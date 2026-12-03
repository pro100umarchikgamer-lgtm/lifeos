"""Check real Chromium frame enforcement against the loopback Mini App."""
import argparse
from dataclasses import replace
from html import escape
import os
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from backend.production import Application
from tool.check_web_platform import fixture, login

TELEGRAM_WEB = 'https://web.telegram.org'
LOOKALIKE = 'https://web.telegram.org.invalid'


def configured_app(backend, settings):
    with backend.connect() as db:
        uid = db.execute("SELECT id FROM users WHERE email='web@example.test'").fetchone()['id']
    return Application(backend, replace(settings, telegram_pilot_enabled=True,
                                         telegram_pilot_bot='uladim_fixture_bot',
                                         telegram_pilot_allowlist=(uid,)))


def open_iframe(context, parent, target):
    # Intercept the fixture parent before any network request to Telegram.
    context.route(parent, lambda route: route.fulfill(content_type='text/html', body=(
        '<!doctype html><meta charset="utf-8"><title>Web iframe fixture</title>'
        '<iframe title="ULADIM" width="480" height="640" '
        'sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox" '
        f'src="{escape(target, quote=True)}"></iframe>'
    )))
    return context.new_page()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--evidence', type=Path)
    args = parser.parse_args()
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
                page = open_iframe(context, parent, app + '&lang=' + lang + '#tgWebAppData=synthetic-fixture')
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
        print(f'TELEGRAM_WEB_FRAME_PASS Chromium {browser.version} official frames, fallback and negative policies')
        browser.close()


if __name__ == '__main__':
    main()
