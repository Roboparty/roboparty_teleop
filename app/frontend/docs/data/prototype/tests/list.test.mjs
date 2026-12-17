import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import test from 'node:test';
import { countBadge } from '../view/dom.js';

// 复用前端已锁定的 jsdom, 加载与浏览器预览相同的 HTML 和脚本.
const require = createRequire(new URL('../../../../web/package.json', import.meta.url));
const { JSDOM } = require('jsdom');
const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');

function preview(t, hash = '#/data') {
  const { window } = new JSDOM(read('../index.html'), { url: `http://localhost/${hash}`, runScripts: 'outside-only' });
  t.after(() => window.close());
  window.matchMedia = () => Object.assign(new window.EventTarget(), { matches: false });
  window.structuredClone = structuredClone;
  window.ResizeObserver = class { observe() {} };
  window.CSS = { escape: s => s };
  window.Element.prototype.scrollIntoView = () => {};
  window.eval(read('../../../side-nav/prototype/side-nav.js'));
  window.eval(read('../data.bundle.js'));
  return { doc: window.document, $: s => window.document.querySelector(s) };
}

test('count badges cap at 99+ and keep the exact number for hover and screen readers', () => {
  assert.equal(countBadge(7), '<span class="dp-num tnum">7</span>');
  assert.equal(countBadge(99), '<span class="dp-num tnum">99</span>');
  const big = countBadge(128, 'dp-num--tab');
  assert.match(big, /title="128"/);
  assert.match(big, /<span aria-hidden="true">99\+<\/span><span class="sr-only">128<\/span>/);
});

test('the overview chip is the only indicator of a sub-filter; the toolbar does not repeat it', t => {
  const { $ } = preview(t);
  const chip = $('[data-k="ov-transfer"]');
  chip.click();
  assert.equal($('[data-k="ov-transfer"]').getAttribute('aria-pressed'), 'true');
  assert.equal($('#dp-tb [data-act="subfilter"]'), null);
  assert.equal($('#dp-tb .dp-chip'), null);
  $('[data-k="ov-transfer"]').click();
  assert.equal($('[data-k="ov-transfer"]').getAttribute('aria-pressed'), 'false');
});

test('bulk buttons do not repeat the selected count', t => {
  const { $ } = preview(t);
  $('#dp-rows .dp-check:not([disabled])').click();
  assert.match($('.dp-bulk__count').textContent, /已选\s*1\s*项/);
  assert.equal($('[data-k="bk-transfer"]').textContent.trim(), '回传选中');
  assert.equal($('[data-k="bk-cleanup"]').textContent.trim(), '清理…');
});

test('progress cells: a fully archived recording is four plain done cells, the header names each step', t => {
  const { $ } = preview(t, '#/data?tab=all');
  const row = $('#dp-rows [data-id$="_ab81"]');
  const segs = [...row.querySelectorAll('.dp-cell-seg')].map(s => s.className);
  assert.deepEqual(segs, Array(4).fill('dp-cell-seg is-done'));
  assert.deepEqual([...$('#dp-head .dp-cells--head').children].map(e => e.textContent), ['保存', '回传', '质检', '归档']);
  assert.equal($('[data-act="suggest-cleanup"]'), null);
});

test('batch filter is an iOS pop-up menu: opens on the current item, picks with a click and returns focus', t => {
  const { doc, $ } = preview(t, '#/data?tab=all');
  const btn = $('[data-k="tb-batch"]');
  assert.equal(btn.getAttribute('aria-haspopup'), 'menu');
  assert.equal($('select'), null);
  btn.click();
  const items = [...doc.querySelectorAll('.ios-menu [role="menuitemradio"]')];
  assert.ok(items.length > 2);
  assert.equal(doc.activeElement.getAttribute('aria-checked'), 'true');
  const pick = items[1];
  const id = pick.dataset.batch;
  pick.click();
  assert.equal($('.ios-menu'), null);
  assert.match(doc.defaultView.location.hash, new RegExp(`batch=${id}`));
  assert.equal(doc.activeElement.dataset.k, 'tb-batch');
});

test('location filter is a segmented control and arrow keys move the selection', t => {
  const { doc, $ } = preview(t);
  const cur = $('.dp-loc [aria-checked="true"]');
  assert.equal(cur.dataset.loc, 'all');
  cur.focus();
  cur.dispatchEvent(new doc.defaultView.KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
  assert.equal($('.dp-loc [aria-checked="true"]').dataset.loc, 'local');
  assert.equal(doc.activeElement.dataset.k, 'loc-local');
});

test('dialogs and the drawer use the capture title-bar close button and keep one full-width primary action', t => {
  const { $ } = preview(t, '#/data?tab=all');
  $('#dp-rows [data-action="cleanup"]').closest('.dp-row').click();
  assert.ok($('[data-k="dr-close"]').classList.contains('head-btn'));
  $('#dp-drawer [data-action="cleanup"]').click();
  assert.ok($('[data-k="dlg-close"]').classList.contains('head-btn'));
  const foot = [...$('.modal__foot').children];
  assert.equal(foot.length, 1);
  assert.ok(foot[0].classList.contains('btn--block'));
});

for (const batch of ['1214 下午场', 'b_1214_pm']) {
  test(`capture batch URL selects rows and the current menu item for ${batch}`, t => {
    const { doc, $ } = preview(t, '#/data?tab=pending&batch=' + encodeURIComponent(batch));
    const rows = [...doc.querySelectorAll('#dp-rows .dp-row:not(.dp-row--derived)')];
    assert.ok(rows.length);
    assert.ok(rows.every(row => row.textContent.includes('1214 下午场')));
    assert.match($('[data-k="tb-batch"]').textContent, /1214 下午场/);
    $('[data-k="tb-batch"]').click();
    assert.equal($('[data-k="tb-batch-b_1214_pm"]').getAttribute('aria-checked'), 'true');
    assert.equal(doc.activeElement.dataset.k, 'tb-batch-b_1214_pm');
  });
}
