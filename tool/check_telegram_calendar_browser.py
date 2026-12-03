"""Exercise the calendar on a loopback server and a simulated Telegram WebView."""
import argparse
from dataclasses import replace
from datetime import datetime, timezone
import os
from pathlib import Path
import re
from unittest.mock import patch
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from backend.production import Application
from tool.check_telegram_pilot_browser import NATIVE
from tool.check_web_platform import PASSWORD, fixture


def configured_app(backend, settings):
    with backend.connect() as db:
        uid = db.execute("SELECT id FROM users WHERE email='web@example.test'").fetchone()['id']
    return Application(backend, replace(settings, telegram_pilot_enabled=True,
                                         telegram_pilot_bot='uladim_fixture_bot',
                                         telegram_pilot_allowlist=(uid,)))


def seed_events(backend, actor, workspace):
    backend.batch(actor, workspace, [
        {'id': str(uuid4()), 'action': 'record.put', 'record_id': str(uuid4()),
         'revision': 0, 'kind': 'event', 'visibility': 'private', 'audience': [],
         'data': {'title': title, 'schedule': {'localStart': start, 'timezone': 'Europe/Moscow',
                                             'allDay': False, 'repeat': 'none', 'interval': 1, 'until': None}}}
        for title, start in [('Планирование недели', '2026-12-03T10:00:00'),
                             ('Итоги месяца', '2026-12-28T15:00:00')]
    ])


def first_line(locator):
    return locator.evaluate('''element => {
        const range = document.createRange(); range.selectNodeContents(element);
        const rects = Array.from(range.getClientRects());
        const box = element.getBoundingClientRect();
        return rects.length > 0 && rects.every(rect => Math.abs(rect.top - rects[0].top) < 1 &&
            rect.left >= box.left - 1 && rect.right <= box.right + 1);
    }''')


def viewport_content(locator):
    return locator.evaluate('''element => {
        const box = element.getBoundingClientRect();
        const header = document.querySelector('#root>header').getBoundingClientRect();
        const nav = document.querySelector('.reference-sidebar').getBoundingClientRect();
        const bottom = matchMedia('(max-width:759px)').matches ? nav.top : innerHeight;
        return box.top >= header.bottom && box.bottom <= bottom;
    }''')


def check_calendar(page, origin, width, evidence):
    page.clock.set_fixed_time(datetime(2026, 12, 3, 10, tzinfo=timezone.utc))
    page.goto(origin + '/app?telegram=1&lang=ru&view=calendar')
    expect(page.locator('html')).to_have_attribute('data-telegram-mini', 'true')
    page.get_by_label('Электронная почта', exact=True).fill('web@example.test')
    page.locator('input[name=password]').fill(PASSWORD)
    page.get_by_role('button', name='Войти', exact=True).click()
    expect(page.locator('.calendar-layout')).to_have_attribute('data-mode', 'month')
    page.evaluate('''() => Telegram.WebView.receiveEvent('safe_area_changed',
                     {top: 26, right: 0, bottom: 30, left: 0})''')

    period = page.locator('.calendar-period h2')
    agenda = page.locator('.calendar-agenda')
    date_heading = agenda.locator('.calendar-agenda-date')
    today = page.locator('.calendar-today')
    grid = page.locator('.calendar-grid')
    plan = agenda.get_by_role('heading', name='Планирование недели', exact=True)
    expect(period).to_have_text(re.compile(r'^декабрь 2026 г\.$', re.I))
    assert first_line(period) and first_line(today), (width, 'period wraps or clips')
    modes = page.locator('.calendar-modes')
    assert all(first_line(control) for control in modes.get_by_role('button').all()), (width, 'calendar mode label wraps or clips')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
    expect(date_heading).to_have_accessible_name('четверг, 3 декабря')
    expect(plan).to_be_visible()
    assert viewport_content(date_heading) and viewport_content(plan), (width, 'initial agenda hides below the fold')
    if width < 760:
        assert agenda.bounding_box()['y'] < grid.bounding_box()['y']
    else:
        assert agenda.bounding_box()['x'] > grid.bounding_box()['x']
    if evidence:
        page.screenshot(path=evidence / f'telegram-calendar-{width}.png')
        if width == 390:
            page.screenshot(path=evidence / 'telegram-calendar-390-complete.png', full_page=True)

    previous = page.get_by_role('button', name='Предыдущий месяц', exact=True)
    previous.click()
    expect(period).to_have_text(re.compile(r'^ноябрь 2026 г\.$', re.I))
    expect(previous).to_be_focused()
    page.get_by_role('button', name='Следующий месяц', exact=True).click()
    expect(period).to_have_text(re.compile(r'^декабрь 2026 г\.$', re.I))

    late_date = grid.get_by_role('button', name=re.compile(r'^28 декабря'))
    late_date.click()
    expect(date_heading).to_have_accessible_name('понедельник, 28 декабря')
    expect(late_date).to_have_attribute('aria-pressed', 'true')
    closing = agenda.get_by_role('heading', name='Итоги месяца', exact=True)
    expect(closing).to_be_visible()
    assert viewport_content(closing), (width, 'selected event remains outside the viewport')
    if width == 390 and evidence:
        page.screenshot(path=evidence / 'telegram-calendar-390-day-selected.png')

    keyboard_date = grid.get_by_role('button', name=re.compile(r'^30 декабря'))
    keyboard_date.focus()
    keyboard_date.press('Enter')
    expect(keyboard_date).to_be_focused()
    expect(date_heading).to_have_accessible_name('среда, 30 декабря')
    expect(agenda.locator('.workspace-empty')).to_be_visible()

    today.click()
    expect(today).to_be_focused()
    expect(date_heading).to_have_accessible_name('четверг, 3 декабря')
    expect(plan).to_be_visible()

    modes.get_by_role('button', name='Неделя', exact=True).click()
    expect(page.locator('.calendar-layout')).to_have_attribute('data-mode', 'week')
    expect(grid.locator('button.calendar-date')).to_have_count(7)
    page.get_by_role('button', name='Следующая неделя', exact=True).click()
    expect(date_heading).to_have_accessible_name('четверг, 10 декабря')
    modes.get_by_role('button', name='День', exact=True).click()
    expect(page.locator('.calendar-layout')).to_have_attribute('data-mode', 'day')
    expect(grid).to_have_count(0)
    page.get_by_role('button', name='Предыдущий день', exact=True).click()
    expect(date_heading).to_have_accessible_name('среда, 9 декабря')
    page.locator('[name=calendar-day]').fill('2026-12-03')
    expect(plan).to_be_visible()
    agenda.get_by_role('button', name=re.compile(r'Планирование недели')).click()
    editor = page.locator('dialog.record-editor')
    expect(editor.get_by_label('Название', exact=True)).to_have_value('Планирование недели')
    editor.locator('.editor-cancel').click()
    expect(editor).to_have_count(0)
    agenda.get_by_role('button', name='Добавить событие', exact=True).click()
    expect(editor.locator('[name=localStart]')).to_have_value(re.compile(r'^2026-12-03T'))
    editor.locator('.editor-cancel').click()
    page.get_by_role('button', name='Новое событие', exact=True).click()
    expect(editor.locator('[name=localStart]')).to_have_value(re.compile(r'^2026-12-03T'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--engine', choices=('chromium', 'webkit'), default='chromium')
    parser.add_argument('--evidence-dir', type=Path)
    args = parser.parse_args()
    if args.evidence_dir:
        args.evidence_dir.mkdir(parents=True, exist_ok=True)
    with patch('tool.check_web_platform.Application', side_effect=configured_app), \
            fixture(https=True) as (origin, backend, actor, workspace), sync_playwright() as runtime:
        seed_events(backend, actor, workspace)
        chromium = os.environ.get('ULADIM_CHROMIUM')
        options = {'executable_path': chromium} if args.engine == 'chromium' and chromium else {}
        browser = getattr(runtime, args.engine).launch(**options)
        for width, height in ((320, 820), (390, 844), (820, 1024)):
            with browser.new_context(viewport={'width': width, 'height': height}, locale='ru-RU',
                                     timezone_id='Europe/Moscow', service_workers='block',
                                     reduced_motion='reduce', ignore_https_errors=True) as context:
                context.add_init_script(NATIVE)
                page = context.new_page()
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                check_calendar(page, origin, width, args.evidence_dir)
                assert not errors, (width, errors)
        print(f'TELEGRAM_CALENDAR_BROWSER_PASS {args.engine} {browser.version} 320×820, 390×844, 820×1024')
        browser.close()


if __name__ == '__main__':
    main()
