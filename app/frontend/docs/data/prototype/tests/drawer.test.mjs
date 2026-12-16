import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import test from 'node:test';

// 复用前端已锁定的 jsdom, 加载与浏览器预览相同的 HTML 和脚本.
const require = createRequire(new URL('../../../../web/package.json', import.meta.url));
const { JSDOM } = require('jsdom');
const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');

function preview(t, width) {
  const { window } = new JSDOM(read('../index.html'), { url: 'http://localhost/#/data', runScripts: 'outside-only' });
  t.after(() => window.close());
  const media = new window.EventTarget();
  const resize = w => {
    media.matches = w <= 760;
    media.dispatchEvent(new window.Event('change'));
  };
  resize(width);
  window.matchMedia = query => {
    assert.equal(query, '(max-width: 760px)');
    return media;
  };
  window.structuredClone = structuredClone;
  window.ResizeObserver = class { observe() {} };
  window.CSS = { escape: s => s }; // 测试使用的 data-k 无需转义
  window.eval(read('../../../side-nav/prototype/side-nav.js'));
  window.eval(read('../data.bundle.js'));
  const doc = window.document;
  const $ = selector => doc.querySelector(selector);
  const key = key => doc.activeElement.dispatchEvent(new window.KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
  return { doc, $, key, resize, drawer: $('#dp-drawer') };
}

test('open drawer switches between nonblocking and modal at 760 px without losing the row', t => {
  const { doc, $, key, resize, drawer } = preview(t, 761);
  const row = $('#dp-rows .dp-row');
  row.focus();
  key('Enter');
  const check = modal => {
    assert.equal(drawer.hidden, false);
    assert.equal(drawer.getAttribute('role'), modal ? 'dialog' : 'complementary');
    assert.equal(drawer.getAttribute('aria-modal'), modal ? 'true' : null);
    assert.equal(doc.getElementById(drawer.getAttribute('aria-labelledby')).textContent, row.dataset.id);
    for (const region of ['.app-header', '#side-nav', '#dp-main']) assert.equal(Boolean($(region).inert), modal);
    assert.equal($('#demo').hidden, modal);
    assert.equal(doc.documentElement.classList.contains('is-modal-open'), modal);
  };
  check(false);
  resize(760);
  check(true);
  key('/');
  assert.equal(doc.activeElement.dataset.k, 'dr-close');
  resize(761);
  check(false);
  key('/');
  assert.equal(doc.activeElement.dataset.k, 'tb-search');
});

test('closing a nested confirmation keeps the narrow drawer modal until it closes', t => {
  const { doc, $, key, drawer } = preview(t, 390);
  const row = $('#dp-rows [data-action="cleanup"]').closest('.dp-row');
  row.click();
  assert.equal(doc.activeElement.dataset.k, 'dr-close');
  const trigger = $('#dp-drawer [data-action="cleanup"]');
  trigger.focus();
  trigger.click();
  assert.ok($('.app').inert && $('#dp-overlay').contains(doc.activeElement));
  key('Escape');
  assert.equal($('.app').inert, false);
  assert.ok($('#dp-main').inert && drawer.contains(doc.activeElement));
  assert.equal(doc.activeElement, trigger);
  key('Escape');
  assert.ok(drawer.hidden && !drawer.hasAttribute('aria-modal'));
  assert.equal($('#dp-main').inert, false);
  assert.equal(doc.documentElement.classList.contains('is-modal-open'), false);
  assert.equal(doc.activeElement, $('#dp-rows .dp-row.is-focus'));
  assert.equal(doc.activeElement.dataset.id, row.dataset.id);
});
