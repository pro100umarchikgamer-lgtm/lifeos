"""Real HTTPS fixture and browser with simulated native Telegram window events."""
import argparse
from dataclasses import replace
from html import escape
import os
from pathlib import Path
import secrets
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest.mock import patch
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from backend.control import totp
from backend.customer_mfa import CustomerMFA
from backend.early_access import CONSENT_VERSION, EarlyAccess
from backend.production import Application
from backend.telegram_login import ISSUER
from backend.telegram_pilot import TelegramPilot
from backend.telegram_worker import Poller
from tool.check_web_platform import fixture, PASSWORD
from tool.check_web_personal_import import upload
from tool.web_browser_navigation import choose_field, open_finance_section, open_settings, open_tab

BOT = 'uladim_fixture_bot'
SENDER = 1_334_441_222
ONBOARDING_EMAIL = 'mini-onboarding@example.test'
NATIVE = """(() => {
 window.nativeEvents = [];
 window.TelegramWebviewProxy = {postEvent(name, data) {
     window.nativeEvents.push({name, data: JSON.parse(data)});
 }};
 const viewport = window.visualViewport;
 if (viewport) {
     const height = viewport.height;
     Object.defineProperty(viewport, 'height', {get: () => window.syntheticHeight || height});
 }
})()"""



# WebKit may report fixed viewport edges in 1/64 CSS-pixel steps. Allow
# subpixel alignment while separately checking the usable hit area.
EDGE_TOLERANCE = 0.5


def assert_button_reachable(button, *, top, bottom, minimum_height=44):
    expect(button).to_be_enabled()
    bounds = button.bounding_box()
    assert bounds and bounds['height'] >= minimum_height, bounds
    assert bounds['y'] >= top - EDGE_TOLERANCE, bounds
    assert bounds['y'] + bounds['height'] <= bottom + EDGE_TOLERANCE, bounds
    assert button.evaluate("""node=>{
      const box=node.getBoundingClientRect();
      return [.25,.5,.75].every(fraction=>node.contains(document.elementFromPoint(
          box.left+box.width*fraction,box.top+box.height/2)));
    }"""), bounds


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--engine', choices=('chromium', 'webkit'), default='chromium')
    parser.add_argument('--onboarding-evidence-dir', type=Path)
    args = parser.parse_args()
    configuration = {}
    oidc_claims = {}

    def configured(backend, settings, *, owner_preview=False):
        with backend.connect() as db:
            uid = db.execute("SELECT id FROM users WHERE email='web@example.test'").fetchone()['id']
        configuration['value'] = replace(
            settings, telegram_pilot_enabled=True, telegram_pilot_bot=BOT, telegram_pilot_bot_id=1_101_011_001, telegram_pilot_allowlist=(uid,),
            google_client_id='synthetic-fixture.apps.googleusercontent.com', google_client_secret='synthetic-unused',
            telegram_login_client_id='1234567890', telegram_login_client_secret='synthetic-oidc-unused',
            telegram_login_preview_user_id=uid if owner_preview else '')
        app = Application(backend, configuration['value'])
        app.web.telegram_login.verifier = SimpleNamespace(exchange=lambda *_:'synthetic-token',
                                                           verify=lambda *_:dict(oidc_claims))
        return app

    with patch('tool.check_web_platform.Application', side_effect=configured), fixture(https=True) as (origin, backend, actor, workspace), sync_playwright() as runtime:
        opts = {'executable_path': os.environ['ULADIM_CHROMIUM']} if args.engine == 'chromium' and os.environ.get('ULADIM_CHROMIUM') else {}
        browser = getattr(runtime, args.engine).launch(**opts)
        fixture_clock = backend.clock
        rate_window_offset = 0
        backend.clock = lambda: fixture_clock() + rate_window_offset
        pilot=TelegramPilot(backend,configuration['value'])
        sent=[]
        poller=Poller(SimpleNamespace(call=lambda *payload:sent.append(payload)),pilot,lambda:None)

        def update(identifier,text):
            return {'update_id': identifier, 'message': {'message_id':identifier, 'chat': {'type':'private','id':SENDER},
                    'from': {'id':SENDER,'is_bot':False,'language_code':'ru'}, 'date':int(backend.clock())+1,
                    'text':text}}

        def evidence(page,name,panel=None):
            if args.onboarding_evidence_dir:
                args.onboarding_evidence_dir.mkdir(parents=True,exist_ok=True)
                if panel is not None:
                    panel.evaluate("node => { node.scrollIntoView({block:'start'}); scrollBy(0,-120); }")
                page.screenshot(path=args.onboarding_evidence_dir/(name+'.png'))

        def password_login(page,email):
            page.locator('input[name=email]').fill(email)
            page.locator('input[name=password]').fill(PASSWORD)
            page.get_by_role('button',name='Войти',exact=True).click()

        poller._send(pilot.process(update(101,'/start')))
        setup_url=sent[-1][1]['reply_markup']['inline_keyboard'][0][0]['web_app']['url']
        assert setup_url==origin+'/app?telegram=1&lang=ru&view=account&section=notifications'
        context = browser.new_context(viewport={'width': 390, 'height': 844}, locale='ru-RU',timezone_id='Europe/Moscow',
                                      service_workers='block', ignore_https_errors=True, reduced_motion='reduce')
        context.add_init_script(NATIVE)
        page = context.new_page()
        errors, posts = [], []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda request: posts.append(urlsplit(request.url).path) if request.method == 'POST' else None)

        def native_event(name, details=None):
            page.evaluate("args => Telegram.WebView.receiveEvent(args[0], args[1])", [name, details or {}])

        def events(name):
            return page.evaluate("name => nativeEvents.filter(event => event.name === name).map(event => event.data)", name)

        def task_count(title):
            return len([row for row in backend.pull(actor,workspace,0)['records']
                        if row['kind']=='task' and row['data']['title']==title])

        def capture_help(name):
            evidence = os.environ.get('ULADIM_TELEGRAM_HELP_EVIDENCE')
            if evidence:
                folder = Path(evidence)
                folder.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(folder / name), animations='disabled')

        page.goto(setup_url+'#tgWebAppData=synthetic-untrusted')
        expect(page.locator('html')).to_have_attribute('data-telegram-mini','true')
        expect(page.get_by_role('button',name='Войти',exact=True)).to_be_visible()
        evidence(page,'01-mini-app-sign-in')
        assert page.evaluate("location.hash")=='' and events('web_app_ready') and events('web_app_expand')
        assert page.request.get(origin+'/account/api/session',headers={'X-Telegram-Init-Data':'synthetic-untrusted'}).status==401
        page.get_by_role('button',name='Войти через Google в браузере',exact=True).click()
        assert events('web_app_open_link')[-1]['url']==origin+'/app?lang=ru'
        assert '/account/api/google/start' not in posts
        page.get_by_role('button',name='Войти через Telegram в браузере',exact=True).click()
        assert events('web_app_open_link')[-1]['url']==origin+'/app?lang=ru'
        assert '/account/api/telegram-login/start' not in posts
        page.locator('.focus-login-links').get_by_role('button',name='Создать аккаунт',exact=True).click()
        registration=page.locator('.registration-dialog')
        registration.locator('input[name=email]').fill(ONBOARDING_EMAIL)
        registration.locator('input[name=new-password]').fill(PASSWORD)
        registration.locator('input[name=invitation]').fill('SYNTHETIC-INVITE-CODE')
        registration_url=page.url
        external_events=len(events('web_app_open_link'))
        register_requests=len(posts)
        privacy=registration.get_by_role('button',name='Конфиденциальность',exact=True)
        privacy_dialog=page.get_by_role('dialog',name='Конфиденциальность',exact=True)
        privacy.click()
        expect(privacy_dialog.get_by_role('heading',name='Кто отвечает за данные',exact=True)).to_be_visible()
        expect(privacy_dialog.get_by_text('Редакция готовится к публикации',exact=True)).to_be_visible()
        expect(privacy_dialog.get_by_role('heading',name='Как управлять своими данными',exact=True)).to_be_visible()
        page.set_viewport_size({'width':320,'height':750})
        assert privacy_dialog.evaluate('element=>element.scrollWidth<=element.clientWidth+1')
        evidence(page,'06-registration-privacy')
        privacy_dialog.get_by_role('link',name='Зачем это нужно',exact=True).click()
        expect(privacy_dialog.locator('#purpose')).to_be_focused()
        assert page.url==registration_url
        native_event('back_button_pressed')
        expect(privacy_dialog).to_have_count(0)
        expect(privacy).to_be_focused()
        page.set_viewport_size({'width':390,'height':844})

        page.route(lambda url: '/public-pages/document?' in url and 'terms' in url,
                   lambda route: route.fulfill(status=503),times=1)
        terms=registration.get_by_role('button',name='Условия использования',exact=True)
        terms.click()
        terms_dialog=page.get_by_role('dialog',name='Условия использования',exact=True)
        terms_dialog.get_by_role('button',name='Повторить',exact=True).click()
        expect(terms_dialog.get_by_role('heading',name='О сервисе и операторе',exact=True)).to_be_visible()
        expect(terms_dialog.get_by_role('heading',name='Аккаунт и безопасность',exact=True)).to_be_visible()
        evidence(page,'07-registration-terms')
        terms_dialog.get_by_role('button',name='Закрыть',exact=True).click()
        expect(terms_dialog).to_have_count(0)
        expect(terms).to_be_focused()
        expect(registration.locator('input[name=email]')).to_have_value(ONBOARDING_EMAIL)
        expect(registration.locator('input[name=new-password]')).to_have_value(PASSWORD)
        expect(registration.locator('input[name=invitation]')).to_have_value('SYNTHETIC-INVITE-CODE')
        assert page.url==registration_url and len(context.pages)==1
        assert len(posts)==register_requests and len(events('web_app_open_link'))==external_events
        registration.locator('.registration-secondary').click()
        signup_url=events('web_app_open_link')[-1]['url']
        assert signup_url==origin+'/app?action=signup&lang=ru'
        assert 'SYNTHETIC-INVITE-CODE' not in signup_url and '/account/api/google/start' not in posts
        native_event('back_button_pressed')
        expect(registration).to_have_count(0)
        with browser.new_context(locale='ru-RU',ignore_https_errors=True,service_workers='block') as signup_context:
            signup_context.add_init_script(NATIVE)
            new_page=signup_context.new_page()
            new_page.goto(setup_url)
            new_page.locator('.focus-login-links').get_by_role('button',name='Создать аккаунт',exact=True).click()
            dialog=new_page.locator('.registration-dialog')
            dialog.locator('input[name=email]').fill(ONBOARDING_EMAIL)
            dialog.locator('input[name=new-password]').fill(PASSWORD)
            mail={}
            with patch.object(backend,'_deliver',side_effect=lambda db,email,code,purpose:mail.update({purpose:code})):
                gate=EarlyAccess(backend)
                control=SimpleNamespace(require=lambda *_:None,audit=lambda *_:None)
                gate.apply(ONBOARDING_EMAIL,CONSENT_VERSION)
                gate.confirm(ONBOARDING_EMAIL,mail['early_verify'])
                application,=gate.list(actor,control)['applications']
                gate.decide(actor,control,application['id'],'approved',application['revision'],'Browser fixture')
                dialog.locator('input[name=invitation]').fill(mail['early_invite'])
                dialog.get_by_role('button',name='Создать аккаунт',exact=True).click()
                expect(dialog.locator('input[name=code]')).to_be_visible()
            dialog.locator('input[name=code]').fill(mail['verification'])
            dialog.locator('button[type=submit]').click()
            expect(dialog).to_have_count(0)
            password_login(new_page,ONBOARDING_EMAIL)
            expect(new_page.get_by_role('heading',level=1,name='Уведомления',exact=True)).to_be_visible()
            assert new_page.request.get(origin+'/account/api/session').json().get('telegram_pilot_available') is not True
            assert len(signup_context.pages)==1

        with browser.new_context(locale='ru-RU',ignore_https_errors=True,service_workers='block') as ordinary_context:
            ordinary_context.route('https://t.me/**',lambda route:route.fulfill(body='Synthetic Telegram link'))
            ordinary=ordinary_context.new_page()
            ordinary.goto(origin+'/app?view=account&section=notifications')
            expect(ordinary.get_by_role('button',name='Входили через Google? Настроить пароль ULADIM')).to_have_count(0)
            password_login(ordinary,actor['email'])
            fallback_panel=ordinary.locator('.telegram-settings')
            expect(fallback_panel).to_contain_text('После подключения можно включить запись доходов и расходов из чата.')
            fallback_panel.get_by_role('button',name='Создать ссылку',exact=True).click()
            with ordinary.expect_popup() as popup:
                fallback_panel.get_by_role('link',name='Открыть Telegram',exact=True).click()
            expect(popup.value.locator('body')).to_have_text('Synthetic Telegram link')
            expect(fallback_panel.locator('input[name=code]')).to_be_visible()

        password_login(page,actor['email'])
        panel=page.locator('.telegram-settings')
        expect(panel.get_by_role('button',name='Создать ссылку',exact=True)).to_be_in_viewport()
        expect(panel).to_contain_text('Календарь и заметки доступны в мини-приложении Telegram.')
        evidence(page,'02-telegram-settings')
        open_tab(page,'Сегодня')
        expect(page.get_by_role('heading',name='Сегодня',exact=True)).to_be_visible()
        assert page.request.get(origin+'/account/api/session').json()['user_id']==actor['id']

        native_event('safe_area_changed',{'top':22,'bottom':20,'left':0,'right':0})
        native_event('content_safe_area_changed',{'top':7,'bottom':4})
        native_event('viewport_changed',{'height':844,'is_state_stable':True})
        expect(page.locator('html')).to_have_attribute('data-telegram-viewport','stable')
        sidebar=page.locator('#root>.reference-sidebar')
        workspace_picker=sidebar.locator('.reference-workspace .field-menu-trigger')
        head,nav=page.locator('#root>header').bounding_box(),sidebar.bounding_box()
        assert head['y']>=29 and workspace_picker.bounding_box()['y']>=29,(head,nav)
        assert abs(nav['y'] + nav['height'] - 844) <= EDGE_TOLERANCE, nav
        current_tab=sidebar.locator('button[aria-current=page]').bounding_box()
        assert current_tab['y']+current_tab['height']<=844-24,current_tab
        assert page.evaluate("document.elementFromPoint(innerWidth/2,innerHeight-2).closest('.reference-sidebar') !== null")
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')

        # Telegram may expose a compact area while innerHeight remains full-screen.
        native_event('viewport_changed',{'height':622,'is_state_stable':True})
        nav=sidebar.bounding_box()
        assert abs(nav['y'] + nav['height'] - 622) <= EDGE_TOLERANCE, nav
        for tab in sidebar.locator('.reference-nav-item:visible').all():
            assert_button_reachable(tab, top=29, bottom=622-24)
        evidence(page,'05-mini-navigation-compact')

        page.set_viewport_size({'width':820,'height':1024})
        native_event('safe_area_changed',{'top':22,'bottom':20,'left':12,'right':10})
        native_event('viewport_changed',{'height':1024,'is_state_stable':True})
        head,nav=page.locator('#root>header').bounding_box(),sidebar.bounding_box()
        identity=sidebar.locator('.reference-identity').bounding_box()
        assert head['y']>=29 and head['x']>=nav['x']+nav['width'] and head['x']+head['width']<=810,(head,nav)
        assert nav['x']>=12 and identity['y']+identity['height']<=1024-24,(nav,identity)
        native_event('viewport_changed',{'height':622,'is_state_stable':True})
        sidebar.locator('.reference-identity').scroll_into_view_if_needed()
        nav,identity=sidebar.bounding_box(),sidebar.locator('.reference-identity').bounding_box()
        assert abs(nav['y'] + nav['height'] - 622) <= EDGE_TOLERANCE, nav
        assert 0 <= identity['y'] <= 622 - identity['height'], identity
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        page.set_viewport_size({'width':390,'height':844})
        native_event('safe_area_changed',{'top':22,'bottom':20,'left':0,'right':0})
        native_event('viewport_changed',{'height':844,'is_state_stable':True})

        open_tab(page,'Профиль')
        open_settings(page,'family')
        expect(page.get_by_role('button',name='К настройкам',exact=True)).to_be_in_viewport()
        native_event('back_button_pressed')
        expect(page.get_by_role('heading',name='Профиль',exact=True)).to_be_focused()
        open_tab(page,'Сегодня')
        page.locator('.today-task-title').get_by_role('button',name='Добавить задачу',exact=True).click()
        editor=page.get_by_role('dialog')
        field=editor.get_by_label('Название задачи',exact=True)
        field.fill('Синтетический черновик')
        field.focus()
        page.evaluate("""()=>{
            window.syntheticHeight=420;
            Object.defineProperty(visualViewport,'offsetTop',{configurable:true,get:()=>window.syntheticOffsetTop||0});
            window.syntheticOffsetTop=27;
            visualViewport.dispatchEvent(new Event('resize'));
        }""")
        native_event('viewport_changed',{'height':420})
        expect(page.locator('html')).to_have_attribute('data-telegram-keyboard','true')
        bounds=editor.bounding_box()
        keyboard_top, keyboard_bottom = 27 + 29 + 8, 27 + 420 - 24 - 8
        assert bounds['y'] >= keyboard_top - EDGE_TOLERANCE, bounds
        assert bounds['y'] + bounds['height'] <= keyboard_bottom + EDGE_TOLERANCE, bounds
        for action in editor.locator('.editor-actions button:visible').all():
            assert_button_reachable(action, top=keyboard_top, bottom=keyboard_bottom)
        evidence(page,'06-task-editor-keyboard')
        focused=field.bounding_box()
        assert focused['y']>=bounds['y'] and focused['y']+focused['height']<=27+420,focused
        assert events('web_app_setup_closing_behavior')[-1]=={'need_confirmation':True}
        native_event('back_button_pressed')
        keep = editor.get_by_role('button',name='Продолжить редактирование',exact=True)
        discard = editor.get_by_role('button',name='Не сохранять',exact=True)
        expect(keep).to_be_visible()
        for action in (keep, discard):
            assert_button_reachable(action, top=keyboard_top, bottom=keyboard_bottom)
        expect(field).to_have_value('Синтетический черновик')
        discard.click()
        expect(editor).to_have_count(0)
        page.evaluate("()=>{window.syntheticHeight=0;delete visualViewport.offsetTop;visualViewport.dispatchEvent(new Event('resize'));}")
        native_event('viewport_changed',{'height':844,'is_state_stable':True})
        expect(page.locator('html')).to_have_attribute('data-telegram-keyboard','false')
        assert task_count('Синтетический черновик')==0

        open_tab(page,'Профиль')
        open_settings(page,'notifications')
        channels=panel.locator('.telegram-alert-settings')
        alerts_opt_in=channels.get_by_role('checkbox',name='Разрешить уведомления в этом чате Telegram')
        route_form=channels.locator('form')
        paused=channels.get_by_text('Отправка в Telegram приостановлена.',exact=False)
        save_routes=route_form.get_by_role('button',name='Сохранить',exact=True)
        expect(alerts_opt_in).to_be_disabled()
        choose_field(channels.get_by_label('Календарь',exact=True),'telegram')
        expect(paused).to_contain_text('подключите Telegram и разрешите уведомления')
        previous_saves=posts.count('/account/api/telegram/alert-routes')
        save_routes.click()
        expect(route_form.get_by_role('status')).to_contain_text('подключите Telegram и разрешите уведомления')
        assert posts.count('/account/api/telegram/alert-routes')==previous_saves
        assert page.request.get(origin+'/account/api/telegram/alert-routes').json()['routes']['calendar']=='web'
        evidence(page,'02-telegram-route-requires-connection',channels)
        panel.get_by_role('button',name='Создать ссылку',exact=True).click()
        link=panel.get_by_role('link',name='Открыть Telegram',exact=True)
        expect(link).to_be_visible()
        invite=urlsplit(link.get_attribute('href'))
        token=parse_qs(invite.query)['start'][0]
        evidence(page,'03-chat-invite-and-confirmation',panel)
        external_events=len(events('web_app_open_link'))
        link.evaluate("node => node.href='/privacy'")
        link.click()
        assert events('web_app_open_tg_link')==[{'path_full':invite.path+'?'+invite.query}]
        assert len(events('web_app_open_link'))==external_events and len(context.pages)==1
        proof=pilot.process(update(1,'/start '+token))
        poller._send(proof)
        method,body=sent[-2]
        assert method=='sendMessage'
        [copy_button], [home_button] = body['reply_markup']['inline_keyboard']
        assert copy_button['copy_text']['text'] == proof.code
        assert home_button['web_app']['url'] == origin+'/app?telegram=1&lang=ru'
        page.reload()  # Confirm in the same window that issued the invitation.
        expect(panel.locator('input[name=code]')).to_be_visible()
        panel.locator('input[name=code]').fill(proof.code)
        panel.get_by_role('button',name='Подтвердить подключение',exact=True).click()
        expect(panel.get_by_role('button',name='Отключить Telegram',exact=True)).to_be_visible()
        evidence(page,'04-telegram-connected',panel)
        title='Веб-задача из чата · O‘zbekcha'
        task_update=update(2,'/task '+title)
        receipt=pilot.process(task_update)
        assert receipt.kind=='created' and task_count(title)==1
        assert TelegramPilot(backend,configuration['value']).process(task_update)==receipt
        assert task_count(title)==1

        access=panel.locator('section.card').filter(has=page.get_by_role('heading',name='Доступ из чата',exact=True))
        planning=access.get_by_role('checkbox',name='Задачи, заметки и календарь',exact=True)
        finance_read=access.get_by_role('checkbox',name='Балансы и последние операции',exact=True)
        expect(planning).not_to_be_checked()
        expect(finance_read).not_to_be_checked()
        planning.check()
        with page.expect_response(lambda response: response.url.endswith('/telegram/chat-access') and
                                  response.request.method=='POST') as granted:
            access.get_by_role('button',name='Сохранить',exact=True).click()
        assert granted.value.json()=={'planning':True,'finance_read':False}
        completion_title='Задача для завершения в Telegram'
        assert pilot.process(update(201,'/task '+completion_title)).kind=='created'
        poller._send(pilot.process(update(202,'/tasks')))
        method,daily=sent[-1]
        assert method=='sendMessage' and completion_title in daily['text']
        rows=daily['reply_markup']['inline_keyboard']
        assert rows[-1][0]['web_app']['url']==origin+'/app?telegram=1&lang=ru&view=tasks'
        click={'update_id':203,'callback_query':{'id':'synthetic-daily-click','data':rows[0][0]['callback_data'],
               'from':{'id':SENDER,'is_bot':False},'message':{'message_id':202,
               'chat':{'type':'private','id':SENDER},'from':{'id':pilot.bot_id,'is_bot':True}}}}
        poller._send(pilot.process(click))
        assert pilot.process(click) is None
        assert next(record for record in backend.pull(actor,workspace,0)['records']
                    if record['kind']=='task' and record['data']['title']==completion_title)['data']['completed']==1
        planning.uncheck()
        with page.expect_response(lambda response: response.url.endswith('/telegram/chat-access') and
                                  response.request.method=='POST') as revoked_access:
            access.get_by_role('button',name='Сохранить',exact=True).click()
        assert revoked_access.value.json()=={'planning':False,'finance_read':False}
        assert pilot.process(update(204,'/tasks')).destination=='settings'

        test_alert=channels.get_by_role('button',name='Отправить проверочное уведомление в Telegram',exact=True)
        expect(alerts_opt_in).not_to_be_checked()
        expect(test_alert).not_to_be_visible()
        expect(page.get_by_role('heading',name='Уведомления браузера',exact=True)).to_be_visible()
        choose_field(channels.get_by_label('Финансы',exact=True),'telegram')
        expect(paused).to_contain_text('Разрешите уведомления в этом чате Telegram')
        save_routes.click()
        expect(route_form.get_by_role('status')).to_have_text('Разрешите уведомления в этом чате Telegram, затем сохраните настройки.')
        alerts_opt_in.check()
        expect(paused).to_be_hidden()
        calendar_route=channels.get_by_label('Календарь',exact=True)
        lead_label='Напоминания в Telegram о событиях с указанным временем'
        lead=channels.get_by_role('button',name=lead_label,exact=True)
        no_browser=channels.get_by_text('Активной подписки браузера нет.',exact=False)
        expect(lead).not_to_be_visible()
        choose_field(calendar_route,'both')
        expect(lead).to_be_visible()
        expect(no_browser).to_contain_text('По умолчанию Telegram напоминает к началу события.')
        expect(no_browser).to_contain_text('09:00 (Europe/Moscow)')
        choose_field(channels.get_by_label(lead_label,exact=True),'30')
        channels.get_by_role('button',name='Сохранить',exact=True).click()
        expect(page.get_by_text('Каналы уведомлений сохранены.',exact=True)).to_be_visible()
        routing=page.request.get(origin+'/account/api/telegram/alert-routes').json()
        assert routing['routes']['finances']=='telegram' and routing['routes']['calendar']=='both'
        assert routing['telegram_calendar_lead_minutes']==30
        assert routing['inbox_timezone']=='Europe/Moscow' and routing['browser_calendar_timezone'] is None
        expect(test_alert).to_be_visible()
        test_alert.click()
        expect(channels.get_by_text('Проверка поставлена в очередь.',exact=False)).to_be_visible()
        test_messages=[]
        assert pilot.alerts.deliver(lambda *args:test_messages.append(args))
        assert test_messages==[(SENDER,'ru','test')]
        test_alert.click()
        expect(channels.get_by_text('Повторить проверку можно через минуту.',exact=True)).to_be_visible()

        reminder_destinations = (
            ('tasks','view=tasks','.tasks-page','Открыть задачи'),
            ('calendar','view=calendar','.calendar-layout','Открыть календарь'),
            ('finances','view=money&section=budgets','#finance-budgets','Открыть бюджеты'),
        )
        # These independent launches share the fixture's loopback IP. Keep the
        # real limiter in force without spending the preceding flow's budget.
        rate_window_offset += 61
        with browser.new_context(viewport={'width':390,'height':844},locale='ru-RU',
                                 ignore_https_errors=True,service_workers='block',
                                 reduced_motion='reduce') as reminder_context:
            reminder_context.add_init_script(NATIVE)
            reminder_page=reminder_context.new_page()
            limited_paths=[]
            reminder_page.on('response', lambda response:limited_paths.append(urlsplit(response.url).path)
                             if response.status==429 else None)
            for category,route,selector,label in reminder_destinations:
                poller._send_alert(SENDER,'ru',category)
                method,payload=sent[-1]
                assert method=='sendMessage' and origin not in payload['text']
                button=payload['reply_markup']['inline_keyboard'][0][0]
                url=button['web_app']['url']
                assert button['text']==label and url==origin+'/app?telegram=1&lang=ru&'+route
                response=reminder_page.goto(url)
                assert response.status==200, (category,response.status,limited_paths)
                expect(reminder_page.locator('html')).to_have_attribute('data-telegram-mini','true')
                if category=='tasks':
                    expect(reminder_page.get_by_role('button',name='Войти',exact=True)).to_be_visible()
                    password_login(reminder_page,actor['email'])
                try:
                    expect(reminder_page.locator(selector)).to_be_visible()
                except AssertionError as error:
                    raise AssertionError(f'{category} reminder failed (HTTP 429 paths: {limited_paths})') from error
                if category=='finances':
                    expect(reminder_page.locator('.finance-budget-remaining strong').first).not_to_have_text('—')
                    current=reminder_page.locator('.finance-navigation [data-section="budgets"][aria-current="page"]')
                    expect(current).to_be_in_viewport(ratio=.99)
                assert reminder_page.evaluate("nativeEvents.some(event => event.name==='web_app_ready')")
                assert not reminder_page.evaluate("nativeEvents.some(event => event.name==='web_app_open_link')")
                assert len(reminder_context.pages)==1
                evidence(reminder_page,'05-reminder-'+category)
            assert not limited_paths, limited_paths

        rate_window_offset += 61
        choose_field(calendar_route,'telegram')
        expect(no_browser).to_have_count(0)
        expect(channels.get_by_text('09:00 (Europe/Moscow)',exact=False)).to_be_visible()
        choose_field(calendar_route,'web')
        expect(lead).not_to_be_visible()
        choose_field(calendar_route,'both')
        expect(lead).to_have_text('За 30 мин.')

        alerts_opt_in.uncheck()
        save_routes.click()
        expect(test_alert).not_to_be_visible()
        expect(paused).to_be_visible()
        page.reload()
        expect(channels.get_by_role('button',name='Финансы',exact=True)).to_have_text('В Telegram')
        expect(paused).to_be_visible()
        evidence(page,'05-telegram-route-paused',channels)
        alerts_opt_in.check()
        save_routes.click()
        expect(test_alert).to_be_visible()

        finance_settings=panel.locator('.telegram-finance-settings')
        capture_opt_in=finance_settings.get_by_role('checkbox',name='Разрешить запись финансов из чата')
        expect(capture_opt_in).not_to_be_checked()
        capture_opt_in.check()
        choose_field(finance_settings.get_by_label('Режим записи',exact=True),'quick')
        choose_field(finance_settings.get_by_label('Основной личный счёт',exact=True),label='Основной счёт · RUB')
        finance_settings.get_by_role('checkbox',name='Сохранять однозначные операции сразу').check()
        finance_settings.get_by_role('button',name='Сохранить',exact=True).click()
        expect(page.get_by_text('Настройки записи финансов сохранены.',exact=True)).to_be_visible()
        expect(finance_settings).to_contain_text('Для задачи начните сообщение с /task.')
        expect(panel).to_contain_text('В личном чате с ботом можно добавлять задачи и получать выбранные уведомления.')
        capture=update(3,'кофе 302,01 ₽')
        assert pilot.process(capture).kind=='finance_saved'
        assert pilot.process({**capture,'update_id':33}).kind=='finance_saved'
        page.reload()
        open_tab(page,'Финансы')
        open_finance_section(page,'ledger')
        expect(page.get_by_text('кофе',exact=True)).to_have_count(1)
        open_tab(page,'Задачи')
        task=page.locator('.tasks-page .task-list').get_by_role('checkbox',name=title,exact=True)
        expect(task).to_have_count(1)
        expect(task).to_be_visible()
        assert task_count(title)==1
        page.set_viewport_size({'width':320,'height':640})
        native_event('viewport_changed',{'height':640,'is_state_stable':True})
        page.evaluate('scrollTo(0,0)')
        task_filters=page.locator('.task-filter-toggle')
        expect(task_filters).to_have_attribute('aria-expanded','false')
        expect(page.get_by_role('button',name='Добавить',exact=True)).to_be_visible()
        first_task=page.locator('.tasks-page .task-row').first.bounding_box()
        task_nav=page.locator('.nav').bounding_box()
        assert first_task['y']+first_task['height'] <= task_nav['y'], (first_task,task_nav)
        evidence(page,'telegram-task-list-320')
        task_filters.press('Enter')
        expect(task_filters).to_have_attribute('aria-expanded','true')
        task_search=page.get_by_role('searchbox',name='Поиск задач',exact=True)
        task_search.fill('заказ')
        choose_field(page.get_by_label('Статус задачи',exact=True),'done')
        expect(page.get_by_text('Забрать заказ',exact=True)).to_be_visible()
        expect(page.get_by_text('Подготовить план на неделю',exact=True)).to_have_count(0)
        native_event('back_button_pressed')
        expect(task_filters).to_be_focused()
        expect(task_filters).to_have_text('ФильтрыВыполнено · заказ')
        expect(task_search).not_to_be_visible()
        evidence(page,'telegram-task-filters-active-320')
        task_filters.click()
        expect(task_search).to_have_value('заказ')
        page.locator('.task-reset-filters').click()
        expect(task_search).to_have_value('')
        task_search.press('Escape')
        expect(task_filters).to_have_attribute('aria-expanded','false')
        expect(task_filters).to_have_text('Фильтры')
        expect(task_filters).to_be_focused()
        expect(task).to_be_visible()
        page.set_viewport_size({'width':390,'height':844})
        native_event('viewport_changed',{'height':844,'is_state_stable':True})
        before_help = (page.url, len(context.pages), len(events('web_app_open_link')))
        page.locator('.context-help summary').click()
        help_action = page.get_by_role('button', name='Открыть справку', exact=True)
        page.route(lambda url: '/public-pages/document?' in url,
                   lambda route: route.fulfill(status=503), times=1)
        # A pointer activation in some WebViews does not focus the button.
        help_action.evaluate('control=>{control.blur();control.click()}')
        help_dialog = page.get_by_role('dialog', name='Как пользоваться', exact=True)
        expect(help_dialog.get_by_text('Добавьте задачу и при необходимости', exact=False)).to_be_visible()
        help_dialog.get_by_role('button', name='Повторить', exact=True).click()
        expect(help_dialog.get_by_role('heading', name='Как вести задачи?', exact=True)).to_be_visible()
        expect(help_dialog.get_by_text('Добавьте понятное название', exact=False)).to_be_visible()
        assert help_dialog.locator('a').count() == 0
        capture_help('telegram-task-help-390.png')
        native_event('back_button_pressed')
        expect(help_dialog).to_have_count(0)
        expect(help_action).to_be_focused()
        assert (page.url, len(context.pages), len(events('web_app_open_link'))) == before_help
        for label,css in [('Календарь','.calendar-layout'),('Заметки','.notes-page'),('Финансы','.finance-page')]:
            open_tab(page,label)
            expect(page.locator(css)).to_be_visible()
        open_tab(page,'Профиль')
        open_settings(page,'family')
        expect(page.locator('.reference-space-grid')).to_be_visible()
        native_event('back_button_pressed')
        expect(page.locator('.profile-summary')).to_be_visible()

        open_settings(page,'personal-import')
        before_help = (page.url, len(context.pages), len(events('web_app_open_link')))
        page.set_viewport_size({'width': 320, 'height': 820})
        guide = page.locator('button.personal-import-guide-link')
        guide.click()
        doc_dialog = page.locator('dialog.mini-help-dialog')
        expect(doc_dialog.get_by_text('Файлы проверяются на устройстве.', exact=False)).to_be_visible()
        expect(doc_dialog.get_by_role('heading', name='Проверьте и сохраните', exact=True)).to_be_visible()
        expect(doc_dialog.get_by_role('heading', name='Google Keep', exact=True)).to_be_visible()
        assert doc_dialog.evaluate('(dialog) => dialog.scrollWidth <= dialog.clientWidth')
        capture_help('telegram-import-guide-320.png')
        native_event('back_button_pressed')
        expect(doc_dialog).to_have_count(0)
        expect(guide).to_be_focused()
        assert (page.url, len(context.pages), len(events('web_app_open_link'))) == before_help
        page.set_viewport_size({'width': 390, 'height': 844})
        fallback=page.get_by_role('link',name='Открыть в браузере',exact=True)
        expect(fallback).to_be_visible()
        fallback.click()
        assert events('web_app_open_link')[-1]['url']==origin+'/app?view=account&section=personal-import&lang=ru'
        page.get_by_role('button',name='Импортировать заметки',exact=True).click()
        importer=page.get_by_role('dialog')
        expect(importer.get_by_text('Личное пространство',exact=True)).to_be_visible()
        with page.expect_file_chooser():
            importer.locator('input[type=file]').click()
        native_event('back_button_pressed')
        expect(importer).to_have_count(0)
        page.get_by_role('button',name='Импортировать заметки',exact=True).click()
        picker=importer.locator('input[type=file]')
        keep_import=importer.get_by_role('button',name='Продолжить редактирование',exact=True)
        import_posts=posts.count('/account/api/sync')
        current_file=upload('mini-note.txt','Синтетическая заметка Mini App')
        skipped_file=upload('mini-skip.txt','Пропустить эту заметку')
        during_preview=[]

        def observe_import_preview(route):
            if route.request.method=='GET' and not during_preview:
                native_event('back_button_pressed')
                expect(importer).to_be_visible()
                expect(keep_import).to_be_hidden()
                during_preview.append(True)
            route.continue_()

        page.route('**/account/api/sync*',observe_import_preview)
        picker.set_input_files([current_file,skipped_file])
        skip=importer.get_by_role('checkbox',name='Пропустить эту заметку')
        expect(skip).to_be_checked()
        assert during_preview==[True]
        page.unroute('**/account/api/sync*',observe_import_preview)
        skip.uncheck()
        native_event('back_button_pressed')
        expect(keep_import).to_be_visible()
        keep_import.click()
        expect(keep_import).to_be_hidden()
        expect(skip).not_to_be_checked()
        native_event('back_button_pressed')
        importer.get_by_role('button',name='Не сохранять',exact=True).click()
        expect(importer).to_have_count(0)
        assert posts.count('/account/api/sync')==import_posts

        page.get_by_role('button',name='Импортировать заметки',exact=True).click()
        picker.set_input_files(current_file)
        import_operations=[]

        def lose_import_reply(route):
            if route.request.method=='POST':
                import_operations.append(route.request.post_data_json['operations'])
                if len(import_operations)==1:
                    native_event('back_button_pressed')
                    expect(importer).to_be_visible()
                    expect(keep_import).to_be_hidden()
                    committed=route.fetch()
                    assert committed.ok and committed.json()['results'][0]['status']=='accepted'
                    return route.fulfill(status=503,json={'error':'service_unavailable'})
            route.continue_()

        page.route('**/account/api/sync*',lose_import_reply)
        importer.get_by_role('button',name='Импортировать',exact=True).click()
        retry_import=importer.get_by_role('button',name='Повторить импорт',exact=True)
        expect(retry_import).to_be_enabled()
        native_event('back_button_pressed')
        expect(keep_import).to_be_visible()
        expect(importer.locator('.editor-discard-choice').get_by_role('button',name='Закрыть',exact=True)).to_be_visible()
        keep_import.click()
        retry_import.click()
        expect(importer.get_by_text('Сохранено: 1')).to_be_visible()
        assert len(import_operations)==2 and import_operations[0]==import_operations[1]
        page.unroute('**/account/api/sync*',lose_import_reply)
        native_event('back_button_pressed')
        expect(importer).to_have_count(0)
        open_tab(page,'Заметки')
        note='Синтетическая заметка Mini App'
        expect(page.get_by_text(note,exact=True)).to_be_visible()
        assert len([row for row in backend.pull(actor,workspace,0)['records']
                    if row['kind']=='note' and row['data']['body']==note])==1

        open_tab(page,'Финансы')
        page.locator('button:visible').filter(has_text='Импортировать выписку').first.click()
        bank=page.get_by_role('dialog')
        expect(bank.locator('input[type=file]')).to_be_visible()
        bank.get_by_role('link',name='Открыть в браузере',exact=True).click()
        statement_destination=urlsplit(events('web_app_open_link')[-1]['url'])
        assert statement_destination.geturl()==origin+'/app?view=money&section=ledger&statementFallback=1&lang=ru'
        with page.expect_file_chooser():
            bank.locator('input[type=file]').click()
        bank.locator('input[type=file]').set_input_files(upload(
            'mini.csv','Дата;Сумма;Валюта;Описание\n10.11.2026;-123,45;RUB;Синтетическая выписка\n'))
        row=bank.locator('tbody tr').first
        expect(row).to_be_visible()
        native_event('back_button_pressed')
        keep=bank.get_by_role('button', name='Продолжить редактирование', exact=True)
        expect(keep).to_be_visible()
        keep.click()
        expect(keep).not_to_be_visible()
        expect(row).to_be_visible()
        native_event('back_button_pressed')
        expect(keep).to_be_visible()
        bank.get_by_role('button', name='Не сохранять', exact=True).click()
        expect(bank).to_have_count(0)

        page.locator('button:visible').filter(has_text='Импортировать выписку').first.click()
        native_event('back_button_pressed')
        expect(bank).to_have_count(0)
        page.locator('button:visible').filter(has_text='Импортировать выписку').first.click()
        bank.locator('input[type=file]').set_input_files(upload(
            'mini.csv','Дата;Сумма;Валюта;Описание\n10.11.2026;-123,45;RUB;Синтетическая выписка\n'))
        expect(row).to_be_visible()
        write_observed=[]
        def observe_write(route):
            if route.request.method=='POST' and any(
                    op.get('kind')=='transaction' for op in route.request.post_data_json.get('operations', [])):
                native_event('back_button_pressed')
                expect(bank).to_be_visible()
                expect(keep).not_to_be_visible()
                write_observed.append(True)
            route.continue_()
        page.route('**/account/api/sync*', observe_write)
        bank.locator('.statement-actions button').click()
        expect(bank.locator('.statement-receipt')).to_be_visible()
        assert write_observed==[True]
        page.unroute('**/account/api/sync*', observe_write)
        native_event('back_button_pressed')
        expect(bank).to_have_count(0)

        open_tab(page,'Профиль')
        browser_link=page.get_by_role('link',name='Открыть в браузере',exact=True)
        expect(browser_link).to_have_count(0)
        open_settings(page,'security')
        expect(browser_link).to_have_count(0)
        telegram_link=page.get_by_role('button',name='Подключить вход в браузере',exact=True)
        expect(telegram_link).to_be_visible()
        before=len(events('web_app_open_link'))
        page.get_by_role('button',name='Google',exact=True).click()
        google_link=page.get_by_role('button',name='Подключить Google в браузере',exact=True)
        expect(google_link).to_be_visible()
        assert len(events('web_app_open_link'))==before
        google_link.click()
        assert events('web_app_open_link')[-1]['url']==origin+'/app?settings=security&lang=ru'
        telegram_link.click()
        assert events('web_app_open_link')[-1]['url']==origin+'/app?settings=security&lang=ru'
        assert len(events('web_app_open_link'))==before+2
        assert '/account/api/google/link' not in posts and '/account/api/telegram-login/link' not in posts
        page.goto(origin+'/app?telegram=1&settings=deletion')
        expect(page.locator('.account-deletion-panel')).to_be_visible()
        expect(browser_link).to_have_count(0)
        assert '/account/api/deletion' not in posts
        response=page.request.get(origin+'/app?telegram=1')
        assert response.headers['content-security-policy'].split('; ')[-1]=='frame-ancestors https://web.telegram.org'
        for path in ('/app','/app?telegram=1&telegram=1'):
            response=page.request.get(origin+path)
            assert 'data-telegram-mini=' not in response.text()
            assert "frame-ancestors 'none'" in response.headers['content-security-policy']
        page.goto(origin+'/app?telegram=1&view=today')
        expect(page.get_by_role('heading',name='Сегодня',exact=True)).to_be_visible()
        quick=page.locator('.quick-capture [name=quick-task]')
        close_events=len(events('web_app_close'))
        confirmation=page.locator('dialog.quick-task-discard')

        title='Быстрая задача с ожидающим сохранением'
        observed=[]
        def verify_quick_write(route):
            if route.request.method=='POST' and any(op.get('data',{}).get('title')==title
                                                     for op in route.request.post_data_json.get('operations',[])):
                assert page.locator('.quick-capture button[type=submit]').is_disabled()
                native_event('back_button_pressed')
                assert confirmation.count()==0 and len(events('web_app_close'))==close_events
                assert quick.input_value()==title
                observed.append(True)
            route.continue_()
        page.route('**/account/api/sync*',verify_quick_write)
        quick.fill(title)
        quick.press('Enter')
        expect(quick).to_have_value('')
        assert observed==[True] and task_count(title)==1
        page.unroute('**/account/api/sync*',verify_quick_write)

        quick.fill('Черновик быстрой задачи')
        native_event('back_button_pressed')
        expect(confirmation).to_be_visible()
        native_event('back_button_pressed')
        expect(confirmation).to_have_count(0)
        expect(quick).to_have_value('Черновик быстрой задачи')
        for keep_label in ('Продолжить редактирование','Не сохранять'):
            native_event('back_button_pressed')
            expect(confirmation).to_be_visible()
            confirmation.get_by_role('button',name=keep_label,exact=True).click()
            expect(confirmation).to_have_count(0)
            expect(quick).to_have_value('Черновик быстрой задачи' if keep_label=='Продолжить редактирование' else '')
            assert len(events('web_app_close'))==close_events
        assert task_count('Черновик быстрой задачи')==0
        native_event('back_button_pressed')
        assert len(events('web_app_close'))==close_events+1
        assert not errors,errors
        context.close()

        with fixture(https=True) as (fallback_origin, fallback_backend, fallback_actor, _), browser.new_context(
                viewport={'width':390,'height':844}, ignore_https_errors=True, service_workers='block') as external:
            other_workspace=str(uuid4())
            fallback_backend.family(fallback_actor,{'id':str(uuid4()),'action':'workspace.create',
                'workspace_id':other_workspace,'kind':'personal','name':'Второе пространство'})
            account={'id':str(uuid4()),'record_id':str(uuid4()),'action':'record.put','revision':0,
                'kind':'account','visibility':'private','audience':[],'data':{
                    'name':'Счёт второго пространства','currency':'RUB','opening_minor':0}}
            assert fallback_backend.batch(fallback_actor,other_workspace,[account])['results'][0]['status']=='accepted'
            first,other=fallback_backend.spaces(fallback_actor)
            page=external.new_page()
            page.goto(fallback_origin+statement_destination.path+'?'+statement_destination.query)

            def cancel_statement_login(route):
                provider=urlsplit(route.request.url).hostname
                endpoint='google' if provider=='accounts.google.com' else 'telegram-login'
                state=parse_qs(urlsplit(route.request.url).query)['state'][0]
                callback=fallback_origin+f'/account/api/{endpoint}/callback?error=access_denied&state='+state
                route.fulfill(content_type='text/html',
                              body=f'<meta http-equiv="refresh" content="0;url={escape(callback, quote=True)}">')

            for provider,label in (('accounts.google.com','Продолжить с Google'),('oauth.telegram.org','Войти через Telegram')):
                page.route('https://'+provider+'/**',cancel_statement_login)
                for query in ('view=account&section=notifications','view=money&section=ledger&statementFallback=1'):
                    page.goto(fallback_origin+'/app?'+query)
                    with page.expect_response(lambda response: response.url.endswith('/complete')):
                        page.get_by_role('button',name=label,exact=True).click()
                    expect(page.get_by_role('button',name='Войти',exact=True)).to_be_visible()
                    assert parse_qs(urlsplit(page.url).query)==parse_qs(query)

            page.locator('input[name=email]').fill(fallback_actor['email'])
            page.locator('input[name=password]').fill(PASSWORD)
            page.get_by_role('button',name='Войти',exact=True).click()
            expect(page.locator('.finance-page')).to_be_visible()
            workspace_picker=page.locator('select.workspace')
            expect(workspace_picker).to_have_value(first['id'])
            import_button=page.locator('button:visible').filter(has_text='Импортировать выписку').first
            import_button.click()
            choice=page.get_by_role('dialog',name='Куда импортировать выписку?')
            expect(choice.locator('.statement-workspace strong')).to_have_text(first['name'])
            expect(page.locator('input[type=file]')).to_have_count(0)
            choice.get_by_role('button',name='Выбрать другое пространство').click()
            expect(choice).to_have_count(0)
            workspace_menu=page.locator('.reference-workspace')
            workspace_menu.get_by_role('option',name=other['name'],exact=True).click()
            expect(workspace_picker).to_have_value(other['id'])
            expect(page.locator('.workspace-sync')).to_have_attribute('data-status','read')

            import_button.click()
            expect(choice.locator('.statement-workspace strong')).to_have_text(other['name'])
            expect(page.locator('input[type=file]')).to_have_count(0)
            choice.get_by_role('button',name='Импортировать сюда').click()
            bank=page.locator('dialog.statement-dialog')
            expect(bank.locator('.statement-workspace strong')).to_have_text(other['name'])
            transaction='Выписка во второе пространство'
            bank.locator('input[type=file]').set_input_files(upload('second.csv',
                'Дата;Сумма;Валюта;Описание\n10.11.2026;-179,25;RUB;'+transaction+'\n'))
            expect(bank.locator('tbody tr').first).to_be_visible()
            writes=[]
            def observe_fallback_write(route):
                if route.request.method=='POST':
                    writes.append(route.request.post_data_json['workspace_id'])
                    page.keyboard.press('Escape')
                    expect(bank).to_be_visible()
                    expect(bank.get_by_role('button',name='Закрыть',exact=True)).to_be_disabled()
                route.continue_()
            page.route('**/account/api/sync*',observe_fallback_write)
            bank.locator('.statement-actions button').click()
            expect(bank.locator('.statement-receipt')).to_be_visible()
            assert writes==[other['id']]
            page.unroute('**/account/api/sync*',observe_fallback_write)
            for space,count in ((first,0),(other,1)):
                records=fallback_backend.pull(fallback_actor,space['id'],0)['records']
                assert sum(row['kind']=='transaction' and row['data']['label']==transaction for row in records)==count

        for language,label in [('en','Open in browser'),('uz-Latn','Brauzerda ochish')]:
            # Independent visitors should not inherit the earlier scenario's
            # real per-IP request quota from its single loopback server.
            with fixture(https=True) as (locale_origin, _, _, _), browser.new_context(
                    ignore_https_errors=True,service_workers='block') as isolated:
                page=isolated.new_page()
                assert page.goto(locale_origin+'/app?telegram=1&lang='+language).status==200
                external=page.get_by_role('link',name=label,exact=True)
                expect(external).to_have_attribute('href',locale_origin+'/app?lang='+language)
                expect(page.locator('html')).to_have_attribute('lang',language)
        with fixture(https=True) as (locale_origin, _, _, _), browser.new_context(
                ignore_https_errors=True,service_workers='block') as isolated:
            page=isolated.new_page()
            assert page.goto(locale_origin+'/app?telegram=1&lang=ru').status==200
            expect(page.get_by_role('button',name='Войти',exact=True)).to_be_visible()
            page.locator('select[name=language]').select_option('en',force=True)
            expect(page.get_by_role('link',name='Open in browser',exact=True)).to_be_visible()
            assert page.goto(locale_origin+'/app?telegram=1&lang=ru').status==200
            expect(page.get_by_role('link',name='Open in browser',exact=True)).to_be_visible()
            expect(page.locator('html')).to_have_attribute('lang','en')

        with fixture(https=True) as (external_origin, external_backend, external_actor, _), browser.new_context(
                ignore_https_errors=True,service_workers='block') as external:
            page=external.new_page()
            def cancel_at_provider(route):
                state=parse_qs(urlsplit(route.request.url).query)['state'][0]
                callback=external_origin+'/account/api/google/callback?error=access_denied&state='+state
                route.fulfill(content_type='text/html',
                              body=f'<meta http-equiv="refresh" content="0;url={escape(callback, quote=True)}">')
            page.route('https://accounts.google.com/**',cancel_at_provider)
            signup_destination=urlsplit(signup_url)
            page.goto(external_origin+signup_destination.path+'?'+signup_destination.query)
            registration=page.locator('.registration-dialog')
            expect(registration).to_be_visible()
            expect(registration.locator('input[name=invitation]')).to_have_value('')
            registration.locator('input[name=invitation]').fill('SYNTHETIC-EXTERNAL-INVITE')
            registration.get_by_role('button',name='Продолжить с Google',exact=True).click()
            page.wait_for_url(external_origin+'/app?action=signup')
            expect(registration).to_be_visible()
            expect(registration.locator('input[name=invitation]')).to_have_value('')
            assert urlsplit(page.url).query=='action=signup'
            page.goto(external_origin+'/app?lang=ru')
            page.locator('input[name=email]').fill(external_actor['email'])
            page.locator('input[name=password]').fill(PASSWORD)
            page.get_by_role('button',name='Войти',exact=True).click()
            expect(page.get_by_role('heading',name='Сегодня',exact=True)).to_be_visible()
            open_tab(page,'Профиль')
            open_settings(page,'security')
            consent=page.get_by_role('checkbox',name='Разрешить использовать этот Telegram-аккаунт для входа в ULADIM')
            expect(consent).to_be_visible()
            expect(consent).not_to_be_checked()
            expect(page.get_by_role('button',name='Подключить вход',exact=True)).to_be_visible()
            with external_backend.transaction() as db:
                db.execute('INSERT INTO account_credentials VALUES(?,0) ON CONFLICT(user_id) DO UPDATE SET has_password=0',
                           (external_actor['id'],))
            page.reload()
            open_tab(page,'Профиль')
            open_settings(page,'security')
            expect(page.get_by_text('Для подключения входа через Telegram сначала установите пароль.',exact=False)).to_be_visible()
            page.get_by_role('button',name='Настроить пароль ULADIM',exact=True).click()
            expect(page.get_by_role('dialog').get_by_role('heading',name='Настроить пароль ULADIM')).to_be_visible()
            expect(page.get_by_role('dialog').get_by_role('button',name='Отправить код')).to_be_visible()

        with fixture(https=True) as (public_origin, public_backend, public_actor, _), browser.new_context(
                ignore_https_errors=True,service_workers='block') as public:
            app = CustomerMFA(public_backend)
            enrollment = app.begin(public_actor,PASSWORD)
            seed = enrollment['totp_secret']
            app.enable(public_actor,PASSWORD,enrollment['enrollment'],totp(seed,int(public_backend.clock())//30))
            with public_backend.transaction() as db:
                db.execute('INSERT INTO account_credentials VALUES(?,1) ON CONFLICT(user_id) DO NOTHING',(public_actor['id'],))
                db.execute('INSERT INTO telegram_login_identities VALUES(?,?,?)',('1234567890','synthetic-subject',public_actor['id']))

            outcome = 'cancelled'

            def telegram_callback(route):
                query = parse_qs(urlsplit(route.request.url).query)
                now = int(public_backend.clock())
                subject = 'unlinked-subject' if outcome == 'unlinked' else 'synthetic-subject'
                # Even a matching email cannot stand in for the connected subject.
                oidc_claims.update(iss=ISSUER,aud='1234567890',sub=subject,email=public_actor['email'],
                                   nonce=query['nonce'][0],iat=now,exp=now+120)
                result = {'error':'access_denied'} if outcome == 'cancelled' else {'code':'synthetic-public-provider-code'}
                callback = public_origin+'/account/api/telegram-login/callback?' + urlencode({
                    'state':query['state'][0],**result,
                })
                route.fulfill(content_type='text/html',
                              body=f'<meta http-equiv="refresh" content="0;url={escape(callback, quote=True)}">')

            page=public.new_page()
            completed = []
            page.on('request', lambda request: completed.append(request.url)
                    if request.url.endswith('/telegram-login/complete') else None)
            page.goto(public_origin+'/account?telegramLogin=return')
            expect(page.get_by_role('button', name='Войти через Telegram', exact=True)).to_be_visible()
            assert completed == []
            assert page.request.get(public_origin+'/account/api/session').status == 401
            page.route('https://oauth.telegram.org/**', telegram_callback)
            page.goto(public_origin+'/')
            sign_in=page.get_by_role('link',name='Войти',exact=True).first
            expect(sign_in).to_have_attribute('href','/account')
            sign_in.click()
            telegram_login = page.get_by_role('button', name='Войти через Telegram', exact=True)
            google_login = page.get_by_role('button', name='Продолжить с Google', exact=True)
            for outcome, feedback in (
                ('cancelled', 'Вход через Telegram отменён.'),
                ('unlinked', 'Для этого Telegram-аккаунта вход ещё не подключён.'),
            ):
                expect(telegram_login).to_be_visible()
                expect(google_login).to_be_visible()
                telegram_login.click()
                expect(page.get_by_text(feedback, exact=False)).to_be_visible()
                expect(google_login).to_be_visible()
                assert page.url == public_origin+'/account'
                assert page.request.get(public_origin+'/account/api/session').status == 401
            outcome = 'linked'
            telegram_login.click()
            page.wait_for_url(public_origin+'/account')
            expect(page.get_by_role('heading',name='Двухфакторная защита',exact=True)).to_be_visible()
            assert len(completed) == 3
            assert page.request.get(public_origin+'/account/api/session').status==401
            page.locator('input[name=code]').fill(totp(seed,int(public_backend.clock())//30+1))
            with page.expect_response(lambda response: response.url.endswith('/account/api/telegram-login/mfa')) as mfa:
                page.get_by_role('button',name='Войти',exact=True).click()
            assert mfa.value.status==200
            expect(page.get_by_role('heading',name='Сегодня',exact=True)).to_be_visible()
            assert page.request.get(public_origin+'/account/api/session').json()['user_id']==public_actor['id']
            print('TELEGRAM_WEB_LOGIN_PASS landing, Google alongside, cancel, unlinked subject, MFA, existing account', flush=True)

        def google_only(backend, settings):
            return Application(backend, replace(settings, google_client_id='synthetic-fixture.apps.googleusercontent.com',
                                                google_client_secret='synthetic-unused'))

        with patch('tool.check_web_platform.Application', side_effect=google_only), \
             fixture(https=True) as (unconfigured_origin, *_), browser.new_context(
                 ignore_https_errors=True, service_workers='block') as unconfigured:
            page = unconfigured.new_page()
            for path in ('/account', '/app'):
                page.goto(unconfigured_origin+path)
                expect(page.get_by_role('button', name='Продолжить с Google', exact=True)).to_be_visible()
                expect(page.get_by_role('button', name='Войти через Telegram', exact=True)).to_have_count(0)
            print('TELEGRAM_UNCONFIGURED_PASS Google visible and Telegram absent in /account and /app', flush=True)

        with fixture(https=True) as (recovery_origin, recovery_backend, recovery_actor, recovery_space), browser.new_context(
                viewport={'width':390,'height':844},locale='ru-RU',timezone_id='Europe/Moscow',
                ignore_https_errors=True,service_workers='block',reduced_motion='reduce') as recovery:
            recovery.add_init_script(NATIVE)
            uid=recovery_actor['id']
            mfa=CustomerMFA(recovery_backend)
            enrollment=mfa.begin(recovery_actor,PASSWORD)
            seed=enrollment['totp_secret']
            now=int(recovery_backend.clock())
            mfa.enable(recovery_actor,PASSWORD,enrollment['enrollment'],totp(seed,now//30))
            original_records=recovery_backend.pull(recovery_actor,recovery_space,0)['records']
            google_subject='SyntheticExistingGoogleSubject'
            with recovery_backend.transaction() as db:
                previous=recovery_backend.new_session(db,uid,True)
                # Model an existing verified Google account with no usable password.
                db.execute('UPDATE users SET password_hash=?,salt=? WHERE id=?',
                           (secrets.token_hex(32),secrets.token_hex(16),uid))
                db.execute('INSERT INTO account_credentials VALUES(?,0) ON CONFLICT(user_id) DO UPDATE SET has_password=0',(uid,))
                db.execute('INSERT INTO google_identities VALUES(?,?,?)',(google_subject,uid,now))
                db.execute('INSERT INTO telegram_pilot_links VALUES(?,?,?,?,?,?)',
                           (uid,previous['device_id'],configuration['value'].telegram_pilot_bot_id,SENDER,now,'ru'))
                db.execute('INSERT INTO telegram_alert_consents VALUES(?,?)',(uid,now))
                db.execute('INSERT INTO telegram_finance_settings VALUES(?,?,?,?,?,?)',(uid,'quick',0,None,'{}','UTC'))

            setup=urlsplit(setup_url)
            page=recovery.new_page()
            page.goto(recovery_origin+setup.path+'?'+setup.query)
            page.get_by_role('button',name='Входили через Google? Настроить пароль ULADIM',exact=True).click()
            dialog=page.get_by_role('dialog',name='Настроить пароль ULADIM',exact=True)
            expect(dialog).to_contain_text('с которым вы уже входили в ULADIM через Google')
            dialog.locator('input[name=email]').fill(recovery_actor['email'])
            mail={}
            with patch.object(recovery_backend,'_deliver',side_effect=lambda db,email,code,purpose:mail.update({purpose:code})):
                dialog.get_by_role('button',name='Отправить код',exact=True).click()
                expect(dialog.locator('input[name=code]')).to_be_visible()
            expect(dialog).to_contain_text('завершит сеансы на всех устройствах')
            expect(dialog).to_contain_text('подключите его снова и разрешите нужные функции')
            expect(dialog).to_contain_text('Для входа с двухфакторной защитой потребуется код')
            evidence(page,'05-google-account-password-setup')
            dialog.locator('input[name=code]').fill(mail['recovery'])
            new_password='Synthetic recovery password phrase 98'
            dialog.locator('input[name=new-password]').fill(new_password)
            with page.expect_response(lambda response:response.url.endswith('/account/api/reset')) as reset:
                dialog.get_by_role('button',name='Сохранить пароль',exact=True).click()
            assert reset.value.ok
            expect(dialog).to_have_count(0)
            expect(page.locator('input[name=email]')).to_have_value(recovery_actor['email'])
            assert page.request.get(recovery_origin+'/account/api/session').status==401
            page.locator('input[name=password]').fill(new_password)
            page.get_by_role('button',name='Войти',exact=True).click()
            expect(page.get_by_role('heading',name='Двухфакторная защита',exact=True)).to_be_visible()
            assert page.request.get(recovery_origin+'/account/api/session').status==401
            page.locator('input[name=code]').fill(totp(seed,int(recovery_backend.clock())//30+1))
            page.get_by_role('button',name='Войти',exact=True).click()
            expect(page.locator('.telegram-settings').get_by_role('button',name='Создать ссылку',exact=True)).to_be_visible()
            query=parse_qs(urlsplit(page.url).query)
            assert query['telegram']==['1'] and query['view']==['account'] and query['section']==['notifications']
            assert page.request.get(recovery_origin+'/account/api/session').json()['user_id']==uid
            assert page.request.get(recovery_origin+'/account/api/telegram').json()['state']=='disconnected'
            assert recovery_backend.pull(recovery_actor,recovery_space,0)['records']==original_records
            with recovery_backend.connect() as db:
                assert db.execute('SELECT subject FROM google_identities WHERE user_id=?',(uid,)).fetchone()['subject']==google_subject
                assert db.execute('SELECT has_password FROM account_credentials WHERE user_id=?',(uid,)).fetchone()['has_password']
                assert db.execute('SELECT revoked_at FROM devices WHERE id=?',(previous['device_id'],)).fetchone()['revoked_at']
                assert db.execute('SELECT 1 FROM telegram_alert_consents WHERE user_id=?',(uid,)).fetchone() is None
                assert db.execute('SELECT 1 FROM telegram_finance_settings WHERE user_id=?',(uid,)).fetchone() is None
            assert len(recovery.pages)==1 and not page.evaluate("nativeEvents.some(event=>event.name==='web_app_open_link')")

        with patch('tool.check_web_platform.Application',
                   side_effect=lambda backend,settings: configured(backend,settings,owner_preview=True)), \
             fixture(https=True) as (providers_origin, providers_backend, providers_actor, _), \
             browser.new_context(viewport={'width':390,'height':844},locale='ru-RU',
                                 ignore_https_errors=True,service_workers='block',reduced_motion='reduce') as providers:
            providers.add_init_script(NATIVE)
            uid=providers_actor['id']
            now=int(providers_backend.clock())
            providers_backend.clock=lambda:now
            mfa=CustomerMFA(providers_backend)
            enrollment=mfa.begin(providers_actor,PASSWORD)
            seed=enrollment['totp_secret']
            mfa.enable(providers_actor,PASSWORD,enrollment['enrollment'],totp(seed,now//30))
            with providers_backend.transaction() as db:
                db.execute('INSERT INTO account_credentials VALUES(?,1) ON CONFLICT(user_id) DO NOTHING',(uid,))
                db.execute('INSERT INTO telegram_login_identities VALUES(?,?,?)',('1234567890','synthetic-provider-settings',uid))
                db.execute('INSERT INTO google_identities VALUES(?,?,?)',('synthetic-provider-settings',uid,now))
            page=providers.new_page()
            response=page.goto(providers_origin+'/app?telegram=1&settings=security&lang=ru')
            assert response.status==200
            assert not page.request.get(providers_origin+'/account/api/config').json().get('telegram_login_enabled')
            for name,route,other_route,linked_key,submit_label in (
                    ('Telegram','telegram-login','google','linked','Отключить вход'),
                    ('Google','google','telegram-login','google_linked','Отключить Google')):
                now+=30
                password_login(page,providers_actor['email'])
                expect(page.get_by_role('heading',name='Двухфакторная защита',exact=True)).to_be_visible()
                page.locator('input[name=code]').fill(totp(seed,now//30))
                page.get_by_role('button',name='Войти',exact=True).click()
                expect(page.locator('.settings-content[data-section="security"]')).to_be_visible()
                if name=='Telegram':
                    panel=page.locator('section.card').filter(has=page.get_by_role('heading',name='Вход через Telegram',exact=True))
                    expect(panel.get_by_text('Вход через Telegram подключён.',exact=True)).to_be_visible()
                    evidence(page,'06-mini-provider-settings',panel)
                    panel.get_by_role('button',name=submit_label,exact=True).click()
                    panel=page.get_by_role('dialog')
                    expect(panel).to_contain_text('Все сеансы ULADIM завершатся, а чат Telegram отвяжется.')
                else:
                    page.get_by_role('button',name='Google',exact=True).click()
                    panel=page.locator('.settings-inline-panel')
                    expect(panel).to_contain_text('Отключение завершит все сеансы ULADIM.')
                submit=panel.get_by_role('button',name=submit_label,exact=True)
                endpoint=providers_origin+'/account/api/'+route+'/unlink'
                password=panel.locator('input[name=password]')
                code=panel.locator('input[name=code]')
                password.fill(PASSWORD)
                code.fill('incorrect-factor')
                with page.expect_response(endpoint) as rejected:
                    submit.click()
                assert rejected.value.status==401
                assert page.request.get(providers_origin+'/account/api/'+route).json()[linked_key]
                expect(password).to_have_value('')
                now+=30
                password.fill(PASSWORD)
                code.fill(totp(seed,now//30))
                with page.expect_response(endpoint) as unlinked:
                    submit.click()
                assert unlinked.value.status==200
                expect(page.get_by_role('heading',name='Войти',exact=True)).to_be_visible()
                assert page.request.get(providers_origin+'/account/api/session').status==401
                assert page.request.get(providers_origin+'/account/api/'+other_route).status==401
                assert len(providers.pages)==1 and not page.evaluate("nativeEvents.some(event=>event.name==='web_app_open_link')")
                with providers_backend.connect() as db:
                    table='telegram_login_identities' if name=='Telegram' else 'google_identities'
                    assert not db.execute(f'SELECT 1 FROM {table} WHERE user_id=?',(uid,)).fetchone()
                    if name=='Telegram':
                        assert db.execute('SELECT 1 FROM google_identities WHERE user_id=?',(uid,)).fetchone()

        print('TELEGRAM_MINI_BROWSER_PASS',args.engine,browser.version,
              'Mini App signup, Google account recovery with MFA, chat setup, ordinary Web fallback, saved locale, viewport, Back/Close, real task and finance sync, alert settings and destinations, files, Google signup return, public Telegram sign-in with MFA, owner preview provider unlink')
        browser.close()


if __name__=='__main__':
    main()
