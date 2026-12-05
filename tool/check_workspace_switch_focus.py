"""Browser history and delayed sync keep each workspace scoped to its own data."""
import argparse
from pathlib import Path
import os
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from tool.check_web_platform import fixture, login
from tool.web_browser_navigation import choose_field, open_tab


PERSONAL_TITLE = 'Личная задача для проверки истории'
FAMILY_TITLE = 'Семейная задача для проверки истории'


def route(page):
    return {key: value[0] for key, value in parse_qs(urlsplit(page.url).query).items() if len(value) == 1}


def add_task(backend, actor, workspace, title):
    result = backend.batch(actor, workspace, [{
        'id': str(uuid4()), 'action': 'record.put', 'record_id': str(uuid4()),
        'kind': 'task', 'revision': 0, 'visibility': 'private', 'audience': [],
        'data': {'title': title, 'completed': 0, 'assignment': 'any', 'assignees': [], 'review': 0},
    }])
    assert result['results'][0]['status'] == 'accepted'


def seed_cases(backend, actor):
    now = int(backend.clock())
    staff, owned, other = (str(uuid4()) for _ in range(3))
    other_account = backend.register('history-second@example.test', 'synthetic-history-password')
    other_actor = backend.authenticate(other_account['token'])
    with backend.transaction() as db:
        db.execute('INSERT INTO staff(id,user_id,roles,mfa_secret,created_at) VALUES(?,?,?,?,?)',
                   (staff, actor['id'], '["support"]', 'fixture-not-used-for-sign-in', now))
        for case, target in ((owned, actor['id']), (other, other_actor['id'])):
            db.execute("INSERT INTO support_recovery_cases VALUES(?,?,NULL,?,'waiting_owner',1,?,?,0,?,?)",
                       (case, target, 'records', now, now + 86400, now, staff))
    return owned, other


def screenshot(page, output, filename):
    if output:
        page.screenshot(path=output / filename, animations='disabled')


def assert_scope(page, workspace, title, foreign):
    expect(page.locator('select.workspace')).to_have_value(workspace)
    expect(page.locator('main').get_by_text(title, exact=True)).to_be_visible()
    expect(page.locator('main').get_by_text(foreign, exact=True)).to_have_count(0)
    assert route(page)['selectedspace'] == workspace
    assert page.evaluate("workspace=>state.space===workspace && state.syncSpace===workspace && state.records.every(r=>r.workspace_id===workspace)", workspace)


def workspace_history(page, origin, backend, actor, personal, baseline, output):
    family = str(uuid4())
    backend.family(actor, {'id': str(uuid4()), 'action': 'workspace.create',
                           'workspace_id': family, 'kind': 'family', 'name': 'Тестовая семья'})
    add_task(backend, actor, personal, PERSONAL_TITLE)
    add_task(backend, actor, family, FAMILY_TITLE)
    login(page, origin)
    choose_field(page.locator('select.workspace'), personal)
    assert_scope(page, personal, PERSONAL_TITLE, FAMILY_TITLE)
    open_tab(page, 'Задачи')
    choose_field(page.locator('select.workspace'), family)
    assert_scope(page, family, FAMILY_TITLE, PERSONAL_TITLE)
    if baseline:
        page.go_back(wait_until='commit')
        expect(page.locator('main h1')).to_have_text('Сегодня')
        assert_scope(page, family, FAMILY_TITLE, PERSONAL_TITLE)
        screenshot(page, output, 'web02-back-red.png')
        print('WEB02_RED Back shows family URL, selector and records on Today', flush=True)
        return

    held = []
    def hold_sync(intercept):
        if intercept.request.method == 'GET':
            held.append(intercept)
        else:
            intercept.continue_()
    page.route('**/account/api/sync?*', hold_sync)
    for direction, expected_view, workspace, title, foreign in (
        (page.go_back, 'Сегодня', personal, PERSONAL_TITLE, FAMILY_TITLE),
        (page.go_forward, 'Задачи', family, FAMILY_TITLE, PERSONAL_TITLE),
        (page.go_back, 'Сегодня', personal, PERSONAL_TITLE, FAMILY_TITLE),
    ):
        with page.expect_request('**/account/api/sync?*') as event:
            direction(wait_until='commit')
        assert parse_qs(urlsplit(event.value.url).query)['workspace'] == [workspace]
        expect(page.locator('main h1')).to_have_text(expected_view)
        expect(page.locator('select.workspace')).to_have_value(workspace)
        expect(page.locator('main').get_by_text(foreign, exact=True)).to_have_count(0)
        assert route(page)['selectedspace'] == workspace
        assert page.evaluate("() => state.records.length===0 && state.syncSpace===null && state.roster===null")
        screenshot(page, output, 'web02-pending-'+('personal' if workspace==personal else 'family')+'.png')
        assert len(held) == 1
        held.pop().continue_()
        assert_scope(page, workspace, title, foreign)
        expect(page.locator('main h1')).to_be_focused()
        screenshot(page, output, 'web02-'+('personal' if workspace==personal else 'family')+'.png')
    page.unroute('**/account/api/sync?*', hold_sync)
    print('WEB02_PASS Back/Forward/Back, matching URL and picker, empty while real sync is held', flush=True)


def recovery_history(page, origin, backend, actor, baseline, output):
    owned, other = seed_cases(backend, actor)
    panel = page.locator('.recovery-cases')
    confirm = page.locator('.recovery-case-confirm')
    page.goto(origin+'/app?settings=recovery&case='+owned+'&history_probe=fixture-value#fixture-fragment')
    expect(confirm).to_be_visible()
    assert route(page)['case'] == page.evaluate('state.recoveryCaseId') == owned
    open_tab(page, 'Задачи')
    assert 'case' not in route(page) and not page.evaluate('state.recoveryCaseId')
    if baseline:
        page.go_back(wait_until='commit')
        expect(panel).to_be_visible()
        expect(panel.locator('.recovery-case-open')).to_have_count(1)
        assert 'case' not in route(page) and not page.evaluate('state.recoveryCaseId')
        screenshot(page, output, 'web03-back-red.png')
        print('WEB03_RED Back opens assistance list and drops the authorized case from URL and state', flush=True)
        return

    assert set(route(page)) <= {'view','selectedspace'} and not urlsplit(page.url).fragment
    for _ in range(2):
        page.go_back(wait_until='commit')
        expect(confirm).to_be_visible()
        assert route(page)['case'] == page.evaluate('state.recoveryCaseId') == owned
        assert 'history_probe' not in route(page) and not urlsplit(page.url).fragment
        expect(panel).to_contain_text(owned)
        screenshot(page, output, 'web03-owned-case.png')
        page.go_forward(wait_until='commit')
        expect(page.locator('main h1')).to_have_text('Задачи')
        assert 'case' not in route(page) and not page.evaluate('state.recoveryCaseId')
    page.go_back(wait_until='commit')
    expect(confirm).to_be_visible()
    page.goto(origin+'/app?settings=recovery&case='+other)
    expect(panel).to_contain_text('Это обращение недоступно для этого аккаунта.')
    expect(confirm).to_have_count(0)
    expect(panel).not_to_contain_text(other)
    print('WEB03_PASS owned case restored twice, forward clears it, foreign case remains unavailable', flush=True)


def delayed_switch():
    with fixture() as (origin, _backend, _actor, _workspace), sync_playwright() as p:
        options = {'executable_path': os.environ['ULADIM_CHROMIUM']} if os.environ.get('ULADIM_CHROMIUM') else {}
        browser = p.chromium.launch(**options)
        try:
            page = browser.new_page()
            login(page, origin)
            # Control sync response order while exercising the real workspace
            # picker, refresh queue, readSpace and renderer.
            page.evaluate("""() => {
                window.focusOriginalCall = call;
                window.focusSyncResolvers = {};
                state.space = 'A';
                state.spaces = [{id:'A', name:'Space A'}, {id:'B', name:'Space B'}];
                state.syncSpace = null;
                state.records = [];
                call = async path => {
                    if (path === 'spaces') return {spaces:state.spaces};
                    if (path.startsWith('roster')) return {};
                    if (path.startsWith('sync?')) return new Promise(resolve => {
                        focusSyncResolvers[path.includes('workspace=A') ? 'A' : 'B'] = resolve;
                    });
                    return focusOriginalCall(path);
                };
                refresh().then(render);
            }""")
            page.wait_for_function('!!window.focusSyncResolvers.A')
            page.evaluate('render()')
            page.locator('select.workspace').select_option('B')
            page.evaluate("""() => focusSyncResolvers.A({
                records:[{id:'a-task', kind:'task', data:{title:'ONLY SPACE A SECRET',
                    completed:0, assignment:'any', assignees:[], review:0}}],
                cursor:1, epoch:'test', more:false
            })""")
            page.wait_for_function('!!window.focusSyncResolvers.B')
            pending = page.evaluate("""() => ({
                space:state.space, syncSpace:state.syncSpace,
                records:state.records.map(record => record.id),
                leaked:document.body.innerText.includes('ONLY SPACE A SECRET')
            })""")
            assert pending['space'] == 'B', pending
            assert pending['syncSpace'] != 'A' and not pending['records'] and not pending['leaked'], pending
            page.evaluate("""() => focusSyncResolvers.B({
                records:[{id:'b-task', kind:'task', data:{title:'ONLY SPACE B TASK',
                    completed:0, assignment:'any', assignees:[], review:0}}],
                cursor:1, epoch:'test', more:false
            })""")
            page.wait_for_function("state.syncSpace === 'B' && state.syncState === 'read'")
            assert page.get_by_text('ONLY SPACE B TASK', exact=True).count() > 0
            assert page.get_by_text('ONLY SPACE A SECRET', exact=True).count() == 0
        finally:
            browser.close()
    print('PASS: delayed old workspace sync cannot render after workspace selection')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    options = {'executable_path': os.environ['ULADIM_CHROMIUM']} if os.environ.get('ULADIM_CHROMIUM') else {}
    with fixture() as (origin, backend, actor, workspace), sync_playwright() as p:
        browser = p.chromium.launch(**options)
        print('Chromium', browser.version, flush=True)
        page = browser.new_page(viewport={'width': 820, 'height': 900}, service_workers='block',
                                locale='ru-RU', reduced_motion='reduce')
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        workspace_history(page, origin, backend, actor, workspace, args.baseline, args.output)
        recovery_history(page, origin, backend, actor, args.baseline, args.output)
        assert not errors, errors
        browser.close()
    if args.baseline:
        raise SystemExit(1)
    delayed_switch()


if __name__ == '__main__':
    main()
