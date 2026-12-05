"""Capture the current ULADIM Today screen using the existing web fixture."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess

from playwright.sync_api import expect, sync_playwright

from tool.check_web_feedback_browser import contrast
from tool.check_web_platform import fixture, login
from tool.web_browser_navigation import open_tab


def check_layout(page, variant, width):
    workspace = page.locator('.reference-workspace .field-menu-trigger')
    expect(workspace).to_have_text('Личное пространство')
    assert workspace.evaluate("element => getComputedStyle(element).whiteSpace") == 'nowrap', (
        variant, 'Workspace name wraps inside its selector')
    summary = page.locator('.today-finance-brief')
    expenses = summary.locator('.expense')
    expect(workspace).to_have_attribute('title', 'Личное пространство')
    expect(expenses).to_contain_text('3 520,00')
    expect(expenses).to_contain_text('RUB')
    expect(summary.locator('.income')).to_contain_text('150 000,00')
    expect(summary.locator('.total')).to_contain_text('146 480,00')
    metric_tops = summary.locator('.today-money-row>div').evaluate_all(
        'metrics => metrics.map(metric => metric.getBoundingClientRect().top)')
    assert len(metric_tops) == 3 and max(metric_tops) - min(metric_tops) <= 1, metric_tops
    expect(page.locator('.today-tasks progress')).to_have_js_property('value', 1)
    expect(page.get_by_role('checkbox', name='Забрать заказ', exact=True)).to_be_checked()
    expect(page.locator('.today-timeline time')).to_have_text('18:30')
    expect(page.locator('.today-notes .note-link')).to_contain_text('Планы на выходные')
    quick_input = page.locator('input[name=quick-task]')
    placeholder, background, opacity = quick_input.evaluate('''element => {
        const placeholder = getComputedStyle(element, '::placeholder');
        return [placeholder.color, getComputedStyle(element).backgroundColor, placeholder.opacity];
    }''')
    assert opacity == '1' and contrast(placeholder, background) >= 4.5, (
        variant, 'Quick task placeholder contrast', placeholder, background, opacity)
    if variant == 'mobile':
        assert workspace.bounding_box()['height'] <= 46
        controls = page.locator('.header-tools').bounding_box()
        picker = workspace.bounding_box()
        sync = page.locator('.workspace-sync').bounding_box()
        assert picker['x'] + picker['width'] < controls['x']
        assert picker['y'] + picker['height'] <= sync['y'], (picker, sync)
        tasks = page.locator('.today-tasks').bounding_box()
        brief = summary.bounding_box()
        assert tasks['y'] + tasks['height'] <= brief['y'], (tasks, brief)
        bottom_navigation = page.locator('.reference-sidebar').bounding_box()
        quick = quick_input.bounding_box()
        assert quick['y'] + quick['height'] < bottom_navigation['y'], quick
        assert brief['y'] + brief['height'] < bottom_navigation['y'], brief
    else:
        tasks = page.locator('.today-tasks').bounding_box()
        finance = summary.bounding_box()
        assert tasks['x'] + tasks['width'] <= finance['x'], (tasks, finance)
        timeline = page.locator('.today-schedule').bounding_box()
        assert timeline['y'] + timeline['height'] <= finance['y'], (timeline, finance)
        notes = page.locator('.today-notes').bounding_box()
        assert notes['y'] >= finance['y'] + finance['height'], (finance, notes)
    viewport = page.evaluate('() => [document.documentElement.scrollWidth, innerWidth]')
    assert viewport == [width, width], (variant, viewport)


def check_actions(page):
    workspace = page.locator('.reference-workspace')
    workspace.locator('.field-menu-trigger').click()
    expect(workspace.get_by_role('option', name='Личное пространство', exact=True)).to_be_visible()
    page.keyboard.press('Escape')
    expect(workspace.locator('.field-menu-trigger')).to_be_focused()

    for selector in ('.today-timeline li button', '.today-notes .note-link'):
        page.locator(selector).first.click()
        expect(page.get_by_role('dialog')).to_be_visible()
        page.keyboard.press('Escape')
        expect(page.get_by_role('dialog')).to_be_hidden()

    page.locator('.today-finance-brief').get_by_role('button', name='История операций').click()
    expect(page.locator('.finance-page')).to_have_attribute('data-finance-view', 'ledger')
    open_tab(page, 'Сегодня')

    title = 'Забронировать билеты'
    quick = page.locator('input[name=quick-task]')
    quick.fill(title)
    quick.press('Enter')
    task = page.get_by_role('checkbox', name=title, exact=True)
    expect(task).to_be_visible()
    task.click()
    expect(page.locator('.today-tasks progress')).to_have_js_property('value', 2)
    page.reload()
    expect(page.locator('.today-tasks progress')).to_have_js_property('value', 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)

    captures = []
    with fixture() as (origin, _, _, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get('ULADIM_CHROMIUM'),
            args=['--disk-cache-size=1048576'],
        )
        viewports = (('desktop', 1440, 1000), ('mobile', 390, 844))
        for variant, width, height in viewports:
            context = browser.new_context(
                locale='ru-RU',
                timezone_id='Europe/Moscow',
                viewport={'width': width, 'height': height},
                color_scheme='light',
                reduced_motion='reduce',
                service_workers='block',
                is_mobile=variant == 'mobile',
                has_touch=variant == 'mobile',
            )
            context.add_init_script('''(() => {
                if (!localStorage.getItem('uladim-interface')) {
                    localStorage.setItem('uladim-interface', JSON.stringify({palette: 'forest'}));
                }
            })()''')
            page = context.new_page()
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.clock.set_fixed_time(datetime(2026, 11, 17, 12, tzinfo=timezone.utc))
            login(page, origin)
            expect(page.locator('body')).to_have_attribute('data-palette', 'forest')
            page.evaluate('document.fonts.ready')
            for theme in ('light', 'dark'):
                if theme == 'dark':
                    page.locator('.header-theme').click()
                    page.mouse.move(0, 0)
                expect(page.locator('html')).to_have_attribute('data-boot-theme', theme)
                check_layout(page, variant, width)
                name = f'today-{variant}-{theme}.png'
                page.screenshot(path=output / name, animations='disabled')
                captures.append({'viewport': [width, height], 'theme': theme, 'file': name})
            if variant == 'mobile':
                check_actions(page)
            assert not errors, (variant, errors)
            context.close()
        version = browser.version
        browser.close()

    receipt = {
        'commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
        'browser': f'Chromium {version}',
        'path': '/app',
        'data': 'existing synthetic web fixture',
        'palette': 'forest',
        'checks': ['workspace selector and status have separate space',
                   'mobile expenses and quick capture above the bottom navigation',
                   'desktop tasks and finance in separate columns',
                   'task progress, expense, timeline and note visible in both themes',
                   'quick task placeholder contrast at least 4.5:1',
                   'workspace selector, event and note editors, finance navigation work',
                   'new task and completion persist through reload',
                   'no horizontal overflow or uncaught page errors'],
        'captures': captures,
    }
    (output / 'today-captures.json').write_text(json.dumps(receipt, indent=2) + '\n')


if __name__ == '__main__':
    main()
