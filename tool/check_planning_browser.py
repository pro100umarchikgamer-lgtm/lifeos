"""Task and calendar acceptance through the real Web app and an isolated database."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re

from playwright.sync_api import expect, sync_playwright

from tool.check_web_platform import fixture, login
from tool.web_browser_navigation import choose_field, open_settings, open_tab, open_task_filters


FIXED_TIME = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
TIMED = 'Синтетическая серия · 00:15'
EDITED = 'Синтетическая серия · уточнено'
ALL_DAY = 'Синтетическая серия · весь день'
TASK = 'Синтетическая задача · повтор'
TASK_EDITED = 'Синтетическая задача · уточнено'
SYNC = '**/account/api/sync*'


def screenshot(page, output, name):
    if output:
        page.screenshot(path=output / f'{name}.png', animations='disabled')


def check_focus(control, failures, description):
    try:
        expect(control).to_be_focused(timeout=1000)
    except AssertionError:
        failures.append(description)
        print('FOCUS_FAIL', description, flush=True)


def keyboard_click(control):
    control.focus()
    control.press('Enter')


def in_bounds(page, selector):
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), selector
    assert page.locator(selector).evaluate('element => element.scrollWidth <= element.clientWidth + 1'), selector


def hittable(control):
    control.scroll_into_view_if_needed()
    assert control.evaluate('''element => {
        const r = element.getBoundingClientRect();
        return element.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
    }'''), 'Control is covered at its centre'


def calendar_touch(page, output):
    open_tab(page, 'Календарь')
    cell = page.get_by_role('button', name='6 декабря', exact=True)
    geometry = cell.evaluate('''element => {
        const r = element.getBoundingClientRect();
        const x = r.x + r.width / 2, y = r.y + r.height / 2;
        const hit = document.elementFromPoint(x, y);
        const nav = document.querySelector('.reference-sidebar').getBoundingClientRect();
        return {x, y, navTop: nav.top, scrollY,
            hitsDate: element.contains(hit), target: hit?.closest('button')?.innerText};
    }''')
    assert geometry['scrollY'] == 0, 'Use the unscrolled month view'
    width = page.viewport_size['width']
    screenshot(page, output, f'calendar-touch-{width}-before')
    # Tap the reported point without locator scrolling or retrying failed hit tests.
    page.touchscreen.tap(geometry['x'], geometry['y'])
    main = page.locator('main')
    view = main.get_attribute('data-view')
    print('CALENDAR_TOUCH', width, json.dumps({**geometry, 'viewAfterTap': view},
                                            ensure_ascii=False), flush=True)
    screenshot(page, output, f'calendar-touch-{width}-after')
    assert geometry['hitsDate'], 'Tap at the date centre was intercepted'
    expect(page.locator('.nav button[data-tab=calendar]')).to_have_attribute('aria-current', 'page')
    expect(main.get_by_role('heading', name='Профиль', exact=True)).to_have_count(0)
    expect(cell).to_have_attribute('aria-pressed', 'true')
    expect(main.locator('.calendar-agenda-date')).to_have_accessible_name('воскресенье, 6 декабря')


def calendar_touch_sizes(browser, output, https):
    with fixture(https=https) as (origin, *_):
        context, page, errors = configure_context(browser, origin, 'Asia/Tashkent', 320, 820, touch=True)
        with context:
            calendar_touch(page, output)
            for width, height in ((360, 820), (390, 844)):
                page.set_viewport_size({'width': width, 'height': height})
                page.goto(origin + '/app')
                expect(page.get_by_role('heading', name='Сегодня', exact=True)).to_be_visible()
                calendar_touch(page, output)
            assert not errors, errors


def calendar_layout(page, output, failures):
    open_tab(page, 'Календарь')
    agenda = page.locator('.calendar-agenda')
    layout = page.locator('.calendar-layout')
    new_event = page.get_by_role('button', name='Новое событие', exact=True)
    month = page.get_by_role('button', name='Месяц', exact=True)
    today = page.locator('.calendar-today')
    expect(layout).to_have_attribute('data-mode', 'month')
    for label, mode, count, expected_date in (
        ('Месяц', 'month', 31, 'воскресенье, 1 ноября'),
        ('Неделя', 'week', 7, 'суббота, 28 ноября'),
        ('День', 'day', 0, 'пятница, 4 декабря'),
    ):
        control = page.get_by_role('button', name=label, exact=True)
        keyboard_click(control)
        expect(layout).to_have_attribute('data-mode', mode)
        expect(control).to_be_focused()
        expect(page.locator('.calendar-date')).to_have_count(count)
        in_bounds(page, '.calendar-layout')
        assert layout.locator('.calendar-toolbar').evaluate('''toolbar => {
            const boxes = Array.from(toolbar.querySelectorAll('button, h2'), item => item.getBoundingClientRect());
            return boxes.every((a, i) => boxes.slice(i + 1).every(b =>
                Math.min(a.right,b.right) - Math.max(a.left,b.left) <= 1 ||
                Math.min(a.bottom,b.bottom) - Math.max(a.top,b.top) <= 1));
        }'''), 'Calendar toolbar overlaps'
        previous = page.locator('.calendar-previous')
        keyboard_click(previous)
        expect(previous).to_be_focused()
        date_heading = agenda.locator('.calendar-agenda-date')
        if mode == 'month':
            # Month navigation selects the first date of the target month.
            expect(page.locator('.calendar-period h2')).to_contain_text('ноябрь', ignore_case=True)
        expect(date_heading).to_have_accessible_name(expected_date)
        next_control = page.locator('.calendar-next')
        keyboard_click(next_control)
        expect(next_control).to_be_focused()
        keyboard_click(today)
        expect(today).to_be_focused()
        expect(date_heading).to_have_accessible_name('суббота, 5 декабря')
        screenshot(page, output, f'calendar-{mode}-{page.viewport_size["width"]}')
    keyboard_click(month)
    cell = page.locator('.calendar-date').get_by_text('6', exact=True).locator('..')
    hittable(cell)
    keyboard_click(cell)
    expect(cell).to_be_focused()
    expect(agenda.locator('.calendar-agenda-date')).to_have_accessible_name('воскресенье, 6 декабря')
    editor = page.locator('dialog.event-editor')
    for opener in (new_event, agenda.get_by_role('button', name='Добавить событие', exact=True)):
        hittable(opener)
        keyboard_click(opener)
        expect(editor.get_by_role('heading')).to_be_focused()
        expect(editor.locator('[name=localStart]')).to_have_value(re.compile('^2026-12-06T'))
        expect(editor.locator('[name=timezone]')).to_be_hidden()
        expect(editor.locator('[name=repeat]')).to_be_hidden()
        in_bounds(page, 'dialog.event-editor')
        save = editor.get_by_role('button', name='Сохранить', exact=True)
        cancel = editor.get_by_role('button', name='Отмена', exact=True)
        hittable(save)
        hittable(cancel)
        editor.locator('h2').press('Escape')
        expect(editor).to_have_count(0)
        check_focus(opener, failures, f'calendar cancel {page.viewport_size["width"]} {opener.inner_text()}')
    if page.viewport_size['width'] == 390:
        screenshot(page, output, 'calendar-focus-return-390')
    print('CALENDAR_LAYOUT_PASS', page.viewport_size, flush=True)


def create_series(page, title, all_day=False):
    editor = page.locator('dialog.event-editor')
    opener = page.get_by_role('button', name='Новое событие', exact=True)
    keyboard_click(opener)
    editor.get_by_label('Название', exact=True).fill(title)
    editor.locator('[name=localStart]').fill('2026-12-06T00:15')
    if all_day:
        editor.locator('[name=allDay]').check()
    keyboard_click(editor.locator('.event-options > summary'))
    expect(editor.locator('[name=timezone]')).to_have_value('Asia/Tashkent')
    expect(editor.locator('[name=interval]')).to_be_hidden()
    expect(editor.locator('[name=until]')).to_be_hidden()
    choose_field(editor.locator('select[name=repeat]'), 'weekly')
    editor.locator('[name=until]').fill('2026-12-13')
    expect(editor.locator('[name=interval]')).to_have_value('1')
    save = editor.get_by_role('button', name='Сохранить', exact=True)
    hittable(save)
    keyboard_click(save)
    expect(editor).to_have_count(0)
    return opener


def day(page, value):
    page.locator('[name=calendar-day]').fill(value)
    expect(page.locator('[name=calendar-day]')).to_have_value(value)
    return page.locator('.calendar-agenda')


def save_calendar(page, failures):
    open_tab(page, 'Календарь')
    for title, all_day in ((TIMED, False), (ALL_DAY, True)):
        opener = create_series(page, title, all_day)
        check_focus(opener, failures, f'calendar after creating {title}')
    agenda = day(page, '2026-12-06')
    edit = agenda.get_by_role('button', name=re.compile(re.escape(TIMED)))
    keyboard_click(edit)
    editor = page.locator('dialog.event-editor')
    expect(editor.locator('[name=timezone]')).to_be_hidden()
    editor.get_by_label('Название', exact=True).fill(EDITED)
    keyboard_click(editor.get_by_role('button', name='Сохранить', exact=True))
    expect(editor).to_have_count(0)
    check_focus(agenda.get_by_role('button', name=re.compile(re.escape(EDITED))), failures,
                'calendar edited occurrence returns focus to its action')


def assert_series(page, zone, output):
    open_tab(page, 'Календарь')
    keyboard_click(page.get_by_role('button', name='День', exact=True))
    expected = ('06', '13') if zone == 'Asia/Tashkent' else ('05', '12')
    for value in ('05', '06', '12', '13', '19', '20'):
        agenda = day(page, '2026-12-' + value)
        timed = agenda.locator('.event-row').filter(has_text=EDITED)
        all_day = agenda.locator('.event-row').filter(has_text=ALL_DAY)
        expect(timed).to_have_count(int(value in expected))
        expect(all_day).to_have_count(int(value in ('06', '13')))
        if value in expected:
            expect(timed.locator('time')).to_have_text('00:15' if zone == 'Asia/Tashkent' else '22:15')
            utc_day = '05' if value in ('05', '06') else '12'
            expect(timed.locator('time')).to_have_attribute('datetime', f'2026-12-{utc_day}T19:15:00.000Z')
        if value in ('06', '13'):
            expect(all_day.locator('.calendar-event-time')).to_have_text('Весь день', ignore_case=True)
        if timed.count() or all_day.count():
            screenshot(page, output, f'{zone.split("/")[1].lower()}-dec-{value}')
    print('CALENDAR_SERIES_PASS', zone, 'timed days', *expected, 'all-day 06 13', flush=True)


def synced_records(backend, actor, workspace, kind, title):
    return [r for r in backend.pull(actor, workspace, 0)['records']
            if r['kind'] == kind and r.get('data', {}).get('title') == title]


def sign_out(page):
    open_tab(page, 'Профиль')
    open_settings(page, 'profile')
    page.get_by_role('button', name='Выйти', exact=True).click()
    page.locator('.signout-panel button[type=submit]').click()
    expect(page.get_by_role('heading', name='Войти', exact=True)).to_be_visible()


def configure_context(browser, origin, zone, width, height, *, pwa=False, touch=False):
    context = browser.new_context(viewport={'width': width, 'height': height},
                                  timezone_id=zone, locale='ru-RU', reduced_motion='reduce',
                                  is_mobile=touch, has_touch=touch,
                                  service_workers='allow' if pwa else 'block',
                                  ignore_https_errors=origin.startswith('https:'))
    page = context.new_page()
    page.set_default_timeout(6000)
    page.clock.set_fixed_time(FIXED_TIME)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    login(page, origin)
    if pwa:
        page.wait_for_function('Boolean(navigator.serviceWorker.controller)', timeout=10000)
    return context, page, errors


def remove_record(page, kind, opener):
    keyboard_click(opener)
    editor = page.locator(f'dialog.{kind}-editor')
    keyboard_click(editor.locator('.editor-more > summary'))
    with page.expect_response(lambda response: response.request.method == 'POST'
                              and response.url.endswith('/account/api/sync')) as deletion:
        keyboard_click(editor.get_by_role('button', name='Удалить', exact=True))
    assert deletion.value.ok
    expect(editor).to_have_count(0)
    expect(page.locator('main h1')).to_be_focused()


def exercise_tasks(page, origin, backend, actor, workspace, output, failures):
    open_tab(page, 'Задачи')
    add = page.locator('.tasks-page .intro').get_by_role('button', name='Добавить', exact=True)
    keyboard_click(add)
    editor = page.locator('dialog.task-editor')
    expect(editor.get_by_role('heading')).to_be_focused()
    editor.locator('h2').press('Escape')
    expect(editor).to_have_count(0)
    check_focus(add, failures, 'task cancel returns to create button')
    keyboard_click(add)
    editor.get_by_label('Название задачи', exact=True).fill(TASK)
    writes = []

    def lose_first_response(route):
        if route.request.method != 'POST':
            route.continue_()
            return
        writes.append(route.request.post_data_json['operations'][0])
        if len(writes) == 1:
            assert route.fetch().ok
            route.abort()
        else:
            route.continue_()

    page.route(SYNC, lose_first_response)
    keyboard_click(editor.get_by_role('button', name='Сохранить', exact=True))
    retry = editor.get_by_role('button', name='Повторить', exact=True)
    expect(retry).to_be_enabled()
    assert len(synced_records(backend, actor, workspace, 'task', TASK)) == 1
    screenshot(page, output, 'task-retry')
    keyboard_click(retry)
    expect(editor).to_have_count(0)
    page.unroute(SYNC, lose_first_response)
    assert len(writes) == 2 and writes[0] == writes[1]
    saved, = synced_records(backend, actor, workspace, 'task', TASK)
    check_focus(add, failures, 'task creation after retry returns to create button')
    row = page.locator('.task-row').filter(has_text=TASK)
    keyboard_click(row.get_by_role('button', name=re.compile(re.escape(TASK))))
    editor.get_by_label('Название задачи', exact=True).fill(TASK_EDITED)
    keyboard_click(editor.get_by_role('button', name='Сохранить', exact=True))
    expect(editor).to_have_count(0)
    edited_row = page.locator('.task-row').filter(has_text=TASK_EDITED)
    check_focus(edited_row.get_by_role('button', name=re.compile(re.escape(TASK_EDITED))), failures,
                'task edit returns to its action')
    completed = edited_row.get_by_role('checkbox', name=TASK_EDITED, exact=True)
    completed.focus()
    completed.press('Space')
    expect(page.locator('details.task-group[aria-labelledby=tasks-completed] .task-row')
           .filter(has_text=TASK_EDITED)).to_have_count(1)
    open_task_filters(page)
    status = page.locator('select[name=task-status]')
    choose_field(status, 'done')
    expect(completed).to_be_checked()
    search = page.get_by_role('searchbox', name='Поиск задач')
    search.fill('СИНТЕТИЧЕСКАЯ')
    expect(edited_row).to_have_count(1)
    expect(page.get_by_text('Забрать заказ', exact=True)).to_have_count(0)
    choose_field(status, 'open')
    expect(edited_row).to_have_count(0)
    choose_field(status, 'done')
    expect(completed).to_be_checked()
    in_bounds(page, '.tasks-page')
    screenshot(page, output, 'task-filter')
    sign_out(page)
    login(page, origin)
    open_tab(page, 'Задачи')
    open_task_filters(page)
    choose_field(status, 'done')
    expect(completed).to_be_checked()
    edited, = synced_records(backend, actor, workspace, 'task', TASK_EDITED)
    assert edited['id'] == saved['id'] and edited['revision'] == saved['revision'] + 2
    assert edited['data']['completed'] == 1
    remove_record(page, 'task', edited_row.get_by_role('button', name=re.compile(re.escape(TASK_EDITED))))
    expect(edited_row).to_have_count(0)
    assert any(record['id'] == saved['id'] and record['deleted']
               for record in backend.pull(actor, workspace, 0)['records'])
    print('TASKS_PASS lost response, same operation, one record, edit, complete, filter, re-login, delete', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', choices=('chromium', 'webkit'), default='chromium')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    failures = []
    binary = os.environ.get('ULADIM_' + args.engine.upper())
    launch = {'executable_path': binary} if binary else {}
    with fixture(https=args.engine == 'webkit') as (origin, backend, actor, workspace), sync_playwright() as playwright:
        with getattr(playwright, args.engine).launch(**launch) as browser:
            print('BROWSER', args.engine, browser.version, 'DB',
                  'PostgreSQL' if os.environ.get('ULADIM_WEB_TEST_DATABASE_URL') else 'SQLite', flush=True)
            calendar_touch_sizes(browser, args.output, https=args.engine == 'webkit')
            for width, height in ((320, 820), (390, 844), (820, 1180), (1180, 820)):
                context, page, errors = configure_context(browser, origin, 'Asia/Tashkent', width, height)
                with context:
                    calendar_layout(page, args.output, failures)
                    assert not errors, errors
            context, page, errors = configure_context(
                browser, origin, 'Asia/Tashkent', 820, 1180, pwa=args.engine == 'chromium')
            with context:
                save_calendar(page, failures)
                sign_out(page)
                assert not errors, errors
            for title, all_day in ((EDITED, False), (ALL_DAY, True)):
                record, = synced_records(backend, actor, workspace, 'event', title)
                assert record['data']['schedule'] == {
                    'localStart': '2026-12-06T00:15:00', 'timezone': 'Asia/Tashkent',
                    'allDay': all_day, 'repeat': 'weekly', 'interval': 1, 'until': '2026-12-13',
                }
            for zone in ('Asia/Tashkent', 'Europe/Moscow'):
                context, page, errors = configure_context(
                    browser, origin, zone, 390, 844, pwa=args.engine == 'chromium')
                with context:
                    assert_series(page, zone, args.output)
                    assert not errors, errors
            context, page, errors = configure_context(
                browser, origin, 'Asia/Tashkent', 390, 844, pwa=args.engine == 'chromium')
            with context:
                open_tab(page, 'Календарь')
                timed, = synced_records(backend, actor, workspace, 'event', EDITED)
                agenda = day(page, '2026-12-13')
                remove_record(page, 'event', agenda.get_by_role('button', name=re.compile(re.escape(EDITED))))
                expect(agenda.get_by_text(EDITED, exact=True)).to_have_count(0)
                assert any(r['id'] == timed['id'] and r['deleted']
                           for r in backend.pull(actor, workspace, 0)['records'])
                exercise_tasks(page, origin, backend, actor, workspace, args.output, failures)
                open_tab(page, 'Календарь')
                expect(day(page, '2026-12-06').get_by_text(EDITED, exact=True)).to_have_count(0)
                expect(day(page, '2026-12-13').get_by_text(ALL_DAY, exact=True)).to_be_visible()
                assert not errors, errors
    assert not failures, failures
    print('PLANNING_BROWSER_PASS', flush=True)


if __name__ == '__main__':
    main()
