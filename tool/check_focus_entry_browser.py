"""Exercise the public-to-Today Web flow against disposable server records."""
import argparse
from datetime import datetime, timezone
import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from tool.check_web_platform import PASSWORD, fixture


def watch_frame(page, event, selector, anchor):
    """Measure a paint-eligible, hittable frame and transient geometry in the same clock."""
    page.evaluate("""({event, selector, anchor}) => {
      window.focusFrame = null;
      document.addEventListener(event, () => {
        const start = performance.now(), positions = [];
        let visible = null, frames = 0;
        function sample(now) {
          const target = document.querySelector(selector);
          if (target) {
            const rect = target.getBoundingClientRect();
            const hit = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
            if (visible === null && target.contains(hit) && Number(getComputedStyle(target).opacity) >= .9)
              visible = now - start;
          }
          const reference = document.querySelector(anchor);
          if (reference) positions.push(reference.getBoundingClientRect().top);
          if (++frames < 18) requestAnimationFrame(sample);
          else window.focusFrame = {
            response_ms: visible, drift_px: positions.length ? Math.max(...positions) - Math.min(...positions) : null,
            frames, elapsed_ms: now - start
          };
        }
        requestAnimationFrame(sample);
      }, { capture: true, once: true });
    }""", dict(event=event, selector=selector, anchor=anchor))


def recorded_frame(page):
    frame = page.evaluate("""() => new Promise((resolve, reject) => {
      const deadline = performance.now() + 3000;
      function check() {
        if (window.focusFrame) resolve(window.focusFrame);
        else if (performance.now() > deadline) reject(new Error('No sampled frames for the action'));
        else requestAnimationFrame(check);
      }
      check();
    })""")
    assert frame['response_ms'] is not None, frame
    return frame


def hittable(locator):
    locator.scroll_into_view_if_needed()
    return locator.evaluate("""el => {
      const box = el.getBoundingClientRect();
      const hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
      return el.contains(hit);
    }""")


def bounds(page, selector):
    return page.locator(selector).first.bounding_box()


def editorial_fallback(browser, origin):
    for language in ('ru', 'en'):
        with browser.new_context(locale=language) as context:
            page = context.new_page()
            for width, height in ((320, 844), (390, 844), (820, 1180)):
                page.set_viewport_size(dict(width=width, height=height))
                page.goto(origin + '/?lang=' + language)
                links = page.locator('a[href="/faq"]:visible')
                expect(links).to_have_count(1)
                expect(page.locator('.welcome-resources a[href="/faq"]')).to_be_visible()
            def without_faq(route):
                query = parse_qs(urlsplit(route.request.url).query)
                if query.get('page') != ['/']:
                    return route.continue_()
                route.fulfill(json={'page': '/', 'locale': language, 'revision': 1, 'content': {
                    'fields': {}, 'regions': {'resources': [
                        {'kind': 'source', 'id': 'docs', 'fields': {'label': 'Documentation', 'href': '/docs'}}
                    ]}
                }})
            page.route('**/public-pages/document?*', without_faq)
            page.reload()
            expect(page.locator('.welcome-resources').get_by_role('link', name='Documentation', exact=True)).to_be_visible()
            expect(page.locator('.welcome-resources a')).to_have_count(1)
            expect(page.locator('a[href="/faq"]:visible')).to_have_count(1)
            expect(page.locator('body > footer a[href="/faq"]')).to_be_visible()
            page.goto(origin + '/privacy')
            expect(page.locator('body > footer a[href="/faq"]')).to_be_visible()
    print('G04_PASS viewport 320/390/820, RU/EN, late editorial removal and other-page footer', flush=True)


def workflow(browser, case, output, baseline, repeat):
    width, height, theme, motion = case
    name = f'{width}x{height}-{theme}-{motion}'
    record = repeat == 0 and (width, theme, motion) in ((390, 'light', 'no-preference'),
                                                         (1440, 'dark', 'no-preference'))
    with fixture(https=True) as (origin, backend, actor, workspace), browser.new_context(
        viewport={'width': width, 'height': height}, timezone_id='Europe/Moscow',
        locale='ru-RU', color_scheme=theme, reduced_motion=motion, service_workers='block', ignore_https_errors=True,
        **({'record_video_dir': output / 'video'} if record else {}),
    ) as context:
        context.add_init_script(f"""try {{
          if (!localStorage.getItem('uladim-interface'))
            localStorage.setItem('uladim-interface', {json.dumps(json.dumps({'lang': 'ru', 'theme': theme, 'palette': 'forest'}))});
        }} catch {{}}""")
        # Routing disables the HTTP cache consistently, including across Back/Forward.
        context.route('**/*', lambda route: route.continue_() if
                      route.request.url.startswith(origin + '/') else route.abort())
        page = context.new_page()
        video = page.video
        page.clock.set_fixed_time(datetime(2026, 11, 10, 7, tzinfo=timezone.utc))
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(origin + '/')
        expect(page.locator('.product-hero')).to_be_visible()
        faq_count = page.locator('a[href="/faq"]:visible').count()
        if not baseline:
            assert faq_count == 1, faq_count
        menu = page.locator('.public-menu-toggle')
        if menu.is_visible():
            menu.focus()
            menu.press('Enter')
            expect(menu).to_have_attribute('aria-expanded', 'true')
            page.keyboard.press('Escape')
            expect(menu).to_have_attribute('aria-expanded', 'false')
            expect(menu).to_be_focused()
            menu.press('Enter')
        page.get_by_role('link', name='Войти', exact=True).filter(visible=True).click()
        expect(page).to_have_url(origin + '/account')
        page.locator('input[name=email]').fill('web@example.test')
        password = page.locator('input[name=password]')
        password.fill('synthetic-incorrect-password')
        login_form = page.locator('.auth-form-panel form')
        login_form.get_by_role('button', name='Войти', exact=True).click()
        expect(login_form.locator('.error')).to_be_visible()
        expect(password).to_have_value('')
        password.fill(PASSWORD)
        login_form.get_by_role('button', name='Войти', exact=True).click()
        expect(page.locator('main h1')).to_have_text('Сегодня')
        assert page.evaluate("getComputedStyle(document.body).colorScheme") == theme
        ready_ms = page.evaluate('performance.now()')

        task_section = page.locator('.today-tasks')
        open_editor = task_section.get_by_role('button', name='Добавить задачу', exact=True)
        quick = task_section.get_by_role('button', name='Быстро добавить', exact=True)
        field = task_section.get_by_role('textbox', name='Что нужно сделать?', exact=True)
        expect(open_editor).to_have_count(1)
        expect(quick).to_have_count(1)
        expect(page.locator('main.today-page')).to_be_visible()
        note = page.locator('.today-notes').get_by_role('button', name='Планы на выходные', exact=True)
        finance = bounds(page, '.today-finance-brief')
        schedule = bounds(page, '.today-schedule')
        notes = bounds(page, '.today-notes')
        tasks = bounds(page, '.today-tasks')
        assert all((finance, schedule, notes, tasks))
        if width >= 760:
            assert abs(schedule['y'] - tasks['y']) < 2 and schedule['x'] >= tasks['x'] + tasks['width']
            assert schedule['y'] < finance['y'] < notes['y'] and abs(finance['x'] - notes['x']) < 2
        else:
            assert tasks['y'] < finance['y'] < schedule['y'] < notes['y'], (tasks, finance, schedule, notes)
        assert page.evaluate('document.documentElement.scrollWidth') == width
        nav_notes = page.locator('.reference-sidebar button[data-tab="notes"]:visible').first
        assert hittable(nav_notes)
        if width < 760:
            nav = bounds(page, '.reference-sidebar')
            assert abs(nav['y'] + nav['height'] - height) < 2
        if record:
            page.screenshot(path=output / f'{name}-today.png', animations='disabled')

        note.evaluate("el => el.scrollIntoView({block:'center',behavior:'instant'})")
        assert hittable(note), note.bounding_box()
        if not baseline:
            expect(page.get_by_role('region', name='Недавние заметки', exact=True)).to_be_visible()
            icon = note.locator('svg').bounding_box()
            text = note.locator('.today-note-text').bounding_box()
            assert icon['x'] < text['x'] and icon['y'] < text['y'] + text['height'] and text['y'] < icon['y'] + icon['height']
        if record:
            page.screenshot(path=output / f'{name}-notes.png', animations='disabled')
        note.focus()
        note.press('Enter')
        expect(page.locator('dialog.note-editor textarea')).to_have_value(re.compile('Планы на выходные'))
        page.keyboard.press('Escape')
        expect(page.locator('dialog.note-editor')).to_have_count(0)
        if not baseline:
            expect(note).to_be_focused()
        note_focus = note.evaluate('el => document.activeElement === el')

        def titles():
            return [row['data']['title'] for row in backend.pull(actor, workspace, 0)['records']
                    if row['kind'] == 'task' and not row['deleted']]

        initial = titles()
        writes = []
        def lose_first_quick_write(route):
            if route.request.method != 'POST':
                return route.continue_()
            operations = route.request.post_data_json['operations']
            writes.append(operations[0]['id'])
            if operations[0]['data'].get('title') == 'Синтетическая быстрая задача' and writes.count(writes[-1]) == 1:
                return route.abort()
            route.continue_()
        page.route('**/account/api/sync*', lose_first_quick_write)

        field.press('Enter')
        field.fill('   ')
        field.press('Enter')
        expect(task_section.locator('.quick-capture-status')).to_be_visible()
        assert writes == [] and titles() == initial
        field.fill('')
        open_editor.focus()
        watch_frame(page, 'keydown', 'dialog.task-editor', 'dialog.task-editor')
        open_editor.press('Enter')
        dialog = page.locator('dialog.task-editor')
        expect(dialog).to_be_visible()
        expect(dialog.locator('h2')).to_be_focused()
        animation = dialog.evaluate('el => getComputedStyle(el).animationName')
        if motion == 'reduce':
            assert animation == 'none', animation
        editor_frame = recorded_frame(page)
        page.keyboard.press('Escape')
        expect(dialog).to_have_count(0)
        if not baseline:
            expect(open_editor).to_be_focused()
            assert editor_frame['drift_px'] <= .25
        editor_focus = open_editor.evaluate('el => document.activeElement === el')
        open_editor.press('Enter')
        editor_field = dialog.locator('input[name=name]')
        editor_field.fill('Синтетическая задача из редактора')
        page.keyboard.press('Escape')
        keep = dialog.get_by_role('button', name='Продолжить редактирование', exact=True)
        expect(keep).to_be_focused()
        keep.press('Enter')
        expect(editor_field).to_have_value('Синтетическая задача из редактора')
        save = dialog.get_by_role('button', name='Сохранить', exact=True)
        expect(save).to_be_enabled()
        save.press('Enter')
        expect(dialog).to_have_count(0)
        expect(task_section.get_by_text('Синтетическая задача из редактора', exact=True)).to_be_visible()
        assert titles().count('Синтетическая задача из редактора') == 1 and len(writes) == 1
        if not baseline:
            expect(open_editor).to_be_focused()

        field.fill('Синтетическая быстрая задача')
        watch_frame(page, 'keydown', '.quick-capture-status', '.today-task-title')
        field.press('Enter')
        retry = task_section.get_by_role('button', name='Повторить', exact=True)
        expect(retry).to_be_enabled()
        expect(task_section.locator('.quick-capture-status')).to_be_visible()
        error_frame = recorded_frame(page)
        assert len(writes) == 2 and 'Синтетическая быстрая задача' not in titles()
        field.press('Enter')
        expect(task_section.get_by_text('Синтетическая быстрая задача', exact=True)).to_be_visible()
        assert titles().count('Синтетическая быстрая задача') == 1 and writes[-1] == writes[-2] and len(writes) == 3
        if not baseline:
            expect(field).to_be_focused()
            expect(page.locator('#alerts .toast')).not_to_have_count(0)

        nav_tasks = task_section.get_by_role('button', name='Все задачи', exact=True)
        nav_tasks.scroll_into_view_if_needed()
        nav_tasks.focus()
        watch_frame(page, 'keydown', 'main h1', 'main h1')
        nav_tasks.press('Enter')
        expect(page.locator('main h1')).to_have_text('Задачи')
        expect(page.locator('main h1')).to_be_focused()
        navigation_frame = recorded_frame(page)
        page.go_back(wait_until='commit')
        try:
            expect(page.locator('main h1')).to_have_text('Сегодня', timeout=1400)
            back_forward = True
        except AssertionError:
            if not baseline:
                raise
            back_forward = False
            page.goto(origin + '/app?view=today')
            expect(page.locator('main h1')).to_have_text('Сегодня')
        if back_forward:
            page.go_forward(wait_until='commit')
            expect(page.locator('main h1')).to_have_text('Задачи')
            page.go_back(wait_until='commit')
            expect(page.locator('main h1')).to_have_text('Сегодня')
            expect(page.locator('main h1')).to_be_focused()
        expect(task_section.get_by_text('Синтетическая быстрая задача', exact=True)).to_be_visible()
        assert errors == [], errors
        page.close()
    if video:
        video.save_as(output / 'video' / (name + '.webm'))
        video.delete()
    return {'size': name, 'repeat': repeat + 1, 'faq_links': faq_count, 'initial_today_ready_ms': ready_ms,
            'layout': {'notes': notes, 'finance': finance, 'schedule': schedule, 'tasks': tasks},
            'editor_open': editor_frame, 'quick_error': error_frame, 'navigation': navigation_frame,
            'editor_esc_focus': editor_focus, 'note_esc_focus': note_focus, 'back_forward': back_forward,
            'writes': {'blank': 0, 'editor': 1, 'quick': 1},
            'motion': animation}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', choices=('chromium', 'webkit'), required=True)
    parser.add_argument('--baseline', action='store_true')
    parser.add_argument('--repeats', type=int, default=1)
    parser.add_argument('--width', type=int)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    cases = [(width, height, theme, 'no-preference')
             for width, height in ((320, 844), (390, 844), (820, 1180), (1440, 1000))
             for theme in ('light', 'dark')]
    cases.extend((width, 844, theme, 'reduce') for width, theme in ((320, 'dark'), (390, 'light')))
    with sync_playwright() as playwright:
        executable = os.environ.get('ULADIM_' + args.engine.upper())
        options = {'executable_path': executable} if executable else {}
        browser = getattr(playwright, args.engine).launch(**options)
        results = []
        for repeat in range(args.repeats):
            for case in cases:
                if args.width and args.width != case[0]:
                    continue
                print(f'RUN {args.engine} {case} repeat {repeat+1}', flush=True)
                results.append(workflow(browser, case, output, args.baseline, repeat))
                (output/'metrics.json').write_text(json.dumps({
                    'engine': args.engine, 'browser': browser.version, 'cache': 'HTTP and SW disabled',
                    'date': '2026-11-10T07:00:00Z', 'runs': results
                }, ensure_ascii=False, indent=2)+'\n')
        if not args.baseline:
            with fixture() as (origin, *_):
                editorial_fallback(browser, origin)
        print(f'FOCUS_ENTRY_PASS {args.engine} {browser.version} cases={len(results)}', flush=True)
        browser.close()


if __name__ == '__main__':
    main()
