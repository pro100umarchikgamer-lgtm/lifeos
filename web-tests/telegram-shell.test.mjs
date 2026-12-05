import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

const shell = readFileSync(new URL('../backend/webassets/app/telegram-shell.js', import.meta.url), 'utf8');

function launch(width = 390, height = 844, { hash = '', parent = null, previousState = null } = {}) {
  const dataset = { telegramMini: 'true' };
  const styles = new Map();
  const document = new EventTarget();
  document.documentElement = { dataset, style: { setProperty: styles.set.bind(styles) } };
  const windowEvents = new EventTarget();
  const visualViewport = new EventTarget();
  visualViewport.height = height;
  const host = {
    URLSearchParams,
    location: new URL('https://uladim.example/app?telegram=1' + hash),
    history: { state: previousState, replaceState(state, _title, url) { this.state = state; host.location = new URL(url, host.location); } },
    parent,
    URL,
    document,
    visualViewport,
    innerWidth: width,
    innerHeight: height,
    screen: { orientation: { angle: 0 } },
    addEventListener: windowEvents.addEventListener.bind(windowEvents),
    requestAnimationFrame: callback => callback(),
    TelegramWebviewProxy: parent ? undefined : { postEvent() {} },
  };
  runInNewContext(shell, host);

  return {
    styles,
    host,
    windowEvents,
    keyboard: () => dataset.telegramKeyboard === 'true',
    focus(editable) {
      document.activeElement = editable ? { matches: () => true } : null;
      document.dispatchEvent(new Event(editable ? 'focusin' : 'focusout'));
    },
    resize(innerHeight, visualHeight = innerHeight, innerWidth = host.innerWidth, angle = host.screen.orientation.angle) {
      host.innerHeight = innerHeight;
      host.innerWidth = innerWidth;
      host.screen.orientation.angle = angle;
      visualViewport.height = visualHeight;
      windowEvents.dispatchEvent(new Event('resize'));
    },
    native(name, payload) {
      host.Telegram.WebView.receiveEvent(name, payload);
    },
  };
}

test('detects a keyboard when both browser viewports shrink during editing', () => {
  const shell = launch();
  shell.focus(true);
  shell.resize(780);
  assert.equal(shell.keyboard(), false);
  shell.resize(720);
  assert.equal(shell.keyboard(), true);
  shell.resize(420);
  assert.equal(shell.styles.get('--telegram-visible-height'), '420px');

  shell.focus(false);
  assert.equal(shell.keyboard(), false);
  shell.focus(true);
  assert.equal(shell.keyboard(), true);
  shell.resize(844);
  assert.equal(shell.keyboard(), false);
});

test('accepts visual-only keyboard resize without changing Telegram safe areas', () => {
  const shell = launch();
  shell.native('safe_area_changed', { top: 21, bottom: 20 });
  shell.native('content_safe_area_changed', { top: 9, bottom: 4 });
  shell.focus(true);
  shell.resize(844, 420);
  assert.equal(shell.keyboard(), true);
  assert.equal(shell.styles.get('--telegram-visible-height'), '420px');
  assert.equal(shell.styles.get('--telegram-top'), '30px');
  assert.equal(shell.styles.get('--telegram-bottom'), '24px');
});

test('does not infer a keyboard from tablet focus, rotation or native compact height alone', () => {
  const shell = launch(834, 1194);
  shell.resize(980);
  shell.focus(true);
  assert.equal(shell.keyboard(), false);
  shell.native('viewport_changed', { height: 600, is_state_stable: true });
  assert.equal(shell.keyboard(), false);
  assert.equal(shell.styles.get('--telegram-visible-height'), '600px');

  shell.resize(834, 834, 834, 90);
  assert.equal(shell.keyboard(), false);
  shell.resize(794, 794, 1154, 90);
  assert.equal(shell.keyboard(), false);
  shell.resize(770, 770, 1154, 90);
  assert.equal(shell.keyboard(), false);
  shell.resize(590, 590, 1154, 90);
  assert.equal(shell.keyboard(), true);
});


test('removes launch proof from the URL and transfers it once without retaining it in history', () => {
  const proof = 'user=fixture&auth_date=123&signature=test';
  const { host } = launch(390, 844, { hash: '#tgWebAppData=' + encodeURIComponent(proof) });
  assert.equal(host.location.hash, '');
  assert.equal(host.UladimTelegramShell.signedLaunch, true);
  assert.equal(JSON.stringify(host.history.state), '{"uladimTelegramLaunch":true}');
  assert.equal(host.UladimTelegramShell.takeLaunchData(), proof);
  assert.equal(host.UladimTelegramShell.takeLaunchData(), '');
  assert.equal(host.UladimTelegramShell.url('pair', 'ru'), 'https://uladim.example/app?view=account&section=notifications&lang=ru');
  const reload = launch(390, 844, { previousState: host.history.state }).host.UladimTelegramShell;
  assert.equal(reload.signedLaunch, true);
  assert.equal(reload.takeLaunchData(), '');
});

test('hands a fresh native launch to the app when Telegram reuses the same document', () => {
  const { host, windowEvents } = launch();
  const received = [];
  host.UladimTelegramShell.onLaunch(() => received.push(host.UladimTelegramShell.takeLaunchData()));
  for (const proof of ['user=fixture&auth_date=123&signature=first', 'user=fixture&auth_date=124&signature=second']) {
    host.location.hash = '#tgWebAppData=' + encodeURIComponent(proof);
    windowEvents.dispatchEvent(new Event('hashchange'));
    assert.equal(received.at(-1), proof);
    assert.equal(host.location.hash, '');
    assert.equal(host.UladimTelegramShell.signedLaunch, true);
    assert.equal(JSON.stringify(host.history.state), '{"uladimTelegramLaunch":true}');
    assert.equal(host.UladimTelegramShell.takeLaunchData(), '');
  }
  host.location.hash = '#content';
  windowEvents.dispatchEvent(new Event('hashchange'));
  assert.equal(received.length, 2);
  assert.equal(host.location.hash, '#content');
});

test('duplicate and oversized launch parameters do not reach the exchange', () => {
  for (const hash of ['#tgWebAppData=user%3D1&tgWebAppData=user%3D2', '#tgWebAppData=user%3D' + 'a'.repeat(16384)]) {
    const { host } = launch(390, 844, { hash });
    assert.equal(host.UladimTelegramShell.suppliedLaunch, true);
    assert.equal(host.UladimTelegramShell.takeLaunchData(), '');
    assert.equal(host.location.hash, '');
  }
});

test('only the official frame parent can drive the viewport or receive shell events', () => {
  const posts = [];
  const parent = { postMessage: (body, target) => posts.push([JSON.parse(body), target]) };
  const { host, styles, windowEvents } = launch(390, 844, { parent });
  function update(origin, source) {
    const event = Object.assign(new Event('message'), { origin, source, data: JSON.stringify({ eventType: 'viewport_changed', eventData: { height: 622 } }) });
    windowEvents.dispatchEvent(event);
  }
  update('https://unrelated.example', parent);
  update('https://web.telegram.org', {});
  assert.equal(styles.get('--telegram-visible-height'), '844px');
  update('https://web.telegram.org', parent);
  assert.equal(styles.get('--telegram-visible-height'), '622px');
  host.UladimTelegramShell.close();
  assert.deepEqual(posts, [[{ eventType: 'web_app_close', eventData: {} }, 'https://web.telegram.org']]);
});
