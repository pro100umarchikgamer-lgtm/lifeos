import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

const shell = readFileSync(new URL('../backend/webassets/app/telegram-shell.js', import.meta.url), 'utf8');

function launch(width = 390, height = 844) {
  const dataset = { telegramMini: 'true' };
  const styles = new Map();
  const document = new EventTarget();
  document.documentElement = { dataset, style: { setProperty: styles.set.bind(styles) } };
  const windowEvents = new EventTarget();
  const visualViewport = new EventTarget();
  visualViewport.height = height;
  const host = {
    URLSearchParams,
    location: new URL('https://uladim.example/app?telegram=1'),
    document,
    visualViewport,
    innerWidth: width,
    innerHeight: height,
    screen: { orientation: { angle: 0 } },
    addEventListener: windowEvents.addEventListener.bind(windowEvents),
    requestAnimationFrame: callback => callback(),
    TelegramWebviewProxy: { postEvent() {} },
  };
  runInNewContext(shell, host);

  return {
    styles,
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
