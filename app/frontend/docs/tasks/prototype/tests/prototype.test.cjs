/* Dependency-free regression tests for the static prototype. Run with node --test tests/*.test.cjs. */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function load(url = 'http://prototype.test/index.html?demo=0') {
  const nodes = new Map();
  const handlers = new Map();
  const listeners = new Map();
  let brandOptions;
  const replacements = [];
  const nav = { options: null, current: null };
  const media = { matches: false, addEventListener(type, fn) { listeners.set(`media:${type}`, fn); } };
  let current = new URL(url);
  const location = {
    get hash() { return current.hash; },
    set hash(value) { current.hash = value; },
    get search() { return current.search; },
  };
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, {
      innerHTML: '', hidden: false, dataset: {}, attributes: new Map(),
      classList: {
        classes: new Set(),
        toggle(name, value) { if (value) this.classes.add(name); else this.classes.delete(name); },
        contains(name) { return this.classes.has(name); },
      },
      contains() { return false; },
      setAttribute(name, value) { this.attributes.set(name, value); },
      removeAttribute(name) { this.attributes.delete(name); },
      addEventListener(type, handler) { handlers.set(`${id}:${type}`, handler); },
      querySelector() { return null; },
    });
    return nodes.get(id);
  };
  const document = {
    body: node('body'), documentElement: node('html'), activeElement: null,
    getElementById: node,
    addEventListener(type, handler) { handlers.set(type, handler); },
  };
  const context = vm.createContext({
    document, location,
    history: { replaceState(_state, _title, value) { replacements.push(value); current = new URL(value, current); } },
    URLSearchParams, structuredClone, console, Date, Set, Map,
    setTimeout: (fn) => setTimeout(fn, 0), clearTimeout,
    innerWidth: 1280,
    matchMedia: () => media,
    CSS: { escape: (value) => value },
    addEventListener(type, handler) { listeners.set(type, handler); },
    createBrand(_root, options) { brandOptions = options; },
    createSideNav(_root, options) {
      nav.options = options;
      nav.current = options.current;
      return { setCurrent(id) { nav.current = id; } };
    },
  });
  context.window = context;
  const run = (file) => vm.runInContext(fs.readFileSync(path.join(__dirname, '..', file), 'utf8'), context, { filename: file });
  run('mock-backend.js');
  function click(act, data = {}) {
    const target = { dataset: { act, ...data }, closest(selector) { return selector === '[data-act]' ? this : null; } };
    handlers.get('click')({ target, preventDefault() {} });
  }
  return { context, run, nodes, handlers, listeners, location, media, click, replacements, nav, backend: context.TasksMock, get brandOptions() { return brandOptions; } };
}
const tick = () => new Promise((resolve) => setTimeout(resolve, 10));
const detailHtml = (app) => app.nodes.get('tk-detail').innerHTML;
const listIds = (app) => [...app.nodes.get('tk-list').innerHTML.matchAll(/data-act="pick" data-id="([^"]+)"/g)].map((m) => m[1]);

test('search keeps list, detail, URL and selected command consistent', async () => {
  const app = load();
  app.run('view.js');
  const view = app.context.TasksView.mount({ onNavigate() {} });
  assert.equal(view.selected(), 't_pick_cup');
  app.handlers.get('input')({ target: { id: 'tk-search', value: '折叠' } });
  await tick();
  assert.equal(view.selected(), 't_fold_towel');
  assert.equal(app.location.hash, '#/tasks/t_fold_towel');
  assert.match(detailHtml(app), /折叠毛巾/);
  assert.match(app.nodes.get('tk-list').innerHTML, /aria-selected="true"[^>]*data-tab="todo"/);
  await app.backend.selectTask(view.selected());
  assert.equal(app.backend.summary().batch.taskId, 't_fold_towel');
});

test('search with no results clears detail, command and URL', async () => {
  const app = load();
  app.run('view.js');
  const view = app.context.TasksView.mount({ onNavigate() {} });
  app.handlers.get('input')({ target: { id: 'tk-search', value: 'no-such-task' } });
  await tick();
  assert.equal(view.selected(), null);
  assert.equal(app.location.hash, '#/tasks');
  assert.doesNotMatch(detailHtml(app), /data-act="primary"/);
});

test('explicit deep links select completed tasks and switch to all', () => {
  const app = load('http://prototype.test/index.html?demo=0#/tasks/t_stack_blocks');
  app.run('view.js');
  const view = app.context.TasksView.mount({ onNavigate() {} });
  assert.equal(view.selected(), 't_stack_blocks');
  assert.match(app.nodes.get('tk-list').innerHTML, /aria-selected="true"[^>]*data-tab="all"/);
});

test('filter changes and task-state pushes choose from the visible result', () => {
  const app = load();
  app.run('view.js');
  const view = app.context.TasksView.mount({ onNavigate() {} });
  app.backend.demoEvent('complete_selected', view.selected());
  assert.notEqual(view.selected(), 't_pick_cup');
  app.click('tab', { tab: 'done' });
  assert.equal(app.backend.detail(view.selected()).tab, 'done');
  assert.equal(app.location.hash, `#/tasks/${view.selected()}`);
});

test('report filter finds rejected batches across task tabs and clears search', async () => {
  for (const id of ['t_pick_cup', 't_hand_over', 't_press_button']) {
    const app = load();
    app.run('view.js');
    const view = app.context.TasksView.mount({ onNavigate() {} });
    app.backend.demoEvent('reject_report', id);
    if (id === 't_pick_cup') app.backend.demoEvent('complete_selected', id);
    app.handlers.get('input')({ target: { id: 'tk-search', value: '折叠' } });
    await tick();
    assert.equal(app.backend.summary().counts.pendingBatches, 1);
    app.click('filter', { flag: 'report' });
    assert.equal(view.selected(), id);
    assert.equal(listIds(app).join(), id);
    assert.equal(app.location.hash, `#/tasks/${id}`);
    const tab = id === 't_press_button' ? 'todo' : 'all';
    assert.match(app.nodes.get('tk-list').innerHTML, new RegExp(`aria-selected="true"[^>]*data-tab="${tab}"`));
    // Retry is an action (small secondary button, as on the data page); the data-page entry stays a link.
    assert.match(detailHtml(app), /class="btn btn--secondary btn--sm" type="button" data-act="retry"[^>]*>重新上报</);
  }
});

test('empty todo exposes one trial action across breakpoints, not for an empty search', async () => {
  const app = load();
  app.backend.reset('empty');
  app.run('view.js');
  let page;
  app.context.TasksView.mount({ onNavigate(id) { page = id; } });
  const list = app.nodes.get('tk-list');
  const trial = /data-act="trial"/;
  assert.match(detailHtml(app), trial);
  assert.doesNotMatch(list.innerHTML, trial);
  app.media.matches = true;
  app.listeners.get('media:change')();
  assert.match(list.innerHTML, trial);
  assert.doesNotMatch(detailHtml(app), trial);
  app.handlers.get('input')({ target: { id: 'tk-search', value: 'no-match' } });
  await tick();
  assert.doesNotMatch(list.innerHTML + detailHtml(app), trial);
  app.click('clear-filters');
  app.backend.setOperator(false);
  // Not available: still focusable, the reason is in the title (data-page actionBtn).
  assert.match(list.innerHTML, /data-act="trial"[^>]*aria-disabled="true" title="只读观看: 接管操作后可体验一段"/);
  app.backend.setOperator(true);
  app.click('trial');
  // Processing: disabled.
  assert.match(list.innerHTML, /data-act="trial"[^>]* disabled/);
  await tick();
  assert.equal(page, 'capture');
  assert.equal(app.backend.summary().batch.trial, true);
});

test('same-task updates preserve reading position and focus; switching tasks resets both', () => {
  const app = load();
  app.run('view.js');
  app.context.TasksView.mount({ onNavigate() {} });
  const detail = app.nodes.get('tk-detail');
  const doc = app.context.document;
  // 模拟 innerHTML 替换时旧滚动容器和焦点失效. 实际布局与 Tab 顺序仍由浏览器验证.
  function control(k) { return { dataset: { k }, focus() { doc.activeElement = this; } }; }
  let body = { scrollTop: 162 }, copy = control('copy'), title = control();
  detail.contains = (el) => el === copy || el === title;
  detail.querySelector = (selector) => {
    if (selector === '.panel__body') return body;
    if (selector === '#tk-detail-title') return title;
    if (selector.startsWith('[data-k="copy"]')) return copy;
    return null;
  };
  Object.defineProperty(detail, 'innerHTML', { set() {
    doc.activeElement = null;
    body = { scrollTop: 0 }; copy = control('copy'); title = control();
  } });
  copy.focus();
  const before = copy;
  app.backend.demoEvent('target_selected', 't_pick_cup');
  assert.notEqual(copy, before);
  assert.equal(body.scrollTop, 162);
  assert.equal(doc.activeElement, copy);
  app.backend.demoEvent('complete_selected', 't_pick_cup');
  assert.equal(body.scrollTop, 0);
  assert.equal(doc.activeElement, title);
});

test('modal drawer isolates the background and releases it on close, resize and navigation', () => {
  const app = load();
  app.media.matches = true;
  app.run('view.js');
  const view = app.context.TasksView.mount({ onNavigate() {} });
  const detail = app.nodes.get('tk-detail');
  const check = (open) => {
    assert.equal(detail.attributes.get('role'), open ? 'dialog' : undefined);
    assert.equal(detail.attributes.get('aria-modal'), open ? 'true' : undefined);
    assert.equal(app.nodes.get('html').classList.contains('is-modal-open'), open);
    for (const id of ['app-header', 'side-nav', 'tk-summary', 'tk-list', 'demo']) assert.equal(app.nodes.get(id).inert, open);
  };
  check(false);
  for (const exit of ['close', 'scrim', 'Escape', 'resize', 'navigate']) {
    app.media.matches = true;
    app.click('pick', { id: 't_pick_cup' });
    check(true);
    if (exit === 'close') app.click('close');
    if (exit === 'scrim') app.handlers.get('tk-scrim:click')();
    if (exit === 'Escape') app.handlers.get('keydown')({ key: 'Escape', preventDefault() {} });
    if (exit === 'resize') { app.media.matches = false; app.listeners.get('media:change')(); }
    if (exit === 'navigate') { app.location.hash = '#/capture'; view.render(); }
    check(false);
    assert.equal(detail.inert, app.media.matches);
  }
});

test('scene and home resolve before initial mount, preserving explicit routes', () => {
  for (const [scene, suffix, expected] of [
    ['in_batch', '', '#/capture'], ['normal', '', '#/tasks/t_pick_cup'],
    ['in_batch', '#/', '#/capture'], ['in_batch', '#/tasks/t_fold_towel', '#/tasks/t_fold_towel'],
  ]) {
    const app = load(`http://prototype.test/index.html?scene=${scene}&demo=0${suffix}`);
    app.run('view.js'); app.run('main.js');
    assert.equal(app.location.hash, expected);
    assert.equal(app.nodes.get('tk').hidden, expected === '#/capture');
  }
});

// Root and unknown routes must resolve before mount can replace the URL with a task selection.
for (const phase of ['initial mount', 'hashchange']) {
  test(`${phase}: root and unknown routes follow backend home`, () => {
    for (const [scene, home, expected] of [
      ['in_batch', 'capture', '#/capture'],
      ['normal', 'tasks', '#/tasks/t_pick_cup'],
      ['empty', 'tasks', '#/tasks'],
    ]) {
      for (const hash of [
        '', '#', '#/', '#/unknown', '#/taskssomething', '#/captureevil',
        '#/datawrong', '#/settingswrong', '#/tasks/t_pick_cup/extra', '#/capture/extra',
      ]) {
        const initialScene = phase === 'initial mount' ? scene : (scene === 'in_batch' ? 'normal' : 'in_batch');
        const app = load(`http://prototype.test/index.html?scene=${initialScene}&demo=0${phase === 'initial mount' ? hash : '#/settings'}`);
        app.run('view.js'); app.run('main.js');
        if (phase === 'hashchange') {
          // Use the latest backend home rather than caching it at startup.
          app.backend.reset(scene);
          app.replacements.length = 0;
          app.location.hash = hash;
          app.listeners.get('hashchange')();
        }
        const label = `${scene} ${JSON.stringify(hash)}`;
        assert.equal(app.backend.summary().home, home, label);
        assert.equal(app.replacements[0], `#/${home}`, label);
        assert.equal(app.location.hash, expected, label);
        if (phase === 'initial mount') assert.equal(app.nav.options.current, home, label);
        assert.equal(app.nav.current, home, label);
        assert.equal(app.context.document.title, `${home === 'capture' ? '采集' : '任务'} · RoboParty 遥操作`, label);
        assert.equal(app.nodes.get('tk').hidden, home !== 'tasks', label);
        assert.equal(app.nodes.get('placeholder').hidden, home === 'tasks', label);
      }
    }
  });

  test(`${phase}: explicit routes preserve pages, task selection and batch queries`, () => {
    for (const scene of ['in_batch', 'normal']) {
      const defaultHref = scene === 'in_batch' ? '#/tasks/t_fold_towel' : '#/tasks/t_pick_cup';
      for (const [hash, page, expected, replacements] of [
        ['#/tasks', 'tasks', defaultHref, [defaultHref]],
        ['#/tasks/t_pick_cup', 'tasks', '#/tasks/t_pick_cup', []],
        ['#/tasks/t_fold_towel', 'tasks', '#/tasks/t_fold_towel', []],
        ['#/tasks/t_stack_blocks', 'tasks', '#/tasks/t_stack_blocks', []],
        ['#/tasks/no-such-task', 'tasks', defaultHref, [defaultHref]],
        ['#/capture', 'capture', '#/capture', []],
        ['#/data', 'data', '#/data', []],
        ['#/data?batch=20261214%20AM', 'data', '#/data?batch=20261214%20AM', []],
        ['#/settings', 'settings', '#/settings', []],
      ]) {
        const app = load(`http://prototype.test/index.html?scene=${scene}&demo=0${phase === 'initial mount' ? hash : '#/settings'}`);
        app.run('view.js'); app.run('main.js');
        if (phase === 'hashchange') {
          app.replacements.length = 0;
          app.location.hash = hash;
          app.listeners.get('hashchange')();
        }
        const label = `${scene} ${hash}`;
        assert.equal(app.location.hash, expected, label);
        assert.deepEqual(app.replacements, replacements, label);
        if (phase === 'initial mount') assert.equal(app.nav.options.current, page, label);
        assert.equal(app.nav.current, page, label);
        assert.equal(app.nodes.get('tk').hidden, page !== 'tasks', label);
        assert.equal(app.nodes.get('placeholder').hidden, page === 'tasks', label);
        if (page === 'tasks') {
          assert.match(app.nodes.get('tk-list').innerHTML, new RegExp(`aria-activedescendant="opt-${expected.split('/').pop()}"`), label);
        }
        if (hash.includes('?batch=')) assert.match(app.nodes.get('placeholder').innerHTML, /20261214 AM/, label);
      }
    }
  });
}

test('brand always navigates to tasks during an active batch', () => {
  const app = load('http://prototype.test/index.html?scene=in_batch&demo=0#/capture');
  app.run('view.js');
  app.run('main.js');
  assert.equal(app.brandOptions.href, '#/tasks');
  assert.equal(app.brandOptions.label, '任务');
  app.brandOptions.onNavigate();
  assert.equal(app.location.hash, '#/tasks');
});

test('read-only and active batches cannot select another task', async () => {
  const { backend } = load();
  backend.reset('readonly');
  assert.equal((await backend.selectTask('t_pick_cup')).ok, false);
  backend.reset('in_batch');
  assert.equal(backend.summary().home, 'capture');
  assert.equal((await backend.selectTask('t_pick_cup')).ok, false);
  assert.equal(backend.detail('t_fold_towel').primary.action, 'goto_capture');
});

test('offline recovery moves pending to platform without changing total', async () => {
  const { backend } = load();
  backend.reset('offline');
  assert.equal(backend.detail('t_pick_cup').progress.settled, 24);
  backend.setPlatformReachable(true);
  await backend.sync();
  const p = backend.detail('t_pick_cup').progress;
  assert.equal(p.platform, 24); assert.equal(p.pending, 0); assert.equal(p.settled, 24);
  await backend.sync();
  assert.equal(backend.detail('t_pick_cup').progress.settled, 24);
});

test('lost acknowledgement is reconciled before retry, with no duplicate count', async () => {
  const { backend } = load();
  backend.reset('ack_lost');
  assert.equal(backend.detail('t_pick_cup').progress.platform, 20);
  assert.equal(backend.detail('t_pick_cup').progress.pending, 4);
  await backend.sync();
  const p = backend.detail('t_pick_cup').progress;
  assert.equal(p.platform, 24); assert.equal(p.pending, 0); assert.equal(p.settled, 24);
  assert.equal(backend.summary().counts.pendingBatches, 0);
  await backend.sync();
  assert.equal(backend.detail('t_pick_cup').progress.platform, 24);
});

test('draft requirements and recording code refresh, old response cannot revert them', async () => {
  const { backend } = load();
  await backend.selectTask('t_pick_cup');
  backend.demoEvent('requirements_selected', 't_pick_cup');
  const b = backend.summary().batch;
  assert.equal(b.code, 'pick_cup_v2');
  assert.equal(b.task.req.maxSec, 30);
  assert.equal(b.task.req.hands, 'left');
  assert.equal(b.task.req.device, 'pico');
  assert.equal(b.taskRevision, 2);
  backend.demoEvent('stale_response', 't_pick_cup');
  assert.equal(backend.summary().batch.code, 'pick_cup_v2');
  assert.equal(backend.detail('t_pick_cup').req.find((r) => r.k === '单段上限').v, '30 秒');
});

test('draft plan refreshes when target changes and completed task unbinds', async () => {
  const { backend } = load();
  await backend.selectTask('t_pick_cup');
  assert.equal(backend.summary().batch.targetCount, 36);
  backend.demoEvent('target_selected', 't_pick_cup');
  assert.equal(backend.summary().batch.targetCount, 56);
  backend.demoEvent('complete_selected', 't_pick_cup');
  const b = backend.summary().batch;
  assert.equal(b.taskId, null); assert.equal(b.code, null); assert.equal(b.metaLocked.length, 0);
});

test('paused draft unbinds while open batches retain their started snapshot', async () => {
  const { backend } = load();
  await backend.selectTask('t_pick_cup');
  backend.demoEvent('pause_selected', 't_pick_cup');
  assert.equal(backend.summary().batch.taskId, null);
  backend.reset('in_batch');
  backend.demoEvent('requirements_selected', 't_fold_towel');
  assert.equal(backend.summary().batch.task.code, 'fold_towel');
  assert.equal(backend.summary().batch.task.req.maxSec, 90);
  backend.demoEvent('pause_selected', 't_fold_towel');
  assert.equal(backend.summary().batch.taskId, 't_fold_towel');
  assert.equal(backend.detail('t_fold_towel').primary.action, 'goto_capture');
});

test('legacy task retains its 24 + 4 progress through first platform sync', async () => {
  const { backend } = load();
  backend.reset('legacy');
  const before = backend.detail('local_pick_cup');
  assert.equal(before.source, 'local');
  assert.equal(before.progress.settled, 28);
  assert.ok(before.flags.some((f) => f.id === 'local'));
  assert.equal(backend.summary().counts.pendingBatches, 0);
  await backend.sync();
  assert.equal(backend.detail('local_pick_cup').progress.settled, 28);
  assert.equal(backend.detail('t_pick_cup').progress.settled, 24);
});

test('rejected injection preserves accepted history and retry counts only once', async () => {
  const { backend } = load();
  backend.demoEvent('reject_report', 't_pick_cup');
  let p = backend.detail('t_pick_cup').progress;
  assert.equal(p.platform, 24); assert.equal(p.rejected, 4);
  await backend.retryReport('b_rejected_1');
  p = backend.detail('t_pick_cup').progress;
  assert.equal(p.platform, 28); assert.equal(p.rejected, 0);
  await backend.retryReport('b_rejected_1');
  assert.equal(backend.detail('t_pick_cup').progress.platform, 28);
});

test('summary counts are status filters over the list, toggled by a second click', () => {
  const app = load();
  app.run('view.js');
  const view = app.context.TasksView.mount({ onNavigate() {} });
  const summary = () => app.nodes.get('tk-summary').innerHTML;
  // The summary bar no longer repeats the 待采集 tab count.
  assert.doesNotMatch(summary(), />待采集</);
  for (const [flag, key] of [['due_soon', 'dueSoon'], ['overdue', 'overdue']]) {
    const hits = app.backend.list().tabs.all.filter((c) => c.flags.some((f) => f.id === flag)).map((c) => String(c.id));
    const hitsCopy = [...hits];
    assert.ok(hits.length > 0, flag);
    assert.equal(app.backend.summary().counts[key], hits.length);
    app.click('filter', { flag });
    assert.deepEqual(listIds(app), hitsCopy);
    assert.ok(hits.includes(view.selected()));
    assert.match(summary(), new RegExp(`data-flag="${flag}"[^>]*aria-pressed="true"`));
    // Tab counts (fixed-width badges) follow the active filter.
    assert.match(app.nodes.get('tk-list').innerHTML, new RegExp(`待采集<span class="dp-num tnum">${hits.length}</span>`));
    app.click('filter', { flag });
    assert.ok(listIds(app).length > hits.length);
    assert.match(summary(), new RegExp(`data-flag="${flag}"[^>]*aria-pressed="false"`));
  }
  // A filter with no hits in the current tab offers to clear it.
  app.click('filter', { flag: 'overdue' });
  app.click('tab', { tab: 'done' });
  assert.equal(listIds(app).length, 0);
  assert.match(app.nodes.get('tk-list').innerHTML, /class="btn btn--secondary" type="button" data-act="clear-filters"[^>]*>清除筛选/);
  app.click('clear-filters');
  assert.doesNotMatch(summary(), /aria-pressed="true"/);
});

test('detail, list and summary follow the capture card language', () => {
  const app = load('http://prototype.test/index.html?demo=0#/tasks/t_pick_cup');
  app.backend.reset('in_batch');
  app.media.matches = true;
  app.run('view.js');
  app.context.TasksView.mount({ onNavigate() {} });
  app.click('pick', { id: 't_pick_cup' });
  const html = detailHtml(app);
  // Hero: title + tags only; code and assignment live in the requirement legend, code with the batch-bar copy button.
  assert.doesNotMatch(html, /panel-hero__sub/);
  assert.match(html, /录制代号[\s\S]*class="res__code">pick_cup<[\s\S]*class="bb-copy"/);
  assert.match(html, /分配人[\s\S]*分配时间/);
  // Footer: secondary entry beside the primary (flow-actions--pair); the primary keeps its action label while blocked.
  assert.match(html, /class="flow-actions flow-actions--pair">[\s\S]*data-k="capture"[\s\S]*>去采集<\/span><\/button>/);
  assert.match(html, /data-act="primary"[^>]*aria-describedby="tk-primary-reason" aria-disabled="true"/);
  assert.doesNotMatch(html, /data-act="primary"[^>]* disabled/);
  // Drawer close is the round head button, like capture closeBtn.
  assert.match(html, /class="head-btn" data-act="close"[^>]*aria-label="关闭详情 \(Esc\)"/);
  // No current-batch side bar on list cards; the tag carries it.
  assert.doesNotMatch(app.nodes.get('tk-list').innerHTML, /is-current/);
  // Summary filters follow the data-page todo bar: status pills with a fixed-width count badge, all three always shown.
  const summary = app.nodes.get('tk-summary').innerHTML;
  assert.equal([...summary.matchAll(/<button type="button" class="sb-pill[^"]*" data-act="filter"[^>]*aria-pressed="false"/g)].length, 3);
  assert.match(summary, /data-flag="overdue"[\s\S]*?<span class="k">已逾期<\/span><span class="dp-num tnum dp-num--warn">/);
  assert.match(summary, /data-flag="due_soon"[\s\S]*?<span class="dp-num tnum dp-num--primary">/);
  assert.doesNotMatch(summary, /class="chip/);
  // List: data-page tabs, small search with the / hint; no task-platform account in the header.
  const list = app.nodes.get('tk-list').innerHTML;
  assert.match(list, /role="tablist"[\s\S]*class="dp-tab is-on" role="tab" aria-selected="true"/);
  assert.match(list, /class="input input--sm" id="tk-search"[^>]*aria-keyshortcuts="\/"/);
  assert.doesNotMatch(app.nodes.get('app-header-status').innerHTML, /tk-acct|>模拟账号</);
  // Blocked states never rename the primary button.
  const cards = app.backend.list().tabs.all;
  for (const id of ['completed', 'paused', 'cancelled']) {
    const card = cards.find((c) => c.status.id === id);
    if (!card) continue;
    const pr = app.backend.detail(card.id).primary;
    assert.equal(pr.label, '去采集', id);
    assert.equal(pr.enabled, false, id);
    assert.ok(pr.reason, id);
  }
});

test('narrow explicit task links open the modal, including completed tasks', () => {
  for (const id of ['t_fold_towel', 't_stack_blocks']) {
    const app = load(`http://prototype.test/index.html?demo=0#/tasks/${id}`);
    app.media.matches = true;
    app.run('view.js'); app.run('main.js');
    const detail = app.nodes.get('tk-detail');
    assert.equal(detail.classList.contains('is-open'), true);
    assert.equal(detail.inert, false);
    assert.equal(detail.attributes.get('aria-modal'), 'true');
    assert.equal(app.nodes.get('tk-list').inert, true);
    app.click('close');
    app.backend.setOperator(false);
    assert.equal(detail.classList.contains('is-open'), false, 'a snapshot refresh must not reopen the drawer');
  }
});

test('narrow capture links reopen the same task after leaving the task page', () => {
  const app = load('http://prototype.test/index.html?demo=0#/tasks/t_fold_towel');
  app.media.matches = true;
  app.run('view.js'); app.run('main.js');
  const detail = app.nodes.get('tk-detail');
  app.location.hash = '#/capture';
  app.listeners.get('hashchange')();
  assert.equal(detail.classList.contains('is-open'), false);
  app.location.hash = '#/tasks/t_fold_towel';
  app.listeners.get('hashchange')();
  assert.equal(detail.classList.contains('is-open'), true);
  assert.equal(detail.inert, false);
  assert.match(detailHtml(app), /折叠毛巾/);
});

test('narrow list selection, filters and searches keep the drawer closed', async () => {
  const app = load('http://prototype.test/index.html?demo=0#/tasks');
  app.media.matches = true;
  app.run('view.js');
  app.context.TasksView.mount({ onNavigate() {} });
  const detail = app.nodes.get('tk-detail');
  assert.equal(detail.classList.contains('is-open'), false);
  app.click('filter', { flag: 'due_soon' });
  assert.equal(detail.classList.contains('is-open'), false);
  app.click('tab', { tab: 'all' });
  app.handlers.get('input')({ target: { id: 'tk-search', value: '折叠' } });
  await tick();
  assert.equal(detail.classList.contains('is-open'), false);
  assert.equal(detail.inert, true);
});

test('disconnected trial is unavailable and its command preserves the batch', async () => {
  for (const scene of ['empty', 'signed_out']) {
    const app = load();
    app.backend.reset(scene);
    app.run('view.js');
    app.context.TasksView.mount({ onNavigate() { assert.fail('a disconnected command must not navigate'); } });
    app.backend.setConnected(false);
    const html = app.nodes.get('tk-list').innerHTML + detailHtml(app);
    assert.match(html, /data-act="trial"[^>]*aria-disabled="true" title="后端连接中断, 正在重连…"/);
    const before = JSON.stringify(app.backend.summary().batch);
    assert.equal((await app.backend.selectTrial()).ok, false);
    assert.equal(JSON.stringify(app.backend.summary().batch), before);
    app.backend.setConnected(true);
    assert.doesNotMatch(app.nodes.get('tk-list').innerHTML + detailHtml(app), /data-act="trial"[^>]*aria-disabled/);
    assert.equal((await app.backend.selectTrial()).ok, true);
  }
  const app = load();
  await app.backend.selectTask('t_pick_cup');
  const before = JSON.stringify(app.backend.summary().batch);
  const request = app.backend.selectTrial();
  app.backend.setConnected(false);
  assert.equal((await request).ok, false, 'disconnect during the command must also reject it');
  assert.equal(JSON.stringify(app.backend.summary().batch), before);
});

test('disconnected retry is unavailable and preserves the rejected report', async () => {
  const app = load();
  app.backend.demoEvent('reject_report', 't_pick_cup');
  app.run('view.js');
  app.context.TasksView.mount({ onNavigate() {} });
  app.backend.setConnected(false);
  assert.match(detailHtml(app), /data-act="retry"[^>]*aria-disabled="true" title="后端连接中断, 正在重连…"/);
  const before = JSON.stringify(app.backend.detail('t_pick_cup'));
  await app.backend.retryReport('b_rejected_1');
  assert.equal(JSON.stringify(app.backend.detail('t_pick_cup')), before);
  app.backend.setConnected(true);
  assert.doesNotMatch(detailHtml(app), /data-act="retry"[^>]*aria-disabled/);
  await app.backend.retryReport('b_rejected_1');
  assert.equal(app.backend.detail('t_pick_cup').progress.platform, 28);
});

test('newly completed tasks sort first and retain their original completion time', async () => {
  const { backend } = load();
  backend.demoEvent('complete_selected', 't_pick_cup');
  const firstTime = backend.list().tabs.done[0]._done;
  assert.equal(backend.list().tabs.done[0].id, 't_pick_cup');
  assert.ok(firstTime > 0);
  await tick();
  backend.demoEvent('complete_selected', 't_fold_towel');
  assert.deepEqual(Array.from(backend.list().tabs.done, (task) => task.id), ['t_fold_towel', 't_pick_cup', 't_stack_blocks']);
  await tick();
  backend.demoEvent('complete_selected', 't_pick_cup');
  assert.equal(backend.list().tabs.done[0].id, 't_fold_towel', 'repeated completion must not move an older task to the top');
  assert.equal(backend.list().tabs.done.find((task) => task.id === 't_pick_cup')._done, firstTime);
  await backend.sync();
  assert.equal(backend.list().tabs.done[0].id, 't_fold_towel');
});
