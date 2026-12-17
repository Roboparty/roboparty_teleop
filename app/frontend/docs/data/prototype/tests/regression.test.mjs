import test from 'node:test';
import assert from 'node:assert/strict';
import { initialState } from '../mock/presets.js';
import { currentContext, batchRedoCount } from '../mock/context.js';
import { createPlan, checkExecute, runCleanupItem } from '../mock/cleanup.js';
import { runCommand } from '../mock/commands.js';
import { createJob, tickJobs } from '../mock/jobs.js';
import { facts } from '../mock/rules.js';
import { summarize } from '../mock/summary.js';
import { qcView, warningKey } from '../mock/qc.js';
import { replayValid, makeSmoothing } from '../mock/files.js';
import { renderViewer } from '../view/qc-viewer.js';
import { createQc } from '../controller/qc.js';

/** 质检控制器的回放打开函数 (只注入它用到的依赖). */
const replayOpener = (backend, ui, { render, onError }) => createQc({ backend, ui, render, toastError: onError }).openReplay;

const command = (state, name, args) => runCommand({ state, ctx: () => currentContext(state) }, name, args);
const local = (state) => state.facts.find(f => f.raw && f.replay && f.robot && f.session.schema_version === 6);
const planFor = (state, f, scope = 'local', targets = [f.id]) => {
  const { plan, error } = createPlan(state, currentContext(state), scope, targets);
  assert.equal(error, undefined);
  assert.ok(plan.items.length);
  return plan;
};
const ack = plan => plan.risks.filter(r => r.requires_ack).map(r => r.code);
const execute = (state, plan) => command(state, 'cleanup_execute', { planId: plan.plan_id, ack: ack(plan), confirmText: '删除' });

for (const [label, mutate] of [
  ['new viewer', (s, f) => s.viewers.set(f.id, 'viewer-after-plan')],
  ['new recording gate', s => { s.live = { state: 'recording', sessionId: 'another-session' }; }],
  ['new conflicting job', (s, f) => createJob(s, 'smooth', [f.id])],
  ['saving target', (s, f) => { s.allowDuringRecording = true; s.live = { state: 'saving', sessionId: f.id }; }],
]) {
  test(`cleanup rechecks ${label} at admission and deletion`, () => {
    const s = initialState(), f = local(s), plan = planFor(s, f);
    mutate(s, f);
    assert.equal(checkExecute(s, plan.plan_id, ack(plan), '删除').code, 'CLEANUP_BLOCKED');
    assert.equal(runCleanupItem(s, plan, f.id).error.code, 'CLEANUP_BLOCKED');
    assert.ok(f.raw);
  });
}

test('cleanup excludes its own task but rejects viewer acquired while queued', () => {
  for (const block of [false, true]) {
    const s = initialState(), f = local(s), plan = planFor(s, f);
    const result = execute(s, plan);
    assert.equal(result.ok, true);
    if (block) s.viewers.set(f.id, 'late-viewer');
    tickJobs(s, .6);
    const job = s.jobs.find(j => j.id === result.jobId);
    assert.equal(job.state, block ? 'failed' : 'succeeded');
    assert.equal(!!f.raw, block);
  }
});

test('cleanup preserves data on changed fingerprint and requires confirmations', () => {
  const s = initialState(), f = local(s), plan = planFor(s, f);
  assert.equal(checkExecute(s, plan.plan_id, [], 'wrong').code, 'CONFIRM_TEXT');
  assert.equal(checkExecute(s, plan.plan_id, [], '删除').code, 'RISK_NOT_ACKED');
  f.incoming = { bytes: 1 };
  assert.equal(runCleanupItem(s, plan, f.id).error.code, 'DATA_CHANGED');
  assert.ok(f.raw);
});

for (const change of ['offline', 'root', 'host']) test(`robot cleanup rechecks ${change}`, () => {
  const s = initialState(), f = local(s), plan = planFor(s, f, 'robot');
  if (change === 'offline') s.robotOnline = false;
  if (change === 'root') s.remoteRoot += '-other';
  if (change === 'host') s.robotHost = 'another-host';
  assert.equal(execute(s, plan).error.code, 'CLEANUP_BLOCKED');
  assert.ok(f.robot);
});

test('processed cleanup maps task locks to source and permits source viewer', () => {
  const s = initialState(), f = s.facts.find(f => f.derived.length), d = f.derived[0];
  const plan = planFor(s, f, 'processed', [d.id]);
  s.viewers.set(f.id, 'source-viewer');
  const result = execute(s, plan);
  assert.equal(result.ok, true);
  assert.equal(facts(f, currentContext(s)).active.job.id, result.jobId);
  assert.equal(command(s, 'smooth', { id: f.id, sigma_ms: 90, gap_ms: 100 }).error.code, 'LOCKED');
  tickJobs(s, .6);
  assert.equal(f.derived.length, 0);
  assert.ok(f.raw);
  assert.ok(f.replay);
});

test('processed cleanup rechecks conflicts after plan', () => {
  const s = initialState(), f = s.facts.find(f => f.derived.length), d = f.derived[0];
  const plan = planFor(s, f, 'processed', [d.id]);
  createJob(s, 'replay_build', [f.id]);
  assert.equal(runCleanupItem(s, plan, d.id).error.code, 'CLEANUP_BLOCKED');
  assert.equal(f.derived.length, 1);
});

test('cache verifies all inputs, ignores legacy source path and object key order', () => {
  const s = initialState(), f = local(s);
  assert.equal(replayValid(f, s.replayOptions), true);
  f.replay.signature = { source: '/old/path', ...Object.fromEntries(Object.entries(f.replay.signature).reverse()) };
  assert.equal(replayValid(f, s.replayOptions), true);
  for (const [key, value] of Object.entries(s.replayOptions)) {
    assert.equal(replayValid(f, { ...s.replayOptions, [key]: value + 1 }), false, key);
  }
  f.sourceHashes = { 'bag/bag_0.mcap': 'new-content-hash' };
  assert.equal(replayValid(f, s.replayOptions), false);
  assert.equal(qcView(f, currentContext(s), s).l1.items.find(i => i.key === 'report').pass, false);
  assert.equal(summarize(f, currentContext(s)).replay_state, 'stale');
});

test('cache rejects missing signature, edited metadata, size and sha mismatch', () => {
  for (const mutate of [
    f => { delete f.replay.signature; },
    f => { f.session.task = 'changed'; },
    f => { f.replayFile.bytes += 1; },
    f => { f.replayFile.sha256 = 'changed'; },
  ]) {
    const s = initialState(), f = local(s);
    mutate(f);
    assert.equal(replayValid(f, s.replayOptions), false);
  }
});

test('rebuild replaces stale cache and invalidates old confirmations', () => {
  const s = initialState(), f = local(s), old = f.replay;
  s.qcDrafts[f.id] = { acked: { [warningKey(0, 'warning')]: old.rrd_sha256 }, l3: { continuous: true } };
  s.replayOptions.stale_ms += 10;
  assert.equal(command(s, 'replay_open', { id: f.id }).state, 'building');
  tickJobs(s, 4);
  assert.equal(replayValid(f, s.replayOptions), true);
  assert.equal(s.qcDrafts[f.id], undefined);
  assert.notEqual(f.replay.rrd_sha256, old.rrd_sha256);
  assert.equal(command(s, 'replay_open', { id: f.id }).state, 'ready');
});

test('redo is idempotent, survives modeled reload, keeps closed batch and acceptance', () => {
  const s = initialState(), f = s.facts.find(f => f.qc.at(-1)?.conclusion === 'rejected');
  const before = JSON.stringify(f.sheet), batch = s.batches[f.sheet.batchId];
  assert.equal(batch.state, 'closed');
  const result = command(s, 'redo', { id: f.id });
  assert.equal(result.ok, true);
  assert.equal(result.batch_closed, true);
  assert.equal(command(s, 'redo', { id: f.id }).already, true);
  assert.equal(batchRedoCount(s, batch.id), 1);
  assert.equal(JSON.stringify(f.sheet), before);
  assert.equal(f.events.filter(e => e.kind === 'redo_requested').length, 1);
  // 模拟从持久化表重新装载，原型本身不写 SQLite。
  s.redoRequests = JSON.parse(JSON.stringify(s.redoRequests));
  assert.equal(command(s, 'redo', { id: f.id }).already, true);
  const redo = qcView(f, currentContext(s), s).redo_action;
  assert.equal(redo.enabled, false);
  assert.equal(redo.label, '已安排重采');
  assert.equal(batch.state, 'closed');
});

test('field redo and imported sources do not create duplicate requests', () => {
  const s = initialState(), field = s.facts.find(f => f.sheet?.status === 'redo');
  field.qc.push({ revision: 1, conclusion: 'rejected', reason: 'field' });
  assert.equal(batchRedoCount(s, field.sheet.batchId), 1);
  assert.equal(command(s, 'redo', { id: field.id }).error.code, 'FIELD_REDO');
  for (const sheet of [null, { batchId: 'imported', status: 'accepted' }, { batchId: 'missing', status: 'accepted' }]) {
    const f = local(s);
    f.sheet = sheet;
    f.qc.push({ revision: 1, conclusion: 'rejected', reason: 'bad' });
    assert.equal(command(s, 'redo', { id: f.id }).error.code, 'NO_BATCH');
  }
  assert.deepEqual(s.redoRequests, {});
});

test('transfer verification requires host and remote root', () => {
  const s = initialState(), f = local(s);
  assert.equal(facts(f, currentContext(s)).localVerified, true);
  s.remoteRoot += '-other';
  assert.equal(facts(f, currentContext(s)).localVerified, false);
  assert.equal(qcView(f, currentContext(s), s).l1.items.find(i => i.key === 'verified').pass, false);
});

test('new transfer records current configured source', () => {
  const s = initialState(), f = s.facts.find(f => f.robot && !f.raw && f.session.status === 'saved');
  s.remoteRoot += '-other'; s.robotHost = 'new-host';
  assert.equal(command(s, 'transfer', { targets: [f.id] }).ok, true);
  for (let i = 0; i < 30; i++) tickJobs(s, 1);
  assert.equal(f.transfer.remote_root, s.remoteRoot);
  assert.equal(f.transfer.host, s.robotHost);
  assert.equal(facts(f, currentContext(s)).localVerified, true);
});

test('smoothing matches real 16-joint metric schema', () => {
  const report = makeSmoothing('source');
  assert.equal(report.joints.length, 16);
  assert.equal(report.joints[0].joint, 'waist_roll_joint');
  assert.equal(report.joints.at(-1).joint, 'right_wrist_pitch_joint');
  for (const joint of report.joints) {
    assert.deepEqual(Object.keys(joint).sort(), ['joint', 'rms_change_rad', 'max_change_rad', 'raw_max_step_rad', 'smooth_max_step_rad', 'raw_rms_step_rad', 'smooth_rms_step_rad'].sort());
    for (const [key, value] of Object.entries(joint)) if (key !== 'joint') assert.ok(Number.isFinite(value));
  }
});

test('readonly missing cache is stable without auto-open, claim recovers and existing cache works', () => {
  const s = initialState(), f = s.facts.find(f => f.raw && !f.replay && f.session.schema_version === 6);
  s.readOnly = true;
  for (let i = 0; i < 20; i++) {
    const view = qcView(f, currentContext(s), s);
    assert.equal(view.replay.state, 'permission_required');
    assert.match(renderViewer(view, {}), /接管操作并生成回放/);
  }
  assert.equal(s.jobs.length, 0);
  assert.equal(command(s, 'replay_open', { id: local(s).id }).state, 'ready');
  assert.equal(command(s, 'replay_open', { id: f.id }).error.code, 'NOT_OPERATOR');
  assert.equal(command(s, 'claim_operator').ok, true);
  assert.equal(qcView(f, currentContext(s), s).replay.state, 'opening');
  assert.equal(command(s, 'replay_open', { id: f.id }).state, 'building');
  tickJobs(s, 4);
  assert.equal(command(s, 'replay_open', { id: f.id }).state, 'ready');
});

test('multiple processed targets on one source clean independently', () => {
  const s = initialState(), f = s.facts.find(f => f.derived.length);
  f.derived.push({ ...f.derived[0], id: f.id + '_upper_gaussian90ms', sigma: 90 });
  const plan = planFor(s, f, 'processed', f.derived.map(d => d.id));
  const result = execute(s, plan);
  tickJobs(s, .6); tickJobs(s, .6);
  assert.equal(s.jobs.find(j => j.id === result.jobId).state, 'succeeded');
  assert.equal(f.derived.length, 0);
});

test('opening errors hold until explicit retry and stale completions do not update another workspace', async () => {
  let calls = 0, renders = 0, errors = 0;
  const ui = { route: { name: 'qc', id: 'one' }, qc: { id: 'one' } };
  const events = { render: () => { renders++; }, onError: () => { errors++; } };
  const backend = { command: async () => { calls++; return { error: { problem: 'busy' } }; } };
  const open = replayOpener(backend, ui, events);
  for (let i = 0; i < 20; i++) await open();
  assert.equal(calls, 1);
  assert.equal(errors, 1);
  await open({ reset: true });
  assert.equal(calls, 2);
  let finish;
  const pending = { command: () => { calls++; return new Promise(resolve => { finish = resolve; }); } };
  const openPending = replayOpener(pending, ui, events);
  const result = openPending({ reset: true });
  await openPending();
  assert.equal(calls, 3);
  ui.route = { name: 'qc', id: 'two' }; ui.qc = { id: 'two' };
  finish({ error: { problem: 'late error' } });
  await result;
  assert.equal(renders, 2);
  assert.equal(ui.qc.openError, undefined);
});

test('open request exceptions offer retry without starting a loop', async () => {
  let calls = 0;
  const ui = { route: { name: 'qc', id: 'one' }, qc: { id: 'one' } };
  const backend = { command: async () => { calls++; throw new Error('offline'); } };
  const open = replayOpener(backend, ui, { render() {}, onError() {} });
  await open();
  await open();
  assert.equal(calls, 1);
  assert.equal(ui.qc.openError.code, 'REPLAY_OPEN_FAILED');
});
