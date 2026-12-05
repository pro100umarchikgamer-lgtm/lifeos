"""Targeted public help/legal acceptance. Disposable fixture; no real accounts."""
import argparse
import json, os
from pathlib import Path
from urllib.request import urlopen
from playwright.sync_api import sync_playwright, expect
from tool.check_web_platform import fixture, login
from tool.web_browser_navigation import open_settings, open_tab

OUT=Path(os.environ.get('ULADIM_PUBLIC_HELP_EVIDENCE','web_evidence/public-help'))
PAGES={'/faq':'.help-question','/privacy':'.help-document','/terms':'.help-document','/delete-account':'.help-steps','/support':'.help-support-grid','/download':'.help-download-grid','/plans':'.help-plans'}
ANCHORS=('today','tasks','calendar','notes','finances','account','security','notifications','recovery','family','import','support','privacy','deletion','plans','installation','delete-staff-account','statement')
GUIDE_ANCHORS=('first-record','account','today','tasks','calendar','notes','finances','statement',
               'import','family','notifications','security','telegram','services','installation')


def check_public_guide(browser, origin):
    context = browser.new_context(viewport={'width': 1024, 'height': 850}, reduced_motion='reduce',
                                  ignore_https_errors=True)
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        login(page, origin)
        open_tab(page, 'Профиль')
        open_settings(page, 'profile')
        page.locator('.settings-content').get_by_role('button', name='Выйти', exact=True).click()
        page.locator('.signout-panel button[type=submit]').click()
        expect(page.get_by_role('heading', name='Войти', exact=True)).to_be_visible()
        assert page.request.get(origin + '/account/api/session').status == 401
        page.goto(origin + '/')
        expect(page.locator('body.surface-loading')).to_have_count(0)
        guide_link = page.locator('header a[href="/docs"]')
        expect(guide_link).to_be_visible()
        expect(guide_link).to_have_text('Руководство')
        guide_link.focus()
        expect(guide_link).to_be_focused()
        page.keyboard.press('Enter')
        expect(page.get_by_role('heading', level=1)).to_have_text('Руководство по ULADIM')
        assert page.url == origin + '/docs'
        page.screenshot(path=OUT / 'guide-ru-desktop.png', animations='disabled')

        # A visitor can read every topic even while the account service is unavailable.
        page.route('**/account/api/config', lambda route: route.fulfill(status=503))
        titles = {'ru': 'Руководство по ULADIM', 'en': 'ULADIM guide',
                  'uz-Latn': 'ULADIM qo‘llanmasi', 'uz-Cyrl': 'ULADIM қўлланмаси'}
        for language, title in titles.items():
            page.set_viewport_size({'width': 320, 'height': 820})
            page.goto(origin + '/docs?lang=' + language)
            expect(page.locator('html')).to_have_attribute('lang', language)
            expect(page.get_by_role('heading', level=1)).to_have_text(title)
            toc = page.locator('.public-guide .guide-navigation')
            assert tuple(toc.locator('a').evaluate_all('links => links.map(link => link.hash.slice(1))')) == GUIDE_ANCHORS
            for width in (320, 390, 820, 1440):
                page.set_viewport_size({'width': width, 'height': 850})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (language, width)
            page.set_viewport_size({'width': 390, 'height': 844})
            for anchor in GUIDE_ANCHORS:
                item = toc.locator(f'a[href="#{anchor}"]')
                item.focus()
                page.keyboard.press('Enter')
                target = page.locator(f'main #{anchor}')
                expect(target).to_be_focused()
                expect(target.get_by_role('heading', level=2).first).to_be_in_viewport()
                assert page.url.endswith('#' + anchor), page.url
                assert item.bounding_box()['height'] >= 44, (language, anchor)
                if anchor == 'telegram':
                    for command in ('/task','/tasks','/note','/notes','/calendar','/balance','/transactions','/disconnect'):
                        expect(target).to_contain_text(command)
                    page.screenshot(path=OUT / f'guide-{language}-phone-telegram.png', animations='disabled')
            expect(page.locator('#statement')).to_contain_text('XLSX')
            expect(page.locator('#import')).to_contain_text('Google Keep')
            assert page.locator('#statement').locator('#import').count() == 0
            assert page.locator('#account a[href="/account"]').count() == 1
            assert page.locator('#installation a[href="/download"]').count() == 1
        page.goto(origin + '/docs?lang=ru#import')
        expect(page.get_by_role('heading', name='Перенос данных в ULADIM')).to_be_in_viewport()
        editorial = []
        page.route('**/public-pages/document?*', lambda route: editorial.append(route))
        with page.expect_request('**/public-pages/document?*'):
            page.reload()
        telegram = page.locator('#guide-link-telegram')
        telegram.focus()
        page.keyboard.press('Enter')
        expect(page.locator('#telegram')).to_be_focused()
        editorial.pop().fulfill(json={'page': '/docs', 'locale': 'ru', 'revision': 1,
                                      'content': {'fields': {'title': 'Руководство ULADIM · тест'}, 'regions': {}}})
        expect(page.get_by_role('heading', level=1)).to_have_text('Руководство ULADIM · тест')
        expect(page.locator('#telegram')).to_be_focused()
        assert page.url.endswith('#telegram')
        page.unroute('**/public-pages/document?*')
        page.locator('#installation a[href="/download"]').click()
        expect(page.locator('#android')).to_have_attribute('data-release-state', 'unavailable')
        expect(page.locator('a[data-release-download]')).to_have_count(0)
        assert not errors, errors
    finally:
        context.close()
    print('PUBLIC_GUIDE_PASS logout, landing keyboard path, 15 anchors x 4 locales, widths 320/390/820/1440, account outage, editorial focus and both import paths', flush=True)


def visit_help(page, origin, path, selector, errors):
    response = None
    try:
        response = page.goto(origin + path)
        page.wait_for_selector(selector)
    except Exception:
        diagnostic = {
            'path': path, 'actual_url': page.url,
            'response_status': response.status if response else None,
            'selector': selector, 'page_errors': list(errors),
            'body_excerpt': page.locator('body').inner_text(timeout=1000)[:1600],
            'selector_nodes': page.locator(selector).evaluate_all("""nodes => nodes.slice(0,4).map(node => {
                const style=getComputedStyle(node),rect=node.getBoundingClientRect();
                return {tag:node.tagName,classes:node.className,display:style.display,
                    visibility:style.visibility,width:rect.width,height:rect.height,
                    text:node.textContent.slice(0,120)};
            })"""),
        }
        (OUT / 'navigation-failure.json').write_text(json.dumps(diagnostic, ensure_ascii=False, indent=2)+'\n')
        print(json.dumps({'public_help_navigation_failure': diagnostic}, ensure_ascii=False), flush=True)
        raise


def check_faq_refresh(browser, origin):
    for order in (('config', 'editorial'), ('editorial', 'config')):
        page = browser.new_page(locale='ru-RU')
        try:
            pending = {}
            page.route('**/account/api/config', lambda route: pending.__setitem__('config', route))
            page.route('**/public-pages/document?*', lambda route: pending.__setitem__('editorial', route))
            with page.expect_request('**/account/api/config'), page.expect_request('**/public-pages/document?*'):
                page.goto(origin+'/faq?lang=ru')

            search = page.locator('#help-search')
            details = page.locator('details#plans')
            answer = details.locator('.telegram-beta-terms')
            summary = details.locator('summary')
            search.fill('Telegram Plus')
            search.press('Home')
            expect(answer).to_be_visible()

            def complete(source):
                search.evaluate('(input, source) => input.dataset.refresh = source', source)
                if source == 'config':
                    response = {'public_legal': {'operatorName': 'Synthetic late config'}}
                else:
                    response = {'page': '/faq', 'locale': 'ru', 'revision': 1,
                                'content': {'fields': {'title': 'Поздняя редакция FAQ'}, 'regions': {}}}
                pending.pop(source).fulfill(json=response)
                expect(search).not_to_have_attribute('data-refresh', source)
                if source == 'editorial':
                    expect(page.get_by_role('heading', level=1)).to_have_text('Поздняя редакция FAQ')

            complete(order[0])
            expect(search).to_have_value('Telegram Plus')
            expect(search).to_be_focused()
            assert search.evaluate('(input) => input.selectionStart') == 0
            expect(answer).to_be_visible()

            latest_query = 'Telegram Plus'
            if order[0] == 'config':
                summary.focus()
                summary.press('Enter')
                expect(answer).to_be_hidden()
            else:
                latest_query = 'Plus Telegram'
                search.fill(latest_query)
                search.press('Home')
            complete(order[1])
            expect(search).to_have_value(latest_query)
            expect(details).to_be_visible()
            if order[0] == 'config':
                expect(summary).to_be_focused()
                expect(answer).to_be_hidden()
                summary.press('Enter')
            else:
                expect(search).to_be_focused()
                assert search.evaluate('(input) => input.selectionStart') == 0
            expect(answer).to_be_visible()
        finally:
            page.close()
    print('FAQ_REFRESH_PASS delayed config/editorial in both orders; query, caret, focus and disclosure retained', flush=True)


def check_statement_faq(browser, origin):
    catalog = json.loads(Path('backend/webassets/app/translations.json').read_text())
    keys = catalog['groups']['grp_483a7f1d812d']
    formats = ('CSV', 'TSV', 'TXT', 'JSON', 'OFX', 'QIF', 'PDF', 'XLSX')
    queries = {'ru':'выписк', 'en':'statement', 'uz-Latn':'ko‘chirma', 'uz-Cyrl':'кўчирма'}
    for index, (language, query) in enumerate(queries.items()):
        page = browser.new_page(viewport={'width':320, 'height':820}, reduced_motion='reduce')
        pending = {}
        try:
            page.route('**/account/api/config', lambda route: pending.__setitem__('config', route))
            page.route('**/public-pages/document?*', lambda route: pending.__setitem__('editorial', route))
            with page.expect_request('**/account/api/config'), page.expect_request('**/public-pages/document?*'):
                page.goto(origin+'/faq?lang='+language)
            search = page.locator('#help-search')
            question = page.locator('details#statement')
            route = question.locator('a[href="/docs#statement"]')
            search.fill(query)
            search.press('Home')
            expect(route).to_be_visible()
            texts = [catalog['translations'][language].get(key) or catalog['source'][key]['values'][language]
                     for key in (keys['help'], keys['import_pdf_scanned'])]
            assert all(value in texts[0] for value in formats) and '5 ' in texts[0], texts[0]
            responses = {'config':{'public_legal':{'operatorName':'Synthetic delayed config'}},
                         'editorial':{'page':'/faq', 'locale':language, 'revision':1,
                                      'content':{'fields':{'title':'Synthetic retained search'},'regions':{}}}}
            order = ('editorial','config') if index % 2 else ('config','editorial')
            for source in order:
                search.evaluate('(input, source) => input.dataset.refresh = source', source)
                pending.pop(source).fulfill(json=responses[source])
                expect(search).not_to_have_attribute('data-refresh', source)
                expect(search).to_have_value(query)
                expect(search).to_be_focused()
                assert search.evaluate('input => input.selectionStart') == 0
                expect(route).to_be_visible()
            for text in texts:
                expect(question.get_by_text(text, exact=True)).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.set_viewport_size({'width':390,'height':844})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            if language == 'ru':
                question.screenshot(path=OUT/'faq-statement-search-390.png', animations='disabled')
            # The delay probes are complete. Let the next document load without interception.
            page.unroute_all(behavior='wait')
            route.focus()
            page.keyboard.press('Enter')
            page.wait_for_url(origin+'/docs#statement', wait_until='commit', timeout=5000)
            expect(page.locator('#statement h2')).to_be_in_viewport()
            assert page.url.endswith('/docs#statement'), page.url
            expect(page.locator('html')).to_have_attribute('lang', language)
            for text in texts:
                expect(page.locator('#statement').get_by_text(text, exact=True)).to_be_visible()
                expect(page.locator('#import').get_by_text(text, exact=True)).to_have_count(0)
            for width in (320,390):
                page.set_viewport_size({'width':width,'height':844})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            if language == 'ru':
                page.screenshot(path=OUT/'guide-statement-formats-390.png', animations='disabled')
        finally:
            page.close()
    print('STATEMENT_FAQ_PASS four locales, 320/390, delayed config/editorial both orders, keyboard link, shared formats and scanned PDF help', flush=True)


def statement_anchor_state(page, stage):
    state = page.evaluate('''() => {
        const heading = document.querySelector('main #statement > h2');
        const rect = heading?.getBoundingClientRect();
        const hit = rect && document.elementFromPoint(rect.x + rect.width/2, rect.y + rect.height/2);
        return {url:location.pathname + location.search + location.hash, hash:location.hash,
                loading:document.body.classList.contains('surface-loading'), scrollY,
                rect:rect?.toJSON() ?? null, viewportHeight:innerHeight,
                visibility:heading ? getComputedStyle(heading).visibility : null,
                hit:!!heading?.contains(hit)};
    }''')
    print(json.dumps({'statement_anchor': stage, **state}), flush=True)
    assert state['hash'] == '#statement', state
    if stage == 'committed':
        assert state['loading'] and state['rect'] is None, state
    else:
        expect(page.locator('main #statement > h2')).to_be_in_viewport(ratio=1)
        assert not state['loading'] and state['visibility'] == 'visible' and state['hit'], state
        assert 0 <= state['rect']['top'] < state['rect']['bottom'] <= state['viewportHeight'], state


def check_statement_anchor(browser, origin):
    context = browser.new_context(viewport={'width':320, 'height':820}, has_touch=True, reduced_motion='reduce')
    page = context.new_page()
    pending = {}
    source_url = '**/assets/public-guide.json'
    editorial_url = '**/public-pages/document?page=%2Fdocs&*'
    target_url = origin+'/docs#statement'
    try:
        page.goto(origin+'/faq?lang=ru')
        search = page.locator('#help-search')
        search.fill('выписк')
        statement_link = page.locator('details#statement a[href="/docs#statement"]')
        page.route(source_url, lambda route: pending.__setitem__('guide', route))
        page.route(editorial_url, lambda route: pending.__setitem__('editorial', route))
        with page.expect_request(source_url), page.expect_request(editorial_url):
            statement_link.tap()
            page.wait_for_url(target_url, wait_until='commit')
        expect(page.locator('body.surface-loading')).to_have_count(1)
        statement_anchor_state(page, 'committed')
        pending.pop('guide').continue_()
        expect(page.locator('body.surface-loading')).to_have_count(0)
        statement_anchor_state(page, 'initial')

        editorial_title = 'Синтетическая редакция руководства'
        pending.pop('editorial').fulfill(json={
            'page':'/docs', 'locale':'ru', 'revision':1,
            'content':{'fields':{'title':editorial_title, 'lead':'Синтетический текст редактора. ' * 120},
                       'regions':{}},
        })
        expect(page.get_by_role('heading', level=1)).to_have_text(editorial_title)
        statement_anchor_state(page, 'editorial')
        page.screenshot(path=OUT/'statement-anchor-editorial-320.png', animations='disabled')

        page.unroute_all(behavior='wait')
        page.go_back(wait_until='commit')
        page.wait_for_url(origin+'/faq?lang=ru', wait_until='commit')
        expect(search).to_be_visible()
        print('STATEMENT_BACK_PASS FAQ search visible after Back', flush=True)
        page.go_forward(wait_until='commit')
        page.wait_for_url(target_url, wait_until='commit')
        expect(page.locator('main #statement > h2')).to_be_in_viewport(ratio=1)
        statement_anchor_state(page, 'forward')

        direct = context.new_page()
        direct.goto(target_url, wait_until='commit')
        expect(direct.locator('main #statement > h2')).to_be_in_viewport(ratio=1)
        statement_anchor_state(direct, 'direct')
    finally:
        context.close()
    print('STATEMENT_ANCHOR_PASS tap, delayed first render and editorial, Back/Forward, direct link', flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--engine', default='chromium', choices=('chromium', 'webkit'))
    parser.add_argument('--faq-refresh-only', action='store_true')
    parser.add_argument('--guide-only', action='store_true')
    args = parser.parse_args()
    OUT.mkdir(parents=True,exist_ok=True)
    results=[]
    # An idle browser connection must not block a separate document request.
    with fixture(threaded=True) as (origin,backend,*_):
        with sync_playwright() as playwright:
            options = {}
            if args.engine == 'chromium':
                options['args'] = ['--no-sandbox']
                if os.environ.get('ULADIM_CHROMIUM'):
                    options['executable_path'] = os.environ['ULADIM_CHROMIUM']
            browser = getattr(playwright, args.engine).launch(**options)
            if not args.faq_refresh_only:
                with fixture(https=True) as (guide_origin, *_):
                    check_public_guide(browser, guide_origin)
                if args.guide_only:
                    browser.close()
                    return
            check_faq_refresh(browser, origin)
            check_statement_faq(browser, origin)
            check_statement_anchor(browser, origin)
            if args.faq_refresh_only:
                browser.close()
                return
            page=browser.new_page(viewport={'width':1440,'height':1100},device_scale_factor=1)
            errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            for path,selector in PAGES.items():
                visit_help(page,origin,path,selector,errors)
                expect(page.locator('h1')).to_have_count(1)
                assert page.locator('a:not([href]), button:not([type])').count()==0,path
                for width in (320,390,768,1440):
                    page.set_viewport_size({'width':width,'height':900})
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),(path,width)
                links=page.locator('main a[href]').evaluate_all('(links)=>links.map(a=>({href:a.getAttribute("href"),path:a.pathname,hash:a.hash}))')
                for link in links:
                    if link['href'].startswith('#'):
                        assert page.locator('[id="'+link['hash'][1:]+'"]').count(),(path,link)
                    elif link['href'].startswith('/'):
                        with urlopen(origin+link['path']) as response: assert response.status==200,(path,link)
                if path in ('/faq','/privacy','/download','/plans'):
                    page.set_viewport_size({'width':1440,'height':1100})
                    page.screenshot(path=str(OUT/(path[1:]+'-desktop.png')),full_page=True)
                    page.set_viewport_size({'width':390,'height':844})
                    page.screenshot(path=str(OUT/(path[1:]+'-phone.png')),full_page=True)
                results.append({'page':path,'widths':[320,390,768,1440],'links':len(links),'heading':True,'overflow':False})
            page.goto(origin+'/faq')
            search=page.get_by_label('О чём хотите узнать?')
            search.fill('удалить аккаунт')
            expect(page.locator('.help-question:visible')).to_have_count(2)
            expect(page.locator('#deletion')).to_have_attribute('open','')
            search.fill('definitely-no-answer')
            expect(page.locator('.help-empty')).to_be_visible()
            search.fill('')
            expect(page.locator('.help-question:visible')).to_have_count(23)
            summary=page.locator('#today summary');summary.focus();page.keyboard.press('Enter')
            expect(page.locator('#today')).to_have_attribute('open','')
            for anchor in ANCHORS:
                page.goto(origin+'/faq#'+anchor)
                expect(page.locator('#'+anchor)).to_have_attribute('open','')
            page.set_viewport_size({'width':390,'height':844})
            page.goto(origin+'/privacy')
            expect(page.locator('.help-draft')).to_be_visible()
            page.emulate_media(color_scheme='dark',reduced_motion='reduce')
            page.screenshot(path=str(OUT/'privacy-phone-dark.png'),full_page=True)
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            # The legal/help escape path must survive a failed account service.
            page.route('**/account/api/config',lambda route:route.fulfill(status=503,body='temporarily unavailable'))
            # Each outage page is an independent scenario. Fast CI otherwise
            # shares the preceding navigation burst's real per-IP minute budget.
            next_window=int(backend.clock())
            backend.clock=lambda:next_window
            for path in ('/faq','/privacy','/terms','/support','/delete-account','/download'):
                next_window+=61
                visit_help(page,origin,path,PAGES[path],errors)
                assert page.locator('h1').inner_text()!='Не удалось загрузить',path
            # Publication never follows from one filled operator field alone.
            # These independent scenarios must not exhaust production's per-IP
            # budget by visiting dozens of pages within one synthetic minute.
            next_window+=61
            page.unroute('**/account/api/config')
            metadata={'published':True,'operatorName':'Synthetic fixture operator'}
            page.route('**/account/api/config',lambda route:route.fulfill(status=200,content_type='application/json',body=json.dumps({'public_legal':metadata})))
            page.goto(origin+'/terms');expect(page.locator('.help-draft')).to_be_visible()
            metadata.update({key:'Synthetic fixture fact' for key in ('operatorCountry','operatorPostalAddress','processingRegion','minimumAgePolicy','legalBasis','securityRetention','backupRetention','correspondenceRetention','deletionPolicy')})
            metadata['supportEmail']='invalid-mailbox'
            page.goto(origin+'/terms');expect(page.locator('.help-draft')).to_be_visible()
            metadata['supportEmail']='support@example.test'
            page.goto(origin+'/terms');expect(page.locator('.help-draft')).to_be_visible()
            metadata.update({key:True for key in ('supportEmailReady','processingVerified','privacyLifecycleReady','retentionVerified','agePolicyEnforced')})
            page.goto(origin+'/terms');expect(page.locator('.help-document')).to_be_visible();expect(page.locator('.help-draft')).to_have_count(0)
            assert 'будут окончательно указаны' not in page.locator('main').inner_text()
            page.goto(origin+'/support');expect(page.locator('a[href="mailto:support@example.test"]')).to_be_visible()
            assert not errors,errors
            results.append({'legal_metadata':'partial/invalid/unverified facts retain draft; complete verified synthetic facts publish; public support email shown'})
            results.append({'search':'match/empty/clear passed','keyboard':'native details Enter passed','context_anchors':len(ANCHORS),'config_outage':'six informational routes passed','page_errors':errors})
            # A published price notice and its searchable FAQ answer must remain consistent.
            for locale, notice in [('ru', 'минимум за два месяца'), ('en', 'at least two months'),
                                   ('uz-Latn', 'kamida ikki oy'), ('uz-Cyrl', 'камида икки ой')]:
                next_window += 61
                page.goto(origin+'/plans?lang='+locale)
                terms = page.locator('.telegram-beta-terms')
                expect(terms).to_contain_text(notice)
                plan_text = terms.inner_text()
                assert 'Telegram' in plan_text and 'Plus' in plan_text
                page.goto(origin+'/faq?lang='+locale)
                page.locator('#help-search').fill('Telegram Plus')
                answer = page.locator('#plans .telegram-beta-terms')
                expect(answer).to_be_visible()
                expect(answer).to_have_text(plan_text)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            results.append({'telegram_open_beta': 'pricing and searchable FAQ match in RU, EN and both Uzbek scripts'})
            # Every supported language exposes the same family policy on both routes.
            localized_answers = set()
            languages = json.loads(Path('backend/webassets/app/locales.json').read_text())
            page.set_viewport_size({'width': 320, 'height': 740})
            for locale in languages:
                next_window += 61
                page.goto(origin+'/plans?lang='+locale)
                policy = page.locator('[data-tier="Free"] .family-beta-terms')
                expect(policy).to_contain_text('Plus')
                text = policy.inner_text()
                localized_answers.add(text)
                if locale == 'ru':
                    page.locator('[data-tier="Free"]').screenshot(path=OUT/'family-plan-320.png')
                page.goto(origin+'/faq?lang='+locale+'#family-access')
                family = page.locator('details#family-access')
                expect(family.locator('summary')).to_be_visible()
                expect(family.locator('.family-beta-terms')).to_have_text(text)
                page.locator('#help-search').fill('Plus')
                expect(family.locator('.family-beta-terms')).to_be_visible()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), locale
                if locale == 'ru':
                    family.screenshot(path=OUT/'family-faq-320.png')
                    for phrase in ('Во время открытого теста', 'второй тариф', 'при смене тарифа',
                                   'принял приглашение', 'остаётся участником', 'ждёт ответа'):
                        assert phrase in text, phrase
            assert len(localized_answers) == len(languages) == 16
            results.append({'family_open_beta': 'all 16 locales have distinct, searchable FAQ terms matching the Free plan at 320px'})
            browser.close()
    (OUT/'browser-results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
    print(json.dumps(results,ensure_ascii=False))

if __name__=='__main__':main()
