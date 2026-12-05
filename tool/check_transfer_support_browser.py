"""FIN01 and POD01 against the signed-in Web UI and a disposable database."""
import argparse
import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from tool.check_web_platform import fixture, login
from tool.web_browser_navigation import choose_field, open_finance_section, open_settings, open_tab


def check_transfer(page, backend, actor, workspace, screenshot):
    open_tab(page, 'Финансы')
    open_finance_section(page, 'accounts')
    writes = []

    def watch(request):
        if request.method == 'POST' and request.url.endswith('/account/api/sync'):
            writes.append(request.url)

    page.on('request', watch)
    page.get_by_role('button', name='Перевод', exact=True).click()
    prerequisite = page.get_by_role('dialog', name='Перевод')
    expect(prerequisite.get_by_text('Для перевода нужны два разных счёта.')).to_be_visible()
    expect(prerequisite.get_by_role('button', name='Сохранить', exact=True)).to_have_count(0)
    assert not writes
    assert sum(record['kind'] == 'transaction' for record in backend.pull(actor, workspace, 0)['records']) == 2
    page.screenshot(path=screenshot, animations='disabled')

    prerequisite.get_by_role('button', name='Добавить счёт', exact=True).press('Enter')
    account = page.locator('dialog.account-editor')
    account.locator('input[name=name]').fill('Второй счёт')
    account.get_by_role('button', name='Сохранить', exact=True).click()

    transfer = page.locator('dialog.transfer-editor')
    save = transfer.get_by_role('button', name='Сохранить', exact=True)
    expect(save).to_be_enabled()
    assert len(writes) == 1, writes
    source, destination = [transfer.locator(f'select[name={name}]').input_value() for name in ('from', 'to')]
    assert source and destination and source != destination
    choose_field(transfer.locator('select[name=to]'), source)
    expect(save).to_be_disabled()
    expect(transfer.get_by_text('Для перевода нужны два разных счёта.')).to_be_visible()
    assert len(writes) == 1, writes
    choose_field(transfer.locator('select[name=to]'), destination)
    transfer.locator('input[name=amount]').fill('10')
    transfer.locator('input[name=received]').fill('10')
    save.click()
    expect(transfer).to_have_count(0)
    records = backend.pull(actor, workspace, 0)['records']
    saved = [record['data'] for record in records if record['kind'] == 'transfer']
    assert len(writes) == 2 and len(saved) == 1, (writes, saved)
    assert (saved[0]['from_id'], saved[0]['to_id'], saved[0]['sent_minor'], saved[0]['received_minor']) == (source, destination, 1000, 1000)
    assert sum(record['kind'] == 'transaction' for record in records) == 2
    page.remove_listener('request', watch)
    return {'blocked_writes': 0, 'existing_operations': 2, 'accounts_added': 1, 'valid_transfers': 1}


def check_support(page, screenshot):
    open_tab(page, 'Профиль')
    open_settings(page, 'support')
    support = page.locator('.settings-content[data-section=support]')
    page.get_by_role('heading', name='Поддержка', exact=True, level=1).wait_for()
    button = support.get_by_role('button', name='Отправить', exact=True)
    subject = support.get_by_label('Тема', exact=True)
    message = support.get_by_label('Сообщение', exact=True)
    expect(button).to_be_visible()

    def fill(mode):
        subject.fill('Синтетическое обращение ' + mode)
        message.fill('Проверка отправки на стенде.')

    def is_send(response):
        return response.request.method == 'POST' and response.url.endswith('/account/api/support')

    fill('касание')
    page.evaluate('window.scrollTo(0, 0)')
    geometry = button.evaluate("""button => {
      const {left, right, top, bottom, width, height} = button.getBoundingClientRect();
      const navTop = document.querySelector('.nav').getBoundingClientRect().top;
      const x = left + width / 2, y = top + height / 2;
      const touches = [[x,y],[left+3,top+3],[right-3,top+3],[left+3,bottom-3],[right-3,bottom-3]];
      return {x,y,top,bottom,height,navTop,scrollY,hit:touches.map(([x,y]) => button.contains(document.elementFromPoint(x,y)))};
    }""")
    assert geometry['scrollY'] == 0 and geometry['height'] >= 44, geometry
    assert geometry['bottom'] <= geometry['navTop'] and all(geometry['hit']), geometry
    page.screenshot(path=screenshot, animations='disabled')
    with page.expect_response(is_send) as tapped:
        page.touchscreen.tap(geometry['x'], geometry['y'])
    assert tapped.value.status == 200, tapped.value.status
    expect(support.get_by_role('button', name='Синтетическое обращение касание')).to_be_visible()

    fill('клавиатура')
    message.press('Tab')
    expect(button).to_be_focused()
    with page.expect_response(is_send) as keyed:
        page.keyboard.press('Enter')
    assert keyed.value.status == 200, keyed.value.status
    expect(support.get_by_role('button', name='Синтетическое обращение клавиатура')).to_be_visible()
    expect(support.get_by_role('button', name='Синтетическое обращение касание')).to_be_visible()
    return {**geometry, 'touch_status': tapped.value.status, 'keyboard_status': keyed.value.status}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--engine', default='chromium', choices=['chromium', 'webkit'])
    args = parser.parse_args()
    output = Path(os.environ.get('ULADIM_TRANSFER_SUPPORT_EVIDENCE', 'web_evidence/transfer-support')) / args.engine
    output.mkdir(parents=True, exist_ok=True)
    results = []
    with sync_playwright() as playwright:
        options = {}
        if args.engine == 'chromium' and os.environ.get('ULADIM_CHROMIUM'):
            options['executable_path'] = os.environ['ULADIM_CHROMIUM']
        browser = getattr(playwright, args.engine).launch(**options)
        for width in (320, 390):
            with fixture(https=True) as (origin, backend, actor, workspace):
                page = browser.new_page(viewport={'width': width, 'height': 844}, locale='ru-RU',
                                        has_touch=True, is_mobile=True, reduced_motion='reduce',
                                        service_workers='block', ignore_https_errors=True)
                try:
                    login(page, origin)
                    finance = check_transfer(page, backend, actor, workspace, output / f'fin01-{width}.png')
                    support = check_support(page, output / f'pod01-{width}.png')
                    results.append({'width': width, 'finance': finance, 'support': support})
                finally:
                    page.close()
        (output / 'results.json').write_text(json.dumps(results, indent=2) + '\n')
        print(json.dumps({'browser': browser.version, 'checks': results}, ensure_ascii=False))
        browser.close()


if __name__ == '__main__':
    main()
