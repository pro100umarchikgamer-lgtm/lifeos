"""Synthetic Stitch sample through the ordinary Today UI."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from tool.check_mobile_today_browser import operation
from tool.check_web_platform import fixture, login
from tool.web_browser_navigation import choose_field


def create_sample(backend, actor):
    workspace = str(uuid4())
    backend.family(actor, {'id': str(uuid4()), 'action': 'workspace.create', 'workspace_id': workspace,
                           'kind': 'personal', 'name': 'Личное · пример'})
    task_titles = [
        'Сверить бюджет на ноябрь', 'Отправить макет отчёта',
        'Подготовить тезисы к созвону', 'Оплатить аренду и интернет', 'Забрать посылку после работы',
    ]
    operations = [
        operation('task', {'title': title, 'completed': int(index < 2), 'assignment': 'any',
                           'assignees': [], 'review': 0})
        for index, title in enumerate(task_titles)
    ]
    account = operation('account', {'name': 'Основной счёт', 'currency': 'RUB', 'opening_minor': 0})
    operations.append(account)
    for kind, amount, date in (('income', 14800000, '2025-11-01'), ('expense', 8380000, '2025-11-18')):
        operations.append(operation('transaction', {'kind': kind, 'amount_minor': amount, 'date': date,
            'currency': 'RUB', 'label': 'Пример', 'account_id': account['record_id']}))
    for title, start in (('Созвон по дизайн-системе', '11:30'), ('Обсуждение квартального плана', '14:00'),
                         ('Тренировка в зале', '17:30')):
        operations.append(operation('event', {'title': title, 'schedule': {
            'localStart': '2025-11-18T'+start, 'timezone': 'Europe/Moscow',
            'allDay': False, 'repeat': 'none', 'interval': 1, 'until': None}}))
    for body in ('Список покупок на неделю', 'Итоги созвона с командой'):
        operations.append(operation('note', {'body': body}))
    result = backend.batch(actor, workspace, operations)
    assert len(result['results']) == len(operations) and all(r['status'] == 'accepted' for r in result['results'])
    return workspace


def geometry(page):
    return page.evaluate("""() => {
      const rect = node => {
        const {x,y,width,height} = node.getBoundingClientRect();
        return {x,y,width,height};
      };
      const dashboard=document.querySelector('.today-grid');
      const box=selector=>{const el=dashboard.querySelector(selector);return el&&rect(el)};
      return {
        tasks: box('.today-tasks'), finance: box('.today-finance-brief'),
        schedule: box('.today-schedule'), next: box('.today-agenda'), notes: box('.today-notes'),
        money: [...dashboard.querySelectorAll('.today-finance-brief .today-money-row > div')].map(rect),
        overflow: document.documentElement.scrollWidth - innerWidth
      };
    }""")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--baseline', action='store_true')
    args = parser.parse_args()
    output = Path(os.environ.get('ULADIM_FOCUS_GEOMETRY_EVIDENCE', 'web_evidence/today-focus'))
    output.mkdir(parents=True, exist_ok=True)
    results = {}
    options = {'executable_path': os.environ['ULADIM_CHROMIUM']} if os.environ.get('ULADIM_CHROMIUM') else {}
    with fixture() as (origin, backend, actor, _), sync_playwright() as playwright:
        workspace = create_sample(backend, actor)
        browser = playwright.chromium.launch(**options)
        context = browser.new_context(locale='ru-RU', timezone_id='Europe/Moscow', service_workers='block',
                                      reduced_motion='reduce', viewport={'width': 1440, 'height': 1000})
        page = context.new_page()
        page.clock.set_fixed_time(datetime(2025, 11, 18, 7, tzinfo=timezone.utc))
        login(page, origin)
        choose_field(page.locator('select[name=workspace]'), workspace)
        expect(page.locator('.today-tasks')).to_contain_text('Подготовить тезисы к созвону')
        page.evaluate("()=>{state.theme='light';state.palette='forest';preferences();render();}")
        for width, height in ((1440, 1000), (390, 844), (320, 844)):
            page.set_viewport_size({'width': width, 'height': height})
            page.evaluate("()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))")
            expect(page.locator('.today-finance-brief .total .money-number')).to_have_text('64 200,00')
            expect(page.locator('.today-tasks').get_by_role('button', name='Быстро добавить', exact=True)).to_have_count(1)
            expect(page.locator('.today-tasks').get_by_role('button', name='Добавить задачу', exact=True)).to_have_count(1)
            info = geometry(page)
            assert info['overflow'] == 0, info
            if not args.baseline:
                tasks, finance, schedule = (info[k] for k in ('tasks', 'finance', 'schedule'))
                if width == 1440:
                    assert schedule['x'] > tasks['x'] + tasks['width'] and abs(schedule['y'] - tasks['y']) < 2, info
                    assert schedule['y'] < finance['y'] < info['notes']['y'], info
                else:
                    assert tasks['y'] < finance['y'] < schedule['y'], info
                money = info['money']
                assert len(money) == 3 and len({round(item['y']) for item in money}) == 1, info
                assert money[0]['x'] < money[1]['x'] < money[2]['x'], info
            results[f'{width}x{height}'] = info
            page.screenshot(path=output / f'today-{width}x{height}.png', animations='disabled')

        page.set_viewport_size({'width': 1440, 'height': 1000})
        page.clock.set_fixed_time(datetime(2025, 11, 17, 7, tzinfo=timezone.utc))
        page.evaluate('render()')
        expect(page.locator('.today-schedule')).to_have_count(0)
        expect(page.locator('.today-agenda')).to_contain_text('Созвон по дизайн-системе')
        info = geometry(page)
        if not args.baseline:
            assert abs(info['next']['y'] - info['tasks']['y']) < 2 and info['next']['y'] < info['finance']['y'], info
        results['1440x1000-next-day-events'] = info
        page.screenshot(path=output / 'today-1440x1000-next-day-events.png', animations='disabled')
        (output/'geometry.json').write_text(json.dumps(results, indent=2) + '\n')
        print(json.dumps({'browser': browser.version, 'viewports': list(results)}, ensure_ascii=False))
        browser.close()


if __name__ == '__main__':
    main()
