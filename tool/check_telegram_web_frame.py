"""Check browser enforcement and the two Telegram entry points against loopback WSGI."""
import argparse
import base64
import hashlib
import json
import secrets
from dataclasses import replace
from html import escape
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from playwright.sync_api import expect, sync_playwright

from backend.control import totp
from backend.customer_mfa import CustomerMFA
from backend.production import Application
from backend.telegram_pilot import TelegramPilot
from backend.telegram_worker import Poller
from backend.tests.test_google_identity import CLIENT, SyntheticGoogle
from tool.check_web_platform import PASSWORD, fixture, login
from tool.web_browser_navigation import open_settings, open_tab

TELEGRAM_WEB = 'https://web.telegram.org'
LOOKALIKE = 'https://web.telegram.org.invalid'
BOT_ID = 1_101_011_001
SENDER = 1_334_441_222


def configured_app(backend, settings):
    with backend.connect() as db:
        uid = db.execute("SELECT id FROM users WHERE email='web@example.test'").fetchone()['id']
    return Application(backend, replace(settings, telegram_pilot_enabled=True,
                                         telegram_pilot_bot='uladim_fixture_bot',
                                         telegram_pilot_bot_id=BOT_ID, telegram_pilot_allowlist=(uid,)))


def open_iframe(context, parent, target):
    # Intercept the fixture parent before any network request to Telegram.
    context.route(parent, lambda route: route.fulfill(content_type='text/html', body=(
        '<!doctype html><meta charset="utf-8"><title>Web iframe fixture</title>'
        '<iframe title="ULADIM" width="480" height="640" '
        'sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox" '
        f'src="{escape(target, quote=True)}"></iframe>'
    )))
    return context.new_page()


def signed_launch(key, timestamp, sender):
    fields = {
        'auth_date': str(timestamp),
        'query_id': secrets.token_urlsafe(16),
        'user': json.dumps({'id': sender, 'first_name': 'Тест'}, ensure_ascii=False, separators=(',', ':')),
    }
    message = str(BOT_ID) + ':WebAppData\n' + '\n'.join(f'{name}={fields[name]}' for name in sorted(fields))
    fields['signature'] = base64.urlsafe_b64encode(key.sign(message.encode())).decode().rstrip('=')
    fields['hash'] = hashlib.sha256(message.encode()).hexdigest()
    return urlencode(fields)


def check_linked_launch(browser, evidence_dir, *, native_only=False):
    private_key = Ed25519PrivateKey.generate()
    services = {}

    def open_audience(backend, settings):
        settings = replace(settings, telegram_pilot_enabled=True, telegram_pilot_bot='uladim_fixture_bot',
                           telegram_pilot_bot_id=BOT_ID, telegram_pilot_audience='open', telegram_pilot_allowlist=())
        services['telegram'] = TelegramPilot(backend, settings)
        return Application(backend, settings)

    def customer_post(page, action, body):
        return page.evaluate("""async ([action, data]) => {
            const session = await (await fetch('/account/api/session')).json();
            const r = await fetch('/account/api/' + action, {method: 'POST',
                headers: {'Content-Type': 'application/json', 'X-CSRF-Token': session.csrf},
                body: JSON.stringify(data)});
            return {status: r.status, data: await r.json()};
        }""", [action, body])

    with patch('backend.telegram_mini.TELEGRAM_PUBLIC_KEY', private_key.public_key()), \
            patch('tool.check_web_platform.Application', side_effect=open_audience), \
            fixture(https=True) as (origin, backend, *_), \
            browser.new_context(ignore_https_errors=True, service_workers='block', locale='ru-RU',
                                viewport={'width': 390, 'height': 844}) as context:
        reopen_url = 'https://t.me/uladim_fixture_bot?start=uladim_open'
        reopen_label = 'Открыть мини-приложение в Telegram'
        context.route(reopen_url, lambda route: route.fulfill(body='Synthetic private bot chat'))
        # Historic messages contained a plain website URL. The current typed
        # Mini App URL can also be opened as a regular link without any proof.
        plain = context.new_page()
        plain.goto(origin + '/app')
        expect(plain.locator('input[name=password]')).to_be_visible()
        legacy_reopen = plain.get_by_role('link', name=reopen_label, exact=True)
        expect(legacy_reopen).to_have_attribute('href', reopen_url)
        with plain.expect_popup() as bot:
            legacy_reopen.click()
        expect(bot.value.locator('body')).to_have_text('Synthetic private bot chat')
        bot.value.close()
        plain.goto(origin + '/app?telegram=1')
        expect(plain.get_by_role('link', name=reopen_label, exact=True)).to_have_attribute('href', reopen_url)
        expect(plain.locator('input[name=password]')).to_have_count(0)
        plain.close()

        site = context.new_page()
        login(site, origin)
        invite = customer_post(site, 'telegram/invite', {})
        assert invite['status'] == 200
        claim = parse_qs(urlsplit(invite['data']['link']).query)['start'][0]
        now = int(backend.clock())
        def chat_command(number, text):
            return services['telegram'].process({'update_id': number, 'message': {
                'message_id': number, 'date': now, 'text': text,
                'chat': {'type': 'private', 'id': SENDER},
                'from': {'id': SENDER, 'is_bot': False, 'language_code': 'ru'}}})

        reply = chat_command(1, '/start ' + claim)
        assert reply.kind == 'code'
        assert customer_post(site, 'telegram/confirm', {'code': reply.code}) == {
            'status': 200, 'data': {'state': 'linked'}}

        sent = []
        poller = Poller(SimpleNamespace(call=lambda *args: sent.append(args)), services['telegram'], lambda: None)
        poller._send(chat_command(2, '/start ' + parse_qs(urlsplit(reopen_url).query)['start'][0]))
        (send, payload), (set_menu, menu) = sent
        assert (send, set_menu) == ('sendMessage', 'setChatMenuButton')
        chat_button = payload['reply_markup']['inline_keyboard'][0][0]
        assert menu == {'chat_id': SENDER, 'menu_button': {'type': 'web_app', **chat_button}}
        home_url = chat_button['web_app']['url']
        assert home_url == origin + '/app?telegram=1&lang=ru'

        def launch_url(sender, route=''):
            return home_url + route + '#' + urlencode({
                'tgWebAppData': signed_launch(private_key, int(backend.clock()), sender),
                'tgWebAppPlatform': 'webk', 'tgWebAppVersion': '8.0',
            })

        # No site cookies. Simulate a delayed native launch on an existing document,
        # then a new WebView after closing it, using a distinct signed proof each time.
        for width, height in ((320, 760), (390, 844), (820, 1024)):
            with browser.new_context(ignore_https_errors=True, service_workers='block', locale='ru-RU',
                                     viewport={'width': width, 'height': height}, has_touch=True) as mobile:
                mobile.add_init_script('window.TelegramWebviewProxy = {postEvent() {}}')
                exchange = '**/account/api/telegram-mini/session'
                account = '**/account/api/session'
                page = mobile.new_page()
                page.goto(home_url)
                expect(page.get_by_role('link', name=reopen_label, exact=True)).to_be_visible()
                expect(page.locator('input[name=password]')).to_have_count(0)
                initial_document = page.evaluate('performance.timeOrigin')
                fresh = urlsplit(launch_url(SENDER)).fragment
                with page.expect_response(account) as principal, page.expect_response(exchange, timeout=5000) as opened:
                    page.evaluate('hash => { location.hash = hash; }', fresh)
                assert opened.value.status == 200 and principal.value.json()['email'] == 'web@example.test'
                expect(page.get_by_role('heading', name='Сегодня', exact=True)).to_be_visible()
                assert page.evaluate('performance.timeOrigin') == initial_document
                assert page.evaluate('location.hash') == ''
                assert not mobile.cookies(origin)
                page.close()

                reopened = mobile.new_page()
                with reopened.expect_response(exchange) as opened, reopened.expect_response(account) as principal:
                    reopened.goto(launch_url(SENDER))
                assert opened.value.status == 200 and principal.value.json()['email'] == 'web@example.test'
                expect(reopened.get_by_role('heading', name='Сегодня', exact=True)).to_be_visible()
                expect(reopened.locator('input[name=password]')).to_have_count(0)
                assert not mobile.cookies(origin)
                if evidence_dir:
                    evidence_dir.mkdir(parents=True, exist_ok=True)
                    reopened.screenshot(path=evidence_dir / f'native-reopen-{width}.png', animations='disabled')
        print('TELEGRAM_NATIVE_REOPEN_PASS delayed fragment in same document, fresh reopen, no cookies, 320/390/820', flush=True)
        if native_only:
            return

        # Start with a valid normal browser cookie. Telegram's user is still authoritative.
        other = context.new_page()
        with other.expect_response(lambda response: response.url.endswith('/telegram-mini/session')) as unlinked:
            other.goto(launch_url(SENDER + 1))
        assert unlinked.value.json()['error'] == 'telegram_mini_unlinked'
        expect(other.locator('.nav')).to_have_count(0)
        expect(other.locator('input[name=password]')).to_have_count(0)
        pair_link = other.locator('a[href*="section=notifications"]').first
        for width, height in ((320, 640), (390, 844), (820, 1024)):
            other.set_viewport_size({'width': width, 'height': height})
            expect(pair_link).to_be_in_viewport(ratio=1)
            assert pair_link.bounding_box()['height'] >= 44
            assert other.evaluate('document.documentElement.scrollWidth <= innerWidth')
            if evidence_dir:
                evidence_dir.mkdir(parents=True, exist_ok=True)
                other.screenshot(path=evidence_dir / f'telegram-unlinked-{width}.png', animations='disabled')
        other.close()

        for width, height in ((320, 640), (390, 844), (820, 1024)):
            target = launch_url(SENDER)
            parent = TELEGRAM_WEB + '/k/'
            frame_page = open_iframe(context, parent, target)
            frame_page.set_viewport_size({'width': width, 'height': height})
            account_paths = []
            frame_page.on('request', lambda request: account_paths.append(urlsplit(request.url).path)
                          if '/account/api/' in request.url else None)
            delayed = []
            if width == 390:
                pattern = '**/account/api/telegram-mini/session'
                frame_page.route(pattern, lambda route: delayed.append(route))
                with frame_page.expect_request(pattern):
                    frame_page.goto(parent)
            else:
                frame_page.goto(parent)
            frame_page.locator('iframe').evaluate("""(el, size) => {
                document.body.style.margin = '0'; Object.assign(el.style,
                    {width: size[0] + 'px', height: size[1] + 'px', border: '0', display: 'block'});
            }""", [width, height])
            frame = frame_page.frame_locator('iframe')
            if width == 390:
                expect(frame.locator('.boot-splash [role=status]')).to_have_text('Открываем ваш аккаунт…')
                expect(frame.locator('input[name=password], .nav')).to_have_count(0)
                assert len(delayed) == 1
                if evidence_dir:
                    frame_page.locator('iframe').screenshot(path=evidence_dir / 'telegram-launch-loading-390.png',
                                                            animations='disabled')
                delayed[0].continue_()
            expect(frame.get_by_role('heading', name='Сегодня', exact=True)).to_be_visible()
            assert account_paths.count('/account/api/telegram-mini/session') == 1
            assert '/account/api/login' not in account_paths
            assert frame_page.frames[-1].evaluate('location.hash') == ''
            assert frame_page.frames[-1].evaluate('document.documentElement.scrollWidth <= innerWidth')
            if evidence_dir:
                frame_page.locator('iframe').screenshot(path=evidence_dir / f'telegram-linked-{width}.png',
                                                        animations='disabled')
            open_tab(frame, 'Задачи')
            expect(frame.get_by_text('Подготовить план на неделю', exact=True).first).to_be_visible()
            if width == 820:
                document_time = frame_page.frames[-1].evaluate('performance.timeOrigin')
                frame.get_by_role('navigation', name='ULADIM').get_by_role(
                    'button', name='ULADIM', exact=True).click()
                expect(frame.get_by_role('heading', name='Сегодня', exact=True)).to_be_visible()
                expect(frame.locator('input[name=password]')).to_have_count(0)
                assert frame_page.frames[-1].evaluate('performance.timeOrigin') == document_time
                assert account_paths.count('/account/api/telegram-mini/session') == 1
            frame_page.close()

            # An independently opened copy of the exact old launch must receive no authenticated data.
            duplicate = context.new_page()
            with duplicate.expect_response(lambda response: response.url.endswith('/telegram-mini/session')) as reused:
                duplicate.goto(target)
            assert reused.value.json()['error'] == 'telegram_mini_replayed'
            expect(duplicate.locator('.nav')).to_have_count(0)
            duplicate.close()

        def mini_session_status(frame_page, token):
            # A real same-origin request with exactly the credential issued to this synthetic launch.
            return frame_page.frames[-1].evaluate("""async token => {
                const response = await fetch('/account/api/session', {credentials: 'omit',
                    headers: {Authorization: 'Bearer ' + token}});
                return response.status;
            }""", token)

        logout_page = open_iframe(context, TELEGRAM_WEB + '/a/',
                                  launch_url(SENDER, '&view=account&section=signout'))
        with logout_page.expect_response(lambda r: r.url.endswith('/telegram-mini/session')) as opened:
            logout_page.goto(TELEGRAM_WEB + '/a/')
        token = opened.value.json()['session_token']
        frame = logout_page.frame_locator('iframe')
        logout = frame.locator('.signout-panel button[type=submit]')
        expect(logout).to_be_visible()
        assert mini_session_status(logout_page, token) == 200
        with logout_page.expect_response(lambda r: r.url.endswith('/logout')) as signed_out:
            logout.click()
        assert signed_out.value.ok and mini_session_status(logout_page, token) == 401
        expect(frame.locator('.nav')).to_have_count(0)
        logout_page.close()
        assert site.evaluate("async () => (await fetch('/account/api/session')).ok")

        # A fresh launch still works after sign-out, until the owner disconnects the chat.
        page = open_iframe(context, TELEGRAM_WEB + '/a/', launch_url(SENDER))
        with page.expect_response(lambda r: r.url.endswith('/telegram-mini/session')) as opened:
            page.goto(TELEGRAM_WEB + '/a/')
        token = opened.value.json()['session_token']
        frame = page.frame_locator('iframe')
        expect(frame.get_by_role('heading', name='Сегодня', exact=True)).to_be_visible()
        assert mini_session_status(page, token) == 200
        assert customer_post(site, 'telegram/disconnect', {})['status'] == 200
        assert mini_session_status(page, token) == 401
        page.close()
        assert site.evaluate("async () => (await fetch('/account/api/session')).ok")
        site.close()



def check_explicit_entry(browser, evidence_dir):
    """Start with a real Google-created profile and pair bot and website separately."""
    key = Ed25519PrivateKey.generate()
    provider = SyntheticGoogle()
    claims = {}
    mail = {}
    email = 'synthetic-telegram-entry@gmail.com'
    services = {}

    def configure(backend, settings):
        settings = replace(
            settings, registration_mode='open',
            google_client_id=CLIENT, google_client_secret='synthetic-google-secret',
            telegram_pilot_enabled=True, telegram_pilot_bot='uladim_fixture_bot',
            telegram_pilot_bot_id=BOT_ID, telegram_pilot_audience='open', telegram_pilot_allowlist=(),
            telegram_login_client_id='1234567890', telegram_login_client_secret='synthetic-telegram-secret',
        )
        services['pilot'] = TelegramPilot(backend, settings)
        app = Application(backend, settings)
        app.google.verifier = provider
        app.web.telegram_login.verifier = SimpleNamespace(exchange=lambda *_: 'synthetic',
                                                          verify=lambda *_: dict(claims))
        backend._deliver = lambda db, address, code, purpose: mail.update({(address, purpose): code})
        return app

    with patch('backend.telegram_mini.TELEGRAM_PUBLIC_KEY', key.public_key()), \
            patch('tool.check_web_platform.Application', side_effect=configure), \
            fixture(https=True, threaded=True) as (origin, backend, *_):
        now = int(backend.clock())
        backend.clock = lambda: now
        session_url = origin + '/account/api/session'

        def provider_redirect(route, callback):
            route.fulfill(content_type='text/html', body=(
                f'<meta http-equiv="refresh" content="0;url={escape(callback, quote=True)}">'
            ))

        def telegram_oidc(route):
            query = parse_qs(urlsplit(route.request.url).query)
            claims.update(iss='https://oauth.telegram.org', aud='1234567890',
                          sub='synthetic-telegram-entry', id=SENDER, email=email,
                          nonce=query['nonce'][0], iat=now, exp=now + 120)
            callback = origin + '/account/api/telegram-login/callback?' + urlencode({
                'state': query['state'][0], 'code': 'synthetic-provider-code',
            })
            provider_redirect(route, callback)

        def google_oidc(route):
            query = parse_qs(urlsplit(route.request.url).query)
            code = provider.sign(query['nonce'][0], sub='synthetic-google-entry', email=email)
            callback = origin + '/account/api/google/callback?' + urlencode({
                'state': query['state'][0], 'code': code,
            })
            provider_redirect(route, callback)

        def chat_command(number, message):
            return services['pilot'].process({'update_id': number, 'message': {
                'message_id': number, 'date': now, 'text': message,
                'chat': {'type': 'private', 'id': SENDER},
                'from': {'id': SENDER, 'is_bot': False, 'language_code': 'ru'}}})

        def account_counts():
            with backend.connect() as db:
                users = db.execute('SELECT COUNT(*) AS n FROM users').fetchone()['n']
                identities = db.execute('SELECT COUNT(*) AS n FROM telegram_login_identities').fetchone()['n']
                return users, identities

        def new_context(**options):
            return browser.new_context(ignore_https_errors=True, service_workers='block', locale='ru-RU',
                                       viewport={'width': 390, 'height': 844}, **options)

        def evidence(page, name):
            if evidence_dir:
                evidence_dir.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=evidence_dir / (name + '.png'), animations='disabled')

        with new_context() as ordinary:
            ordinary.route('https://accounts.google.com/o/oauth2/v2/auth?*', google_oidc)
            ordinary.route('https://oauth.telegram.org/**', telegram_oidc)
            site = ordinary.new_page()
            site.goto(origin + '/app')
            site.get_by_role('button', name='Продолжить с Google', exact=True).click()
            expect(site.locator('.nav')).to_be_visible()
            uid = site.request.get(session_url).json()['user_id']
            with backend.connect() as db:
                actor = dict(db.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone())
                assert db.execute('SELECT has_password FROM account_credentials WHERE user_id=?',
                                  (uid,)).fetchone()['has_password'] == 0
            assert actor['email'] == email and actor['verified'] == 1
            counts = account_counts()
            assert counts[1] == 0
            backend.family(actor, {'id': str(uuid4()), 'action': 'workspace.create',
                                   'workspace_id': str(uuid4()), 'kind': 'personal', 'name': 'Тестовое пространство'})
            site.reload()

            open_tab(site, 'Профиль')
            open_settings(site, 'notifications')
            chat = site.locator('.telegram-settings')
            with site.expect_response('**/account/api/telegram/invite') as issued:
                chat.get_by_role('button', name='Создать ссылку', exact=True).click()
            assert issued.value.ok
            claim = parse_qs(urlsplit(issued.value.json()['link']).query)['start'][0]
            reply = chat_command(1, '/start ' + claim)
            assert reply.kind == 'code'
            chat.locator('input[name=code]').fill(reply.code)
            with site.expect_response('**/account/api/telegram/confirm') as confirmed:
                chat.get_by_role('button', name='Подтвердить подключение', exact=True).click()
            assert confirmed.value.json() == {'state': 'linked'}
            sent = {}
            Poller(SimpleNamespace(call=lambda name, body: sent.update({name: body})),
                   services['pilot'], lambda: None)._send(chat_command(2, '/start uladim_open'))
            home_url = sent['sendMessage']['reply_markup']['inline_keyboard'][0][0]['web_app']['url']

            for launch in range(2):
                with new_context(has_touch=True) as mobile:
                    mobile.add_init_script('window.TelegramWebviewProxy = {postEvent() {}}')
                    mini = mobile.new_page()
                    requests = []
                    mini.on('request', lambda request: requests.append(urlsplit(request.url).path))
                    proof = urlencode({'tgWebAppData': signed_launch(key, now, SENDER)})
                    with mini.expect_response('**/account/api/telegram-mini/session') as opened, \
                            mini.expect_response('**/account/api/session') as principal:
                        mini.goto(home_url + '#' + proof)
                    assert opened.value.ok and principal.value.json()['user_id'] == uid
                    expect(mini.get_by_role('heading', name='Сегодня', exact=True)).to_be_visible()
                    expect(mini.locator('input[name=email], input[type=password]')).to_have_count(0)
                    assert '/account/api/login' not in requests and not mobile.cookies(origin)
                    if launch == 1:
                        evidence(mini, 'paired-bot-second-launch')
            assert account_counts() == counts

            with new_context() as unlinked:
                unlinked.route('https://oauth.telegram.org/**', telegram_oidc)
                entry = unlinked.new_page()
                entry.goto(origin + '/')
                entry.get_by_role('link', name='Войти', exact=True).first.click()
                entry.get_by_role('button', name='Войти через Telegram', exact=True).click()
                expect(entry.get_by_text('Для этого Telegram-аккаунта вход ещё не подключён.', exact=False)).to_be_visible()
                assert entry.request.get(session_url).status == 401 and account_counts() == counts

            open_settings(site, 'security')
            panel = site.locator('section.card').filter(has=site.get_by_role(
                'heading', name='Вход через Telegram', exact=True))
            expect(panel.get_by_text('Для подключения входа через Telegram сначала установите пароль.',
                                     exact=False)).to_be_visible()
            panel.get_by_role('button', name='Настроить пароль ULADIM', exact=True).click()
            dialog = site.get_by_role('dialog', name='Настроить пароль ULADIM', exact=True)
            expect(dialog).to_contain_text('с которым вы уже входили в ULADIM через Google')
            dialog.locator('input[name=email]').fill(email)
            dialog.get_by_role('button', name='Отправить код', exact=True).click()
            expect(dialog).to_contain_text('Если чат Telegram был подключён, подключите его снова')
            evidence(site, 'google-password-setup')
            dialog.locator('input[name=code]').fill(mail[(email, 'recovery')])
            dialog.locator('input[name=new-password]').fill(PASSWORD)
            with site.expect_response('**/account/api/reset') as reset:
                dialog.get_by_role('button', name='Сохранить пароль', exact=True).click()
            assert reset.value.ok
            expect(dialog).to_have_count(0)
            expect(site.locator('input[name=email]')).to_have_value(email)
            assert site.request.get(session_url).status == 401

            mfa = CustomerMFA(backend)
            enrollment = mfa.begin(actor, PASSWORD)
            seed = enrollment['totp_secret']
            mfa.enable(actor, PASSWORD, enrollment['enrollment'], totp(seed, now // 30))

            now += 30
            site.locator('input[name=password]').fill(PASSWORD)
            site.get_by_role('button', name='Войти', exact=True).click()
            expect(site.get_by_role('heading', name='Двухфакторная защита', exact=True)).to_be_visible()
            site.locator('input[name=code]').fill(totp(seed, now // 30))
            site.get_by_role('button', name='Войти', exact=True).click()
            expect(site.locator('.nav')).to_be_visible()
            open_tab(site, 'Профиль')
            open_settings(site, 'security')
            consent = panel.get_by_role('checkbox', name='Разрешить использовать этот Telegram-аккаунт для входа в ULADIM')
            expect(consent).not_to_be_checked()
            assert account_counts() == counts
            consent.check()
            now += 30
            panel.locator('input[name=password]').fill(PASSWORD)
            panel.locator('input[name=code]').fill(totp(seed, now // 30))
            panel.get_by_role('button', name='Подключить вход', exact=True).click()
            expect(panel.get_by_text('Вход через Telegram подключён.', exact=True)).to_be_visible()
            assert account_counts() == (counts[0], 1)
            assert site.request.get(session_url).json()['user_id'] == uid
            # Initial password setup uses the existing recovery path, which revokes the chat link.
            assert site.request.get(origin + '/account/api/telegram').json()['state'] == 'disconnected'

            with new_context() as linked:
                linked.route('https://oauth.telegram.org/**', telegram_oidc)
                entry = linked.new_page()
                entry.goto(origin + '/account')
                entry.get_by_role('button', name='Войти через Telegram', exact=True).click()
                expect(entry.get_by_role('heading', name='Двухфакторная защита', exact=True)).to_be_visible()
                expect(entry.locator('input[name=email], input[type=password]')).to_have_count(0)
                assert entry.request.get(session_url).status == 401
                evidence(entry, 'linked-telegram-web-mfa')
                now += 30
                entry.locator('input[name=code]').fill(totp(seed, now // 30))
                entry.get_by_role('button', name='Войти', exact=True).click()
                expect(entry.get_by_role('heading', name='Сегодня', exact=True)).to_be_visible()
                assert entry.request.get(session_url).json()['user_id'] == uid
                assert account_counts() == (counts[0], 1)
        print(f'TELEGRAM_ENTRY_UI_PASS {browser.browser_type.name} {browser.version} Google-created profile, '
              'bot code, two cookieless starts, unlinked refusal, explicit web consent, passwordless sign-in with MFA',
              flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--evidence', type=Path)
    parser.add_argument('--linked-evidence-dir', type=Path)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--native-only', action='store_true')
    selection.add_argument('--entry-only', action='store_true')
    parser.add_argument('--engine', choices=('chromium', 'webkit'), default='chromium')
    args = parser.parse_args()
    if args.native_only or args.entry_only:
        with sync_playwright() as runtime:
            binary = os.environ.get('ULADIM_CHROMIUM') if args.engine == 'chromium' else None
            browser = getattr(runtime, args.engine).launch(**({'executable_path': binary} if binary else {}))
            if args.entry_only:
                check_explicit_entry(browser, args.linked_evidence_dir)
            else:
                check_linked_launch(browser, args.linked_evidence_dir, native_only=True)
            browser.close()
        return
    with patch('tool.check_web_platform.Application', side_effect=configured_app), \
            fixture(https=True) as (origin, *_), sync_playwright() as runtime:
        binary = os.environ.get('ULADIM_CHROMIUM')
        # The intercepted public parent points to a loopback HTTPS fixture.
        # Keep CSP enforcement while removing Chromium's unrelated loopback prompt.
        browser = runtime.chromium.launch(args=['--disable-features=LocalNetworkAccessChecks'],
                                          **({'executable_path': binary} if binary else {}))
        with browser.new_context(ignore_https_errors=True, service_workers='block', locale='ru-RU',
                                 viewport={'width': 520, 'height': 690}) as context:
            app = origin + '/app?telegram=1&view=account&section=notifications&google=return&telegramLogin=return'
            for path, lang, label in (('/a/', 'en', 'Open ULADIM in your browser'),
                                      ('/k/', 'ru', 'Открыть ULADIM в браузере')):
                parent = TELEGRAM_WEB + path
                page = open_iframe(context, parent, app + '&lang=' + lang + '#tgWebAppVersion=8.0')
                account_requests = []
                page.on('request', lambda request: account_requests.append(urlsplit(request.url).path)
                        if urlsplit(request.url).path.startswith('/account/api/') else None)
                page.goto(parent)
                embedded = page.frame_locator('iframe')
                expect(embedded.locator('html')).to_have_attribute('data-telegram-mini', 'true')
                fallback = embedded.get_by_role('link', name=label, exact=True)
                expect(fallback).to_be_visible()
                expect(fallback).to_have_attribute('href', origin + f'/app?lang={lang}&view=account&section=notifications')
                expect(fallback).to_have_attribute('target', '_blank')
                expect(fallback).to_have_attribute('rel', 'noopener noreferrer')
                expect(embedded.locator('form')).to_have_count(0)
                assert page.frames[-1].evaluate('location.hash') == ''
                if path == '/k/':
                    if args.evidence:
                        args.evidence.parent.mkdir(parents=True, exist_ok=True)
                        page.screenshot(path=args.evidence)
                    with page.expect_popup() as popup:
                        fallback.click()
                    separate_tab = popup.value
                    separate_tab.wait_for_url(origin + '/app?view=account&section=notifications')
                    assert separate_tab.evaluate('window.opener === null')
                    login(separate_tab, origin)
                    page.reload()
                    expect(fallback).to_be_visible()
                    expect(embedded.locator('form')).to_have_count(0)
                    separate_tab.close()
                assert not account_requests, account_requests
                page.close()

            for parent, path, directive in (
                    (LOOKALIKE + '/', '/app?telegram=1', 'frame-ancestors https://web.telegram.org'),
                    (TELEGRAM_WEB + '/ordinary', '/app', "frame-ancestors 'none'"),
                    (TELEGRAM_WEB + '/duplicate', '/app?telegram=1&telegram=1', "frame-ancestors 'none'"),
                    (TELEGRAM_WEB + '/asset', '/app/assets/index.html?telegram=1', "frame-ancestors 'none'"),
                    (TELEGRAM_WEB + '/api', '/account/api/config?telegram=1', "frame-ancestors 'none'")):
                page = open_iframe(context, parent, origin + path)
                with page.expect_console_message(predicate=lambda message: directive in message.text):
                    page.goto(parent)
                expect(page.frame_locator('iframe').locator('#root')).to_have_count(0)
                page.close()
        check_linked_launch(browser, args.linked_evidence_dir)
        check_explicit_entry(browser, args.linked_evidence_dir)
        print(f'TELEGRAM_WEB_FRAME_PASS Chromium {browser.version} old link, typed chat/menu, first frame, paired launches, sign-out, unlink and frame policies')
        browser.close()


if __name__ == '__main__':
    main()
