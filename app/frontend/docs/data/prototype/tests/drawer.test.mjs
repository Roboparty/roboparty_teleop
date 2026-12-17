import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import test from 'node:test';

// 复用前端已锁定的 jsdom, 加载与浏览器预览相同的 HTML 和脚本.
const require = createRequire(new URL('../../../../web/package.json', import.meta.url));
const { JSDOM } = require('jsdom');
const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');

function preview(t) {
  const { window } = new JSDOM(read('../index.html'), { url: 'http://localhost/#/data', runScripts: 'outside-only' });
  t.after(() => window.close());
  window.matchMedia = () => Object.assign(new window.EventTarget(), { matches: false });
  window.structuredClone = structuredClone;
  window.ResizeObserver = class { observe() {} };
  window.CSS = { escape: s => s }; // 测试使用的 data-k 无需转义
  window.eval(read('../../../side-nav/prototype/side-nav.js'));
  window.eval(read('../data.bundle.js'));
  const doc = window.document;
  const $ = selector => doc.querySelector(selector);
  const key = key => doc.activeElement.dispatchEvent(new window.KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
  return { doc, $, key, drawer: $('#dp-drawer') };
}

test('detail drawer is a modal sheet over a dimmed page and closes from the backdrop', t => {
  const { doc, $, key, drawer } = preview(t);
  const row = $('#dp-rows .dp-row');
  row.focus();
  key('Enter');
  const check = open => {
    assert.equal(drawer.hidden, !open);
    assert.equal($('#dp-scrim').hidden, !open);
    assert.equal(drawer.getAttribute('role'), 'dialog');
    assert.equal(drawer.getAttribute('aria-modal'), open ? 'true' : null);
    for (const region of ['.app-header', '#side-nav', '#dp-main']) assert.equal(Boolean($(region).inert), open);
    assert.equal($('#demo').hidden, open);
    assert.equal(doc.documentElement.classList.contains('is-modal-open'), open);
  };
  check(true);
  assert.equal(doc.getElementById(drawer.getAttribute('aria-labelledby')).textContent, row.dataset.id);
  assert.equal(doc.activeElement.dataset.k, 'dr-close');
  key('/');
  assert.equal(doc.activeElement.dataset.k, 'dr-close');
  $('#dp-scrim').click();
  check(false);
  assert.equal(doc.activeElement.dataset.id, row.dataset.id);
  key('/');
  assert.equal(doc.activeElement.dataset.k, 'tb-search');
});

test('closing a nested confirmation keeps the drawer modal until it closes', t => {
  const { doc, $, key, drawer } = preview(t);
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
