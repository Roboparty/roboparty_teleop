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
