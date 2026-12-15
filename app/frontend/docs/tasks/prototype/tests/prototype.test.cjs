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
  let current = new URL(url);
  const location = {
    get hash() { return current.hash; },
    set hash(value) { current.hash = value; },
    get search() { return current.search; },
  };
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, {
      innerHTML: '', hidden: false, dataset: {},
      classList: { toggle() {}, remove() {} },
      addEventListener(type, handler) { handlers.set(`${id}:${type}`, handler); },
      querySelector() { return null; },
    });
    return nodes.get(id);
  };
  const document = {
    body: node('body'), activeElement: null,
    getElementById: node,
    addEventListener(type, handler) { handlers.set(type, handler); },
  };
  const context = vm.createContext({
    document, location,
    history: { replaceState(_state, _title, value) { current = new URL(value, current); } },
    URLSearchParams, structuredClone, console, Date, Set, Map,
    setTimeout: (fn) => setTimeout(fn, 0), clearTimeout,
    innerWidth: 1280,
    matchMedia: () => ({ matches: false }),
    CSS: { escape: (value) => value },
    addEventListener(type, handler) { listeners.set(type, handler); },
    createBrand() {}, createSideNav() { return { setCurrent() {} }; },
  });
  context.window = context;
  const run = (file) => vm.runInContext(fs.readFileSync(path.join(__dirname, '..', file), 'utf8'), context, { filename: file });
  run('mock-backend.js');
  return { context, run, nodes, handlers, listeners, location, backend: context.TasksMock };
}
const tick = () => new Promise((resolve) => setTimeout(resolve, 10));
const detailHtml = (app) => app.nodes.get('tk-detail').innerHTML;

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
  assert.match(app.nodes.get('tk-list').innerHTML, /aria-checked="true"[^>]*data-tab="todo"/);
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
  assert.match(app.nodes.get('tk-list').innerHTML, /aria-checked="true"[^>]*data-tab="all"/);
});

test('filter changes and task-state pushes choose from the visible result', () => {
  const app = load();
  app.run('view.js');
  const view = app.context.TasksView.mount({ onNavigate() {} });
  app.backend.demoEvent('complete_selected', view.selected());
  assert.notEqual(view.selected(), 't_pick_cup');
  const target = { dataset: { act: 'tab', tab: 'done' }, closest(selector) { return selector === '[data-act]' ? this : null; } };
  app.handlers.get('click')({ target });
  assert.equal(app.backend.detail(view.selected()).tab, 'done');
  assert.equal(app.location.hash, `#/tasks/${view.selected()}`);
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
