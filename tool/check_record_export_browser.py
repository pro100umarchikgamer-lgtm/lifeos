"""The real export route and file download on ordinary and signed Mini App pages."""
import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
from urllib.parse import parse_qs, urlencode, urlsplit

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from playwright.sync_api import expect, sync_playwright

from backend.production import Application
from backend.telegram_pilot import TelegramPilot
from tool.check_telegram_web_frame import BOT_ID, SENDER, signed_launch
from tool.check_web_platform import PASSWORD, fixture, login


def check_download(page, section, expected_workspace, *, fail_once=False):
    page.locator('select[name=export-section]').select_option(section)
    prepare = page.get_by_role('button', name='Подготовить файл', exact=True)
    save = page.get_by_role('button', name='Скачать JSON', exact=True)
    if fail_once:
        page.route('**/account/api/export/page', lambda route: route.abort())
        prepare.click()
        expect(prepare).to_be_enabled()
        expect(page.locator('select[name=export-section]')).to_be_enabled()
        expect(save).to_be_hidden()
        page.unroute('**/account/api/export/page')
    pages = []

    def collect(response):
        if response.url.endswith('/account/api/export/page'):
            pages.append(response)

    page.on('response', collect)
    try:
        prepare.click()
        expect(save).to_be_visible()
    except AssertionError as error:
        statuses = [(response.status, response.json().get('error')) for response in pages]
        raise AssertionError((statuses, page.locator('.card [role=status]').all_text_contents())) from error
    finally:
        page.remove_listener('response', collect)
    with page.expect_download() as downloaded:
        save.click()
    assert downloaded.value.suggested_filename == 'ULADIM-records.json'
    archive = json.loads(Path(downloaded.value.path()).read_bytes())
    assert all(response.ok and response.header_value('cache-control') == 'no-store' for response in pages)
    expected = [response.json() for response in pages]
    assert archive == {**expected[0]['metadata'], 'records': [row for part in expected for row in part['records']]}
    assert archive['section'] == section
    assert archive['workspace']['name'] == expected_workspace
    assert archive['format'] == 'uladim-export' and archive['records']
    page.locator('select[name=export-section]').select_option('calendar' if section == 'notes' else 'notes')
    expect(save).to_be_hidden()
    return archive


def cancel_unlink(page, destination):
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    page.goto(destination)
    warning = 'Все сеансы ULADIM завершатся, а чат Telegram отвяжется.'
    expect(page.get_by_text(warning, exact=False)).to_be_visible()
    page.get_by_role('button', name='Отключить вход', exact=True).click()
    dialog = page.get_by_role('dialog')
    expect(dialog.get_by_text(warning, exact=False)).to_be_visible()
    expect(dialog.get_by_text('привяжите чат новым кодом', exact=False)).to_be_visible()
    dialog.locator('input[name=password]').fill(PASSWORD)
    dialog.get_by_role('button', name='Отмена', exact=True).click()
    expect(dialog).to_have_count(0)
    assert not any(url.endswith('/account/api/telegram-login/unlink') for url in requests)



def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--engine', choices=('chromium', 'webkit'), default='chromium')
    args = parser.parse_args()
    private_key = Ed25519PrivateKey.generate()
    services = SimpleNamespace()

    def configured(backend, settings):
        settings = replace(settings, telegram_pilot_enabled=True, telegram_pilot_bot='uladim_fixture_bot',
                           telegram_pilot_bot_id=BOT_ID, telegram_pilot_audience='open',
                           telegram_login_client_id='1234567890', telegram_login_client_secret='synthetic-only')
        services.pilot = TelegramPilot(backend, settings)
        return Application(backend, settings)

    def post(page, path, body):
        return page.evaluate("""async ([path, body]) => {
            const session = await (await fetch('/account/api/session')).json();
            const response = await fetch('/account/api/' + path, {
                method: 'POST', headers: {'Content-Type': 'application/json','X-CSRF-Token': session.csrf},
                body: JSON.stringify(body),
            });
            if (!response.ok) throw Error('Request ' + path + ': ' + response.status);
            return response.json();
        }""", [path, body])

    with patch('backend.telegram_mini.TELEGRAM_PUBLIC_KEY', private_key.public_key()), \
            patch('tool.check_web_platform.Application', side_effect=configured), \
            fixture(https=True) as (origin, backend, actor, workspace), \
            patch('backend.record_export.PAGE_ROWS', 1), sync_playwright() as runtime:
        executable = os.getenv('ULADIM_CHROMIUM') if args.engine == 'chromium' else None
        browser = getattr(runtime, args.engine).launch(**({'executable_path': executable} if executable else {}))
        options = {'ignore_https_errors': True, 'accept_downloads': True, 'locale': 'ru-RU',
                   'viewport': {'width': 390, 'height': 844}, 'service_workers': 'block'}
        with browser.new_context(**options) as site_context:
            site = site_context.new_page()
            operation = {'id': str(uuid4()), 'action': 'record.put', 'record_id': str(uuid4()),
                         'kind': 'note', 'revision': 0, 'visibility': 'private', 'audience': [],
                         'data': {'body': 'Вторая тестовая заметка'}}
            assert backend.batch(actor, workspace, [operation])['results'][0]['status'] == 'accepted'
            login(site, origin)
            site.goto(origin+'/app?settings=deletion')
            site.get_by_role('button', name='Скачать копию записей', exact=True).click()
            personal = 'Личное пространство'
            archive = check_download(site, 'notes', personal, fail_once=True)
            assert [r['kind'] for r in archive['records']] == ['note', 'note']
            claim = parse_qs(urlsplit(post(site, 'telegram/invite', {})['link']).query)['start'][0]
            linked = services.pilot.process({'update_id': 1, 'message': {
                'message_id': 1, 'date': int(backend.clock()), 'text': '/start ' + claim,
                'chat': {'type': 'private', 'id': SENDER},
                'from': {'id': SENDER, 'is_bot': False, 'language_code': 'ru'}}})
            assert linked.kind == 'code'
            assert post(site, 'telegram/confirm', {'code': linked.code}) == {'state': 'linked'}

            with browser.new_context(**options) as mini_context:
                mini_context.add_init_script("""window.nativeEvents = [];
                    window.TelegramWebviewProxy = {postEvent(name, data) {
                       window.nativeEvents.push({name, data:JSON.parse(data)});
                    }};""")
                mini = mini_context.new_page()
                route = '/app?view=account&section=data-export'
                proof = signed_launch(private_key, int(backend.clock()), SENDER)
                launch = route + '&telegram=1&lang=ru#' + urlencode({'tgWebAppData': proof, 'tgWebAppVersion': '8.0'})
                mini.goto(origin+launch)
                expect(mini.get_by_role('heading', name='Скачать копию записей', exact=True).first).to_be_visible()
                assert mini_context.cookies() == []
                money = check_download(mini, 'finance', personal)
                assert all(r['data'].get('amount_minor', '0').isdigit() for r in money['records'])
                fallback = mini.get_by_role('link', name='Открыть в браузере', exact=True)
                expect(fallback).to_have_attribute('href', origin+route+'&lang=ru')
                fallback.click()
                external_url = mini.evaluate("nativeEvents.filter(e=>e.name==='web_app_open_link').at(-1).data.url")
                assert external_url == origin+route+'&lang=ru'
                assert proof not in mini.url

                with browser.new_context(**options) as external_context:
                    external = external_context.new_page()
                    external.goto(external_url)
                    exterior = external.get_by_role('button', name='Войти', exact=True)
                    expect(exterior).to_be_visible()
                    expect(external.get_by_role('button', name='Подготовить файл', exact=True)).to_have_count(0)
                    external.locator('input[name=email]').fill('web@example.test')
                    external.locator('input[name=password]').fill(PASSWORD)
                    exterior.click()
                    expect(external.get_by_role('heading', name='Скачать копию записей', exact=True).first).to_be_visible()
                    check_download(external, 'notes', personal)
            with backend.transaction() as db:
                db.execute('INSERT INTO account_credentials VALUES(?,1) ON CONFLICT(user_id) DO NOTHING', (actor['id'],))
                db.execute('INSERT INTO telegram_login_identities VALUES(?,?,?)',
                           ('1234567890', 'synthetic-export-test', actor['id']))
            security = '/app?view=account&section=security'
            cancel_unlink(site, origin + security)
            with browser.new_context(**options) as mini_context:
                mini_context.add_init_script("window.TelegramWebviewProxy = {postEvent() {}};")
                mini = mini_context.new_page()
                def launch_security():
                    proof = signed_launch(private_key, int(backend.clock()), SENDER)
                    return origin + security + '&telegram=1&lang=ru#' + urlencode({
                        'tgWebAppData': proof, 'tgWebAppVersion': '8.0',
                    })
                cancel_unlink(mini, launch_security())
                with backend.connect() as db:
                    assert db.execute('SELECT 1 FROM telegram_pilot_links WHERE user_id=?', (actor['id'],)).fetchone()
                    assert db.execute('SELECT 1 FROM telegram_login_identities WHERE user_id=?', (actor['id'],)).fetchone()
                mini.goto(launch_security())
                expect(mini.get_by_role('button', name='Отключить вход', exact=True)).to_be_visible()
                site.get_by_role('button', name='Отключить вход', exact=True).click()
                confirm = site.get_by_role('dialog')
                confirm.locator('input[name=password]').fill(PASSWORD)
                with site.expect_response(lambda response: response.url.endswith('/account/api/telegram-login/unlink')) as revoked:
                    confirm.get_by_role('button', name='Отключить вход', exact=True).click()
                assert revoked.value.status == 200
                assert site.request.get(origin + '/account/api/session').status == 401
                with mini.expect_response(lambda response: response.url.endswith('/account/api/telegram-mini/session')) as launch:
                    mini.goto(launch_security())
                assert launch.value.status == 403 and launch.value.json()['error'] == 'telegram_mini_unlinked'
        browser.close()
        print(f'RECORD_EXPORT_BROWSER_PASS {args.engine} {browser.version}: normal and signed JSON download; recovery from failure; credential-free browser handoff; cancel and confirm disconnect')


if __name__ == '__main__':
    main()
