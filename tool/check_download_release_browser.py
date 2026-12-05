"""Exercise the public download with local signed fixture bytes and synthetic release metadata."""
import argparse
import hashlib
import json
import os
from pathlib import Path

from playwright.sync_api import Error, expect, sync_playwright
from tool.check_web_platform import fixture

OUT = Path(os.environ.get('ULADIM_DOWNLOAD_EVIDENCE', 'web_evidence/download-release'))
CERT = '5fa37e4abf1ec90d5787bd0d7dc4cf0b3f49022172f9d25e91f4d8a76702a96e'
SOURCE = 'a' * 40
APK = Path('tool/testdata/android-releases/first.apk').read_bytes()
DIGEST = hashlib.sha256(APK).hexdigest()
LEGACY_PATH = f'/download/android/{SOURCE}/ULADIM.apk'
MANAGED_PATH = f'/download/android/sha256/{DIGEST}/ULADIM.apk'
LEGACY = {'source': SOURCE, 'version_code': 400002, 'version_name': '1.2.3', 'bytes': len(APK),
          'apk_url': f'https://github.com/pro100umarchikgamer-lgtm/lifeos/releases/download/uladim-native-{SOURCE[:12]}/ULADIM.apk',
          'apk_sha256': DIGEST, 'certificate_sha256': CERT}
MANAGED = {key: value for key, value in LEGACY.items() if key != 'source'}
MANAGED.update(origin='control', apk_url=MANAGED_PATH)


def response_headers(manifest):
    headers = {'Content-Length': str(manifest['bytes']), 'Content-Type': 'application/vnd.android.package-archive',
               'Content-Disposition': 'attachment; filename="ULADIM-400002.apk"',
               'ETag': f'"sha256-{manifest["apk_sha256"]}"', 'X-ULADIM-Version-Code': str(manifest['version_code']),
               'X-ULADIM-APK-SHA256': manifest['apk_sha256'], 'X-ULADIM-Certificate-SHA256': CERT}
    if 'source' in manifest:
        headers['X-ULADIM-Source'] = manifest['source']
    else:
        headers['X-ULADIM-Origin'] = 'control'
    return headers


def serve_fixture_download(app, downloads, state):
    def serve(environ, start_response):
        if environ['PATH_INFO'] == '/download/release.json' and state.get('redirect'):
            start_response('302 Found', [('Location', '/download/redirect-probe'), ('Content-Length', '0')])
            return []
        manifests = {LEGACY_PATH: LEGACY, MANAGED_PATH: MANAGED}
        manifest = manifests.get(environ['PATH_INFO'])
        if manifest and environ['REQUEST_METHOD'] == 'GET':
            downloads.append(environ['PATH_INFO'])
            start_response('200 OK', list(response_headers(manifest).items()))
            return [APK]
        return app(environ, start_response)
    return serve


def assert_card(page, state, unavailable='APK для Android сейчас недоступен'):
    card = page.locator('#android')
    expect(card).to_have_attribute('data-release-state', state, timeout=10000)
    expect(card.locator('form,input,button,summary,code')).to_have_count(0)
    assert 'SHA-256' not in page.locator('main').inner_text()
    download = card.locator('[data-release-download]')
    expect(download).to_have_count(1 if state == 'available' else 0)
    if state == 'unavailable':
        expect(card).to_contain_text(unavailable)
        expect(page.locator('.help-download-grid a.button[href="/app"]')).to_be_visible()
    return card, download


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--engine', choices=('chromium', 'webkit'), default='chromium')
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    checks, downloads, state = [], [], {}
    with fixture(wrap_application=lambda app: serve_fixture_download(app, downloads, state)) as (origin, backend, *_), sync_playwright() as playwright:
        now = int(backend.clock())
        backend.clock = lambda: now
        options = {}
        if args.engine == 'chromium':
            options['args'] = ['--no-sandbox']
            if os.environ.get('ULADIM_CHROMIUM'):
                options['executable_path'] = os.environ['ULADIM_CHROMIUM']
        browser = getattr(playwright, args.engine).launch(**options)
        context = browser.new_context(viewport={'width': 390, 'height': 844})
        page = context.new_page()
        errors, unexpected_requests, apk_requests = [], [], []
        phase = 'baseline'
        page.on('pageerror', lambda error: errors.append((phase, str(error))))
        page.on('request', lambda request: unexpected_requests.append(request.url)
                if not request.url.startswith(origin + '/') or request.url.endswith('/download/redirect-probe') else None)

        def visit(language='ru'):
            nonlocal now
            now += 61
            page.goto(origin + '/download?lang=' + language)

        visit()
        assert_card(page, 'unavailable')
        page.screenshot(path=OUT / 'download-unavailable-390.png', animations='disabled')
        checks.append('actual WSGI with absent APK returns unavailable')
        page.set_viewport_size({'width': 320, 'height': 820})
        for language, unavailable in [('en','The Android APK is currently unavailable'),
                                      ('uz-Latn','Android APK hozir mavjud emas'),
                                      ('uz-Cyrl','Android APK ҳозир мавжуд эмас')]:
            visit(language)
            assert_card(page, 'unavailable', unavailable)
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.set_viewport_size({'width': 390, 'height': 844})
        checks.append('localized unavailable state and browser link in RU, EN and both Uzbek scripts')

        state.update(manifest=LEGACY, headers=response_headers(LEGACY))

        def manifest_reply(route):
            if state.get('redirect'):
                route.continue_()
                return
            if state.get('offline'):
                route.abort('failed')
                return
            route.fulfill(status=state.get('status', 200), headers=state.get('response_headers', {}),
                          content_type=state.get('content_type', 'application/json'),
                          body=state.get('body', json.dumps(state['manifest'])))

        def apk_reply(route):
            request = route.request
            if request.method == 'HEAD':
                apk_requests.append(request.url)
                route.fulfill(status=state.get('apk_status', 200), headers=state['headers'], body=b'')
            else:
                route.continue_()

        # A regular download uses the real signed test APK as bytes. Only the
        # transport tuple simulating the production server uses the production pin.
        page.route('**/download/release.json', manifest_reply)
        page.route('**/download/android/**/ULADIM.apk', apk_reply)
        page.add_init_script('''window.releaseFetches=[];window.releaseSnapshots=[];
          const originalFetch=window.fetch;
          window.fetch=function(url,options){
            if(url.startsWith('/download/'))window.releaseFetches.push([url,options.method,options.credentials,options.cache,options.redirect]);
            return originalFetch.apply(this,arguments);
          };
          new MutationObserver(()=>{
            const card=document.querySelector('#android');
            if(card)window.releaseSnapshots.push([card.dataset.releaseState,card.dataset.versionCode || null,
                card.dataset.apkSha256 || null,card.querySelector('[data-release-download]')?.pathname || null]);
          }).observe(document,{childList:true,subtree:true});''')
        for manifest, path in ((LEGACY, LEGACY_PATH), (MANAGED, MANAGED_PATH)):
            state.update(manifest=manifest, headers=response_headers(manifest))
            apk_requests.clear()
            downloads.clear()
            visit()
            card, download = assert_card(page, 'available')
            expect(download).to_have_text('Скачать APK для Android')
            expect(download).to_have_attribute('href', path)
            expect(card).to_have_attribute('data-version-code', '400002')
            expect(card).to_have_attribute('data-apk-sha256', DIGEST)
            expect(card).to_have_attribute('data-apk-bytes', str(len(APK)))
            expect(card).to_have_attribute('data-certificate-sha256', CERT)
            expect(card.locator('.help-download-meta')).to_contain_text('1.2.3')
            assert page.evaluate('window.releaseFetches') == [
                ['/download/release.json','GET','omit','no-store','error'], [path,'HEAD','omit','no-store','error']]
            for observed in page.evaluate('window.releaseSnapshots'):
                assert observed in [['checking',None,None,None], ['available','400002',DIGEST,path]], observed
            download.focus()
            with page.expect_download() as downloaded:
                page.keyboard.press('Enter')
            file = downloaded.value
            assert file.suggested_filename == 'ULADIM-400002.apk'
            assert Path(file.path()).read_bytes() == APK
            assert apk_requests == [origin + path] and downloads == [path], (apk_requests, downloads)
            checks.append('signed fixture download via ' + ('managed' if 'origin' in manifest else 'legacy') + ' route')
        page.screenshot(path=OUT / 'download-available-390.png', animations='disabled')

        for name in (None, '', '<img src=x onerror=window.injected=true>'):
            state.update(manifest={**MANAGED, 'version_name': name})
            visit()
            card, _ = assert_card(page, 'available')
            if name:
                expect(card.locator('.help-download-meta')).to_contain_text(name)
            else:
                expect(card.locator('.help-download-meta')).to_contain_text('Android · 400002')
            expect(card.locator('img')).to_have_count(0)
        checks.append('optional version name renders as plain text')

        invalid = [
            {'apk_url':'https://example.test/ULADIM.apk'}, {'apk_url':LEGACY['apk_url'].replace('/lifeos/', '/other/')},
            {'apk_url':LEGACY['apk_url'] + '?download=1'}, {'source':'c'*40}, {'source':SOURCE[:12]},
            {'certificate_sha256':'0'*64}, {'apk_sha256':'not-a-digest'}, {'version_code':312000},
            {'bytes':123.5}, {'bytes':0}, {'version_name':12}, {'extra':'unknown'},
        ]
        for change in invalid:
            state.update(manifest={**LEGACY, **change})
            visit()
            assert_card(page, 'unavailable')
            assert page.evaluate('window.releaseFetches.length') == 1, change
        checks.append(f'{len(invalid)} invalid manifests have no download')

        for manifest, key, wrong in ((LEGACY,'X-ULADIM-APK-SHA256','c'*64), (LEGACY,'Content-Length','1'),
                                     (MANAGED,'X-ULADIM-Origin','wrong'), (MANAGED,'Content-Disposition','wrong'),
                                     (MANAGED,'X-ULADIM-Certificate-SHA256','c'*64)):
            state.update(manifest=manifest, headers={**response_headers(manifest), key:wrong})
            visit()
            assert_card(page, 'unavailable')
        state.update(headers=response_headers(MANAGED), apk_status=404)
        visit()
        assert_card(page, 'unavailable')
        checks.append('wrong file tuple or missing current file has no fallback')

        for failure in ({'status':503}, {'body':'{'}, {'content_type':'text/html'}, {'offline':True},
                        {'redirect':True}):
            state.clear()
            state.update(manifest=LEGACY, **failure)
            phase = next(iter(failure))
            visit()
            assert_card(page, 'unavailable')
        phase = 'late response or timeout'
        checks.append('unavailable, malformed, offline and redirected manifests have no fallback')

        pending = []
        state.clear()
        state.update(manifest=LEGACY, headers=response_headers(LEGACY))
        page.unroute('**/download/release.json')
        page.route('**/download/release.json', lambda route: pending.append(route))
        visit()
        assert_card(page, 'checking')
        page.wait_for_function('()=>window.releaseFetches.length===1')
        page.evaluate("history.pushState({},'', '/faq'); publicPage({});")
        expect(page.get_by_role('heading', level=1)).to_have_text('Найдём ответ')
        pending.pop().fulfill(json=LEGACY)
        expect(page.locator('#android')).to_have_count(0)
        checks.append('late release cannot overwrite FAQ')
        visit()
        assert_card(page, 'checking')
        assert_card(page, 'unavailable')
        try:
            pending.pop().abort()
        except Error:
            pass  # The browser may already have canceled the route on timeout.
        checks.append('8-second timeout ends checking without download')
        # WebKit can report the browser's expected redirect rejection as a
        # page error. The rejected fetch must never reach the redirect target.
        redirect_diagnostics = [error for error in errors if args.engine == 'webkit' and error[0] == 'redirect'
                                and error[1].endswith('/download/release.json due to access control checks.')]
        unexpected_errors = [error for error in errors if error not in redirect_diagnostics]
        assert not unexpected_errors and not unexpected_requests, (unexpected_errors, unexpected_requests)
        if redirect_diagnostics:
            checks.append('WebKit reported the expected access-control rejection for redirect:error')
        browser.close()
    print(json.dumps({'engine':args.engine,'checks':checks,'fixture_sha256':DIGEST},ensure_ascii=False))


if __name__ == '__main__':
    main()
