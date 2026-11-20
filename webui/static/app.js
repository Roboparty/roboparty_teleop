'use strict';
/* RP1 遥操控制台 —— 页面逻辑（无外部依赖） */

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const pad = (n) => String(n).padStart(2, '0');
const clock = (ms) => { const d = new Date(ms); return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`; };
const duration = (sec) => {
  sec = Math.max(0, Math.floor(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
};
function setHTML(el, html) { if (el._html !== html) { el.innerHTML = html; el._html = html; } }
function show(el, on) { el.classList.toggle('hidden', !on); }

// 每个页面（标签页）一个编号；刷新后重新分配。操作页面离开后只剩一个页面时，它自动获得操作权；
// 没有页面在操作时，新打开或刷新的页面直接获得操作权。
const clientId = (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`).replace(/[^\w-]/g, '').slice(0, 40);

let hello = null;          // 服务器基本信息：采集方式、默认任务名
let S = null;              // 最新状态
let clockOffset = 0;       // 服务器时间 - 本机时间
let isController = false;
let connected = false;
let managementView = null;
let dataLocation = 'remote';
const dismissedAlerts = new Set();
const now = () => Date.now() + clockOffset;

/* ------------------------------------------------------------------ 设置 */
const SETUP_KEY = 'rp-webui-setup-v1';
const setup = { mode: 'pnlink', gamepad: false, publish: false, recording: false, task: '' };
// Also applied when another page of this browser saves its settings (see bindStorageSync).
function loadSetup(text) {
  try {
    const saved = JSON.parse(text || '{}');
    if (saved && typeof saved === 'object' && !Array.isArray(saved)) {
      for (const key of Object.keys(setup)) {
        if (typeof saved[key] === typeof setup[key]) setup[key] = saved[key];
      }
    }
  } catch (_) { /* Corrupt browser storage must not prevent startup. */ }
}
try { loadSetup(localStorage.getItem(SETUP_KEY)); } catch (_) { /* Unavailable browser storage must not prevent startup. */ }
const saveSetup = () => {
  try { localStorage.setItem(SETUP_KEY, JSON.stringify(setup)); } catch (_) { /* Session remains usable. */ }
};
// 现场只需刷新网页：旧后台可能仍发送已移除的选项和检查项。
function consoleModes(modes) {
  return modes.filter((m) => m.id !== 'pico_skeleton').map((m) => ({
    ...m, checklist: m.checklist.filter((item) => !item.includes('DJ06')),
  }));
}

// 浏览器保存的方式已下线时才回退；保留其他有效偏好。
function ensureSetupMode() {
  if (!hello?.modes?.length) return;
  const selected = hello.modes.find((m) => m.id === setup.mode);
  if (selected && selected.available) return;
  const fallback = hello.modes.find((m) => m.available);
  if (!fallback) return;
  setup.mode = fallback.id;
  saveSetup();
}
const TASK_RE = /^[A-Za-z0-9_-]{1,64}$/;

const ICONS = {
  pnlink: '<svg viewBox="0 0 24 24"><circle cx="12" cy="4.2" r="2.4"/><path d="M6 7.6c0-.6.5-1 1.1-.9l3.4.6h3l3.4-.6c.6-.1 1.1.3 1.1.9 0 .5-.3.9-.8 1L14.5 9.5V14l1.6 6.6a1.1 1.1 0 0 1-2.1.6L12 15.5l-2 5.7a1.1 1.1 0 0 1-2.1-.6L9.5 14V9.5L6.8 8.6c-.5-.1-.8-.5-.8-1Z"/></svg>',
  pico_controller: '<svg viewBox="0 0 24 24"><path d="M4 7h16a2.5 2.5 0 0 1 2.5 2.5v5A2.5 2.5 0 0 1 20 17h-4.3l-2-2.4h-3.4L8.3 17H4a2.5 2.5 0 0 1-2.5-2.5v-5A2.5 2.5 0 0 1 4 7Zm3.2 3.2a1.8 1.8 0 1 0 0 3.6 1.8 1.8 0 0 0 0-3.6Zm9.6 0a1.8 1.8 0 1 0 0 3.6 1.8 1.8 0 0 0 0-3.6Z"/></svg>',
  pn_demo: '<svg viewBox="0 0 24 24"><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm-2 5.8 6.2 4.2-6.2 4.2V7.8Z"/></svg>',
};

function currentMode() {
  return hello?.modes.find((m) => m.id === setup.mode)
    || hello?.modes.find((m) => m.available) || hello?.modes[0];
}

function renderModes() {
  const grid = $('modeGrid');
  grid.innerHTML = hello.modes.map((m) => {
    const reason = m.reason || (m.available ? '' : '找不到对应配置文件');
    const unavailable = m.available ? '' : ' unavailable';
    const badge = m.available ? '' : `<span class="mode-unavailable">${esc(reason)}</span>`;
    return `
    <button type="button" class="mode${m.demo ? ' demo' : ''}${unavailable}" data-mode="${esc(m.id)}" ${m.available ? '' : `disabled title="${esc(reason)}"`}>
      <span class="mode-icon">${ICONS[m.id] || ICONS.pnlink}</span>
      <span><b>${esc(m.label)}</b><small>${esc(m.description)}</small>${badge}</span>
    </button>`;
  }).join('');
  grid.querySelectorAll('.mode').forEach((el) => {
    el.addEventListener('click', () => {
      const mode = hello.modes.find((m) => m.id === el.dataset.mode);
      if (!mode || !mode.available) return;
      setup.mode = mode.id;
      saveSetup();
      renderSetupForm();
    });
  });
}

function renderSetupForm() {
  if (!hello) return;
  const mode = currentMode();
  document.querySelectorAll('.mode').forEach((el) => el.classList.toggle('on', el.dataset.mode === mode.id));
  $('optGamepad').checked = setup.gamepad;
  $('optPublish').checked = setup.publish;
  $('optRecording').checked = setup.recording && !mode.demo;
  $('optRecording').disabled = mode.demo;
  $('recordingHint').textContent = mode.demo ? '演示模式不录制。' : '机器人端需已带录制服务启动。开启后才能在页面上开始/停止录制。';
  show($('picoChip'), mode.source === 'pico');
  if (document.activeElement !== $('optTask')) $('optTask').value = setup.task || hello.default_task;
  $('taskRow').classList.toggle('disabled', !setup.recording || mode.demo);
  setHTML($('checklist'), mode.checklist.map((c) => `<li>${esc(c)}</li>`).join(''));
  validateTask();
  const editable = isController;
  document.querySelectorAll('#setupView input, #setupView .mode').forEach((el) => {
    if (el.id === 'optRecording' && mode.demo) return;
    if (el.classList.contains('mode') && el.title) return;
    el.disabled = !editable;
  });
  $('startBtn').disabled = !editable || !mode?.available
    || !!S?.jobs?.some((j) => j.group === 'device' && j.status === 'running');
}

function validateTask() {
  const value = $('optTask').value.trim();
  const ok = !setup.recording || currentMode()?.demo || TASK_RE.test(value);
  $('optTask').classList.toggle('bad', !ok);
  $('taskHint').classList.toggle('bad', !ok);
  $('taskHint').textContent = ok ? '英文字母、数字、下划线或短横线' : '只能用英文字母、数字、下划线或短横线（不能有空格和中文）';
  return ok;
}

function bindSetup() {
  $('optGamepad').addEventListener('change', (e) => { setup.gamepad = e.target.checked; saveSetup(); });
  $('optPublish').addEventListener('change', (e) => { setup.publish = e.target.checked; saveSetup(); });
  $('optRecording').addEventListener('change', (e) => { setup.recording = e.target.checked; saveSetup(); renderSetupForm(); });
  $('optTask').addEventListener('input', (e) => { setup.task = e.target.value.trim(); saveSetup(); validateTask(); });
  $('startBtn').addEventListener('click', startTeleop);
}

async function startTeleop() {
  if (!validateTask()) { toast('warn', '请先改正录制任务名'); $('optTask').focus(); return; }
  const mode = currentMode();
  if (!mode?.available) { toast('warn', mode?.reason || '这个采集方式暂时不可用'); return; }
  const payload = { mode: mode.id, gamepad: setup.gamepad, publish: setup.publish,
    recording: setup.recording && !mode.demo, task: $('optTask').value.trim() || hello.default_task };
  $('startBtn').disabled = true;
  try {
    await api('/api/teleop/start', payload);
  } catch (err) {
    toast('error', err.message);
  } finally {
    $('startBtn').disabled = !isController;
  }
}

/* ------------------------------------------------------------------ 通信 */
async function api(path, body) {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-RP-Console': '1', 'X-RP-Client': clientId },
    body: JSON.stringify(body || {}),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `请求失败（${res.status}）`);
  return data;
}

function connect() {
  const source = new EventSource(`/api/events?client=${encodeURIComponent(clientId)}`);
  source.addEventListener('hello', (e) => {
    hello = JSON.parse(e.data);
    hello.modes = consoleModes(hello.modes);
    ensureSetupMode();
    show($('mockBadge'), hello.mock);
    renderModes();
    renderSetupForm();
  });
  source.addEventListener('state', (e) => {
    S = JSON.parse(e.data);
    clockOffset = S.server_time - Date.now();
    render();
  });
  source.addEventListener('notice', (e) => {
    const n = JSON.parse(e.data);
    // 现有后台只在接管时向原操作页面发定向通知；它可能先于下一帧完整状态到达。
    const takeover = n.target === clientId && n.level === 'warn';
    if (followPlan && (takeover || (followPlan.phase === 'delay' && n.level === 'error'))) {
      cancelFollowPlan(takeover ? '本页面失去操作权' : n.text); render();
    }
    toast(n.level, n.text);
  });
  source.onopen = () => { connected = true; setConn('ok', '已连接'); show($('offlineBanner'), false); render(); };
  source.onerror = () => { connected = false; setConn('bad', '已断开'); show($('offlineBanner'), true); render(); };
}
function setConn(cls, text) { $('conn').className = `conn ${cls}`; $('conn').querySelector('span').textContent = text; }

/* ------------------------------------------------------------------ 渲染 */
const RUN_TEXT = { idle: '未启动', starting: '启动中', running: '运行中', stopping: '正在结束', exited: '已结束', failed: '异常结束' };
const SOURCE_TEXT = { keyboard: '网页', gamepad: 'Xbox 手柄', pico: 'PICO 手柄' };
const ACTION_TEXT = { A: '跟随', X: '复原', E: '发布开关', RECORD_START: '开始录制', RECORD_STOP: '停止录制',
  C: '标定', N: '开始采集', F: '停止采集', R: '手部复位', HELP: '帮助', STOP: '退出' };

// 只读横幅说明当前谁在操作。操作页面关闭或刷新后，后台等约 3 秒再交接：
// 只剩一个页面时自动交给它；还有多个页面时不自动交给任何页面，需要在某个页面点按钮接管。
function viewerText(state) {
  if (!state.controller) return '本页面只能查看：目前没有页面在操作。需要操作时请点右侧按钮。';
  // 旧后台不报告 controller_connected；只连着本页时，操作页面必然已经断开。
  const departed = state.controller_connected === false || state.pages === 1;
  if (!departed) return '本页面只能查看：另一个页面正在操作。';
  return state.pages === 1
    ? '本页面只能查看：原操作页面刚关闭或刷新，几秒后本页自动获得操作权。'
    : '本页面只能查看：原操作页面刚关闭或刷新，目前没有页面在操作。需要操作时请点右侧按钮。';
}

// 断开时只显示断线横幅。操作权被别的页面接管时，由后台只发给原操作页面的通知提示，这里不再重复弹出。
function renderViewer() {
  show($('viewerBanner'), connected && !isController);
  $('viewerText').textContent = viewerText(S);
}

function render() {
  if (!S) return;
  const run = S.run, st = run.status;
  isController = connected && S.controller === clientId;
  if (followPlan) {
    const reason = followPlanBlock(followPlan);
    if (reason) cancelFollowPlan(reason);
  }
  if (!isController && pendingDialog) {
    // 不在只读页面上留着“确认”按钮：点了也不会执行，容易误以为已经执行。
    pendingDialog(false);
    toast('warn', connected ? '本页面已不能操作，刚才未确认的操作已取消' : '与控制台的连接已断开，刚才未确认的操作已取消');
  }
  const active = ['starting', 'running', 'stopping'].includes(st);

  $('runPill').className = `run-pill ${st}`;
  $('runPill').querySelector('span').textContent = RUN_TEXT[st] || st;
  renderViewer();

  // Viser 的实际端口随本次进程而定，不能在就绪前猜默认端口。
  renderPreview(run);

  // Never hide live robot controls behind management views.
  if (active) managementView = null;
  show($('setupView'), !active && !managementView);
  show($('runView'), active);
  show($('managementView'), !!managementView);
  $('navDevices').disabled = active;
  $('navData').disabled = active;
  if (active) renderRun(run); else renderSetup(run);
  renderManagement();
  renderRobotControl();
}

// 只嵌入本机遥操子进程报告的 Viser 服务，不把日志里的任意 URL 载入页面。
function localPreviewUrl(raw) {
  try {
    const url = new URL(raw);
    if (url.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)
        && !url.username && !url.password && url.port && url.port !== location.port) return url.origin;
  } catch (_) { /* 尚未收到有效地址。 */ }
  return null;
}

function renderPreview(run) {
  // running 只有标定或遥操两个步骤。二者共享同一个 iframe，状态推送和计时器不刷新画面。
  const visible = run.status === 'running';
  const url = visible && connected && !run.mock ? localPreviewUrl(run.teleop.preview_url) : null;
  $('runLayout').classList.toggle('with-preview', visible);
  const panel = $('posePreview');
  panel.classList.toggle('has-scene', !!url);
  show(panel, visible);
  const frame = $('previewFrame');
  if (frame.getAttribute('src') !== url) {
    if (url) frame.src = url;
    else frame.removeAttribute('src'); // 退出、离线时断开 Viser，不显示上次的姿态。
  }
  show(frame, !!url);
  show($('previewReload'), !!url);
  show($('previewEmpty'), !url);
  const message = !visible || url ? '' : !connected ? '控制台连接已断开。重连后会恢复预览。'
    : run.mock ? '模拟模式不生成 3D 画面。用非模拟控制台的“演示（不接设备）”可查看样例动作。'
      : run.teleop.preview_url ? '预览地址不可用。请检查遥操配置中的本机预览地址。'
        : '正在等待本次遥操的 3D 预览服务…';
  if ($('previewMessage').textContent !== message) $('previewMessage').textContent = message;
}

function renderSetup(run) {
  const box = $('lastResult');
  const ended = ['exited', 'failed'].includes(run.status) && run.ended_at;
  show(box, ended);
  if (ended) {
    const failed = run.status === 'failed';
    box.classList.toggle('failed', failed);
    box.querySelector('.result-icon').textContent = failed ? '!' : '✓';
    box.querySelector('.result-title').textContent = run.message;
    const spent = run.started_at ? `，共运行 ${duration((run.ended_at - run.started_at) / 1000)}` : '';
    box.querySelector('.result-text').textContent =
      `${run.options?.mode_label || ''} · ${clock(run.ended_at)} 结束${spent}` + (failed ? ' · 处理后可以重新开始' : '');
    box.querySelector('.result-log').textContent = run.log_path ? `完整日志：${run.log_path}` : '';
  }
  renderSetupForm();
}

/* ---- 运行阶段：启动程序 → 动捕标定（仅 PN-Link）→ 遥操与录制 → 结束 ---- */
// 页面只显示当前这一步需要的内容；“跳过标定 / 标定完成后点下一步”只影响页面显示，不发送任何命令。
// 同一浏览器的页面共用这份显示进度：新开或重新打开的页面接着本次运行的步骤，不会退回标定。
const FLOW_KEY = 'rp-console-flow';
function parseFlow(text) {
  try {
    const value = JSON.parse(text || '{}');
    return value && typeof value === 'object' && !Array.isArray(value) ? value : {};
  } catch (_) { return {}; }
}
let flow = {};
// Earlier versions kept the flow per tab in sessionStorage.
try { flow = parseFlow(localStorage.getItem(FLOW_KEY) || sessionStorage.getItem(FLOW_KEY)); } catch (_) { /* Display only. */ }
function flowFor(run) {
  if (flow.run !== run.started_at) flow = { run: run.started_at, seenCalib: null, skipped: false, reachedWork: false, followed: {} };
  return flow;
}
function saveFlow() { try { localStorage.setItem(FLOW_KEY, JSON.stringify(flow)); } catch (_) { /* Display only. */ } }
const hasCalib = (o) => o.source === 'pn' && !o.demo;   // 演示数据不接受标定命令

function runStep(run) {
  const st = run.status, o = run.options, t = run.teleop;
  if (st === 'starting') return 'start';
  if (st === 'stopping') return 'end';
  if (!hasCalib(o)) return 'work';
  const c = t.pn.calib, f = flowFor(run);
  if (c.phase === 'waiting' || c.phase === 'running') return 'calib';
  if (t.mode === 'follow') {
    // 例如操作员已用实体手柄进入跟随，页面也应进入下一步。
    if (f.seenCalib !== c.at || !f.skipped) { f.seenCalib = c.at; f.skipped = true; saveFlow(); }
    return 'work';
  }
  if (c.phase === 'done' || c.phase === 'failed') return f.seenCalib === c.at ? 'work' : 'calib';
  return f.skipped ? 'work' : 'calib';
}

function renderStepper(run, step) {
  const o = run.options, c = run.teleop.pn.calib, f = flowFor(run);
  const steps = [{ id: 'start', name: '启动程序' }];
  if (hasCalib(o)) steps.push({ id: 'calib', name: '动捕标定' });
  steps.push({ id: 'work', name: o.recording ? '遥操与录制' : '遥操' }, { id: 'end', name: '结束遥操' });
  const cur = steps.findIndex((s) => s.id === step);
  const sub = (s, state) => {
    if (s.id === 'start') return state === 'done' ? '已就绪' : '启动中';
    if (s.id === 'calib') {
      if (state === 'current') return { waiting: '即将开始', running: '标定中', done: '标定成功', failed: '标定失败' }[c.phase] || '等待开始';
      if (state === 'done') return c.phase === 'done' ? `已完成 ${clock(c.at)}` : '已跳过';
      return '';
    }
    if (s.id === 'work') return state === 'current' ? '进行中' : '';
    return state === 'current' ? '正在退出' : '全部完成后';
  };
  setHTML($('stepper'), steps.map((s, i) => {
    const state = i < cur ? 'done' : i === cur ? 'current' : '';
    return `<li class="${state}"><i>${state === 'done' ? '✓' : i + 1}</i><div><b>${s.name}</b><small>${sub(s, state)}</small></div></li>`;
  }).join(''));
}

function renderRun(run) {
  const st = run.status, t = run.teleop, o = run.options;
  const can = !standBlocked(run);

  // 概要
  $('sumMode').textContent = o.mode_label;
  const tags = [];
  const dev = (name, d) => {
    const map = { on: ['ok', '已连接'], waiting: ['warn', '连接中'], missing: ['bad', '未找到'], lost: ['bad', '已断开'], off: ['', '未启用'] };
    const [cls, text] = map[d.status] || ['', d.status];
    tags.push(`<span class="tag ${cls}" title="${esc(d.text)}"><i></i>${name} ${text}</span>`);
  };
  if (o.gamepad) dev('Xbox 手柄', t.devices.gamepad);
  if (o.source === 'pico') tags.push('<span class="tag ok"><i></i>PICO 手柄</span>');
  tags.push(o.recording ? `<span class="tag"><i></i>录制已启用 · ${esc(o.task)}</span>` : '<span class="tag"><i></i>未启用录制</span>');
  if (o.demo) tags.push('<span class="tag warn"><i></i>演示：不连接机器人</span>');
  setHTML($('sumTags'), tags.join(''));
  $('sumTime').textContent = duration((now() - run.started_at) / 1000);
  $('stopBtn').disabled = !isController || st === 'stopping';
  $('stopBtn').querySelector('span').textContent = st === 'stopping' ? '正在结束…' : st === 'starting' ? '取消启动' : '结束遥操';

  // 报错
  const alerts = t.alerts.filter((a) => !dismissedAlerts.has(a.t + a.text)).slice(-3);
  setHTML($('alerts'), alerts.map((a) => `
    <div class="alert"><div><b>${esc(a.hint || '遥操程序报告了问题')}</b><code>${esc(a.text)}</code></div>
    <button class="x" data-dismiss="${esc(a.t + a.text)}" title="关闭">×</button></div>`).join(''));
  show($('alerts'), alerts.length > 0);

  // 当前步骤
  const step = runStep(run);
  if (step === 'work' && !flowFor(run).reachedWork) { flow.reachedWork = true; saveFlow(); }
  renderStepper(run, step);
  show($('startingCard'), step === 'start' || step === 'end');
  show($('calibStep'), step === 'calib');
  show($('workStep'), step === 'work');

  if (step === 'start' || step === 'end') {
    const stopping = step === 'end';
    $('startingTitle').textContent = stopping ? '正在结束遥操…' : `正在启动遥操程序…（已用 ${Math.floor((now() - run.started_at) / 1000)} 秒）`;
    const names = { source: o.source === 'pn' ? '动捕数据源' : 'PICO 数据源', body: '身体解算', left: '左手', right: '右手' };
    setHTML($('startingSteps'), stopping ? '' : Object.entries(names)
      .map(([k, n]) => `<span class="${t.workers[k] ? 'done' : ''}">${n}</span>`).join(''));
    $('startingHint').textContent = stopping ? '正在让遥操程序安全退出，请稍候。' : '首次启动或程序更新后，可能需要几十秒。';
  }

  renderPn(run, can);
  renderControl(t, o, can, followPlan, followPlanText(followPlan), $('followTimingError').textContent);
  renderRecording(t.recording, o, can);
  renderNext(run, can);
}

function renderControl(t, o, can, plan = null, timerText = '', timingError = '') {
  const follow = t.mode === 'follow' && plan?.phase !== 'delay';
  $('modeHero').className = `mode-hero ${follow ? 'follow' : ''}`;
  $('modeHero').querySelector('b').textContent = plan?.phase === 'delay' ? '正在倒计时' : follow ? '跟随中' : '复原站姿';
  $('publishHero').className = `publish-hero ${t.publish ? 'on' : ''}`;
  $('publishHero').querySelector('b').textContent = t.publish ? '开' : '关';
  $('publishHero').title = t.publish ? '正在向机器人发送目标' : '没有向机器人发送目标';
  setHTML($('lanes'), [['body', '身体'], ['left', '左手'], ['right', '右手']].map(([k, n]) => {
    const v = laneView(t.lanes[k]);
    return `<div class="lane ${v.cls}" title="${esc(t.lanes[k].reason)}"><b>${n}</b><small>${esc(v.text)}</small></div>`;
  }).join(''));
  $('publishLabel').textContent = t.publish ? '关闭发布' : '打开发布';
  $('btnPublish').classList.toggle('is-on', t.publish);
  const followReason = timingError || followInputBlock(t);
  $('btnFollow').disabled = !can || !!followReason || !!plan;
  $('btnFollow').title = timingError || (plan ? timerText : can ? followReason : '');
  for (const id of ['followDelay', 'followDuration']) $(id).disabled = !can || !!plan;
  $('followCountdown').classList.toggle('hidden', !plan);
  $('cancelFollow').classList.toggle('hidden', plan?.phase !== 'delay');
  if ($('followCountdownText').textContent !== timerText) $('followCountdownText').textContent = timerText;
  $('btnStand').disabled = !can;
  $('btnPublish').disabled = !can;
  const lc = t.last_control;
  $('lastAction').textContent = lc ? `最近：${SOURCE_TEXT[lc.source] || lc.source} · ${ACTION_TEXT[lc.action] || lc.action} · ${lc.ok ? '已执行' : '未执行'} · ${clock(lc.t)}` : '';
  const hints = [];
  if (o.gamepad) hints.push('<div><b>Xbox</b>A 跟随 · X 复原 · B 开始录制 · Y 停止录制 · 方向键下 标定</div>');
  if (o.source === 'pico') {
    hints.push('<div><b>PICO 手柄</b>右 A 跟随 · 左 X 复原 · 右 B 开始录制 · 左 Y 停止录制</div>');
    hints.push('<div><b>校准</b>身体校准在头显内完成；重新校准后需要重新连接，再按“跟随”。</div>');
  }
  setHTML($('deviceHints'), hints.join(''));
}

function followInputBlock(t) {
  return ['body', 'left', 'right'].every((k) => t.lanes[k]?.health === 'live')
    ? '' : '身体、左手或右手没有有效数据，恢复后再跟随';
}

function laneView(l) {
  if (!l || l.health === 'unknown') return { cls: '', text: '等待数据' };
  const live = l.health === 'live';
  const reasons = {
    'publication permitted': [live ? 'ok' : '', live ? '有数据 · 正在发布' : '无数据 · 发布站姿'],
    'E off': [live ? 'info' : '', live ? '有数据 · 发布已关' : '无数据 · 发布已关'],
    'waiting for A': ['warn', '数据已恢复，需重新按“跟随”'],
    'no fresh target': ['warn', '跟随中但没有新数据'],
    stopping: ['', '正在退出'],
  };
  const r = reasons[l.reason];
  return r ? { cls: r[0], text: r[1] } : { cls: 'bad', text: `出错：${l.reason}` };
}

/* ---- 下一步提示：告诉操作员现在该做什么，并让对应按钮闪动 ---- */
const SUGGEST_BTN = { follow: 'btnFollow', stand: 'btnStand', publish: 'btnPublish', rec_start: 'btnRecStart', rec_stop: 'btnRecStop' };

function nextAction(run) {
  const t = run.teleop, o = run.options, f = flowFor(run);
  const follow = t.mode === 'follow';
  const rec = o.recording ? t.recording.state : null;
  const session = t.recording.session;
  if (rec === 'recording' && follow && session && !f.followed[session]) { f.followed[session] = true; saveFlow(); }

  if (rec === 'saving') return ['busy', null, '正在保存本段录制，请等待出现“已保存”。'];
  if (rec === 'starting') return ['busy', null, '正在开始录制，请稍候。'];
  if (rec === 'error') return ['bad', null, `录制出错：${t.recording.error || '请检查“机器人录制”卡片'}`];
  const missing = [['body', '身体'], ['left', '左手'], ['right', '右手']]
    .filter(([key]) => t.lanes[key]?.health !== 'live').map(([, name]) => name);
  if (missing.length) return ['bad', null,
    `${missing.join('、')}暂无有效数据。请先检查${o.source === 'pico' ? '头显客户端连接、Send 和身体追踪' : '动捕连接与采集状态'}，恢复后确认预览姿态正常。${t.publish ? '发布仍开启；这不是急停。' : '发布已关闭；这不等于电机失能。'}`];
  if (follow && Object.values(t.lanes).some((l) => l.reason === 'waiting for A'))
    return ['', 'follow', '数据中断后已恢复。确认姿态正常后，重新长按“跟随”。'];
  if (!t.publish) return ['', 'publish', '发布已关闭；这不等于电机失能。确认机器人准备就绪后，再长按“打开发布”。'];
  if (rec === 'recording') {
    if (follow) return ['', 'stand', '录制中。完成任务后点“复原”，再点“停止并保存”。'];
    return session && f.followed[session]
      ? ['', 'rec_stop', '机器人已复原。点“停止并保存”结束本段录制。']
      : ['', 'follow', '录制已开始。长按“跟随”开始本段任务。'];
  }
  if (rec === 'unknown') {
    return follow ? ['', 'stand', '正在跟随。录制服务还没连上，需要停下时点“复原”。']
      : ['busy', null, '正在等待机器人录制服务（确认机器人端已带录制服务启动）。不录制也可以直接长按“跟随”。'];
  }
  if (rec) {
    if (follow) return ['', 'stand', '正在跟随，但没有录制。要录制时先点“复原”，再点“开始录制”。'];
    const before = rec === 'saved' ? '上一段已保存。' : rec === 'incomplete' ? '上一段数据不完整，请检查录制卡片。' : '';
    return ['', 'rec_start', `${before}点“开始录制”，然后长按“跟随”开始本段任务。`];
  }
  return follow ? ['', 'stand', '正在跟随。需要停下时点“复原”；全部完成后点右上角“结束遥操”。']
    : ['', 'follow', '长按“跟随”，机器人开始跟随穿戴者。'];
}

function renderNext(run, can) {
  const [cls, action, text] = followPlan
    ? ['', null, followPlan.phase === 'delay' ? '正在倒计时，尚未发送跟随命令。' : followPlanText(followPlan)]
    : nextAction(run);
  $('nextHint').className = `next-hint ${cls}`;
  $('nextText').textContent = text;
  Object.entries(SUGGEST_BTN).forEach(([key, id]) => $(id).classList.toggle('suggest', can && key === action));
}

/* ---- 标定 ---- */
const POSES = {
  VB: { name: 'VB 姿势', hint: '准备和倒计时阶段保持 V-Pose（双手在身前并拢，四指伸直与地面平行，拇指与四指约 45°）。出现百分比进度后，再缓慢、连续地抬到 B-Pose，到位后保持。', imgs: ['v_pose.webp', 'b_pose.webp'] },
  T: { name: 'T-Pose', hint: '双臂向两侧水平展开，掌心向下。', imgs: ['t_pose.webp'] },
  A: { name: 'A-Pose', hint: '双臂自然竖直向下，双脚平行、与肩同宽，脚尖朝前。', imgs: ['a_pose.webp'] },
  P: { name: 'P-Pose', hint: '双手做 OK 手势，拇指和食指轻轻接触，不要用力挤压。', imgs: [] },
  F: { name: 'F-Pose', hint: '自然向前走 2–3 步，转身回到起点，以 A-Pose 站稳；在本动作采集结束前站定。', imgs: [] },
};
POSES.V = POSES.VB;

function poseInfo(name) {
  const key = String(name || '').toUpperCase().replace(/[\s_-]*POSE$/, '').trim();
  return POSES[key] || null;
}

const CALIB_FLOW = ['穿戴者站到标定位置，确认传感器和手套固定好', '点“开始标定”，等待准备倒计时',
  '按页面提示依次完成每个动作（动作和顺序以设备为准）', '出现“标定成功”后，对照本页 3D 预览检查姿态'];

function renderPn(run, can) {
  const pnMode = hasCalib(run.options);
  show($('toolsBar'), pnMode);
  if (!pnMode) return;
  const pn = run.teleop.pn, mode = run.teleop.mode, f = flowFor(run);
  const cap = { starting: ['warn', '采集启动中'], on: ['on', '动捕采集中'], off: ['', '已停止采集'],
    stopping: ['warn', '正在停止采集'], error: ['bad', '动捕出错'] }[pn.capture] || ['', '采集状态未知'];
  document.querySelectorAll('[data-capture]').forEach((el) => {
    el.className = `capture-state ${cap[0]}`;
    el.querySelector('span').textContent = cap[1];
  });

  const c = pn.calib;
  const busy = ['waiting', 'running'].includes(c.phase);
  let cls = '', html = '';
  if (c.phase === 'waiting') {
    cls = 'active';
    html = `<div class="calib-title">即将开始标定</div><div class="calib-count">${c.countdown}</div>
      <div class="calib-hint" style="text-align:center">秒后开始。请穿戴者站到标定位置，准备第一个动作。</div>`;
  } else if (c.phase === 'running') {
    cls = 'active';
    if (c.step === 'dispatched' || !c.pose) {
      html = '<div class="calib-title">标定中</div><div class="calib-step-text">已发送标定命令，等待设备响应…</div>';
    } else {
      const info = poseInfo(c.pose);
      const step = { prepare: '准备：摆好姿势并保持', countdown: `倒计时 ${c.value}：保持姿势`,
        progress: `采集中 ${c.value}%`, finishing: '已到 100%，等待设备确认' }[c.step] || '';
      const bar = ['progress', 'finishing'].includes(c.step) ? `<div class="progress"><div style="width:${c.value}%"></div></div>` : '';
      const imgs = info?.imgs.length ? `<div class="calib-imgs">${info.imgs.map((i) =>
        `<img src="/pose-images/${i}" alt="" onerror="this.remove()">`).join('')}</div>` : '';
      html = `<div class="calib-title">当前动作</div><div class="calib-big">${esc(info ? info.name : c.pose)}</div>
        <div class="calib-step-text">${esc(step)}</div>${bar}
        ${info ? `<div class="calib-hint">${esc(info.hint)}</div>` : ''}${imgs}`;
    }
  } else if (c.phase === 'done') {
    cls = 'done';
    html = `<div class="calib-big" style="color:#166534">✓ 标定成功</div>
      <div class="calib-hint">在本页 3D 预览中检查站姿、双脚朝向和双手姿态；抬臂、张合手指，确认与实际动作一致。<br>
      正常就点“${f.reachedWork ? '继续遥操' : '下一步'}”。出现扭曲或偏转时，检查穿戴后重新标定。</div>`;
  } else if (c.phase === 'failed') {
    cls = 'failed';
    html = `<div class="calib-big" style="color:#991b1b">标定失败</div><div class="calib-step-text">${esc(c.message)}</div>
      <div class="calib-hint">检查传感器是否亮灯、绑带和手套是否松动，然后重新标定。</div>`;
  } else {
    html = `<div class="calib-big">准备标定</div>
      <div class="calib-hint">每次开始采集前都要先标定。穿戴者站好后点“开始标定”，会先倒计时留出站位时间，之后按提示依次做动作。</div>`;
  }
  $('calibBox').className = `calib-box ${cls}`;
  setHTML($('calibBox'), html);

  // 右侧流程：已完成的打勾，当前这一项高亮
  const active = { idle: 0, failed: 0, waiting: 1, running: 2, done: 3 }[c.phase] ?? 0;
  setHTML($('calibFlow'), CALIB_FLOW.map((text, i) =>
    `<li class="${i < active ? 'done' : i === active ? 'active' : ''}">${esc(text)}</li>`).join(''));

  // 标定步骤的按钮
  const btn = $('btnCalibrate');
  btn.disabled = !can || busy || mode === 'follow';
  btn.title = mode === 'follow' ? '标定前先按“复原”' : '';
  btn.classList.toggle('primary', c.phase !== 'done');
  btn.classList.toggle('ghost', c.phase === 'done');
  $('calibBtnText').textContent = busy ? '标定中…' : c.phase === 'idle' ? '开始标定' : '重新标定';
  show($('btnCalibNext'), c.phase === 'done');
  $('btnCalibNext').textContent = f.reachedWork ? '继续遥操 →' : '下一步：开始遥操 →';
  show($('btnCalibSkip'), c.phase === 'idle' || c.phase === 'failed');
  $('btnCalibSkip').textContent = c.phase === 'failed' ? (f.reachedWork ? '先不重新标定，返回遥操' : '跳过标定')
    : '已经标定过？跳过这一步';

  // 遥操步骤里收起的标定栏
  const sum = $('calibSummary');
  sum.className = `calib-summary ${c.phase === 'done' ? 'ok' : 'warn'}`;
  sum.textContent = c.phase === 'done' ? `✓ 已完成 · ${clock(c.at)}` : c.phase === 'failed' ? '上次标定失败' : '未标定（已跳过）';
  $('btnRecalib').disabled = !can || mode === 'follow';
  show($('calibNote'), can && mode === 'follow');
  document.querySelectorAll('[data-pn-tool]').forEach((b) => { b.disabled = !can || busy; });
}

/* ---- 录制 ---- */
const REC = {
  disabled: ['', '未启用', '本次未启用录制。需要录制时，结束遥操后勾选“启用机器人录制”再开始。'],
  unknown: ['', '未连接', '还没收到机器人录制状态。确认机器人端已带 --capture 启动、网络正常。'],
  idle: ['info', '空闲', '可以开始录制'],
  starting: ['warn', '正在开始…', '请求已发送，等待机器人确认'],
  recording: ['rec', '录制中', ''],
  saving: ['warn', '正在保存…', '请等待保存完成，不要退出'],
  saved: ['ok', '已保存', '本段已保存，可以开始下一段'],
  incomplete: ['warn', '不完整', '录制已结束但数据不完整，请检查缺失话题'],
  error: ['bad', '出错', ''],
};

function renderRecording(r, o, can) {
  const key = o.recording ? r.state : 'disabled';
  const [cls, label, desc] = REC[key] || ['', key, ''];
  const hero = $('recHero');
  hero.className = `rec-hero ${cls}`;
  hero.querySelector('b').textContent = label;
  hero.querySelector('small').textContent = key === 'error' ? (r.error || '录制出错') : desc;
  let time = '';
  if (key === 'recording') time = duration(r.elapsed + (now() - r.elapsed_at) / 1000);
  else if (['saved', 'incomplete', 'saving'].includes(key) && r.elapsed > 0) time = duration(r.elapsed);
  hero.querySelector('.rec-time').textContent = time;
  $('recTask').textContent = o.recording ? `任务名：${o.task}` : '';
  const rows = [];
  if (r.session) rows.push(['录制编号', esc(r.session), '']);
  if (r.path) rows.push(['机器人上的位置', esc(r.path), '']);
  if (r.missing.length) rows.push(['缺失话题', esc(r.missing.join('、')), 'warn']);
  if (r.error && key !== 'error') rows.push(['错误', esc(r.error), 'bad']);
  setHTML($('recInfo'), rows.map(([k, v, c]) => `<dt>${k}</dt><dd class="${c}">${v}</dd>`).join(''));
  const busy = ['starting', 'recording', 'saving'].includes(key);
  $('btnRecStart').disabled = !can || !o.recording || busy || key === 'unknown';
  $('btnRecStop').disabled = !can || !o.recording || !['starting', 'recording', 'unknown', 'error'].includes(key);
  show($('recNote'), o.recording);
}

/* ------------------------------------------------------------------ 按钮 */
async function sendKey(action, onError = (message) => toast('error', message)) {
  try { await api('/api/teleop/key', { action }); return true; }
  catch (err) { onError(err.message); return false; }
}

/* 网页跟随：只保存输入的秒数；计划、截止时间和请求身份不会跨页面保存。 */
let followPlan = null; // delay → sending → return；无时长时受理即结束。
const STAND_ADVICE = '请回到电脑点复原，必要时按急停';

const FOLLOW_FIELDS = ['followDelay', 'followDuration'];
function validFollowSeconds(input, raw = input.value) {
  return /^\d+$/.test(raw) && Number.isInteger(Number(raw)) && Number(raw) <= Number(input.max);
}
function saveFollowSeconds(input) {
  if (!validFollowSeconds(input)) return;
  try { localStorage.setItem(`rp-console-${input.id}`, String(Number(input.value))); } catch (_) { /* 本页仍可使用。 */ }
}
function validateFollowTiming() {
  const errors = [];
  for (const id of FOLLOW_FIELDS) {
    const input = $(id), valid = validFollowSeconds(input);
    input.setAttribute('aria-invalid', String(!valid));
    input.style.borderColor = valid ? '' : 'var(--danger)';
    if (!valid) errors.push(`${input.labels[0].textContent}只能填 0–${input.max} 的整数`);
  }
  const message = errors.join('；'), hint = $('followTimingError');
  if (hint.textContent !== message) hint.textContent = message;
  show(hint, !!message);
  return message;
}

// 发送时必须已连接且本页持有操作权。等待自动复原时，短时断线或无人操作不撤销计划。
function standBlocked(run, { waitForControl = false } = {}) {
  if (S.controller && S.controller !== clientId) return '本页面失去操作权';
  if (!waitForControl && !connected) return '与控制台的连接已断开';
  if (!waitForControl && !S.controller) return '目前没有页面持有操作权';
  return run.status === 'running' ? '' : `遥操${RUN_TEXT[run.status] || '未运行'}`;
}

function followPlanBlock(p, atDeadline = false) {
  const run = S.run, t = run.teleop;
  const reason = standBlocked(run, { waitForControl: p.phase !== 'delay' && !atDeadline });
  if (reason) return reason;
  if (p.run !== run.started_at) return '上一次遥操已结束';
  if (t.stop_requested_by_teleop) return '遥操正在退出';
  // 命令受理可能早于 SSE 跟随回报；不能把尚未更新的旧站姿误认为已经复原。
  const lc = t.last_control;
  if (t.mode === 'stand' && (p.sawFollow || (lc?.action === 'X' && lc.ok && lc.t !== p.lastStand))) return '机器人已复原';
  if (p.phase === 'delay') {
    const alert = t.alerts.at(-1);
    if (alert?.t !== p.lastAlert?.t || alert?.text !== p.lastAlert?.text || t.pn.capture === 'error' || t.recording.state === 'error') return '遥操报告了错误';
    if (!t.publish) return '发布已关闭';
    if (runStep(run) !== 'work') return '已返回标定步骤';
    if (!p.sawFollow && t.mode === 'follow') return '已通过其他输入进入跟随';
    return followInputBlock(t);
  }
  if (t.mode === 'follow') p.sawFollow = true;
  return '';
}

function followWarning(text) {
  $('followWarning').textContent = text;
  show($('followWarning'), !!text);
}

function clearFollowPlan() {
  if (followPlan) { clearTimeout(followPlan.timer); clearTimeout(followPlan.displayTimer); }
  followPlan = null;
}

function cancelFollowPlan(reason) {
  if (!followPlan) return;
  const { phase, duration } = followPlan;
  clearFollowPlan();
  if (phase === 'delay') toast('warn', `跟随已取消：${reason}`);
  else if (duration && reason !== '已点复原' && reason !== '机器人已复原') {
    const lost = reason === '本页面失去操作权' || reason === '与控制台的连接已断开';
    followWarning(`自动复原已取消：${reason}${lost ? '，机器人会继续跟随' : ''}。${STAND_ADVICE}。`);
  }
}

function followPlanText(p) {
  if (!p) return '';
  if (p.phase === 'sending') return '跟随命令已发送，等待控制台确认。';
  const seconds = Math.max(0, Math.ceil((p.deadline - performance.now()) / 1000));
  return p.phase === 'delay' ? `${seconds} 秒后开始跟随` : `跟随中：${seconds} 秒后自动复原`;
}

function updateFollowClock(p) {
  const left = p.deadline - performance.now();
  if (p !== followPlan || p.phase === 'sending' || left <= 0) return;
  const text = followPlanText(p);
  if ($('followCountdownText').textContent !== text) $('followCountdownText').textContent = text;
  if (p.phase === 'return') $('nextText').textContent = text;
  p.displayTimer = setTimeout(() => updateFollowClock(p), Math.ceil(left % 1000 || 1000));
}

// 独立的一次性到期回调，不靠页面每秒渲染来触发。过期回调与异步应答均核对计划身份。
function checkFollowDeadline(p) {
  if (!p || p !== followPlan || p.phase === 'sending') return;
  clearTimeout(p.timer);
  const left = p.deadline - performance.now();
  if (left > 0) {
    clearTimeout(p.displayTimer);
    updateFollowClock(p);
    p.timer = setTimeout(() => checkFollowDeadline(p), Math.ceil(left));
    return;
  }
  clearTimeout(p.displayTimer);
  const reason = followPlanBlock(p, true);
  if (reason) cancelFollowPlan(reason);
  else if (p.phase === 'delay') { sendPageFollow(p); return; }
  else {
    clearFollowPlan(); // 先解除计时，再走手动复原的发送路径；失败也不重试。
    sendKey('stand', (message) => followWarning(`自动复原发送失败：${message}。${STAND_ADVICE}。`));
  }
  render();
}

async function sendPageFollow(p) {
  p.phase = 'sending';
  const accepted = sendKey('follow');
  render();
  if (!await accepted || p !== followPlan || !p.duration) {
    if (p === followPlan) { clearFollowPlan(); render(); }
    return;
  }
  p.phase = 'return';
  p.deadline = performance.now() + 1000 * p.duration;
  checkFollowDeadline(p);
  render();
}

function startPageFollow() {
  if (followPlan) return;
  const run = S.run, t = run.teleop;
  const reason = validateFollowTiming() || standBlocked(run) || followInputBlock(t);
  if (reason) { toast('warn', `未发送跟随：${reason}`); render(); return; }
  const delay = Number($('followDelay').value), duration = Number($('followDuration').value);
  if (delay && !t.publish) { toast('warn', '未发送跟随：发布已关闭'); return; }
  followWarning('');
  const p = followPlan = { phase: 'delay', duration, run: run.started_at, deadline: performance.now() + delay * 1000,
    lastAlert: t.alerts.at(-1), sawFollow: t.mode === 'follow', lastStand: t.last_control?.action === 'X' ? t.last_control.t : null };
  if (!delay) { sendPageFollow(p); return; }
  checkFollowDeadline(p);
  render();
}

function bindFollowTiming() {
  const hint = document.createElement('p');
  hint.id = 'followTimingError'; hint.className = 'follow-timing-note hidden';
  hint.style.color = 'var(--danger)'; hint.setAttribute('role', 'status');
  $('followTimingNote').before(hint);
  for (const id of FOLLOW_FIELDS) {
    const input = $(id);
    input.setAttribute('aria-describedby', 'followTimingError followTimingNote');
    try {
      const saved = localStorage.getItem(`rp-console-${id}`);
      if (saved !== null) {
        if (validFollowSeconds(input, saved)) input.value = saved;
        else {
          input.value = '0'; saveFollowSeconds(input);
          toast('warn', `${input.labels[0].textContent}的保存值无效，已恢复为 0。`);
        }
      }
    } catch (_) { /* 无法读取存储时使用页面默认值。 */ }
    const edited = () => { validateFollowTiming(); saveFollowSeconds(input); render(); };
    input.addEventListener('input', edited);
    input.addEventListener('change', edited);
  }
  validateFollowTiming();
  $('cancelFollow').addEventListener('click', () => {
    if (followPlan?.phase === 'delay') { cancelFollowPlan('已点取消'); render(); }
  });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') checkFollowDeadline(followPlan);
  });
  window.addEventListener('pagehide', clearFollowPlan);
  window.addEventListener('pageshow', () => render()); // 从往返缓存恢复也不续上旧计时。
}

function bindPreviewLayout() {
  const layout = $('runLayout');
  let scheduled = false;
  function measure() {
    if (scheduled || !$('posePreview').classList.contains('has-scene')) return;
    scheduled = true;
    requestAnimationFrame(() => {
      scheduled = false;
      const top = `${Math.round(layout.getBoundingClientRect().top)}px`;
      if (layout.style.getPropertyValue('--run-top') !== top) layout.style.setProperty('--run-top', top);
    });
  }
  new ResizeObserver(measure).observe($('runView'));
  window.addEventListener('resize', measure);
  window.addEventListener('scroll', measure, { passive: true });
}

function bindActions() {
  bindPreviewLayout();
  bindFollowTiming();
  document.querySelectorAll('[data-action]').forEach((btn) => btn.addEventListener('click', () => {
    if (btn.disabled) return;
    const action = btn.dataset.action;
    const cancel = followPlan && (action === 'stand' || (action === 'calibrate' && followPlan.phase === 'delay'));
    if (cancel) cancelFollowPlan(action === 'stand' ? '已点复原' : '已点重新标定');
    sendKey(action).then((ok) => { if (ok && action === 'stand') followWarning(''); });
    if (cancel) render();
  }));
  document.querySelectorAll('[data-hold]').forEach((btn) => setupHold(btn, btn.dataset.hold));
  $('previewReload').addEventListener('click', () => {
    const frame = $('previewFrame');
    const src = frame.getAttribute('src');
    if (src) frame.src = src; // 只重新连接画面，不影响遥操进程或操作权。
  });
  $('stopBtn').addEventListener('click', stopTeleop);
  $('claimBtn').addEventListener('click', async () => {
    try { await api('/api/control/claim'); toast('ok', '本页面现在可以操作'); } catch (err) { toast('error', err.message); }
  });
  // “下一步 / 跳过”只改变本页面显示，不发送命令。
  $('btnCalibNext').addEventListener('click', () => {
    if (!S) return;
    flowFor(S.run).seenCalib = S.run.teleop.pn.calib.at;
    saveFlow(); render();
  });
  $('btnCalibSkip').addEventListener('click', async () => {
    if (!S) return;
    const c = S.run.teleop.pn.calib, f = flowFor(S.run);
    // 没有成功标定就进入遥操都要确认：从未标定，或刚才的标定失败了。
    if (c.phase === 'idle' || c.phase === 'failed') {
      const failed = c.phase === 'failed';
      const ok = await confirmDialog(failed ? '标定失败，仍要跳过？' : '跳过标定？',
        `${failed ? '<b>刚才的标定没有成功。</b>' : ''}只有这套动捕<b>本次已经标定过</b>（例如只是重新启动了遥操）才可以跳过。<br>没有标定就跟随，机器人动作可能异常。`, '跳过标定');
      if (!ok) return;
      if (failed) f.seenCalib = c.at; else f.skipped = true;
    } else {
      f.seenCalib = c.at;
    }
    saveFlow(); render();
  });
  $('alerts').addEventListener('click', (e) => {
    const key = e.target.dataset?.dismiss;
    if (key) { dismissedAlerts.add(key); render(); }
  });
}

// 长按约 1 秒才触发（跟随、发布开关），松手或移出按钮即取消。
function setupHold(btn, action, ms = 1000) {
  const fill = btn.querySelector('.hold-fill');
  let start = 0, raf = 0;
  const reset = () => { cancelAnimationFrame(raf); raf = 0; fill.style.transform = 'scaleX(0)'; };
  const tick = () => {
    // 按住期间按钮变灰（例如操作权被别的页面接管、连接断开）就取消，不再发送。
    if (btn.disabled) { reset(); return; }
    const p = Math.min(1, (performance.now() - start) / ms);
    fill.style.transform = `scaleX(${p})`;
    if (p < 1) { raf = requestAnimationFrame(tick); return; }
    reset();
    btn.classList.remove('fired'); void btn.offsetWidth; btn.classList.add('fired');
    if (action === 'follow') { startPageFollow(); return; }
    if (action === 'publish' && followPlan?.phase === 'delay') {
      cancelFollowPlan('正在关闭发布'); render();
    }
    sendKey(action);
  };
  btn.addEventListener('pointerdown', (e) => {
    if (btn.disabled || raf || e.button > 0) return;
    e.preventDefault();
    start = performance.now();
    raf = requestAnimationFrame(tick);
  });
  ['pointerup', 'pointerleave', 'pointercancel'].forEach((ev) => btn.addEventListener(ev, reset));
  btn.addEventListener('contextmenu', (e) => e.preventDefault());
  btn.addEventListener('click', (e) => {
    // 单击不触发；用键盘时提示需要按住。
    if (e.detail === 0) toast('info', '这个按钮需要用鼠标按住约 1 秒');
  });
}

async function stopTeleop() {
  if (followPlan) { cancelFollowPlan('已点结束遥操'); render(); }
  const t = S.run.teleop, st = S.run.status;
  const recBusy = S.run.options?.recording && ['starting', 'recording', 'saving'].includes(t.recording.state);
  let body = st === 'starting' ? '将取消启动，遥操程序会退出。' :
    '将停止向机器人发送目标。结束前请确认机器人已复原，并已按现场流程做好支撑。'
    + '<div class="warn-box"><b>正常收尾顺序：</b>先点“复原”，再“停止并保存”录制并等待出现“已保存”；支撑机器人后，在“机器人电机与推理”中依次点“停止推理”和“失能”，最后结束遥操。本页<b>不会自动停止推理或让机器人失能</b>，请逐项确认。</div>';
  if (recBusy) body += '<div class="warn-box"><b>机器人仍在录制。</b>结束遥操不会停止机器人端录制，建议先点“停止并保存”，等出现“已保存”再结束。</div>';
  const ok = await confirmDialog(st === 'starting' ? '取消启动？' : '结束遥操？', body, recBusy ? '仍然结束' : '结束遥操');
  if (!ok) return;
  try { await api('/api/teleop/stop'); } catch (err) { toast('error', err.message); }
}

// 在可操作时打开、还没确认的对话框；本页失去操作权时由 render() 取消。
let pendingDialog = null;

function confirmDialog(title, html, okText) {
  return new Promise((resolve) => {
    $('modalTitle').textContent = title;
    $('modalBody').innerHTML = html;
    $('modalOk').textContent = okText;
    show($('modal'), true);
    $('modalCancel').focus();
    const done = (value) => {
      if (pendingDialog === done) pendingDialog = null;
      show($('modal'), false);
      $('modalOk').onclick = $('modalCancel').onclick = $('modal').onclick = document.onkeydown = null;
      resolve(value);
    };
    pendingDialog = isController ? done : null;
    $('modalOk').onclick = () => done(true);
    $('modalCancel').onclick = () => done(false);
    $('modal').onclick = (e) => { if (e.target === $('modal')) done(false); };
    document.onkeydown = (e) => { if (e.key === 'Escape') done(false); };
  });
}

/* ------------------------------------------------------------------ 提示 */
function toast(level, text) {
  const el = document.createElement('div');
  el.className = `toast ${level || 'info'}`;
  el.textContent = text;
  $('toasts').prepend(el);
  while ($('toasts').children.length > 5) $('toasts').lastChild.remove();
  setTimeout(() => { el.classList.add('out'); setTimeout(() => el.remove(), 300); }, level === 'error' ? 9000 : 4500);
}

/* ------------------------------------------------------------------ 设备与数据管理 */
function previewSummary(result) {
  const plan = result.plan;
  if (plan) {
    const place = result.location === 'robot' || result.location === 'remote' ? '机器人' : '本机';
    // Like ./record, a robot deletion shows the local copy's state (not re-verified now).
    const copy = result.local_copy ? `<br><b>本机副本：</b>${esc(result.local_copy)}（本次未重新校验）` : '';
    return `<p><b>位置：</b>${place}<br><b>录制：</b>${esc(plan.name)}<br><b>范围：</b>${plan.cache_only ? '仅回放缓存' : '列出的录制及关联文件'}${copy}</p><ul>${(plan.entries || []).map((entry) => `<li>${esc(entry.path)}（${(Number(entry.bytes || 0) / 1048576).toFixed(2)} MiB）</li>`).join('')}</ul>`;
  }
  return `<p><b>录制编号：</b>${esc(result.session_id)}<br><b>状态：</b>${esc(result.recording_state)}<br>${esc(result.message || '')}</p>`;
}

const operating = () => isController && connected;

// limitMs 为 null 时一直等到任务结束（下载可能超过两分钟；后台自己有超时，超时会标成“结果待确认”）。
async function submitManagement(path, payload, wait = false, limitMs = 120000) {
  if (!operating()) throw new Error('页面未连接或没有操作权');
  const response = await api(path, payload);
  if (!wait || !response.task_id) return response;
  const deadline = Date.now() + (limitMs ?? Infinity);
  while (Date.now() < deadline) {
    const job = S?.jobs?.find((j) => j.id === response.task_id);
    if (job && job.status !== 'running') {
      if (job.status !== 'done') throw new Error(job.message || '操作未完成');
      return job.result;
    }
    if (!connected) throw new Error('连接已断开。后台任务可能仍在运行，重连后查看结果。');
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error('等待超时，请查看任务结果，不要重复操作。');
}

/* ---- 机器人电机与推理：替代板端手柄共用的一组服务 ---- */
const ROBOT_ACTIONS = ['enable', 'reset', 'start_inference', 'reset_left', 'reset_right', 'wave_left', 'wave_right',
  'stop_inference', 'disable'];
const NORMAL_ROBOT_ACTIONS = ['enable', 'reset', 'start_inference', 'reset_left', 'reset_right', 'wave_left', 'wave_right'];
const ROBOT_ACTION_TEXT = {
  enable: '使能并回零双手', reset: '身体复位', start_inference: '开始推理',
  stop_inference: '停止推理', disable: '失能', reset_left: '左手回零', reset_right: '右手回零',
  wave_left: '左手测试', wave_right: '右手测试',
};
const ROBOT_GROUP_TEXT = { 'robot-control': '电机操作', 'robot-stop': '停止推理', 'robot-disable': '失能' };
const ROBOT_SERVICE_TEXT = {
  '/init_motors': '使能电机', '/deinit_motors': '失能电机', '/reset_joints': '身体复位',
  '/start_inference': '开始推理', '/stop_inference': '停止推理',
  '/dexhand_left/reset': '左手回零', '/dexhand_right/reset': '右手回零',
  wave_left: '左手测试', wave_right: '右手测试',
};
// A request is locked from the click until its job finishes, including before the 202 response.
const ROBOT_PENDING_MS = 30000;
const ROBOT_JOB_PENDING_MS = 120000;
let controlPending = new Map();

const CONTROL_CONFIRM = {
  enable: {
    title: '使能机器人电机并回零双手？',
    body: '<p>请确认：急停有人看守，机器人已做好支撑，周围留有动作空间。</p>'
      + '<p>使能会让电机上电，成功后再分别请求左手和右手回零。回零返回成功只表示命令已受理，请现场观察双手完成回零。</p>'
      + '<p><b>这不是急停，也不会开始推理或让机器人跟随。</b></p>',
    ok: '确认使能',
  },
  reset: {
    title: '让机器人身体复位？',
    body: '<p>机器人身体会回到复位站姿。请确认已有支撑、周围留有动作空间，并且急停有人看守。</p>'
      + '<p><b>这不是急停。</b>复位返回成功只表示命令已受理，请现场观察动作完成。</p>',
    ok: '确认复位',
  },
  start_inference: {
    title: '开始推理？',
    body: '<p>推理程序会开始运行。它不代表网页已经开始向机器人发布遥操目标，但机器人仍可能按板端程序的动作响应。</p>'
      + '<p>请确认已有支撑、周围留有动作空间，并且急停有人看守。<b>这不是急停。</b></p>',
    ok: '确认开始推理',
  },
  disable: {
    title: '让机器人失能？',
    body: '<p>失能后电机不再保持位置，机器人可能因重力下坠。</p>'
      + '<p>请确认<b>已有可靠支撑</b>、周围留有动作空间、急停有人看守、周围无人。<b>这不是急停。</b></p>',
    ok: '确认失能',
  },
  reset_left: {
    title: '让左手回零？',
    body: '<p>只让左手回零。请确认机器人已有支撑、周围留有动作空间，这只手周围无人、没有卡住，并且急停有人看守。</p>'
      + '<p>返回成功只表示命令已受理，请现场观察左手完成回零。</p>',
    ok: '确认左手回零',
  },
  reset_right: {
    title: '让右手回零？',
    body: '<p>只让右手回零。请确认机器人已有支撑、周围留有动作空间，这只手周围无人、没有卡住，并且急停有人看守。</p>'
      + '<p>返回成功只表示命令已受理，请现场观察右手完成回零。</p>',
    ok: '确认右手回零',
  },
  wave_left: {
    title: '让左手做测试动作？',
    body: '<p>左手手指会做约 10 秒的测试动作：拇指侧摆、拇指屈伸、四指运动。</p>'
      + '<p>请确认已先完成“使能并回零双手”，机器人已有支撑、这只手周围无人且没有卡住，并且急停有人看守。</p>'
      + '<p><b>返回成功只表示测试动作已发送，不代表测试通过</b>，请现场观察动作是否正常。遥操运行中不能做手部测试。</p>',
    ok: '确认左手测试',
  },
  wave_right: {
    title: '让右手做测试动作？',
    body: '<p>右手手指会做约 10 秒的测试动作：拇指侧摆、拇指屈伸、四指运动。</p>'
      + '<p>请确认已先完成“使能并回零双手”，机器人已有支撑、这只手周围无人且没有卡住，并且急停有人看守。</p>'
      + '<p><b>返回成功只表示测试动作已发送，不代表测试通过</b>，请现场观察动作是否正常。遥操运行中不能做手部测试。</p>',
    ok: '确认右手测试',
  },
};

function robotControlConfirmation(action) {
  // 停止推理是现场常用的立即停止操作，按约定单击直接发送。
  return action === 'stop_inference' ? null : CONTROL_CONFIRM[action] || null;
}

function robotControlPath(action) { return `/api/devices/control/${action}`; }
function robotControlPayload(action, mode) { return { confirmed: true, mode }; }

function controlRequestActive(action, jobs = S?.jobs || [], nowMs = Date.now()) {
  const pending = controlPending.get(action);
  if (!pending) return false;
  if (pending.task_id) {
    const job = (jobs || []).find((item) => item.id === pending.task_id);
    if (job && job.status !== 'running') { controlPending.delete(action); return false; }
    if (nowMs - pending.at > ROBOT_JOB_PENDING_MS) { controlPending.delete(action); return false; }
    return true;
  }
  // No task id yet: the POST may still be on its way to the server.
  if (nowMs - pending.at > ROBOT_PENDING_MS) { controlPending.delete(action); return false; }
  return true;
}

function controlStatusText(status) {
  return ({ succeeded: '成功', success: '成功', ok: '成功', done: '完成', accepted: '已受理', running: '处理中',
    partial: '部分完成', failed: '失败', error: '失败', timeout: '超时', unknown: '结果待确认',
    interrupted: '已中断', skipped: '未执行', not_called: '未调用', pending: '等待中' }[status] || status || '未知');
}

function controlTone(status) {
  return ({ succeeded: 'ok', success: 'ok', ok: 'ok', done: 'ok', accepted: 'info', running: 'info',
    partial: 'warn', timeout: 'warn', unknown: 'warn', interrupted: 'warn', pending: 'warn',
    skipped: 'muted', not_called: 'muted', failed: 'bad', error: 'bad' }[status] || 'muted');
}

function robotControlStepsHTML(steps) {
  if (!Array.isArray(steps) || !steps.length) return '';
  return `<div class="control-steps">${steps.map((step) => {
    const tone = controlTone(step?.status);
    return `<div class="control-step tone-${tone}"><b>${esc(ROBOT_SERVICE_TEXT[step?.service] || step?.service || '服务')}</b>`
      + `<span>${esc(controlStatusText(step?.status))}</span>`
      + `${step?.message ? `<small>${esc(step.message)}</small>` : ''}</div>`;
  }).join('')}</div>`;
}

// Latest snapshot result (devices.results.control). It is history, never a live "enabled/inferring" state.
function robotControlResultHTML(result) {
  if (!result) return '<p class="note">还没有通过网页操作过机器人电机或推理。第一次操作后，这里显示上次操作结果。</p>';
  const tone = controlTone(result.status);
  return `<div class="control-result tone-${tone}">`
    + `<div class="control-result-head"><b>上次操作：${esc(ROBOT_ACTION_TEXT[result.action] || result.action || '未知操作')}</b>`
    + `<span class="control-result-status">${esc(controlStatusText(result.status))}</span>`
    + `${result.updated_at ? `<small>${clock(result.updated_at)}</small>` : ''}</div>`
    + `${result.message ? `<div class="control-result-message">${esc(result.message)}</div>` : ''}`
    + (result.action === 'stop_inference' && result.status === 'succeeded'
      ? '<div class="control-result-message">停止推理不会卸力：电机仍使能，机器人保持停止前的姿态。需要卸力时先确认支撑，再点“失能”。</div>' : '')
    + (['wave_left', 'wave_right'].includes(result.action) && result.status === 'succeeded'
      ? '<div class="control-result-message">测试动作已发送不代表测试通过：请现场观察拇指侧摆、拇指屈伸和四指运动是否正常。</div>' : '')
    + robotControlStepsHTML(result.steps) + '</div>';
}

function robotControlJobRows(jobs) {
  return (jobs || [])
    .filter((job) => job && ['robot-control', 'robot-stop', 'robot-disable'].includes(job.group))
    .sort((a, b) => (b.ended_at || b.started_at || 0) - (a.ended_at || a.started_at || 0))
    .slice(0, 12);
}

function robotControlJobHTML(job) {
  const label = ROBOT_ACTION_TEXT[job.kind] || job.kind || ROBOT_GROUP_TEXT[job.group] || job.group;
  const time = job.ended_at || job.started_at;
  return `<div class="control-job tone-${controlTone(job.status)}${job.status === 'failed' ? ' failed' : ''}">`
    + `<div class="control-job-head"><b>${esc(label)}</b>`
    + `<span>${esc(controlStatusText(job.status))}</span>${time ? `<small>${clock(time)}</small>` : ''}</div>`
    + `<div class="control-job-message">${esc(job.message || '')}</div>`
    + robotControlStepsHTML(job.result && job.result.steps) + '</div>';
}

// The robot exposes no live "enabled / inference running" query. Only this console's own
// successful operations say what we know; null means unknown (never guess a state).
function robotControlKnown() {
  const at = (job) => job.ended_at || job.started_at || 0;
  // Job rows carry the label in kind; the action id and its outcome live in result.
  const jobs = (S?.jobs || []).filter((job) => job && job.status === 'done' && job.result
    && job.result.action && job.result.status === 'succeeded'
    && ['robot-control', 'robot-stop', 'robot-disable'].includes(job.group));
  const last = (kinds) => jobs.filter((job) => kinds.includes(job.result.action)).sort((a, b) => at(b) - at(a))[0];
  const state = (on, off) => {
    const a = last(on), b = last(off);
    if (!a) return b ? false : null;
    if (!b) return true;
    return at(a) >= at(b);
  };
  return { motors: state(['enable'], ['disable']), inference: state(['start_inference'], ['stop_inference']) };
}

function robotActionStateReason(known, action) {
  if (!known) return '';
  if (known.motors === false
    && ['reset', 'start_inference', 'reset_left', 'reset_right', 'wave_left', 'wave_right'].includes(action))
    return '按本次控制台记录，电机已失能；请先“使能并回零双手”。';
  if (action === 'stop_inference' && known.inference === false)
    return '按本次控制台记录，推理已停止。';
  if (action === 'disable' && known.motors === false)
    return '按本次控制台记录，电机已失能。';
  return '';
}

function robotControlView() {
  const run = S.run;
  const active = ['starting', 'running', 'stopping'].includes(run.status);
  const modeId = active ? (run.options?.mode || setup.mode) : setup.mode;
  const mode = hello?.modes?.find((item) => item.id === modeId);
  // Demo mode never talks to the robot, including a mock console (the server rejects it too).
  const lastChecked = S.devices?.mode;
  const lastCheckedMode = hello?.modes?.find((item) => item.id === lastChecked);
  const demoBlocked = !!(mode && mode.demo);
  const operated = connected && isController;
  // Match the server's control_ready(): a completed check in a real (non-demo) mode.
  const robot = S.devices?.robot || {};
  // Idle actions are sent with setup.mode, so the check must have been made for that same mode;
  // while a run is active the server's run mode decides and only a real-mode check is needed.
  const checked = robot.updated_at != null && !!lastChecked && !lastCheckedMode?.demo
    && (active || lastChecked === modeId);
  const jobs = S.jobs || [];
  const groupBusy = (group) => jobs.some((job) => job.group === group && job.status === 'running');
  const normalBusy = NORMAL_ROBOT_ACTIONS.some((action) => controlRequestActive(action, jobs));
  const stopBusy = groupBusy('robot-stop') || controlRequestActive('stop_inference', jobs);
  const disableBusy = groupBusy('robot-disable') || controlRequestActive('disable', jobs);
  const normalBlocked = !operated || demoBlocked || !checked
    || groupBusy('robot-control') || normalBusy || stopBusy || disableBusy;
  return {
    active, modeId: modeId || null, demo: !!(mode && mode.demo), demoBlocked, operated, checked,
    normalBlocked, stopBusy, disableBusy, known: robotControlKnown(),
    stopBlocked: !operated || demoBlocked || stopBusy,
    disableBlocked: !operated || demoBlocked || disableBusy,
    reason: !operated ? '页面未连接或没有操作权，不能操作机器人。'
      : demoBlocked ? '演示模式不执行真实机器人操作。'
        : !checked ? '设备尚未检查：请先在“设备准备”点“检查连接与环境”。'
          : normalBlocked ? '机器人操作进行中，请等待当前任务完成。' : '',
  };
}

function renderRobotControl() {
  if (!S) return;
  const card = $('robotControlCard');
  const view = robotControlView();
  if (view.active) {
    if (card.parentElement !== $('runLayout')) $('runLayout').insertBefore(card, $('startingCard'));
  } else if (managementView === 'device') {
    if (card.parentElement !== $('devicePanel')) $('devicePanel').insertBefore(card, $('deviceResults').nextSibling);
  } else if (card.parentElement !== $('robotControlHome')) {
    $('robotControlHome').appendChild(card);
  }
  show(card, view.active || managementView === 'device');
  document.querySelectorAll('[data-robot-action]').forEach((button) => {
    const action = button.dataset.robotAction;
    const blocked = botActionBlocked(view, action);
    button.disabled = !!blocked;
    button.title = blocked;
  });
  show($('robotControlReason'), !!view.reason);
  $('robotControlReason').textContent = view.reason || '';
  // Default view: only the newest result. Earlier operations collapse into a details block.
  const rows = robotControlJobRows(S.jobs);
  const result = S.devices?.results?.control;
  const running = rows[0]?.status === 'running' ? rows[0] : null;
  setHTML($('robotControlLast'), running ? robotControlJobHTML(running)
    : result ? robotControlResultHTML(result)
      : rows[0] ? robotControlJobHTML(rows[0]) : robotControlResultHTML(null));
  setHTML($('robotControlJobs'), rows.slice(1).map(robotControlJobHTML).join(''));
  show($('robotControlHistory'), rows.length > 1);
}

function botActionBlocked(view, action) {
  if (!['stop_inference', 'disable'].includes(action)) {
    if (view.normalBlocked) return view.reason || '当前不能执行这个操作';
    // The teleop hand bridge publishes to the same /dexhand_<side>/cmd topic.
    if (['wave_left', 'wave_right'].includes(action) && view.active)
      return '遥操运行中不能做手部测试：请先结束遥操，在“设备准备”中测试。';
  } else {
    if (view.demoBlocked) return '演示模式不执行真实机器人操作';
    if (!view.operated) return '页面未连接或没有操作权，不能操作机器人。';
    if (action === 'stop_inference' ? view.stopBusy : view.disableBusy) return '对应任务进行中，请等待完成';
  }
  return view.operated && !view.demoBlocked ? robotActionStateReason(view.known, action) : '';
}

async function runRobotControl(action) {
  if (!ROBOT_ACTIONS.includes(action) || !S || pendingDialog) return;
  const before = robotControlView();
  const blocked = botActionBlocked(before, action);
  if (blocked || controlRequestActive(action)) {
    if (blocked) toast('warn', blocked);
    return;
  }
  const confirmation = robotControlConfirmation(action);
  if (confirmation) {
    const confirmed = await confirmDialog(confirmation.title, confirmation.body, confirmation.ok);
    if (!confirmed) return;
  }
  if (!operating() || !S) { toast('warn', '本页面已不能操作，未执行'); return; }
  // Re-check after the dialog: another page, job or connection may have changed meanwhile.
  const current = robotControlView();
  const blockedNow = botActionBlocked(current, action);
  if (blockedNow || controlRequestActive(action)) {
    toast('warn', blockedNow || '当前不能执行这个操作');
    return;
  }
  // Lock before the POST so a second click cannot send the same request before the 202 arrives.
  controlPending.set(action, { task_id: null, at: Date.now() });
  renderRobotControl();
  try {
    const response = await api(robotControlPath(action), robotControlPayload(action, current.modeId));
    controlPending.set(action, { task_id: response?.task_id || null, at: Date.now() });
    toast('info', `${ROBOT_ACTION_TEXT[action]}请求已发送，等待机器人处理`);
  } catch (err) {
    controlPending.delete(action);
    toast('error', err.message);
  } finally {
    if (S) renderRobotControl();
  }
}

function bindRobotControl() {
  $('robotControlCard').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-robot-action]');
    if (!button || button.disabled) return;
    runRobotControl(button.dataset.robotAction);
  });
}

/* ---- PICO PC Service：只在“设备准备”且选择 PICO 手柄时显示 ---- */
const PC_SERVICE_MODE = 'pico_controller';
const PC_SERVICE_GROUP = 'pc-service';
const PC_SERVICE_ACTIONS = ['check', 'start', 'stop'];
const PC_SERVICE_STATUS = {
  unconfigured: ['muted', '未配置'],
  stopped: ['muted', '已停止'],
  starting: ['warn', '启动中'],
  running: ['ok', '运行中'],
  external: ['info', '外部占用'],
  failed: ['bad', '启动失败'],
  stopping: ['warn', '正在停止'],
};
const PC_SERVICE_ACTION_TEXT = { check: '检查 PC Service', start: '启动 PC Service', stop: '停止 PC Service' };
const PC_SERVICE_MESSAGE = {
  unconfigured: 'PC Service 尚未配置，无法启动。',
  stopped: 'PC Service 未运行。',
  starting: 'PC Service 正在启动，请稍候。',
  running: 'PC Service 已就绪；这不代表头显已连接。',
  external: 'PC Service 由其他程序启动，网页只能查看状态。',
  failed: 'PC Service 启动失败，请查看日志后重试。',
  stopping: 'PC Service 正在停止，请稍候。',
};
const PC_SERVICE_CONFIRM = {
  start: {
    title: '启动 PICO PC Service？',
    body: '<p>启动后 PC Service 会在本机运行，允许局域网内的 PICO 头显连接。'
      + '<b>它不会向机器人发布动作，也不会开始遥操。</b></p>'
      + '<p>请确认头显与电脑在同一网络、急停有人看守，并且机器人已有支撑。</p>',
    ok: '确认启动',
  },
  stop: {
    title: '停止 PICO PC Service？',
    body: '<p>停止后 PICO 头显会断开，正在使用 PICO 手柄的遥操将无法继续。</p>'
      + '<p>请确认当前没有进行中的遥操，并已按现场流程收尾。<b>这不是急停。</b></p>',
    ok: '确认停止',
  },
};

function pcServicePath(action) { return `/api/devices/pc-service/${action}`; }
function pcServicePayload(action) {
  // 检查只报告状态；启停需要页面确认，服务端也要求 confirmed。
  return action === 'check' ? { mode: PC_SERVICE_MODE } : { mode: PC_SERVICE_MODE, confirmed: true };
}
function pcServiceState(status) { return PC_SERVICE_STATUS[status] || ['muted', '未检查']; }

function pcServiceView() {
  const pc = S?.devices?.pc_service || {};
  const status = typeof pc.status === 'string' ? pc.status : 'unknown';
  const operated = connected && isController;
  const teleopActive = ['starting', 'running', 'stopping'].includes(S?.run?.status);
  const jobs = S?.jobs || [];
  const pending = PC_SERVICE_ACTIONS.some((action) => controlRequestActive(`pc-service-${action}`, jobs));
  const jobBusy = jobs.some((job) => job?.group === PC_SERVICE_GROUP && job.status === 'running');
  const busy = pending || jobBusy || ['starting', 'stopping'].includes(status);
  const external = status === 'external' || (status === 'running' && pc.owned === false);
  const configured = pc.configured !== false;
  const checkBlocked = !operated || busy;
  const startBlocked = !operated || teleopActive || busy || external
    || pc.owned === true || status === 'running' || status === 'unconfigured' || !configured;
  const stopBlocked = !operated || teleopActive || busy
    || !['running', 'failed'].includes(status) || pc.owned !== true;
  const reason = !operated ? '页面未连接或没有操作权，不能操作 PC Service。'
    : teleopActive ? '遥操进行中，不能启动或停止 PC Service。'
      : busy ? 'PC Service 操作进行中，请等待完成。' : '';
  const checkTitle = !checkBlocked ? ''
    : !operated ? '页面未连接或没有操作权' : reason;
  const startTitle = !startBlocked ? ''
    : !operated || teleopActive || busy ? reason
      : external ? 'PC Service 由其他程序占用，网页不能启动。'
        : status === 'running' ? 'PC Service 已在运行，不能重复启动。'
          : pc.owned === true ? '本控制台的进程仍在，请先停止再启动。'
          : status === 'unconfigured' || !configured ? 'PC Service 尚未配置，无法启动。' : reason;
  const stopTitle = !stopBlocked ? ''
    : !operated || teleopActive || busy ? reason
      : external || pc.owned === false ? 'PC Service 由其他程序启动，网页不能停止。'
        : 'PC Service 未在运行。';
  return {
    shown: managementView === 'device' && setup.mode === PC_SERVICE_MODE,
    status, operated, teleopActive, busy, checkBlocked, startBlocked, stopBlocked,
    checkTitle, startTitle, stopTitle,
    message: typeof pc.message === 'string' ? pc.message : '',
    logPath: typeof pc.log_path === 'string' ? pc.log_path : '',
    owned: pc.owned, configured: pc.configured,
  };
}

function renderPcService() {
  const view = pcServiceView();
  show($('pcServiceCard'), view.shown);
  if (!view.shown) return;
  const [tone, label] = pcServiceState(view.status);
  $('pcServiceCard').dataset.tone = tone;
  const pill = $('pcServiceState');
  pill.className = `status-pill tone-${tone}`;
  pill.textContent = label;
  $('pcServiceMessage').textContent = view.message
    || PC_SERVICE_MESSAGE[view.status] || '尚未检查 PC Service 状态。';
  const meta = [];
  if (view.configured === false) meta.push('尚未配置');
  if (view.owned === true) meta.push('由本控制台启动');
  else if (view.owned === false && ['running', 'external'].includes(view.status)) meta.push('由其他程序启动');
  $('pcServiceMeta').textContent = meta.join(' · ');
  show($('pcServiceMeta'), !!meta.length);
  // 只显示简明结果和日志路径，不把原始日志堆到页面上。
  $('pcServiceLog').textContent = view.logPath ? `日志：${view.logPath}` : '';
  show($('pcServiceLog'), !!view.logPath);
  $('pcServiceCheck').disabled = view.checkBlocked;
  $('pcServiceCheck').title = view.checkTitle;
  $('pcServiceStart').disabled = view.startBlocked;
  $('pcServiceStart').title = view.startTitle;
  $('pcServiceStop').disabled = view.stopBlocked;
  $('pcServiceStop').title = view.stopTitle;
}

async function runPcService(action) {
  if (!PC_SERVICE_ACTIONS.includes(action) || !S || pendingDialog) return;
  const before = pcServiceView();
  const blocked = action === 'check' ? before.checkBlocked
    : action === 'start' ? before.startBlocked : before.stopBlocked;
  if (blocked) {
    toast('warn', action === 'start' ? before.startTitle
      : action === 'stop' ? before.stopTitle : before.checkTitle);
    return;
  }
  if (action !== 'check') {
    const confirmation = PC_SERVICE_CONFIRM[action];
    if (!(await confirmDialog(confirmation.title, confirmation.body, confirmation.ok))) return;
    if (!operating()) { toast('warn', '本页面已不能操作，未执行'); return; }
    // 确认期间状态、任务或操作权可能已经变化，发送前再检查一次。
    const current = pcServiceView();
    if (action === 'start' ? current.startBlocked : current.stopBlocked) {
      toast('warn', action === 'start' ? current.startTitle : current.stopTitle);
      return;
    }
  }
  // 与机器人电机操作共用同一套“请求已发出但任务号未到”锁定机制。
  const key = `pc-service-${action}`;
  controlPending.set(key, { task_id: null, at: Date.now() });
  renderPcService();
  try {
    const response = await submitManagement(pcServicePath(action), pcServicePayload(action));
    controlPending.set(key, { task_id: response?.task_id || null, at: Date.now() });
    toast('info', `${PC_SERVICE_ACTION_TEXT[action]}请求已发送`);
  } catch (err) {
    controlPending.delete(key);
    toast('error', err.message);
  } finally {
    if (S) renderPcService();
  }
}

function bindPcService() {
  $('pcServiceCheck').addEventListener('click', () => runPcService('check'));
  $('pcServiceStart').addEventListener('click', () => runPcService('start'));
  $('pcServiceStop').addEventListener('click', () => runPcService('stop'));
}

function bindManagement() {
  const open = (view) => { managementView = view; render(); };
  $('navSetup').onclick = $('managementBack').onclick = () => open(null);
  $('navDevices').onclick = () => open('device');
  $('navData').onclick = () => open('data');
  const action = (id, fn) => $(id).addEventListener('click', async () => {
    $(id).disabled = true;
    try { await fn(); } catch (err) { toast('error', err.message); }
    finally { render(); }
  });
  action('deviceCheck', () => submitManagement('/api/devices/check', { mode: setup.mode }));
  action('robotStart', async () => {
    // Real starts need the configured robot SSH user's password for the inference realtime manager's sudo.
    const passwordField = hello?.mock ? '' : '<label class="modal-field">机器人 SSH 用户密码<input type="password" id="robotPassword" autocomplete="off" spellcheck="false"><small>推理的实时隔离程序需要 sudo 验证。密码只用于本次启动，不保存、不写入日志。</small></label>';
    const pending = confirmDialog('启动机器人程序？', `<p>请确认急停有人看守、机器人支撑到位。此操作只启动板端程序，<b>不会自动使能电机、复位或开始推理</b>；启动后在“机器人电机与推理”中单独操作。</p><p>机器人端脚本会先编译灵巧手程序，再依次启动推理、手柄、灵巧手和采集，<b>可能需要几分钟</b>；期间显示“处理中”，不要关闭控制台或重复点击。</p>${passwordField}`, '确认启动');
    const input = $('robotPassword');
    if (input) {
      input.focus();
      input.addEventListener('keydown', (e) => { if (e.key === 'Enter') $('modalOk').click(); });
    }
    const confirmed = await pending;
    const password = input ? input.value : '';
    if (input) input.value = '';
    if (!confirmed) return;
    if (!hello?.mock && !password) { toast('error', '请输入机器人密码后再启动'); return; }
    await submitManagement('/api/devices/robot/start', { confirmed: true, ego: $('deviceEgo').checked, ...(password ? { password } : {}) });
  });
  action('robotStop', async () => {
    if (await confirmDialog('停止机器人程序？', '<p>机器人端停止脚本会关闭遥操和采集（capture_session）会话。<b>如果正在录制，请先停止录制并等待保存完成</b>，否则这段录制可能无法正常保存。</p><p>停止后会重新检查并显示仍在运行的会话。<b>这不是急停。</b></p>', '确认停止'))
      await submitManagement('/api/devices/robot/stop', { confirmed: true });
  });
  action('recoveryPreview', async () => {
    const result = await submitManagement('/api/devices/recovery/preview', {}, true);
    // 等待期间操作权可能已被别的页面接管：只读页面不再弹出确认。
    if (!operating()) { toast('warn', '本页面已不能操作，没有停止录制'); return; }
    if (await confirmDialog('停止这段遗留录制？', `<p>请核对录制目标，执行前后台会再次检查是否变化。</p>${previewSummary(result)}`, '确认停止这段录制'))
      await submitManagement('/api/devices/recovery/confirm', { token: result.token });
  });
  const location = (value) => { dataLocation = value; render(); };
  $('dataRemote').onclick = () => location('remote');
  $('dataLocal').onclick = () => location('local');
  action('dataRefresh', () => submitManagement('/api/data/refresh', { location: dataLocation }));
  action('replayStop', async () => {
    await submitManagement('/api/data/replay/stop', {}, true);
    // Replay creates a cache; refresh so "清缓存" reflects it (only while this page still operates).
    if (operating()) await submitManagement('/api/data/refresh', { location: 'local', auto: true });
  });
  $('dataList').addEventListener('click', async (event) => {
    const button = event.target.closest('button[data-operation]');
    if (!button || button.disabled) return;
    button.disabled = true;
    const { operation, name } = button.dataset;
    try {
      if (operation === 'download') {
        let failure = null;
        try { await submitManagement('/api/data/download', { name }, true, null); } catch (err) { failure = err; }
        // 成功或失败都重新列出本机录制（中断后能看到“下载未完成”）；本页已不能操作时不再继续。
        if (operating()) await submitManagement('/api/data/refresh', { location: 'local', auto: true }).catch(() => {});
        if (failure) throw failure;
        // 与 ./record 一样，下载后重新列出机器人录制，“本机副本”随之更新。
        if (operating()) await submitManagement('/api/data/refresh', { location: 'remote', auto: true });
      }
      else if (operation === 'replay') await submitManagement('/api/data/replay/start', { name });
      else {
        const result = await submitManagement('/api/data/delete/preview', {
          name, location: dataLocation, cache_only: operation === 'cache',
        }, true);
        // 预览期间操作权可能已被别的页面接管：只读页面不再弹出删除确认。
        if (!operating()) { toast('warn', `本页面已不能操作，${operation === 'cache' ? '清理' : '删除'}没有执行`); return; }
        if (await confirmDialog(operation === 'cache' ? '清理回放缓存？' : '删除录制？',
          `<p>删除不可撤销，请核对下面的位置和范围；另一端副本不会自动删除。</p>${previewSummary(result)}`, '确认删除'))
        {
          await submitManagement('/api/data/delete/confirm', { token: result.token }, true);
          if (operating()) await submitManagement('/api/data/refresh', { location: result.location === 'robot' ? 'remote' : result.location, auto: true });
        }
      }
    } catch (err) { toast('error', err.message); }
    finally { button.disabled = false; $('dataList')._html = null; render(); }
  });
}

// Colour by meaning: green passed, red failed, orange needs attention, grey not applicable.
const checkTone = (status) => ({ ok: 'ok', done: 'ok', failed: 'bad', unknown: 'warn', interrupted: 'warn', running: 'info' }[status] || 'muted');

function renderDeviceResults(devices) {
  const labels = { pnlink: 'PN-Link 连接', robot: '机器人连接', runtime_route: '机器人网口', ros: 'ROS 环境', pc_service: 'PICO PC Service' };
  const states = { ok: '检查通过', failed: '检查失败', unknown: '待确认', unsupported: '暂不支持', disabled: '未启用', not_applicable: '不适用' };
  const itemStates = { ok: '已找到', failed: '缺失', unknown: '待准备' };
  const rows = Object.entries(devices.checks || {}).map(([name, item]) => {
    // Session chips: green while the screen session exists, grey when it was not found.
    const sessions = item.sessions ? Object.entries(item.sessions).map(([key, value]) => `<span class="check-item tone-${value ? 'ok' : 'muted'}">${esc(key)}：${value ? '存在' : '未发现'}</span>`).join('') : '';
    const disk = item.disk?.available_kb ? `可用空间 ${(Number(item.disk.available_kb) / 1048576).toFixed(1)} GiB` : '';
    const items = (item.items || []).map((i) => `<span class="check-item tone-${checkTone(i.status)}">${esc(i.label)}：${esc(itemStates[i.status] || i.status)}</span>`).join('');
    const pcNotNeeded = name === 'pc_service' && setup.mode !== PC_SERVICE_MODE;
    const status = pcNotNeeded ? 'not_applicable' : item.status;
    const message = pcNotNeeded ? '当前采集方式不需要 PC Service。' : item.message;
    return `<div class="management-row check-row tone-${checkTone(status)}"><div class="management-description"><b>${esc(labels[name] || name)} <span class="status-pill tone-${checkTone(status)}">${esc(states[status] || status)}</span></b><small>${esc([message, disk].filter(Boolean).join(' · '))}</small>${sessions ? `<div class="check-items">${sessions}</div>` : ''}${items ? `<div class="check-items">${items}</div>` : ''}${item.log_path ? `<small>日志：${esc(item.log_path)}</small>` : ''}</div></div>`;
  }).join('');
  setHTML($('deviceResults'), `${rows || '<p class="note">尚未检查，请先点击“检查连接与环境”。</p>'}<p class="note">${esc(devices.robot?.message || '')}</p>`);
  const caps = devices.capabilities || {};
  $('recoveryPreview').disabled ||= !devices.mock && !caps.recovery_stop?.enabled;
  $('recoveryPreview').title = devices.mock ? '仅模拟异常恢复' : caps.recovery_stop?.message || '待现场核实接口后启用';
  // Only a fresh, successful SSH/screen check allows start/stop; the server re-checks before acting.
  $('robotStart').disabled ||= !['ready_to_start', 'stopped'].includes(devices.robot?.status);
  $('robotStop').disabled ||= devices.robot?.status !== 'running';
  if (!devices.mock && setup.mode === 'pn_demo') {
    $('robotStart').disabled = true;
    $('robotStop').disabled = true;
    $('recoveryPreview').disabled = true;
  }
}

function renderDataResults(data, busy) {
  const list = data[dataLocation === 'remote' ? 'robot' : 'local'] || { rows: [] };
  const replay = data.replay || {};
  $('dataRemote').classList.toggle('primary', dataLocation === 'remote');
  $('dataLocal').classList.toggle('primary', dataLocation === 'local');
  $('replayStop').disabled = !isController || !['ready', 'starting'].includes(replay.status);
  let replayURL = null;
  try {
    const candidate = new URL(replay.url);
    if (candidate.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(candidate.hostname)) replayURL = candidate.href;
  } catch (_) { /* no ready URL */ }
  show($('replayOpen'), replay.status === 'ready' && !!replayURL);
  if (replayURL) $('replayOpen').href = replayURL; else $('replayOpen').removeAttribute('href');
  const statuses = { saved: '已保存', incomplete: '数据不完整', failed: '失败', recording: '录制中', saving: '保存中', partial: '下载未完成', 'cache-only': '仅有缓存或报告' };
  // ./record's "本机副本" labels: green verified, orange partial or unconfirmed, red unreadable, grey not downloaded.
  const copyTones = { '下载时已校验': 'ok', '本机存在，未确认': 'warn', '下载未完成': 'warn', '不可读取': 'bad' };
  // An empty list after a successful refresh means "no recordings", not "not refreshed yet".
  const emptyText = list.updated_at && !list.stale
    ? `${dataLocation === 'remote' ? '机器人上' : '本机'}没有录制。`
    : '暂无列表。请点击“刷新列表”。';
  const rows = (list.rows || []).map((row) => {
    const name = row.name;
    const saved = row.status === 'saved' && !row.error;
    const unavailable = busy || !isController || !!list.stale;
    const buttons = dataLocation === 'remote'
      ? `<button class="btn small" data-operation="download" data-name="${esc(name)}" ${!saved || unavailable ? 'disabled' : ''}>下载</button>`
      : `<button class="btn small" data-operation="replay" data-name="${esc(name)}" ${!saved || unavailable ? 'disabled' : ''}>回放</button><button class="btn small" data-operation="cache" data-name="${esc(name)}" ${unavailable || row.has_cache === false ? 'disabled' : ''} ${row.has_cache === false ? 'title="没有回放缓存"' : ''}>清缓存</button>`;
    return `<div class="management-row"><div class="management-description"><b>${esc(name)}</b><small>${esc(statuses[row.status] || row.status)} · ${row.bytes == null ? '大小未知' : `${(row.bytes / 1048576).toFixed(1)} MiB`}${row.duration_s == null ? '' : ` · ${duration(row.duration_s)}`}${row.task ? `<span class="check-item copy-state tone-info">任务：${esc(row.task)}</span>` : ''}${row.local_copy ? `<span class="check-item copy-state tone-${copyTones[row.local_copy] || 'muted'}">本机副本：${esc(row.local_copy)}</span>` : ''}${row.error ? ` · ${esc(row.error)}` : ''}</small></div><div class="management-buttons">${buttons}<button class="btn small danger-outline" data-operation="delete" data-name="${esc(name)}" ${unavailable || ['recording', 'saving'].includes(row.status) ? 'disabled' : ''}>删除</button></div></div>`;
  }).join('');
  setHTML($('dataList'), `${list.error ? `<p class="note">${esc(list.error)}${list.stale ? '（当前为上次结果）' : ''}</p>` : ''}${list.updated_at ? `<p class="muted">上次刷新 ${clock(list.updated_at)}</p>` : ''}${rows || `<p class="note">${emptyText}</p>`}${replay.status && replay.status !== 'stopped' ? `<p class="note">回放：${esc({ starting: '准备中', ready: '已就绪', error: '失败' }[replay.status] || replay.status)} ${esc(replay.name || '')}</p>` : ''}`);
}

// Device operations, list refreshes and replay stops name no recording, so a newer run of the same
// kind supersedes older results. Download/delete/replay jobs keep their recent history.
function recentJobs(jobs, deviceView, limit = 3) {
  const seenKinds = new Set();
  const deviceGroups = ['device', 'pc-service'];
  // The page refreshes the list itself after download/delete/replay; that housekeeping
  // job must never become the visible "latest result" of the user's operation.
  const automatic = (j) => typeof j.kind === 'string' && j.kind.startsWith('自动刷新');
  // Robot motor operations have their own card; they do not belong in either list here.
  const dataGroups = (j) => j.group === 'data' || j.group === 'replay-stop' || j.group.startsWith('listing-');
  const targetless = (j) => deviceView || j.group.startsWith('listing-') || j.group === 'replay-stop';
  return (jobs || []).filter((j) => j && !automatic(j))
    .filter((j) => deviceView ? deviceGroups.includes(j.group) : dataGroups(j)).reverse()
    .filter((j) => !targetless(j) || (!seenKinds.has(j.kind) && seenKinds.add(j.kind))).slice(0, limit);
}

function jobCard(j) {
  const labels = { running: '处理中', done: '完成', failed: '失败', unknown: '结果待确认', interrupted: '已中断' };
  // Self-contained label map: this function is also exercised in isolation by the tests.
  const label = j.group === 'pc-service'
    ? ({ check: '检查 PC Service', start: '启动 PC Service', stop: '停止 PC Service' }[j.kind] || j.kind)
    : j.kind;
  // Many messages already end with "；日志：<path>"; never print the same path twice.
  const log = j.log_path && !String(j.message || '').includes(j.log_path) ? `<small>日志：${esc(j.log_path)}</small>` : '';
  return `<div class="management-job ${esc(j.status)}"><b>${esc(label)} · ${labels[j.status] || esc(j.status)}</b><div>${esc(j.message)}</div>${log}</div>`;
}

function renderManagement() {
  if (!S) return;
  const deviceView = managementView === 'device';
  show($('devicePanel'), deviceView);
  show($('dataPanel'), managementView === 'data');
  $('managementTitle').textContent = deviceView ? '设备准备' : '录制数据';
  $('navSetup').classList.toggle('primary', !managementView);
  $('navDevices').classList.toggle('primary', deviceView);
  $('navData').classList.toggle('primary', managementView === 'data');
  $('managementHint').textContent = hello?.mock
    ? '模拟模式：不连接真实设备。这里的状态、下载及回放仅用于验证操作流程。'
    : deviceView ? '先检查连接与环境，再按结果操作；现场穿戴、急停仍需人工确认。电机的使能、复位和推理在下方“机器人电机与推理”中操作。'
      : '选择一段录制进行操作。复制完成后仍需等待校验；回放期间其他数据变更需等待。';
  const deviceBusy = S.jobs?.some((j) => j.group === 'device' && j.status === 'running');
  const dataBusy = S.data?.busy || S.jobs?.some((j) => j.group === 'data' && j.status === 'running');
  for (const id of ['deviceCheck', 'deviceEgo', 'robotStart', 'robotStop', 'recoveryPreview']) $(id).disabled = !isController || deviceBusy;
  // A refresh waits for the running download/deletion (or fails during replay), so it is unavailable meanwhile.
  $('dataRefresh').disabled = !isController || !!dataBusy || S.jobs?.some((j) => j.group === `listing-${dataLocation}` && j.status === 'running');
  $('dataRefresh').title = dataBusy ? '数据操作或回放进行中，结束后再刷新' : '';
  renderDeviceResults(S.devices || {});
  renderPcService();
  renderDataResults(S.data || {}, !!dataBusy);
  // Default view: only the newest job result; earlier ones collapse into a details block.
  const recent = recentJobs(S.jobs, deviceView, 10);
  setHTML($('managementLatest'), recent.length ? jobCard(recent[0]) : '');
  setHTML($('managementJobs'), recent.slice(1).map(jobCard).join(''));
  show($('managementHistory'), recent.length > 1);
}

/* ------------------------------------------------------------------ 启动 */
// 同一浏览器的其他页面保存了启动设置或步骤进度时同步过来（storage 事件只发给其他页面），
// 接管操作权后看到和使用的就是刚保存的设置。
function bindStorageSync() {
  window.addEventListener('storage', (e) => {
    if (e.key === SETUP_KEY) { loadSetup(e.newValue); ensureSetupMode(); renderSetupForm(); }
    else if (e.key === FLOW_KEY) { flow = parseFlow(e.newValue); render(); }
  });
}

bindManagement();
bindRobotControl();
bindPcService();
bindSetup();
bindActions();
bindStorageSync();
connect();
setInterval(() => { if (S && ['starting', 'running', 'stopping'].includes(S.run.status)) render(); }, 1000);
