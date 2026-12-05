"""Check real Chromium frame enforcement against the loopback Mini App."""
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

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from playwright.sync_api import expect, sync_playwright

from backend.production import Application
from backend.telegram_pilot import TelegramPilot
from backend.telegram_worker import Poller
from tool.check_web_platform import fixture, login
from tool.web_browser_navigation import open_tab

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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--evidence', type=Path)
    parser.add_argument('--linked-evidence-dir', type=Path)
    parser.add_argument('--native-only', action='store_true')
    parser.add_argument('--engine', choices=('chromium', 'webkit'), default='chromium')
    args = parser.parse_args()
    if args.native_only:
        with sync_playwright() as runtime:
            binary = os.environ.get('ULADIM_CHROMIUM') if args.engine == 'chromium' else None
            browser = getattr(runtime, args.engine).launch(**({'executable_path': binary} if binary else {}))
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
        print(f'TELEGRAM_WEB_FRAME_PASS Chromium {browser.version} old link, typed chat/menu, first frame, paired launches, sign-out, unlink and frame policies')
        browser.close()


if __name__ == '__main__':
    main()
