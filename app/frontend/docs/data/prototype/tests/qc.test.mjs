import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import test from 'node:test';
import { initialState } from '../mock/presets.js';

const require = createRequire(new URL('../../../../web/package.json', import.meta.url));
const { JSDOM } = require('jsdom');
const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');

function preview(t, id) {
  const { window } = new JSDOM(read('../index.html'), { url: `http://localhost/#/data/${id}/qc`, runScripts: 'outside-only' });
  t.after(() => window.close());
  window.matchMedia = () => Object.assign(new window.EventTarget(), { matches: false });
  window.structuredClone = structuredClone;
  window.ResizeObserver = class { observe() {} };
  window.CSS = { escape: s => s };
  window.scrollTo = () => {};
  // 手动交付 mock 的延迟响应, 精确覆盖提交后立即导航的顺序.
  const responses = [];
  const setTimeout = window.setTimeout.bind(window);
  window.setTimeout = (callback, ms, ...args) => {
    if (ms !== 160) return setTimeout(callback, ms, ...args);
    responses.push(() => callback(...args));
    return 0;
  };
  window.eval(read('../../../side-nav/prototype/side-nav.js'));
  window.eval(read('../data.bundle.js'));
  return {
    window,
    $: selector => window.document.querySelector(selector),
    async respond() {
      while (responses.length) {
        responses.shift()();
        await Promise.resolve();
      }
    },
  };
}

for (const destination of ['current workspace', 'list', 'other workspace']) {
  test(`preview QC save response preserves ${destination}`, async t => {
    const recordings = initialState().facts.filter(f => f.raw && f.replay && f.robot && !f.replay.warnings.length);
    const [first, second] = recordings;
    const { window, $, respond } = preview(t, first.id);
    await respond();
    const operator = $('[data-k="qc-operator"]');
    operator.value = 'review';
    operator.dispatchEvent(new window.Event('input', { bubbles: true }));
    assert.equal($('[data-k="qc-save"]').disabled, false);
    $('[data-act="qc-form"]').dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }));
    assert.equal($('[data-k="qc-save"]').disabled, true);
    if (destination === 'list') $('[data-k="qc-back"]').click();
    if (destination === 'other workspace') {
      window.location.hash = `#/data/${second.id}/qc`;
      window.dispatchEvent(new window.Event('hashchange'));
    }
    await respond();
    if (destination === 'current workspace') {
      assert.match($('.qc-saved').textContent, /已保存.*合格/);
      assert.equal($('[data-k="qc-save"]').disabled, false);
    } else {
      assert.equal($('.qc-saved'), null);
      assert.equal($('#dp-toast').textContent, '');
      if (destination === 'list') assert.equal($('#dp-main').hidden, false);
      else assert.ok($('#qc-top').textContent.includes(second.id));
    }
  });
}
