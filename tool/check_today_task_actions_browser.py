"""V38: Today keyboard actions use distinct accessible names and save once."""
import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from tool.check_web_platform import fixture, login


def main():
    output = Path(os.environ.get('ULADIM_TODAY_TASK_ACTIONS_EVIDENCE', 'web_evidence/today-task-actions'))
    output.mkdir(parents=True, exist_ok=True)
    results = []
    with sync_playwright() as playwright:
        options = {'executable_path': os.environ['ULADIM_CHROMIUM']} if os.environ.get('ULADIM_CHROMIUM') else {}
        browser = playwright.chromium.launch(**options)
        for width in (320, 390):
            with fixture() as (origin, backend, actor, workspace):
                page = browser.new_page(viewport={'width': width, 'height': 844}, locale='ru-RU',
                                        reduced_motion='reduce', service_workers='block')
                login(page, origin)
                tabs = page.locator('.today-tasks')
                open_editor = tabs.get_by_role('button', name='Добавить задачу', exact=True)
                quick = tabs.get_by_role('button', name='Быстро добавить', exact=True)
                field = tabs.get_by_role('textbox', name='Что нужно сделать?', exact=True)
                requests = []
                page.on('request', lambda request: requests.append(request) if
                        request.method == 'POST' and request.url.endswith('/account/api/sync') else None)

                def titles():
                    return [row['data']['title'] for row in backend.pull(actor, workspace, 0)['records']
                            if row['kind'] == 'task' and not row['deleted']]

                initial = titles()
                expect(open_editor).to_have_count(1)
                expect(quick).to_have_count(1)
                (output / f'names-{width}.txt').write_text(tabs.aria_snapshot() + '\n')
                tabs.screenshot(path=output / f'today-{width}.png', animations='disabled')
                field.focus()
                page.keyboard.press('Enter')
                field.fill('   ')
                page.keyboard.press('Enter')
                expect(tabs.locator('.quick-capture-status')).to_be_visible()
                assert not requests and titles() == initial

                field.fill('')
                open_editor.focus()
                page.keyboard.press('Enter')
                dialog = page.locator('dialog.task-editor')
                expect(dialog).to_be_visible()
                dialog.locator('input[name=name]').fill('Синтетическая задача из редактора')
                dialog.screenshot(path=output / f'editor-{width}.png', animations='disabled')
                save = dialog.get_by_role('button', name='Сохранить', exact=True)
                save.focus()
                page.keyboard.press('Enter')
                expect(dialog).to_have_count(0)
                expect(tabs.get_by_text('Синтетическая задача из редактора', exact=True)).to_be_visible()
                assert len(requests) == 1 and titles().count('Синтетическая задача из редактора') == 1

                field.fill('Синтетическая быстрая задача')
                page.keyboard.press('Enter')
                expect(tabs.get_by_text('Синтетическая быстрая задача', exact=True)).to_be_visible()
                assert len(requests) == 2 and titles().count('Синтетическая быстрая задача') == 1
                results.append({'width': width, 'blank': 0, 'editor': 1, 'quick': 1})
                page.close()
        print(json.dumps({'browser': browser.version, 'checks': results}))
        browser.close()


if __name__ == '__main__':
    main()
