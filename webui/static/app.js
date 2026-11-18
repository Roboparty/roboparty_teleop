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

// 每个页面（标签页）一个编号；刷新后重新分配，只剩一个页面时自动获得操作权。
const clientId = (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`).replace(/[^\w-]/g, '').slice(0, 40);

let hello = null;          // 服务器基本信息：采集方式、默认任务名
let S = null;              // 最新状态
let clockOffset = 0;       // 服务器时间 - 本机时间
let isController = false;
let wasController = null;
let connected = false;
let managementView = null;
let dataLocation = 'remote';
const dismissedAlerts = new Set();
const now = () => Date.now() + clockOffset;

/* ------------------------------------------------------------------ 设置 */
const SETUP_KEY = 'rp-webui-setup-v1';
// Match the terminal defaults; persisted, explicitly selected booleans remain valid.
const setup = { mode: 'pnlink', gamepad: false, publish: false, recording: false, task: '' };
try {
  const saved = JSON.parse(localStorage.getItem(SETUP_KEY) || '{}');
  if (saved && typeof saved === 'object' && !Array.isArray(saved)) {
    for (const key of Object.keys(setup)) {
      if (typeof saved[key] === typeof setup[key]) setup[key] = saved[key];
    }
  }
} catch (_) { /* Corrupt/unavailable browser storage must not prevent startup. */ }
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
  source.addEventListener('notice', (e) => { const n = JSON.parse(e.data); toast(n.level, n.text); });
  source.onopen = () => { connected = true; setConn('ok', '已连接'); show($('offlineBanner'), false); render(); };
  source.onerror = () => { connected = false; setConn('bad', '已断开'); show($('offlineBanner'), true); render(); };
}
function setConn(cls, text) { $('conn').className = `conn ${cls}`; $('conn').querySelector('span').textContent = text; }

/* ------------------------------------------------------------------ 渲染 */
const RUN_TEXT = { idle: '未启动', starting: '启动中', running: '运行中', stopping: '正在结束', exited: '已结束', failed: '异常结束' };
const SOURCE_TEXT = { keyboard: '网页', gamepad: 'Xbox 手柄', pico: 'PICO 手柄' };
const ACTION_TEXT = { A: '跟随', X: '复原', E: '发布开关', RECORD_START: '开始录制', RECORD_STOP: '停止录制',
  C: '标定', N: '开始采集', F: '停止采集', R: '手部复位', HELP: '帮助', STOP: '退出' };

function render() {
  if (!S) return;
  const run = S.run, st = run.status;
  isController = connected && S.controller === clientId;
  if (wasController === true && !isController) toast('warn', '操作权已转到另一个页面，本页现在只能查看');
  wasController = isController;
  const active = ['starting', 'running', 'stopping'].includes(st);

  $('runPill').className = `run-pill ${st}`;
  $('runPill').querySelector('span').textContent = RUN_TEXT[st] || st;
  show($('viewerBanner'), !isController);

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
const FLOW_KEY = 'rp-console-flow';
let flow = JSON.parse(sessionStorage.getItem(FLOW_KEY) || '{}');
function flowFor(run) {
  if (flow.run !== run.started_at) flow = { run: run.started_at, seenCalib: null, skipped: false, reachedWork: false, followed: {} };
  return flow;
}
function saveFlow() { sessionStorage.setItem(FLOW_KEY, JSON.stringify(flow)); }
const hasCalib = (o) => o.source === 'pn' && !o.demo;   // 演示数据不接受标定命令

function runStep(run) {
  const st = run.status, o = run.options, t = run.teleop;
  if (st === 'starting') return 'start';
  if (st === 'stopping') return 'end';
  if (!hasCalib(o)) return 'work';
  const c = t.pn.calib, f = flowFor(run);
  if (c.phase === 'waiting' || c.phase === 'running') return 'calib';
  if (t.mode === 'follow') {
    // 已经在跟随（例如用 DJ06 按了跟随），说明操作员已进入下一步。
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
  const running = st === 'running';
  const can = running && isController;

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
  renderControl(t, o, can);
  renderRecording(t.recording, o, can);
  renderNext(run, can);
}

function renderControl(t, o, can) {
  const follow = t.mode === 'follow';
  $('modeHero').className = `mode-hero ${follow ? 'follow' : ''}`;
  $('modeHero').querySelector('b').textContent = follow ? '跟随中' : '复原站姿';
  $('publishHero').className = `publish-hero ${t.publish ? 'on' : ''}`;
  $('publishHero').querySelector('b').textContent = t.publish ? '开' : '关';
  $('publishHero').title = t.publish ? '正在向机器人发送目标' : '没有向机器人发送目标';
  setHTML($('lanes'), [['body', '身体'], ['left', '左手'], ['right', '右手']].map(([k, n]) => {
    const v = laneView(t.lanes[k]);
    return `<div class="lane ${v.cls}" title="${esc(t.lanes[k].reason)}"><b>${n}</b><small>${esc(v.text)}</small></div>`;
  }).join(''));
  $('publishLabel').textContent = t.publish ? '关闭发布' : '打开发布';
  $('btnPublish').classList.toggle('is-on', t.publish);
  $('btnFollow').disabled = !can;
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
  const [cls, action, text] = nextAction(run);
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
async function sendKey(action) {
  try { await api('/api/teleop/key', { action }); } catch (err) { toast('error', err.message); }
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
  document.querySelectorAll('[data-action]').forEach((btn) => btn.addEventListener('click', () => {
    if (!btn.disabled) sendKey(btn.dataset.action);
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
    if (c.phase === 'idle') {
      const ok = await confirmDialog('跳过标定？',
        '只有这套动捕<b>本次已经标定过</b>（例如只是重新启动了遥操）才可以跳过。<br>没有标定就跟随，机器人动作可能异常。', '跳过标定');
      if (!ok) return;
      f.skipped = true;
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
    const p = Math.min(1, (performance.now() - start) / ms);
    fill.style.transform = `scaleX(${p})`;
    if (p < 1) { raf = requestAnimationFrame(tick); return; }
    reset();
    btn.classList.remove('fired'); void btn.offsetWidth; btn.classList.add('fired');
    sendKey(action);
  };
  btn.addEventListener('pointerdown', (e) => {
    if (btn.disabled || e.button > 0) return;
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
  const t = S.run.teleop, st = S.run.status;
  const recBusy = S.run.options?.recording && ['starting', 'recording', 'saving'].includes(t.recording.state);
  let body = st === 'starting' ? '将取消启动，遥操程序会退出。' :
    '将停止向机器人发送目标。结束前请确认机器人已复原，并已按现场流程做好支撑。';
  if (recBusy) body += '<div class="warn-box"><b>机器人仍在录制。</b>结束遥操不会停止机器人端录制，建议先点“停止并保存”，等出现“已保存”再结束。</div>';
  const ok = await confirmDialog(st === 'starting' ? '取消启动？' : '结束遥操？', body, recBusy ? '仍然结束' : '结束遥操');
  if (!ok) return;
  try { await api('/api/teleop/stop'); } catch (err) { toast('error', err.message); }
}

function confirmDialog(title, html, okText) {
  return new Promise((resolve) => {
    $('modalTitle').textContent = title;
    $('modalBody').innerHTML = html;
    $('modalOk').textContent = okText;
    show($('modal'), true);
    $('modalCancel').focus();
    const done = (value) => {
      show($('modal'), false);
      $('modalOk').onclick = $('modalCancel').onclick = $('modal').onclick = document.onkeydown = null;
      resolve(value);
    };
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

async function submitManagement(path, payload, wait = false) {
  if (!isController || !connected) throw new Error('页面未连接或没有操作权');
  const response = await api(path, payload);
  if (!wait || !response.task_id) return response;
  const deadline = Date.now() + 120000;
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
    // Real starts need the robot user's password for the inference realtime manager's sudo.
    const passwordField = hello?.mock ? '' : '<label class="modal-field">机器人 robo 用户密码<input type="password" id="robotPassword" autocomplete="off" spellcheck="false"><small>推理的实时隔离程序需要 sudo 验证。密码只用于本次启动，不保存、不写入日志。</small></label>';
    const pending = confirmDialog('启动机器人程序？', `<p>请确认急停有人看守、机器人支撑到位。此操作启动板端程序，不替代手柄使能、复位和推理。</p><p>机器人端脚本会先编译灵巧手程序，再依次启动推理、手柄、灵巧手和采集，<b>可能需要几分钟</b>；期间显示“处理中”，不要关闭控制台或重复点击。</p>${passwordField}`, '确认启动');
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
    if (await confirmDialog('停止这段遗留录制？', `<p>请核对录制目标，执行前后台会再次检查是否变化。</p>${previewSummary(result)}`, '确认停止这段录制'))
      await submitManagement('/api/devices/recovery/confirm', { token: result.token });
  });
  const location = (value) => { dataLocation = value; render(); };
  $('dataRemote').onclick = () => location('remote');
  $('dataLocal').onclick = () => location('local');
  action('dataRefresh', () => submitManagement('/api/data/refresh', { location: dataLocation }));
  action('replayStop', async () => {
    await submitManagement('/api/data/replay/stop', {}, true);
    // Replay creates a cache; refresh so "清缓存" reflects it.
    await submitManagement('/api/data/refresh', { location: 'local' });
  });
  $('dataList').addEventListener('click', async (event) => {
    const button = event.target.closest('button[data-operation]');
    if (!button || button.disabled) return;
    button.disabled = true;
    const { operation, name } = button.dataset;
    try {
      if (operation === 'download') {
        await submitManagement('/api/data/download', { name }, true);
        await submitManagement('/api/data/refresh', { location: 'local' });
      }
      else if (operation === 'replay') await submitManagement('/api/data/replay/start', { name });
      else {
        const result = await submitManagement('/api/data/delete/preview', {
          name, location: dataLocation, cache_only: operation === 'cache',
        }, true);
        if (await confirmDialog(operation === 'cache' ? '清理回放缓存？' : '删除录制？',
          `<p>删除不可撤销，请核对下面的位置和范围；另一端副本不会自动删除。</p>${previewSummary(result)}`, '确认删除'))
        {
          await submitManagement('/api/data/delete/confirm', { token: result.token }, true);
          await submitManagement('/api/data/refresh', { location: result.location === 'robot' ? 'remote' : result.location });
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
    return `<div class="management-row check-row tone-${checkTone(item.status)}"><div class="management-description"><b>${esc(labels[name] || name)} <span class="status-pill tone-${checkTone(item.status)}">${esc(states[item.status] || item.status)}</span></b><small>${esc([item.message, disk].filter(Boolean).join(' · '))}</small>${sessions ? `<div class="check-items">${sessions}</div>` : ''}${items ? `<div class="check-items">${items}</div>` : ''}${item.log_path ? `<small>日志：${esc(item.log_path)}</small>` : ''}</div></div>`;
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
    return `<div class="management-row"><div class="management-description"><b>${esc(name)}</b><small>${esc(statuses[row.status] || row.status)} · ${row.bytes == null ? '大小未知' : `${(row.bytes / 1048576).toFixed(1)} MiB`}${row.duration_s == null ? '' : ` · ${duration(row.duration_s)}`}${row.local_copy ? `<span class="check-item copy-state tone-${copyTones[row.local_copy] || 'muted'}">本机副本：${esc(row.local_copy)}</span>` : ''}${row.error ? ` · ${esc(row.error)}` : ''}</small></div><div class="management-buttons">${buttons}<button class="btn small danger-outline" data-operation="delete" data-name="${esc(name)}" ${unavailable || ['recording', 'saving'].includes(row.status) ? 'disabled' : ''}>删除</button></div></div>`;
  }).join('');
  setHTML($('dataList'), `${list.error ? `<p class="note">${esc(list.error)}${list.stale ? '（当前为上次结果）' : ''}</p>` : ''}${list.updated_at ? `<p class="muted">上次刷新 ${clock(list.updated_at)}</p>` : ''}${rows || `<p class="note">${emptyText}</p>`}${replay.status && replay.status !== 'stopped' ? `<p class="note">回放：${esc({ starting: '准备中', ready: '已就绪', error: '失败' }[replay.status] || replay.status)} ${esc(replay.name || '')}</p>` : ''}`);
}

// Device operations, list refreshes and replay stops name no recording, so a newer run of the same
// kind supersedes older results. Download/delete/replay jobs keep their recent history.
function recentJobs(jobs, deviceView) {
  const seenKinds = new Set();
  const targetless = (j) => deviceView || j.group.startsWith('listing-') || j.group === 'replay-stop';
  return (jobs || []).filter((j) => deviceView ? j.group === 'device' : j.group !== 'device').reverse()
    .filter((j) => !targetless(j) || (!seenKinds.has(j.kind) && seenKinds.add(j.kind))).slice(0, 3);
}

function jobCard(j) {
  const labels = { running: '处理中', done: '完成', failed: '失败', unknown: '结果待确认', interrupted: '已中断' };
  // Many messages already end with "；日志：<path>"; never print the same path twice.
  const log = j.log_path && !String(j.message || '').includes(j.log_path) ? `<small>日志：${esc(j.log_path)}</small>` : '';
  return `<div class="management-job ${esc(j.status)}"><b>${esc(j.kind)} · ${labels[j.status] || esc(j.status)}</b><div>${esc(j.message)}</div>${log}</div>`;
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
    : deviceView ? '先检查连接与环境，再按结果操作；现场穿戴、急停和手柄使能仍需人工确认。'
      : '选择一段录制进行操作。复制完成后仍需等待校验；回放期间其他数据变更需等待。';
  const deviceBusy = S.jobs?.some((j) => j.group === 'device' && j.status === 'running');
  const dataBusy = S.data?.busy || S.jobs?.some((j) => j.group === 'data' && j.status === 'running');
  for (const id of ['deviceCheck', 'deviceEgo', 'robotStart', 'robotStop', 'recoveryPreview']) $(id).disabled = !isController || deviceBusy;
  $('dataRefresh').disabled = !isController || S.jobs?.some((j) => j.group === `listing-${dataLocation}` && j.status === 'running');
  renderDeviceResults(S.devices || {});
  renderDataResults(S.data || {}, !!dataBusy);
  setHTML($('managementJobs'), recentJobs(S.jobs, deviceView).map(jobCard).join(''));
}

/* ------------------------------------------------------------------ 启动 */
bindManagement();
bindSetup();
bindActions();
connect();
setInterval(() => { if (S && ['starting', 'running', 'stopping'].includes(S.run.status)) render(); }, 1000);
