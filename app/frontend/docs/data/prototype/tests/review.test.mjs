import test from 'node:test';
import assert from 'node:assert/strict';
import { initialState, applyPreset } from '../mock/presets.js';
import { currentContext } from '../mock/context.js';
import { facts } from '../mock/rules.js';
import { summarize, filterRows } from '../mock/summary.js';
import { createPlan, checkExecute, runCleanupItem, scopeOptions } from '../mock/cleanup.js';
import { detailView } from '../mock/detail.js';
import { runCommand } from '../mock/commands.js';
import { tickJobs } from '../mock/jobs.js';
import { createQc } from '../controller/qc.js';
import { parseHash } from '../controller/state.js';

const command = (state, name, args) => runCommand({ state, ctx: () => currentContext(state) }, name, args);
const acknowledgements = plan => plan.risks.filter(r => r.requires_ack).map(r => r.code);
const localOnly = state => {
  const f = state.facts.find(f => f.derived.length);
  f.robot = null;
  return f;
};
const unfinalize = f => {
  f.session.status = 'recording';
  f.session.closed_time_ns = null;
};

for (const online of [true, false]) {
  test(`local unfinalized data blocks every cleanup scope with probe ${online ? 'online' : 'offline'}`, () => {
    const s = initialState(), f = localOnly(s);
    s.robotOnline = online;
    unfinalize(f);
    const ctx = currentContext(s), x = facts(f, ctx), row = summarize(f, ctx);
    assert.equal(x.eff, online ? 'unfinalized' : 'recording');
    assert.equal(x.statusUnknown, !online);
    assert.equal(row.stage, online ? 'abnormal' : 'in_progress');
    assert.equal(row.next_action.id, online ? 'forensic' : 'none');
    assert.ok(row.actions.every(a => a.id !== 'cleanup' || !a.enabled));
    for (const scope of ['local', 'cache', 'processed']) {
      const targets = scope === 'processed' ? [f.derived[0].id] : [f.id];
      const { plan } = createPlan(s, ctx, scope, targets);
      assert.equal(plan.items.length, 0, scope);
      assert.equal(plan.blocked.length, 1, scope);
    }
    assert.ok(scopeOptions(s, ctx, [f.id]).every(o => o.available === 0));
    if (online) {
      const forensic = detailView(f, ctx).forensic;
      assert.match(forensic.steps[0], /本机.*\/raw\//);
      assert.doesNotMatch(forensic.steps.join('\n'), /在板端|板端目录/);
    }
  });
}

for (const online of [true, false]) {
  for (const scope of ['local', 'cache', 'processed']) {
    test(`cleanup rechecks local unfinalized data for ${scope} with probe ${online ? 'online' : 'offline'}`, () => {
      const s = initialState(), f = localOnly(s);
      const id = scope === 'processed' ? f.derived[0].id : f.id;
      const { plan } = createPlan(s, currentContext(s), scope, [id]);
      assert.equal(plan.items.length, 1);
      unfinalize(f);
      s.robotOnline = online;
      assert.equal(checkExecute(s, plan.plan_id, acknowledgements(plan), '删除').code, 'CLEANUP_BLOCKED');
      assert.equal(runCleanupItem(s, plan, id).error.code, 'CLEANUP_BLOCKED');
      assert.ok(f.raw && f.replay && f.derived.length);
    });
  }
}

for (const liveState of ['recording', 'saving', 'unknown']) {
  test(`local metadata respects live ${liveState} state`, () => {
    const s = initialState(), f = localOnly(s);
    s.live = { state: liveState, sessionId: f.id };
    const row = summarize(f, currentContext(s));
    assert.equal(row.stage, 'in_progress');
    const { plan } = createPlan(s, currentContext(s), 'local', [f.id]);
    assert.equal(plan.items.length, 0);
  });
}

test('local saved copies keep working while the robot is offline', () => {
  const s = initialState(), f = localOnly(s);
  s.robotOnline = false;
  const x = facts(f, currentContext(s));
  assert.equal(x.eff, 'saved');
  assert.equal(x.robotState, 'none');
  assert.equal(x.statusUnknown, false);
  assert.equal(createPlan(s, currentContext(s), 'local', [f.id]).plan.items.length, 1);
  assert.equal(command(s, 'replay_open', { id: f.id }).state, 'ready');
});

for (const scope of ['local', 'robot']) {
  test(`legacy ${scope} deletion requires acknowledgement until archived`, () => {
    const s = initialState(), f = s.facts.find(f => f.session.schema_version === 5);
    if (scope === 'robot') f.robot = { unreadable: false };
    const { plan } = createPlan(s, currentContext(s), scope, [f.id]);
    const risk = plan.risks.find(r => r.code === 'NOT_ARCHIVED');
    assert.ok(risk?.requires_ack);
    assert.deepEqual(risk.session_ids, [f.id]);
    assert.equal(plan.risks.some(r => r.code === 'NOT_INSPECTED'), false);
    assert.equal(checkExecute(s, plan.plan_id, [], '删除').code, 'RISK_NOT_ACKED');
    assert.equal(checkExecute(s, plan.plan_id, acknowledgements(plan), '删除'), null);
    assert.equal(command(s, 'archive', { id: f.id, confirmed: true, operator: 'review' }).ok, true);
    const archived = createPlan(s, currentContext(s), scope, [f.id]).plan;
    assert.equal(archived.risks.some(r => r.code === 'NOT_ARCHIVED'), false);
  });
}

for (const condition of ['online', 'offline', 'recording', 'archived']) {
  test(`remote legacy recording exposes guarded transfer when ${condition}`, () => {
    const s = initialState(), f = s.facts.find(f => f.session.schema_version === 5);
    f.raw = null;
    f.robot = { unreadable: false };
    f.transfer = null;
    if (condition === 'offline') s.robotOnline = false;
    if (condition === 'recording') s.live = { state: 'recording', sessionId: 'another-session' };
    if (condition === 'archived') f.archive = { operator: 'review', at: s.now() };
    const row = summarize(f, currentContext(s));
    assert.equal(row.next_action.id, 'transfer');
    assert.equal(row.next_action.enabled, condition !== 'offline' && condition !== 'recording');
    assert.equal(row.selectable_for_batch, true);
    if (row.next_action.enabled) {
      assert.equal(command(s, 'transfer', { targets: [f.id] }).ok, true);
      for (let i = 0; i < 30; i++) tickJobs(s, 1);
      assert.ok(f.raw);
      const after = summarize(f, currentContext(s));
      assert.equal(after.next_action.id, condition === 'archived' ? 'cleanup' : 'archive');
      assert.ok(after.actions.filter(a => ['qc', 'smooth'].includes(a.id)).every(a => !a.enabled));
    } else {
      assert.ok(row.next_action.disabled_reason);
      assert.ok(command(s, 'transfer', { targets: [f.id] }).error);
    }
  });
}

test('batch names from capture URLs and existing IDs select the same rows', () => {
  const s = initialState(), rows = s.facts.map(f => summarize(f, currentContext(s)));
  const { params } = parseHash('#/data?batch=' + encodeURIComponent('1214 下午场') + '&tab=pending');
  const named = filterRows(rows, params);
  const byId = filterRows(rows, { ...params, batch: 'b_1214_pm' });
  assert.ok(named.length);
  assert.deepEqual(named, byId);
  assert.equal(filterRows(rows, { tab: 'all', batch: 'missing-batch' }).length, 0);
  assert.ok(filterRows(rows, { tab: 'all', batch: '__none__' }).every(r => !r.has_sheet || r.batch_id === 'imported'));
});

test('capture-to-data demo exercises the documented batch-name link', () => {
  const s = initialState();
  assert.equal(applyPreset(s, 'batch', {}).batch, s.batches.b_1214_pm.name);
});

function pendingSave() {
  const workspace = () => ({ id: 'one', form: { conclusion: 'passed', reason: '', ranges: '', operator: 'review' }, errors: {}, saved: null });
  const ui = { route: { name: 'qc', id: 'one' }, qc: workspace() };
  const original = ui.qc, toasts = [], requests = [];
  let complete;
  const response = new Promise(resolve => { complete = resolve; });
  const qc = createQc({
    ui,
    backend: { qc: id => ({ session_id: id, l1: { warnings: [] } }) },
    render() {},
    toast: (...args) => toasts.push(args),
    run: async (name, args, handlers) => {
      requests.push({ name, args });
      const result = await response;
      if (result.error) handlers.onError(result.error);
      else handlers.onOk(result);
      return result;
    },
  });
  return { ui, original, workspace, toasts, requests, complete, save: qc.submits['qc-form'] };
}

for (const destination of ['list', 'other recording', 'reentered recording']) {
  for (const success of [true, false]) {
    test(`late QC ${success ? 'success' : 'error'} leaves ${destination} unchanged`, async () => {
      const h = pendingSave();
      const pending = h.save();
      h.ui.route = destination === 'list' ? { name: 'list' } : { name: 'qc', id: destination === 'other recording' ? 'two' : 'one' };
      h.ui.qc = destination === 'list' ? null : { ...h.workspace(), id: h.ui.route.id };
      h.complete(success ? { revision: 2 } : { error: { fields: { reason: 'invalid' } } });
      await pending;
      assert.equal(h.toasts.length, 0);
      assert.equal(h.original.saved, null);
      assert.deepEqual(h.original.errors, {});
      if (h.ui.qc) {
        assert.equal(h.ui.qc.saved, null);
        assert.deepEqual(h.ui.qc.errors, {});
      }
    });
  }
}

test('QC success uses the submitted conclusion snapshot', async () => {
  const h = pendingSave(), pending = h.save();
  h.original.form.conclusion = 'rejected';
  h.complete({ revision: 2 });
  await pending;
  assert.equal(h.requests[0].args.conclusion, 'passed');
  assert.deepEqual(h.original.saved, { revision: 2, conclusion: 'passed' });
  assert.equal(h.toasts.length, 1);
});

test('QC validation errors still appear in the submitting workspace', async () => {
  const h = pendingSave(), pending = h.save();
  h.complete({ error: { fields: { reason: 'invalid' } } });
  await pending;
  assert.deepEqual(h.original.errors, { reason: 'invalid' });
  assert.equal(h.toasts.length, 0);
});

for (const probe of ['unknown', 'error']) {
  test(`local unfinalized data stays protected when the probe reports ${probe}`, () => {
    const s = initialState(), f = localOnly(s);
    unfinalize(f);
    s.live = { state: probe, sessionId: probe === 'unknown' ? null : f.id };
    s.allowDuringRecording = true; // 仍须由单段状态守卫拒绝清理.
    const x = facts(f, currentContext(s));
    assert.equal(x.eff, probe === 'unknown' ? 'recording' : 'unfinalized');
    assert.equal(x.statusUnknown, probe === 'unknown');
    assert.equal(createPlan(s, currentContext(s), 'local', [f.id]).plan.items.length, 0);
  });
}

test('queued local cleanup preserves data that becomes unfinalized before execution', () => {
  const s = initialState(), f = localOnly(s);
  const { plan } = createPlan(s, currentContext(s), 'local', [f.id]);
  const result = command(s, 'cleanup_execute', { planId: plan.plan_id, ack: acknowledgements(plan), confirmText: '删除' });
  assert.equal(result.ok, true);
  unfinalize(f);
  tickJobs(s, 1);
  const job = s.jobs.find(j => j.id === result.jobId);
  assert.equal(job.state, 'failed');
  assert.equal(job.items[0].error.code, 'CLEANUP_BLOCKED');
  assert.ok(f.raw && f.replay);
});
