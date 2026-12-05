"""Control publication journeys on isolated WSGI, SQLite and loopback TLS."""
import io
import hashlib
import json
import os
from pathlib import Path
from dataclasses import replace
import shutil
from uuid import uuid4

from PIL import Image
from playwright.sync_api import expect, sync_playwright

from backend.control import Control, StaffPrincipal, totp
from backend.android_releases import AndroidReleases
from backend.apk_verifier import ApkVerifier
from backend.native_download import CERTIFICATE, NativeDownload
from backend.tests.test_apk_verifier import FIXTURES
from tool.check_web_platform import PASSWORD
from tool.control_browser_fixture import admit_control, choose_control_field, choose_control_section, control_fixture

OUT = Path(os.environ.get('ULADIM_PUBLISHING_EVIDENCE', '/tmp/uladim-control-publishing'))
TITLE = 'Synthetic status update'
EDITORIAL = '<script>window.testInjection=true</script> Add status details here.'


def android_tools():
    return [os.environ.get('ULADIM_TEST_' + name.upper()) or shutil.which(name) for name in ('apksigner', 'aapt')]


def configure_android(application, root):
    apksigner, aapt = android_tools()
    if not apksigner or not aapt:
        return
    store = root / 'managed'
    store.mkdir(mode=0o700)
    previous = root / 'legacy'
    previous.mkdir()
    source = 'd' * 40
    data = b'PK\x03\x04' + b'synthetic prior release'
    manifest = {'source': source, 'version_code': 400001, 'version_name': '1.2.2',
                'bytes': len(data), 'apk_sha256': hashlib.sha256(data).hexdigest(), 'certificate_sha256': CERTIFICATE,
                'apk_url': f'https://github.com/pro100umarchikgamer-lgtm/lifeos/releases/download/uladim-native-{source[:12]}/ULADIM.apk'}
    (previous / 'release.json').write_text(json.dumps(manifest))
    (previous / 'ULADIM.apk').write_bytes(data)
    legacy = NativeDownload(str(previous), trusted_uid=os.getuid())
    service = AndroidReleases(application.backend, replace(application.settings, native_publish_dir=str(store)), legacy)
    service.verifier = ApkVerifier(apksigner=apksigner, aapt=aapt,
                                   certificate=(FIXTURES / 'certificate.sha256').read_text().strip())
    application.web._android = service


def check_android(staff, guest, site):
    choose_control_section(staff, 'android-releases')
    expect(staff.get_by_role('heading', name='Релизы Android')).to_be_visible()

    def upload(filename):
        staff.get_by_role('button', name='Новый кандидат').click()
        staff.get_by_label('Файл APK', exact=True).set_input_files(FIXTURES / filename)
        with staff.expect_response('**/control/api/android-releases/upload') as response:
            staff.get_by_role('button', name='Загрузить APK', exact=True).click()
        result = response.value
        assert result.ok and result.request.headers['content-type'] == 'application/vnd.android.package-archive'
        digest = hashlib.sha256((FIXTURES / filename).read_bytes()).hexdigest()
        expect(staff.locator('.publishing-releases code').filter(has_text=digest)).to_be_visible()
        staff.get_by_role('button', name='Проверить APK', exact=True).click()

    upload('wrong-package.apk')
    expect(staff.get_by_text('Неверный пакет Android.', exact=True)).to_be_visible()
    staff.get_by_text('Отменить кандидата', exact=True).click()
    staff.get_by_role('button', name='Подтвердить', exact=True).click()
    expect(staff.get_by_role('heading', name='Отменено')).to_be_visible()
    upload('first.apk')
    expect(staff.get_by_role('heading', name='Подпись проверена')).to_be_visible()
    read_manifest = "fetch('/download/release.json', {credentials:'omit'}).then(response => response.json())"
    assert guest.evaluate(read_manifest)['version_code'] == 400001
    staff.get_by_text('Проверить публикацию', exact=True).click()
    staff.get_by_role('button', name='Опубликовать APK', exact=True).click()
    expect(staff.get_by_role('heading', name='Опубликовано')).to_be_visible()
    manifest = guest.evaluate(read_manifest)
    assert manifest['origin'] == 'control' and manifest['version_code'] == 400002
    assert manifest['apk_sha256'] == hashlib.sha256((FIXTURES / 'first.apk').read_bytes()).hexdigest()
    assert staff.evaluate('document.documentElement.scrollWidth <= innerWidth')
    staff.screenshot(path=str(OUT / 'android-releases.png'), full_page=True)


def mfa(page, backend, actor):
    with backend.connect() as db:
        encrypted = db.execute('SELECT mfa_secret FROM staff WHERE user_id=?', (actor['id'],)).fetchone()['mfa_secret']
    secret = backend.cipher.decrypt(bytes(encrypted)).decode()
    page.get_by_label('Электронная почта', exact=True).fill(actor['email'])
    page.locator('input[name=password]').fill(PASSWORD)
    page.get_by_role('button', name='Войти', exact=True).click()
    page.get_by_label('Код подтверждения', exact=True).fill(totp(secret, int(backend.clock()) // 30))
    page.get_by_role('button', name='Войти', exact=True).click()
    expect(page.get_by_role('heading', name='Обзор сервиса')).to_be_visible()


def check_reconcile_and_urls(staff):
    choose_control_field(staff, 'Страница сайта', '/plans')
    editor = staff.locator('.publishing-editor')
    fields = editor.locator('details').first
    fields.get_by_label('Заголовок', exact=True).fill('My edited title')
    fields.get_by_label('Адрес ссылки').fill('https://docs.example.test/validated-link')
    assert staff.evaluate('''async () => {
      const get = path => fetch('/control/api/' + path).then(response => response.json());
      const [session, state] = await Promise.all([get('session'), get('pages/page?page=%2Fplans&lang=en')]);
      const content = structuredClone(state.baseline.content);
      content.fields.title = 'Separately saved title';
      content.fields.lead = 'Separately saved introduction';
      return (await fetch('/control/api/pages/save', {method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf},
        body:JSON.stringify({page:'/plans',locale:'en',expected_version:state.version,content})})).ok;
    }''')
    editor.get_by_role('button', name='Сохранить черновик', exact=True).click()
    staff.get_by_role('button', name='Сравнить с новой версией', exact=True).click(timeout=5000)
    review = staff.locator('.publishing-reconciliation')
    expect(review).to_contain_text('Separately saved title')
    expect(review).to_contain_text('Separately saved introduction')
    expect(review).to_contain_text('My edited title')
    staff.get_by_role('button', name='Продолжить с выбранными правками', exact=True).click()
    expect(fields.get_by_label('Заголовок', exact=True)).to_have_value('My edited title')
    expect(fields.get_by_label('Введение', exact=True)).to_have_value('Separately saved introduction')
    editor.get_by_role('button', name='Сохранить черновик', exact=True).click()
    expect(staff.get_by_role('status').filter(has_text='Черновик сохранён')).to_be_visible()
    editor.get_by_role('button', name='Предпросмотр черновика').click()
    content = staff.locator('.publishing-preview-content')
    expect(content.get_by_text('https://docs.example.test/validated-link', exact=True)).to_be_visible()
    expect(content.locator('a[href]')).to_have_count(0)
    choose_control_field(staff, 'Страница сайта', '/docs')
    resources = editor.locator(':scope > details').filter(has=staff.locator('summary').filter(has_text='Ссылки по теме'))
    resources.locator(':scope > summary').click()
    resources.get_by_label('Адрес ссылки', exact=True).fill('#first-record')
    editor.get_by_role('button', name='Сохранить черновик', exact=True).click()
    expect(staff.get_by_role('status').filter(has_text='Черновик сохранён')).to_be_visible()
    editor.get_by_role('button', name='Предпросмотр черновика').click()
    expect(content.get_by_text('#first-record', exact=True)).to_be_visible()
    expect(content.locator('a[href]')).to_have_count(0)


def check_pending_save(staff):
    choose_control_field(staff, 'Страница сайта', '/status')
    editor = staff.locator('.publishing-editor')
    editor.locator('details').first.get_by_label('Заголовок', exact=True).fill('Pending save survives scope changes')
    held = []
    pattern = '**/control/api/pages/save'
    staff.route(pattern, lambda route: held.append(route))
    editor.get_by_role('button', name='Сохранить черновик', exact=True).click()
    choose_control_field(staff, 'Страница сайта', '/docs')
    expect(staff.locator('.publishing-editor')).to_be_visible()
    choose_control_field(staff, 'Страница сайта', '/status')
    assert held
    expect(staff.locator('.publishing-editor')).to_have_count(0)
    held.pop().continue_()
    staff.unroute(pattern)
    expect(editor.locator('details').first.get_by_label('Заголовок', exact=True)).to_have_value('Pending save survives scope changes')


def check_discarded_upload(staff):
    editor = staff.locator('.publishing-editor')
    guidance = editor.locator('details').filter(has_text='Рекомендации').first
    guidance.locator('summary').click()
    choose_control_field(staff, 'Тип блока', 'image')
    guidance.get_by_role('button', name='Добавить блок', exact=True).click()
    image = guidance.locator('fieldset').last
    image.get_by_label('Описание изображения', exact=True).fill('Image from discarded draft')
    png = io.BytesIO()
    Image.new('RGB', (16, 16), '#6e2431').save(png, format='PNG')
    image.locator('input[type=file]').set_input_files({'name': 'discard.png', 'mimeType': 'image/png', 'buffer': png.getvalue()})
    held = []
    pattern = '**/control/api/pages/media'
    staff.route(pattern, lambda route: held.append(route))
    image.get_by_role('button', name='Загрузить изображение', exact=True).click()
    editor.get_by_role('button', name='Отменить несохранённые изменения', exact=True).click()
    expect(editor.get_by_label('Описание изображения', exact=True)).to_have_count(0)
    with staff.expect_response(pattern) as upload:
        held.pop().continue_()
    assert upload.value.ok
    staff.unroute(pattern)
    choose_control_field(staff, 'Страница сайта', '/docs')
    choose_control_field(staff, 'Страница сайта', '/status')
    expect(editor.locator('details').first.get_by_label('Заголовок', exact=True)).to_have_value('Pending save survives scope changes')
    expect(editor.get_by_label('Описание изображения', exact=True)).to_have_count(0)


def check_frozen_source(browser, site):
    page = browser.new_context(viewport={'width': 390, 'height': 844}, service_workers='block').new_page()
    catalog = json.loads(Path('backend/webassets/app/translations.json').read_text())
    catalog['translations']['en']['literal_fb3af7870fa3'] = 'Changed live translation'
    page.route('**/app/assets/translations.json', lambda route: route.fulfill(json=catalog))
    held = []
    page.route('**/public-pages/document?*', lambda route: held.append(route))
    page.goto(site + '/status?lang=en', wait_until='domcontentloaded')
    expect(page.get_by_role('heading', name='Changed live translation')).to_be_visible()
    assert held
    held.pop().continue_()
    expect(page.get_by_role('heading', name='Service status')).to_be_visible()
    page.context.close()


def check_control_language(staff):
    choose_control_section(staff, 'public-pages')
    staff.locator('header .global-language select').select_option('de')
    expect(staff.get_by_role('heading', name='Öffentliche Seiten', exact=True)).to_be_visible()
    choose_control_field(staff, 'Seite der Website', '/docs')
    expect(staff.get_by_role('button', name='Seite der Website', exact=True)).to_have_text('Anleitung · /docs')
    expect(staff.locator('.publishing-editor').get_by_label('Einleitung', exact=True)).to_be_visible()
    topic = staff.locator('.publishing-editor [data-guide-section="telegram"]')
    topic.locator(':scope > summary').click()
    topic.locator('details > summary').click()
    expect(topic.get_by_role('button', name='Blocktyp', exact=True)).to_be_visible()


def enroll_publishing_roles(backend, owner, now):
    mail = {}
    deliver = backend._deliver
    backend._deliver = lambda db, email, code, purpose: mail.update({email: code})
    members = []
    control = Control(backend)
    try:
        for role in ('content_editor', 'content_publisher'):
            email = f'{role}@example.test'
            token = backend.register(email, PASSWORD)['token']
            backend.verify(backend.authenticate(token), mail[email])
            actor = backend.authenticate(token)
            backend.family(actor, {'id':str(uuid4()), 'action':'workspace.create',
                                   'workspace_id':str(uuid4()), 'kind':'personal', 'name':'Личное пространство'})
            invitation = control.invite_staff(owner, email, [role], 'Synthetic publishing acceptance')
            setup = control.prepare_enrollment(actor, invitation['invitation'], PASSWORD)
            control.finish_enrollment(actor, setup['enrollment'], totp(setup['totp_secret'], now[0] // 30))
            members.append(actor)
    finally:
        backend._deliver = deliver
    now[0] += 61
    return members


def landing_geometry(page):
    return page.locator('.product-hero').evaluate('''hero => {
        const title=hero.querySelector('h1'), button=hero.querySelector('.hero-actions a.button');
        const typography = element => {
            const style=getComputedStyle(element);
            return [style.fontFamily, style.fontWeight, style.fontSize, style.lineHeight, style.letterSpacing];
        };
        const range=document.createRange();range.selectNodeContents(title);
        return {lang:document.documentElement.lang, title:title.textContent, button:button.textContent,
                href:button.getAttribute('href'), titleFont:typography(title), buttonFont:typography(button),
                titleRect:title.getBoundingClientRect().toJSON(), buttonRect:button.getBoundingClientRect().toJSON(),
                lineTops:[...new Set(Array.from(range.getClientRects(), rect=>rect.top))],
                overflow:document.documentElement.scrollWidth>innerWidth};
    }''')


def check_landing_preview(browser, staff, guest, site, control, backend, actor, now):
    title = 'Планы, задачи и домашние дела на каждый день в одном приложении'
    literal = '</template><script>window.previewProbe=true</script>'
    staff_id = staff.evaluate("fetch('/control/api/session').then(r=>r.json()).then(session=>session.staff_id)")
    members = enroll_publishing_roles(backend, StaffPrincipal(staff_id, actor['id'], ('owner',)), now)
    layout = {'width':390, 'height':844}
    contexts = [browser.new_context(viewport=layout, color_scheme='light', reduced_motion='reduce') for _ in members]
    editor, publisher = [context.new_page() for context in contexts]
    guest.emulate_media(color_scheme='light', reduced_motion='reduce')

    def open_editor(page):
        choose_control_section(page, 'public-pages')
        choose_control_field(page, 'Страница сайта', '/')
        choose_control_field(page, 'Язык страницы', 'ru')

    def publish(page, reason):
        page.get_by_label('Причина для журнала аудита', exact=True).fill(reason)
        page.get_by_role('button', name='Опубликовать', exact=True).click()
        expect(page.get_by_role('status').filter(has_text='Опубликовано')).to_be_visible()

    def published_revision():
        return guest.evaluate("fetch('/public-pages/document?page=%2F&lang=ru').then(r=>r.json()).then(document=>document.revision)")

    try:
        for page, member, role in zip((editor, publisher), members, ('content_editor', 'content_publisher')):
            admit_control(page, site, control, email=member['email'])
            mfa(page, backend, member)
            assert page.evaluate("fetch('/control/api/session').then(r=>r.json()).then(session=>session.roles)") == [role]

        guest.goto(site+'/?lang=ru')
        public_title=guest.locator('.product-hero h1')
        expect(public_title).to_be_visible()
        old_title=public_title.text_content()
        open_editor(editor)
        editor.locator('.publishing-editor').get_by_label('Заголовок', exact=True).first.fill(title)
        editor.locator('.publishing-editor').get_by_label('Введение', exact=True).fill(literal)
        editor.get_by_role('button', name='Сохранить черновик', exact=True).click()
        expect(editor.get_by_role('status').filter(has_text='Черновик сохранён')).to_be_visible()
        editor.get_by_role('button', name='Предпросмотр черновика', exact=True).click()
        preview_link=editor.get_by_role('link', name='Открыть предпросмотр главной в новой вкладке', exact=True)
        expect(editor.get_by_role('button', name='Опубликовать', exact=True)).to_have_count(0)
        path=preview_link.get_attribute('href')
        assert path.endswith('revision=1'), path
        assert guest.goto(control+path).status == 404
        assert guest.goto(site+path).status == 404
        guest.goto(site+'/?lang=ru')
        assert published_revision() == 0
        expect(public_title).to_have_text(old_title)
        denied=editor.evaluate('''async () => {
            const session=await fetch('/control/api/session').then(r=>r.json());
            const response=await fetch('/control/api/pages/publish',{method:'POST',
                headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf},
                body:JSON.stringify({page:'/',locale:'ru',expected_version:1,draft_revision:1,reason:'Synthetic forbidden publish'})});
            return response.status;
        }''')
        assert denied == 403

        with editor.context.expect_page() as opened:
            preview_link.click()
        preview=opened.value
        expect(preview.locator('.product-hero h1')).to_contain_text(title)
        expect(preview.locator('.hero-description')).to_have_text(literal)
        expect(preview.locator('.hero-actions a')).to_have_attribute('inert','')
        assert not preview.evaluate('Boolean(window.previewProbe)')
        assert preview.evaluate('window.opener === null')

        open_editor(publisher)
        publisher.get_by_role('button', name='Предпросмотр черновика', exact=True).click()
        publish(publisher, 'Publish synthetic homepage')
        assert published_revision() == 2
        guest.reload()
        expect(public_title).to_contain_text(title)
        expect(guest.locator('.hero-description')).to_have_text(literal)

        for width in (320,390):
            sizes={'width':width, 'height':844}
            preview.set_viewport_size(sizes)
            guest.set_viewport_size(sizes)
            private, live=landing_geometry(preview), landing_geometry(guest)
            assert private == live, (width, private, live)
            assert len(private['lineTops']) > 1 and not private['overflow'] and private['href'] == '/app', private
            preview.screenshot(path=OUT/f'landing-preview-{width}.png', animations='disabled')
            guest.screenshot(path=OUT/f'landing-published-{width}.png', animations='disabled')
            print(json.dumps({'landing_preview':width, 'geometry':private}, ensure_ascii=False), flush=True)
        assert not guest.evaluate('Boolean(window.previewProbe)')

        publisher.get_by_role('button', name='История версий', exact=True).click()
        baseline=publisher.locator('.publishing-history-row').filter(has_text='Редакция 0')
        baseline.get_by_role('button', name='Восстановить как черновик').click()
        baseline.get_by_label('Причина для журнала аудита').fill('Restore previous homepage')
        baseline.get_by_role('button', name='Сохранить восстановленный черновик').click()
        expect(publisher.get_by_role('status').filter(has_text='Версия восстановлена в черновик')).to_be_visible()
        publisher.get_by_role('button', name='Предпросмотр черновика', exact=True).click()
        publish(publisher, 'Publish the restored homepage')
        guest.reload()
        expect(public_title).to_have_text(old_title)
    finally:
        for context in contexts:
            context.close()
    print('LANDING_PREVIEW_PASS editor save and preview, publish 403, publisher publish and restore, guest isolation, layout parity 320/390', flush=True)


def check_guide_editor(staff, guest, site, control, backend, actor, now):
    editor = staff.locator('.publishing-editor')
    article = staff.locator('.publishing-preview-content')
    headings = {'telegram':'Telegram и Mini App', 'statement':'Импорт банковской выписки'}
    names = {key: title + ' · проверка' for key, title in headings.items()}

    def open_editor():
        choose_control_section(staff, 'public-pages')
        choose_control_field(staff, 'Страница сайта', '/docs')
        choose_control_field(staff, 'Язык страницы', 'ru')
        expect(editor.get_by_label('Заголовок', exact=True).first).to_have_value('Руководство по ULADIM')

    def topic(id):
        section = editor.locator(f'[data-guide-section="{id}"]')
        summary = section.locator(':scope > summary')
        if section.get_attribute('open') is None:
            summary.click()
        steps = section.locator(':scope > details')
        if steps.get_attribute('open') is None:
            steps.locator(':scope > summary').click()
        return section, steps.get_by_label('Текст', exact=True).first

    def change(revision):
        for id, title in names.items():
            section, step = topic(id)
            section.get_by_label('Заголовок', exact=True).fill(title)
            step.fill(f'{id} · {revision} · <strong>синтетический текст</strong>')
        editor.get_by_role('button', name='Сохранить черновик', exact=True).click()
        expect(staff.get_by_role('status').filter(has_text='Черновик сохранён')).to_be_visible()

    def observe_guest(revision):
        url = site + '/docs?lang=ru#statement'
        if guest.url == url:
            guest.reload()
        else:
            guest.goto(url)
        for id, title in (names if revision else headings).items():
            section = guest.locator('#' + id)
            expect(section.get_by_role('heading', level=2).first).to_have_text(title)
            if revision:
                expect(section).to_contain_text(f'{id} · {revision} · <strong>синтетический текст</strong>')
            else:
                expect(section).not_to_contain_text('синтетический текст')
        expect(guest.locator('.public-guide strong').filter(has_text='синтетический текст')).to_have_count(0)
        assert guest.evaluate('document.documentElement.scrollWidth <= innerWidth')

    def preview_and_publish(revision):
        editor.get_by_role('button', name='Предпросмотр черновика', exact=True).click()
        for id, title in names.items():
            section = article.locator(f'[data-guide-section="{id}"]')
            expect(section.get_by_role('heading', name=title, exact=True)).to_be_visible()
            expect(section).to_contain_text(f'{id} · {revision} · <strong>синтетический текст</strong>')
        expect(article.locator('strong').filter(has_text='синтетический текст')).to_have_count(0)
        if revision == 'первая':
            article.locator('[data-guide-section="telegram"]').screenshot(path=OUT/'guide-private-preview.png')
        staff.get_by_label('Причина для журнала аудита', exact=True).fill('Публикация проверки руководства')
        with staff.expect_response('**/control/api/pages/publish') as published:
            staff.get_by_role('button', name='Опубликовать', exact=True).click()
        assert published.value.status == 200
        expect(staff.get_by_role('status').filter(has_text='Опубликовано')).to_be_visible()
        return published.value.json()['published']['revision']

    open_editor()
    groups = editor.locator('[data-guide-section]')
    expect(groups).to_have_count(15)
    for group in groups.all():
        summary = group.locator(':scope > summary')
        assert summary.inner_text().strip()
        summary.click()
        expect(group.get_by_label('Заголовок', exact=True).first).to_be_editable()
        summary.click()
    staff.set_viewport_size({'width':390,'height':844})
    assert staff.evaluate('document.documentElement.scrollWidth <= innerWidth')
    staff.screenshot(path=OUT/'guide-editable-390.png', full_page=True)
    staff.set_viewport_size({'width':1100,'height':900})
    change('первая')
    staff.get_by_role('button', name='Выйти', exact=True).click()
    expect(staff.get_by_role('heading', name='ULADIM Control', exact=True)).to_be_visible()
    now[0] += 61
    mfa(staff, backend, actor)
    open_editor()
    for id in names:
        _, step = topic(id)
        expect(step).to_have_value(f'{id} · первая · <strong>синтетический текст</strong>')
    observe_guest(None)
    first = preview_and_publish('первая')
    observe_guest('первая')

    change('вторая')
    observe_guest('первая')
    preview_and_publish('вторая')
    observe_guest('вторая')
    editor.get_by_role('button', name='История версий', exact=True).click()
    row = staff.locator('.publishing-history-row').filter(has=staff.get_by_role('heading', name=f'Редакция {first} · Опубликовано', exact=True))
    row.get_by_role('button', name='Восстановить как черновик').click()
    row.get_by_label('Причина для журнала аудита').fill('Вернуть первую проверенную редакцию')
    row.get_by_role('button', name='Сохранить восстановленный черновик').click()
    expect(staff.get_by_role('status').filter(has_text='Версия восстановлена в черновик')).to_be_visible()
    observe_guest('вторая')
    preview_and_publish('первая')
    observe_guest('первая')
    guest.screenshot(path=OUT/'guide-restored-statement-390.png')
    guest.goto(site + '/docs?lang=en#telegram')
    expect(guest.locator('#telegram h2')).to_have_text('Telegram and Mini App')

    with backend.connect() as db:
        staff_id = db.execute('SELECT id FROM staff WHERE user_id=?',(actor['id'],)).fetchone()['id']
    with backend.transaction() as db:
        db.execute('INSERT INTO staff_permission_restrictions VALUES(?,?)',(staff_id,'pages.edit'))
    try:
        staff.goto(control + '/')
        expect(staff.get_by_role('heading', name='Обзор сервиса')).to_be_visible()
        expect(staff.locator('select option[value="public-pages"]')).to_have_count(0)
        statuses = staff.evaluate('''async () => {
          const session = await (await fetch('/control/api/session')).json();
          const get = await fetch('/control/api/pages/page?page=%2Fdocs&lang=ru');
          const post = action => fetch('/control/api/pages/'+action,{method:'POST',
            headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf},body:'{}'});
          return [get.status, (await post('save')).status, (await post('publish')).status];
        }''')
        assert statuses == [403,403,403], statuses
    finally:
        with backend.transaction() as db:
            db.execute('DELETE FROM staff_permission_restrictions WHERE staff_id=? AND permission=?',(staff_id,'pages.edit'))
        staff.goto(control + '/')
    expect(staff.get_by_role('heading',name='Обзор сервиса')).to_be_visible()
    print('GUIDE_EDITOR_PASS 15 groups, real Control MFA re-entry, separate draft/preview/publish and history, isolated locale, effective role 403', flush=True)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    if os.environ.get('ULADIM_REQUIRE_APK_TOOLS') == '1' and not all(android_tools()):
        raise RuntimeError('Required Android verification tools are unavailable')
    checks, errors = [], []
    with control_fixture(configure=configure_android) as (_, site, control, backend, actor, _, launch), sync_playwright() as playwright:
        # Keep each independent scenario under its own fixture rate window.
        now = [int(backend.clock())]
        backend.clock = lambda: now[0]
        browser = playwright.chromium.launch(**launch)
        staff = browser.new_context(viewport={'width': 1100, 'height': 900}, service_workers='block').new_page()
        guest = browser.new_context(viewport={'width': 390, 'height': 844}, service_workers='block').new_page()
        for page in (staff, guest):
            page.on('pageerror', lambda err: errors.append(str(err)))
        admit_control(staff, site, control)
        mfa(staff, backend, actor)
        check_landing_preview(browser, staff, guest, site, control, backend, actor, now)
        checks.append('real preview and published landing layout match for editor and publisher, including rollback')
        now[0] += 61
        check_guide_editor(staff, guest, site, control, backend, actor, now)
        checks.append('all guide chapters editable, private draft survives new session, publish and restore, permission boundary')
        now[0] += 61
        check_frozen_source(browser, site)
        checks.append('real public revision zero restores the frozen copy after live UI translations change')
        choose_control_section(staff, 'public-pages')
        choose_control_field(staff, 'Страница сайта', '/status')
        choose_control_field(staff, 'Язык страницы', 'en')
        editor = staff.locator('.publishing-editor')
        editor.get_by_label('Заголовок', exact=True).first.fill(TITLE)
        guidance = editor.locator('details').filter(has_text='Рекомендации').first
        guidance.locator('summary').click()
        guidance.get_by_role('button', name='Добавить блок', exact=True).click()
        new_text = guidance.locator('fieldset').last
        new_text.get_by_label('Заголовок', exact=True).fill('Operations')
        new_text.get_by_label('Текст', exact=True).fill(EDITORIAL)
        new_text.get_by_role('button', name='Выше', exact=True).click()
        expect(guidance.locator('fieldset').first.get_by_label('Текст', exact=True)).to_have_value(EDITORIAL)
        choose_control_field(staff, 'Тип блока', 'image')
        guidance.get_by_role('button', name='Добавить блок', exact=True).click()
        image = guidance.locator('fieldset').last
        image.get_by_label('Описание изображения', exact=True).fill('Status illustration')
        png = io.BytesIO()
        Image.new('RGB', (16, 16), '#215341').save(png, format='PNG')
        image.locator('input[type=file]').set_input_files({'name': 'status.png', 'mimeType': 'image/png', 'buffer': png.getvalue()})
        image.get_by_role('button', name='Загрузить изображение', exact=True).click()
        expect(image.get_by_alt_text('Status illustration')).to_be_visible()
        private_path = image.get_by_alt_text('Status illustration').get_attribute('src')
        public_path = private_path.replace('/control/api/pages/media/', '/public-pages/media/')
        assert guest.goto(site + public_path).status == 404
        editor.get_by_role('button', name='Сохранить черновик', exact=True).click()
        expect(staff.get_by_role('status').filter(has_text='Черновик сохранён')).to_be_visible()
        guest.goto(site + '/status?lang=en')
        expect(guest.get_by_role('heading', name=TITLE)).to_have_count(0)
        editor.get_by_role('button', name='Предпросмотр черновика').click()
        expect(staff.locator('.publishing-preview-content')).to_contain_text(EDITORIAL)
        expect(staff.locator('.publishing-preview-content script')).to_have_count(0)
        staff.get_by_label('Причина для журнала аудита', exact=True).fill('Synthetic browser acceptance')
        staff.get_by_role('button', name='Опубликовать', exact=True).click()
        expect(staff.get_by_role('status').filter(has_text='Опубликовано')).to_be_visible()
        now[0] += 61
        guest.goto(site + '/status?lang=en')
        expect(guest.get_by_role('heading', name=TITLE)).to_be_visible()
        expect(guest.get_by_text(EDITORIAL, exact=True)).to_be_visible()
        expect(guest.get_by_alt_text('Status illustration')).to_be_visible()
        assert guest.evaluate("!window.testInjection && document.querySelector('main script') === null")
        guest.goto(site + '/status?lang=ru')
        expect(guest.get_by_role('heading', name='Состояние сервиса')).to_be_visible()
        checks.append('real scoped draft media preview publish and safe public DOM')

        staff.get_by_role('button', name='История версий', exact=True).click()
        baseline = staff.locator('.publishing-history-row').filter(has_text='Редакция 0')
        baseline.get_by_role('button', name='Восстановить как черновик').click()
        baseline.get_by_label('Причина для журнала аудита').fill('Restore shipped status copy')
        baseline.get_by_role('button', name='Сохранить восстановленный черновик').click()
        expect(staff.get_by_role('status').filter(has_text='Версия восстановлена в черновик')).to_be_visible()
        guest.goto(site + '/status?lang=en')
        expect(guest.get_by_role('heading', name=TITLE)).to_be_visible()
        for width in (320, 390, 820):
            staff.set_viewport_size({'width': width, 'height': 900})
            assert staff.evaluate('document.documentElement.scrollWidth <= innerWidth')
        staff.screenshot(path=str(OUT / 'pages-editor.png'), full_page=True)
        checks.append('restore stages independently of publication; editor fits narrow widths')
        now[0] += 61
        check_reconcile_and_urls(staff)
        checks.append('stale drafts preserve local edits and merge reviewed remote values; saved URL previews are inert')
        check_pending_save(staff)
        checks.append('returning to a scope during a pending save cannot lose newer edits')
        check_discarded_upload(staff)
        checks.append('a detached media response cannot resurrect discarded edits')

        # Hold only the unauthenticated publication GET to exercise a customer's
        # in-progress application while an editorial response is delayed.
        held = []
        guest.route('**/public-pages/document?*', lambda route: held.append(route))
        guest.goto(site + '/early-access?lang=ru', wait_until='domcontentloaded')
        email = guest.get_by_label('Электронная почта', exact=True)
        email.fill('guest@example.test')
        assert held
        held.pop().fulfill(json={'page': '/early-access', 'locale': 'ru', 'revision': 2,
                                 'content': {'fields': {'closed.title': 'Обновлённое введение'}, 'regions': {}}})
        expect(guest.get_by_role('heading', name='Обновлённое введение')).to_be_visible()
        expect(email).to_have_value('guest@example.test')
        checks.append('late editorial update preserves typed early-access form')
        guest.set_viewport_size({'width': 1100, 'height': 900})
        guest.goto(site + '/account?lang=ru', wait_until='domcontentloaded')
        email = guest.get_by_label('Электронная почта', exact=True)
        email.fill('guest@example.test')
        assert held
        held.pop().fulfill(json={'page': '/account', 'locale': 'ru', 'revision': 2,
                                 'content': {'fields': {'title': 'Новая история входа'}, 'regions': {}}})
        expect(guest.get_by_text('Новая история входа', exact=True)).to_be_visible()
        expect(email).to_have_value('guest@example.test')
        guest.locator('.focus-login-language select').select_option('en')
        expect(guest.locator('input[name=email]')).to_have_value('guest@example.test')
        expect(guest).to_have_title('ULADIM')
        expect(guest.locator('html')).to_have_attribute('lang', 'en')
        assert held
        held.pop().fulfill(json={'page': '/account', 'locale': 'en', 'revision': 3,
                                 'content': {'fields': {'title': 'A different sign-in story'}, 'regions': {}}})
        expect(guest.get_by_text('A different sign-in story', exact=True)).to_be_visible()
        expect(guest.locator('input[name=email]')).to_have_value('guest@example.test')
        checks.append('late and switched-locale account copy preserves typed sign-in form')
        now[0] += 61
        if all(android_tools()):
            check_android(staff, guest, site)
            checks.append('real binary APK upload, wrong package, cancellation, verification and explicit publication')
        else:
            checks.append('Android browser journey requires Android verification tools')
        check_control_language(staff)
        checks.append('German Control displays translated route names, editor fields and block controls')
        assert not errors, errors
        browser.close()
    output = {'checks': checks, 'scope': 'Real isolated WSGI and Control MFA; synthetic held editorial response'}
    (OUT / 'checks.json').write_text(json.dumps(output, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(output, ensure_ascii=False))


if __name__ == '__main__':
    main()
