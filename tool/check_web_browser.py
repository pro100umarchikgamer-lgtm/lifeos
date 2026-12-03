"""Actual rendered browser acceptance against a loopback-only synthetic backend.

TLS uses an ephemeral pinned certificate for two same-site names mapped to
loopback. No production credentials, global TLS bypass, or real audience is used.
"""
from dataclasses import replace
import json
import os
import tempfile
import threading
import uuid
from pathlib import Path
from wsgiref.simple_server import make_server, WSGIRequestHandler
from cryptography.fernet import Fernet
from tool.web_browser_navigation import open_tab, open_settings
from tool.web_test_tls import enable_test_tls
from tool.control_browser_fixture import choose_control_section, choose_control_field
from playwright.sync_api import sync_playwright, expect
from backend.config import Settings
from backend.control import Control, totp
from backend.production import Application
from backend.service import Backend

OUT=Path('web_evidence')
PASSWORD='synthetic-browser-password'

class Quiet(WSGIRequestHandler):
    def log_message(self,*args): pass


def check_header_layout(page):
    for width in (320,390,430):
        page.set_viewport_size({'width':width,'height':844})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),(page.url,width)
        assert page.locator('.brand:visible').evaluate('''element => {
            const range=document.createRange();range.selectNodeContents(element.firstChild);
            return range.getClientRects().length===1;
        }'''),('wordmark wraps',width)
        for link in page.locator('header nav a').all():
            box=link.bounding_box()
            if box is not None:assert box['height']>=48,('navigation target',width,box)
    page.set_viewport_size({'width':390,'height':844})



def check_family_access(page, backend, creator, partner):
    from backend.entitlements import record_family_cutoff
    from backend.control import StaffPrincipal
    from backend.service import Failure

    family = page.get_by_role('region', name='Семейный доступ')
    expect(family).to_contain_text('нет активных семейных пространств')
    def operation(workspace, action, **fields):
        return backend.family(creator, {'id':str(uuid.uuid4()), 'workspace_id':workspace,
                                       'action':action, **fields})

    def reopen():
        choose_control_section(page, 'users')
        page.get_by_label('Имя, почта или ID',exact=True).fill(creator['email'])
        page.get_by_role('button',name='Найти',exact=True).click()
        page.locator('.cw-user-row').filter(has_text=creator['email']).get_by_role('button',name='Открыть аккаунт').click()
        expect(family).to_be_visible()

    accepted, pending = str(uuid.uuid4()), str(uuid.uuid4())
    for wid in (accepted, pending):
        operation(wid, 'workspace.create', kind='family', name='Hidden family name')
        invitation=operation(wid, 'invite.create', role='adult', email=partner['email'])
        if wid == accepted:
            backend.accept(partner, {'id':str(uuid.uuid4()), 'invitation':invitation['invitation']})
    control = Control(backend)
    for role in ('owner','admin','billing_manager'):
        staff = StaffPrincipal('fixture', partner['id'], (role,))
        projection = control.user(staff, creator['id'])['entitlements']['family_legacy']
        assert {s['workspace_id'] for s in projection['workspaces']} == {accepted, pending}
        partner_projection = control.user(staff, partner['id'])['entitlements']['family_legacy']
        assert partner_projection['workspaces'] == []
    for role, denied in (('support',()),('moderator',()),('owner',('plans.grant',))):
        staff = StaffPrincipal('fixture', partner['id'], (role,), denied)
        assert 'family_legacy' not in control.user(staff, creator['id'])['entitlements']
    assert all(set(s) == {'workspace_id','grandfathered','qualifies_now'} for s in projection['workspaces'])
    for staff in (StaffPrincipal('fixture', partner['id'], ('auditor',)),
                  StaffPrincipal('fixture', partner['id'], ('support',), ('users.read',))):
        try:
            control.user(staff, creator['id'])
        except Failure as err:
            assert err.code == 'staff_forbidden'
        else:
            raise AssertionError('Account read permission is required for family status')

    reopen()
    expect(family.locator('li').filter(has_text=accepted)).to_contain_text('Условие сейчас выполнено')
    expect(family.locator('li').filter(has_text=pending)).to_contain_text('Условие пока не выполнено')
    expect(family).not_to_contain_text('Hidden family name')
    expect(family).not_to_contain_text(partner['email'])
    expect(family.get_by_role('button')).to_have_count(0)
    for width,height in ((320,640),(390,844),(820,1000)):
        page.set_viewport_size({'width':width,'height':height})
        family.evaluate("element=>element.scrollIntoView({block:'center'})")
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert family.evaluate('node=>node.scrollWidth<=node.clientWidth')
        page.screenshot(path=str(OUT/f'family-preview-{width}.png'))
    # Simulate the future catalog transition only in the disposable fixture.
    cutoff = int(backend.clock())
    with backend.transaction() as db:
        record_family_cutoff(db, {'sales_enabled':False}, {'sales_enabled':True}, cutoff)
    backend.family(partner, {'id':str(uuid.uuid4()), 'workspace_id':accepted, 'action':'workspace.leave','revision':1})
    reopen()
    expect(family.locator('li').filter(has_text=accepted)).to_contain_text('Бесплатно бессрочно')
    expect(family.locator('li').filter(has_text=pending)).to_contain_text('Действуют условия Plus')
    date = page.evaluate("stamp=>new Date(stamp*1000).toLocaleDateString('ru')", cutoff)
    expect(family.locator('.cw-family-policy')).to_contain_text(date)
    page.set_viewport_size({'width':390,'height':844})
    family.evaluate("node=>node.scrollIntoView({block:'center'})")
    page.screenshot(path=str(OUT/'family-future-fixture-390.png'))

def main():
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        mail={}
        backend=Backend(Path(folder)/'synthetic.db',deliver=lambda e,c:mail.update({e:c}))
        backend.cipher=Fernet(Fernet.generate_key())
        with backend.connect() as db:db.execute('CREATE TABLE http_limits(key TEXT PRIMARY KEY,count BIGINT NOT NULL,until_at BIGINT NOT NULL)')
        people = {}
        for email in ('owner@example.test','tester@example.test'):
            session=backend.register(email,PASSWORD);actor=backend.authenticate(session['token']);backend.verify(actor,mail[email])
            people[email] = backend.authenticate(session['token'])
        control=Control(backend);enrollment=control.bootstrap('owner@example.test')
        settings=Settings.load({'DATABASE_URL':'postgresql://example/db','EMAIL_QUEUE_KEY':Fernet.generate_key().decode(),'RATE_LIMIT_KEY':'synthetic-browser-rate-key-'+'x'*32,'SMTP_HOST':'127.0.0.1','SMTP_TLS':'none','EMAIL_FROM':'fixture@example.test'})
        server=make_server('127.0.0.1',0,lambda e,s:[],handler_class=Quiet)
        pin=enable_test_tls(server,folder,('app.uladim.test','control.uladim.test'))
        site='https://app.uladim.test:'+str(server.server_port)
        staff='https://control.uladim.test:'+str(server.server_port)
        # No user/service data or credentials from the runner enter this fixture.
        app=Application(backend,replace(settings,site_origin=site,control_origin=staff,require_https=False,registration_allowlist=('new@example.test',)))
        server.set_app(app)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        scenario_clock=[int(backend.clock())];backend.clock=lambda:scenario_clock[0]
        try:
            with sync_playwright() as p:
                browser=p.chromium.launch(executable_path=os.environ.get('ULADIM_CHROMIUM') or p.chromium.executable_path,proxy={'server':os.environ['HTTPS_PROXY'],'bypass':'.uladim.test'} if os.environ.get('HTTPS_PROXY') else None,args=['--host-resolver-rules=MAP *.uladim.test 127.0.0.1','--proxy-bypass-list=*.uladim.test','--ignore-certificate-errors-spki-list='+pin])
                for theme in ('light','dark'):
                    scenario_clock[0]+=61
                    context=browser.new_context(viewport={'width':390,'height':844},color_scheme=theme)
                    page=context.new_page();errors=[];page.on('pageerror',lambda e:(errors.append(str(e)),print('SYNTHETIC_PAGE_ERROR',str(e),flush=True)))
                    for name,path in (('home','/'),('plans','/plans'),('privacy','/privacy'),('account_login','/account')):
                        page.goto(site+path);expect(page.locator('h1')).to_be_visible()
                        check_header_layout(page)
                        page.screenshot(path=str(OUT/(name+'_'+theme+'.png')),full_page=True)
                        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),path
                    page.get_by_label('Электронная почта',exact=True).fill('tester@example.test')
                    page.locator('input[name=password]').fill(PASSWORD)
                    page.get_by_role('button',name='Войти',exact=True).click()
                    expect(page.locator('.nav')).to_be_visible()
                    open_tab(page,'Профиль')
                    open_settings(page,'plan')
                    expect(page.get_by_role('heading',name='Доступ и тарифы',exact=True)).to_be_visible()
                    expect(page.get_by_text('Free',exact=True)).to_be_visible()
                    page.screenshot(path=str(OUT/('customer_'+theme+'.png')),full_page=True)
                    page.evaluate("dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}))")
                    assert 'tester@example.test' not in page.locator('body').inner_text()
                    page.evaluate("dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
                    expect(page.locator('.nav')).to_be_visible()
                    open_tab(page,'Профиль')
                    open_settings(page,'support')
                    expect(page.get_by_role('heading',name='Поддержка',exact=True)).to_be_visible()
                    page.get_by_label('Тема',exact=True).fill('Synthetic browser support '+theme)
                    page.get_by_label('Сообщение',exact=True).fill('A synthetic fixture, no personal records.')
                    page.get_by_role('button',name='Отправить',exact=True).click()
                    page.get_by_role('button',name='Synthetic browser support '+theme,exact=True).click()
                    expect(page.get_by_role('heading',name='Synthetic browser support '+theme,exact=True)).to_be_visible()
                    expect(page.get_by_text('A synthetic fixture, no personal records.',exact=True)).to_be_visible()
                    page.screenshot(path=str(OUT/('support_'+theme+'.png')),full_page=True)
                    # Control is hidden until this same browser signs into its
                    # own staff-linked customer account and admits one use.
                    anonymous= context.new_page()
                    assert anonymous.goto(staff+'/').status==404
                    anonymous.close()
                    page.evaluate("referenceNavigate('account','signout')")
                    page.locator('main').get_by_role('button',name='Выйти',exact=True).click()
                    expect(page.get_by_role('heading',name='Войти',exact=True)).to_be_visible()
                    page.get_by_label('Электронная почта',exact=True).fill('owner@example.test')
                    page.locator('input[name=password]').fill(PASSWORD)
                    page.get_by_role('button',name='Войти',exact=True).click()
                    expect(page.locator('.nav')).to_be_visible()
                    page.locator('header').get_by_role('button',name='Профиль',exact=True).click()
                    page.get_by_role('button',name='ULADIM Control',exact=True).click()
                    expect(page.get_by_role('heading',name='ULADIM Control',exact=True)).to_be_visible()
                    page.screenshot(path=str(OUT/('control_login_'+theme+'.png')),full_page=True)
                    # TOTP counters are replay-protected; use a fresh context/counter
                    # for the second theme, never regenerate or weaken the assertion.
                    if theme=='light':
                        page.get_by_label('Электронная почта',exact=True).fill('owner@example.test')
                        page.locator('input[name=password]').fill(PASSWORD)
                        expect(page.locator('input[name=code]')).to_have_count(0)
                        page.get_by_role('button',name='Войти',exact=True).click()
                        expect(page.get_by_role('heading',name='Двухфакторная защита',exact=True)).to_be_visible()
                        expect(page.locator('input[type=password]')).to_have_count(0)
                        page.get_by_label('Код подтверждения',exact=True).fill(totp(enrollment['totp_secret'],int(backend.clock())//30))
                        page.get_by_role('button',name='Войти',exact=True).click()
                        expect(page.get_by_role('heading',name='Обзор сервиса')).to_be_visible()
                        page.screenshot(path=str(OUT/'control_dashboard_light.png'),full_page=True)
                        page.evaluate("dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}))")
                        assert page.get_by_role('button',name='Раздел Control',exact=True).count()==0
                        page.evaluate("dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
                        expect(page.get_by_role('heading',name='Обзор сервиса')).to_be_visible()
                        choose_control_section(page,'users')
                        page.get_by_label('Имя, почта или ID',exact=True).fill('tester@example.test')
                        page.get_by_role('button',name='Найти',exact=True).click()
                        expect(page.get_by_text('tester@example.test',exact=True)).to_be_visible()
                        page.screenshot(path=str(OUT/'control_users_light.png'),full_page=True)
                        page.get_by_role('button',name='Открыть аккаунт',exact=True).click()
                        expect(page.get_by_role('heading',name='Доступ: Free',exact=True)).to_be_visible()
                        page.get_by_label('Причина выдачи',exact=True).fill('Synthetic 30-day closed test')
                        choose_control_field(page,'Уровень','Plus')
                        choose_control_field(page,'Основание','promo')
                        choose_control_field(page,'Срок доступа','30')
                        page.get_by_role('button',name='Выдать доступ',exact=True).click()
                        expect(page.get_by_role('heading',name='Доступ: Plus',exact=True)).to_be_visible()
                        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                        page.screenshot(path=str(OUT/'control_user_grant_light.png'),full_page=True)
                        with backend.connect() as db:
                            grant=db.execute('SELECT * FROM entitlement_grants').fetchone()
                        assert grant['source']=='promo' and grant['tier']=='Plus'
                        assert 29*86400 < grant['valid_until']-int(backend.clock()) <= 30*86400
                        page.get_by_role('button',name='Отозвать выдачу',exact=True).click()
                        page.get_by_label('Причина отзыва',exact=True).fill('Synthetic test finished')
                        page.get_by_role('button',name='Подтвердить отзыв выдачи',exact=True).click()
                        expect(page.get_by_role('heading',name='Доступ: Free',exact=True)).to_be_visible()
                        expect(page.get_by_role('heading',name='Plus · Отозван',exact=True)).to_be_visible()
                        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                        page.screenshot(path=str(OUT/'control_user_revoked_light.png'),full_page=True)
                        check_family_access(page,backend,people['tester@example.test'],people['owner@example.test'])
                    assert not errors,errors
                    context.close()
                browser.close()
        finally:
            server.shutdown();server.server_close();thread.join(5)
    (OUT/'RESULT.json').write_text(json.dumps({'result':'passed','fixture':'loopback synthetic only','screenshots':len(list(OUT.glob('*.png'))),'production_deployed':False},indent=2)+'\n')
    print('Browser acceptance passed; real rendered screenshots saved to web_evidence.')

if __name__=='__main__':main()
