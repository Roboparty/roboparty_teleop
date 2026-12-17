/* 任务页 prototype 的模拟后端.
 *
 * 对应 app/backend/docs/tasks.md:
 *   - §2.2 进度口径: done = 平台已结算 + 本机待上报 (+ 当前批次, 仅展示)
 *   - §2.3 显示状态与标记推导
 *   - §2.4 主按钮判定顺序 (与前端 design.md §6.4 相同)
 *   - §7.3 视图模型 (TaskCardView / TaskDetailView / TasksSummaryView) 的主要字段
 * 正式实现中这些推导全部在后端完成, 前端只渲染. 原型把它们放在这里, 便于检查规则.
 *
 * 普通脚本 (非模块), 以便 file:// 直接打开. 对外只暴露 window.TasksMock.
 */
(function () {
  "use strict";

  // 原型时钟: 固定从 2026-12-14 15:30 (本地时区) 开始, 随页面停留时间走, 让截止日期判定可复现.
  const START = new Date(2026, 11, 14, 15, 30, 0).getTime();
  const LOADED = Date.now();
  const now = () => new Date(START + (Date.now() - LOADED));
  const at = (mo, d, h, mi) => new Date(2026, mo - 1, d, h || 0, mi || 0);

  const pad = (n) => String(n).padStart(2, "0");
  const hhmm = (t) => `${pad(t.getHours())}:${pad(t.getMinutes())}`;
  const mmdd = (t) => `${pad(t.getMonth() + 1)}-${pad(t.getDate())}`;
  const mmddhhmm = (t) => `${mmdd(t)} ${hhmm(t)}`;
  const WEEK = ["日", "一", "二", "三", "四", "五", "六"];
  const dayStart = (t) => new Date(t.getFullYear(), t.getMonth(), t.getDate()).getTime();
  const DAY = 86400000;

  const DEVICE = { pnlink: "PN-Link", pico: "PICO", any: "不限" };
  const HANDS = { both: "双手", left: "左手", right: "右手" };
  const PRIORITY = { high: "高", normal: "中", low: "低" };

  // ---------------------------------------------------------------- 夹具 (平台下发的任务)

  function fixtureTasks() {
    return [
      {
        id: "t_pick_cup", code: "pick_cup", title: "抓取水杯放入托盘", target: 60, platformDone: 24,
        status: "active", priority: "high", due: at(12, 20), assignedBy: "王组长", assignedAt: at(12, 8, 10, 12),
        req: { device: "pnlink", hands: "right", maxSec: 60, scene: "桌面 · 白色托盘 · 3 种水杯" },
        instruction:
          "1. 站在桌前标记点, 右手自然下垂.\n2. 右手抓取桌面上的水杯 (杯口朝上), 抬起约 10 cm.\n3. 平稳移动到托盘上方, 放下后松手.\n4. 右手收回到身体右侧, 保持 2 秒后停止录制.\n\n每段只抓一个水杯, 水杯位置每段随机变化. 碰倒水杯请标记 \"手滑\" 并记为失败.",
        refs: [
          { kind: "video", name: "示范视频: 标准动作", host: "tasks.example.com" },
          { kind: "image", name: "水杯摆放位置示意", host: "tasks.example.com" },
        ],
        note: "本周优先完成, 周五前至少 40 段.",
      },
      {
        id: "t_fold_towel", code: "fold_towel", title: "折叠毛巾", target: 40, platformDone: 15,
        status: "active", priority: "normal", due: at(12, 15), assignedBy: "王组长", assignedAt: at(12, 6, 9, 0),
        req: { device: "any", hands: "both", maxSec: 90, scene: "桌面 · 方形毛巾" },
        instruction: "1. 双手拿起毛巾两角.\n2. 对折两次, 边角对齐.\n3. 放回桌面中央, 双手离开毛巾后停止录制.",
        refs: [{ kind: "video", name: "示范视频: 对折两次", host: "tasks.example.com" }],
        note: "",
      },
      {
        id: "t_pour_water", code: "pour_water", title: "倒水入杯", target: 30, platformDone: 3,
        status: "active", priority: "normal", due: at(12, 12), assignedBy: "赵工", assignedAt: at(12, 1, 14, 30),
        req: { device: "pico", hands: "both", maxSec: 45, scene: "桌面 · 水壶与玻璃杯" },
        instruction: "左手扶杯, 右手提壶倒水至半杯, 放回水壶.",
        refs: [],
        note: "需要使用 PICO 头显采集手部细节.",
      },
      {
        id: "t_open_drawer", code: "open_drawer", title: "拉开抽屉取物", target: 50, platformDone: 0,
        status: "active", priority: "low", due: null, assignedBy: "赵工", assignedAt: at(12, 10, 16, 0),
        req: { device: "pnlink", hands: "left", maxSec: null, scene: "矮柜 · 第二层抽屉" },
        instruction: "左手拉开抽屉, 取出其中的方块, 放到柜面上, 再推回抽屉.",
        refs: [],
        note: "",
      },
      {
        id: "t_wipe_table", code: "wipe_table", title: "擦桌面", target: 20, platformDone: 8,
        status: "paused", priority: "normal", due: at(12, 30), assignedBy: "王组长", assignedAt: at(12, 3, 11, 0),
        req: { device: "any", hands: "right", maxSec: 60, scene: "桌面 · 抹布" },
        instruction: "右手持抹布, 从左到右擦拭桌面一遍.",
        refs: [],
        note: "等待新抹布到货, 暂停采集.",
      },
      {
        id: "t_stack_blocks", code: "stack_blocks", title: "堆叠积木", target: 30, platformDone: 30,
        status: "active", priority: "normal", due: at(12, 10), assignedBy: "王组长", assignedAt: at(11, 28, 9, 30),
        req: { device: "pnlink", hands: "both", maxSec: 60, scene: "桌面 · 4 块积木" },
        instruction: "把 4 块积木按大小从下到上叠成一摞.",
        refs: [],
        note: "",
        completedAt: at(12, 9, 17, 40),
      },
      {
        id: "t_hand_over", code: "hand_over", title: "递交物品给人", target: 40, platformDone: 5,
        status: "cancelled", priority: "normal", due: at(12, 18), assignedBy: "赵工", assignedAt: at(12, 2, 10, 0),
        req: { device: "pnlink", hands: "right", maxSec: 60, scene: "站立 · 对面有人" },
        instruction: "右手拿起物品, 递给对面的人.",
        refs: [],
        note: "安全评审未通过, 任务取消.",
      },
      {
        id: "t_press_button", code: "press_button", title: "按下按钮", target: 25, platformDone: 5,
        status: "active", priority: "high", due: at(12, 24), assignedBy: "王组长", assignedAt: at(12, 11, 15, 0),
        req: { device: "pnlink", hands: "right", maxSec: 30, scene: "墙面 · 红色按钮" },
        instruction: "右手食指按下墙上的按钮并保持 1 秒.",
        refs: [{ kind: "doc", name: "按钮位置与高度说明", host: "tasks.example.com" }],
        note: "",
      },
    ];
  }

  // 本机批次记录 (已结束的非体验批次). report.state: pending | sending | failed | acked | rejected
  function fixtureBatches() {
    return [
      { id: "b_1214am", name: "20261214-上午", taskId: "t_pick_cup", startedAt: at(12, 14, 9, 20), wearer: "李明", valid: 4,
        report: { state: "acked", at: at(12, 14, 11, 52) } },
      { id: "b_1213pm", name: "20261213-下午", taskId: "t_pick_cup", startedAt: at(12, 13, 14, 5), wearer: "李明", valid: 8,
        report: { state: "acked", at: at(12, 13, 17, 31) } },
      { id: "b_1213am", name: "20261213-上午", taskId: "t_fold_towel", startedAt: at(12, 13, 9, 40), wearer: "陈雨", valid: 6,
        report: { state: "acked", at: at(12, 13, 12, 2) } },
      { id: "b_1212am", name: "20261212-上午", taskId: "t_pick_cup", startedAt: at(12, 12, 9, 10), wearer: "李明", valid: 12,
        report: { state: "acked", at: at(12, 12, 12, 10) } },
      { id: "b_1211pm", name: "20261211-下午", taskId: "t_hand_over", startedAt: at(12, 11, 14, 0), wearer: "陈雨", valid: 5,
        report: { state: "acked", at: at(12, 11, 16, 45) } },
      { id: "b_1209pm", name: "20261209-下午", taskId: "t_stack_blocks", startedAt: at(12, 9, 13, 30), wearer: "李明", valid: 10,
        report: { state: "acked", at: at(12, 9, 17, 40) } },
    ];
  }

  // ---------------------------------------------------------------- 场景

  const SCENES = [
    { id: "normal", label: "默认: 草稿批次, 已同步" },
    { id: "in_batch", label: "当前批次进行中 (fold_towel)" },
    { id: "offline", label: "任务平台离线, 有待上报" },
    { id: "ack_lost", label: "平台已接收, 上报响应丢失" },
    { id: "legacy", label: "升级后保留本地历史任务" },
    { id: "stale", label: "缓存超过 24 小时" },
    { id: "readonly", label: "只读观看窗口" },
    { id: "empty", label: "没有待采集任务" },
    { id: "signed_out", label: "未登录" },
  ];

  let state;
  let platformTasks;
  let newCount = 0;
  let rejectedCount = 0;
  let previousCheckpoint = null;
  const clone = (value) => structuredClone(value);
  const listeners = new Set();
  let rev = 0;
  const emit = () => { rev += 1; listeners.forEach((fn) => fn()); };

  function baseState() {
    const t = now();
    return {
      scene: "normal",
      account: { id: "op_zhangxiao", name: "张晓", station: "station-01", mock: true },
      signedIn: true,
      operator: true,
      connected: true,
      platformReachable: true,
      sync: { state: "ok", lastSuccess: new Date(t.getTime() - 2 * 60000), message: "" },
      batch: { id: "b_1214pm", name: "20261214-下午", state: "draft", taskId: null, trial: false, done: 0, targetIsDefault: true },
      tasks: fixtureTasks(),
      batches: fixtureBatches(),
      captureLog: [],
    };
  }

  function reset(sceneId) {
    state = baseState();
    newCount = 0;
    rejectedCount = 0;
    previousCheckpoint = null;
    state.scene = SCENES.some((s) => s.id === sceneId) ? sceneId : "normal";
    const t = now();
    switch (state.scene) {
      case "in_batch":
        Object.assign(state.batch, { state: "open", taskId: "t_fold_towel", done: 3 });
        break;
      case "ack_lost":
      case "offline": {
        state.platformReachable = false;
        state.sync = { state: "offline", lastSuccess: at(12, 14, 11, 20), message: "任务平台无法连接 (网络不可达)." };
        // 上午的批次结束时已离线: 仍在本机待上报, 平台已结算数不含这 4 段.
        const b = state.batches.find((x) => x.id === "b_1214am");
        b.report = { state: "failed", attempts: 3, next: new Date(t.getTime() + 4 * 60000), error: "任务平台无法连接" };
        state.tasks.find((x) => x.id === "t_pick_cup").platformDone = 20;
        break;
      }
      case "legacy":
        state.tasks.push({ ...clone(state.tasks[0]), id: "local_pick_cup", source: "local", title: "抓取水杯放入托盘 (历史)", platformDone: 24 });
        state.batches.push({ id: "b_legacy", name: "升级前批次", taskId: "local_pick_cup", startedAt: at(12, 10, 9, 0), wearer: "李明", valid: 4, report: { state: "local" } });
        break;
      case "stale":
        state.platformReachable = false;
        state.sync = { state: "offline", lastSuccess: new Date(t.getTime() - 26 * 3600000), message: "任务平台无法连接 (网络不可达)." };
        break;
      case "readonly":
        state.operator = false;
        break;
      case "empty":
        state.tasks = state.tasks.filter((x) => x.id === "t_stack_blocks" || x.id === "t_hand_over");
        break;
      case "signed_out":
        state.signedIn = false;
        state.sync = { state: "signed_out", lastSuccess: null, message: "" };
        break;
      default:
        break;
    }
    // 平台和本机镜像分开保存, 避免用本地加数掩盖响应丢失与乱序问题.
    state.tasks.forEach((t) => { t.revision = 1; t.source = t.source || "platform"; });
    state.batches.forEach((b) => { b.report.id = `r_${b.id}`; b.report.validCount = b.valid; });
    platformTasks = new Map(state.tasks.filter((t) => t.source === "platform").map((t) => [t.id, {
      task: clone(t),
      accepted: new Set(state.batches.filter((b) => b.taskId === t.id && b.report.state === "acked").map((b) => b.report.id)),
    }]));
    if (state.scene === "ack_lost") {
      state.platformReachable = true;
      state.sync = { state: "error", lastSuccess: at(12, 14, 11, 20), message: "上报响应丢失, 等待同步对账." };
      acceptOnPlatform(state.batches.find((b) => b.id === "b_1214am"));
    }
    if (state.batch.taskId) snapshotBatch(taskById(state.batch.taskId));
    emit();
  }

  // ---------------------------------------------------------------- 推导 (正式版在后端 B11)

  const taskById = (id) => state.tasks.find((x) => x.id === id) || null;
  const batchesOf = (id) => state.batches.filter((b) => b.taskId === id);
  const PENDING = new Set(["pending", "sending", "failed"]);
  // 概览计数和任务定位都按批次状态判断, 不依赖该批次有多少有效段.
  const isUnresolved = (b) => PENDING.has(b.report.state) || b.report.state === "rejected";
  const isCurrent = (task) => state.batch.taskId === task.id && !state.batch.trial && state.batch.state !== "closed";

  function progress(task) {
    const pending = batchesOf(task.id).filter((b) => task.source === "local" || PENDING.has(b.report.state)).reduce((n, b) => n + (task.source === "local" ? b.valid : b.report.validCount), 0);
    const rejected = batchesOf(task.id).filter((b) => b.report.state === "rejected").reduce((n, b) => n + b.report.validCount, 0);
    const current = isCurrent(task) ? state.batch.done : 0;
    const settled = task.platformDone + pending; // 已结算到任务上的段数 (平台 + 本机待上报)
    const done = Math.min(task.target, settled + current);
    return { platform: task.platformDone, pending, rejected, current, settled, done, remaining: Math.max(0, task.target - done) };
  }

  function displayStatus(task, p) {
    if (task.status === "cancelled") return { id: "cancelled", label: "已取消" };
    if (task.status === "completed" || p.settled >= task.target) return { id: "completed", label: "已采完" };
    if (task.status === "paused") return { id: "paused", label: "已暂停" };
    if (p.done > 0) return { id: "in_progress", label: "进行中" };
    return { id: "not_started", label: "待开始" };
  }

  function dueInfo(task, status) {
    if (!task.due) return null;
    const days = Math.round((dayStart(task.due) - dayStart(now())) / DAY);
    // 已暂停的任务不能采, 不标记逾期 / 今明截止, 与概览条计数口径一致.
    const open = !["completed", "cancelled", "paused"].includes(status.id);
    return {
      short: mmdd(task.due),
      long: `${task.due.getFullYear()}-${mmdd(task.due)} (周${WEEK[task.due.getDay()]})`,
      overdue: open && days < 0,
      overdueDays: -days,
      soon: open && days >= 0 && days <= 1,
    };
  }

  // 标签优先级见 design.md §5.2, 本地任务保留来源标记.
  function flagsOf(task, status, due) {
    const f = [];
    if (isCurrent(task)) f.push({ id: "current", label: "当前批次", tone: "brand" });
    if (task.source === "local") f.push({ id: "local", label: "本地任务", tone: "neutral" });
    if (status.id === "paused" || status.id === "cancelled") f.push({ id: status.id, label: status.label, tone: "neutral" });
    if (status.id === "completed") f.push({ id: "completed", label: "已采完", tone: "ok" });
    if (due && due.overdue) f.push({ id: "overdue", label: "已逾期", tone: "warn" });
    if (due && due.soon) f.push({ id: "due_soon", label: "今明截止", tone: "warn" });
    if (task.priority === "high") f.push({ id: "high", label: "高优先", tone: "neutral" });
    const reports = batchesOf(task.id).filter(isUnresolved);
    if (reports.length) {
      const rejected = reports.some((b) => b.report.state === "rejected");
      const warn = rejected || reports.some((b) => b.report.state === "failed");
      f.push({ id: "report", label: rejected ? "平台拒收" : "待上报", tone: warn ? "warn" : "neutral" });
    }
    return f;
  }

  // 主按钮 (design.md §6.4), 判定顺序自上而下. 与采集页一致, 按钮文字始终是动作 ("去采集" / "回到采集"),
  // 不可用时只禁用并给出原因; 任务状态由标题区标签表达, 不写在按钮上.
  function primaryOf(task, status) {
    const b = state.batch;
    const blocked = (reason) => ({ label: "去采集", action: "select", enabled: false, reason });
    if (!state.connected) return blocked("后端连接中断, 正在重连…");
    if (isCurrent(task)) return { label: "回到采集", action: "goto_capture", enabled: true };
    if (status.id === "completed") {
      return blocked(progress(task).settled >= task.target ? `该任务已采满 ${task.target} 段.` : "该任务已在任务平台标为完成, 不需要再采集.");
    }
    if (status.id === "cancelled") return blocked("该任务已在任务平台取消, 不能再采集. 如有疑问请联系分配人.");
    if (status.id === "paused") return blocked("该任务已在任务平台暂停, 恢复后才能采集.");
    if (b.state === "open" || b.state === "ending") {
      const other = b.trial ? "体验一段" : (taskById(b.taskId) || {}).code || "其他任务";
      return { label: "去采集", action: "select", enabled: false, reason: `当前批次 ${b.name} 正在采集 ${other}. 结束该批次后才能换任务.`,
        secondary: { label: "回到采集", action: "goto_capture" } };
    }
    if (!state.operator) return { label: "去采集", action: "select", enabled: false, reason: "只读观看: 点顶部 \"接管操作\" 后可选择任务.",
      secondary: { label: "查看采集页", action: "goto_capture" } };
    return { label: "去采集", action: "select", enabled: true };
  }

  const TAB_OF = (status) => (status.id === "completed" ? "done" : status.id === "cancelled" ? "none" : "todo");
  const PRI = { high: 0, normal: 1, low: 2 };

  function card(task) {
    const p = progress(task);
    const status = displayStatus(task, p);
    const due = dueInfo(task, status);
    return {
      id: task.id, source: task.source, code: task.code, title: task.title, target: task.target, assignedBy: task.assignedBy,
      progress: p, status, due, flags: flagsOf(task, status, due),
      tab: TAB_OF(status), current: isCurrent(task),
      searchText: `${task.title} ${task.code} ${task.assignedBy}`.toLowerCase(),
      _sort: [isCurrent(task) ? 0 : 1, PRI[task.priority], task.due ? task.due.getTime() : Infinity, task.assignedAt.getTime()],
      _done: task.completedAt ? task.completedAt.getTime() : 0,
    };
  }

  function cmpSort(a, b) {
    for (let i = 0; i < a._sort.length; i += 1) if (a._sort[i] !== b._sort[i]) return a._sort[i] < b._sort[i] ? -1 : 1;
    return 0;
  }

  // GET /api/v1/tasks/mine
  function list() {
    const cards = state.signedIn ? state.tasks.map(card) : [];
    const todo = cards.filter((c) => c.tab === "todo").sort(cmpSort);
    const done = cards.filter((c) => c.tab === "done").sort((a, b) => b._done - a._done);
    const rest = cards.filter((c) => c.tab === "none");
    const all = [...cards.filter((c) => c.tab === "todo").sort(cmpSort), ...done, ...rest];
    return { tabs: { todo, done, all }, counts: { todo: todo.length, done: done.length, all: all.length } };
  }

  // GET /api/v1/tasks/{id}
  function detail(id) {
    const task = taskById(id);
    if (!task || !state.signedIn) return null;
    const c = card(task);
    const rows = [];
    if (isCurrent(task)) {
      rows.push({ id: state.batch.id, name: state.batch.name, current: true, date: state.batch.state === "draft" ? "未开始" : mmddhhmm(at(12, 14, 14, 10)),
        wearer: "李明", valid: state.batch.done, live: state.batch.state !== "draft", report: { label: state.batch.state === "draft" ? "草稿" : "采集中", tone: "neutral" } });
    }
    batchesOf(task.id).sort((a, b) => b.startedAt - a.startedAt).forEach((b) => {
      rows.push({ id: b.id, name: b.name, current: false, date: mmddhhmm(b.startedAt), wearer: b.wearer, valid: task.source === "local" ? b.valid : b.report.validCount,
        report: reportView(b), retry: b.report.state === "rejected" });
    });
    return {
      ...c,
      progressLabels: { platform: task.source === "local" ? "本地累计" : "平台已结算", pending: task.source === "local" ? "本机已结算" : "本机待上报" },
      progressHelp: task.source === "local" ? "本地任务保留升级前累计, 无需上报; 当前批次在批次结束后计入." : "平台已结算包含其他采集电脑上报的段; 当前批次在批次结束后计入.",
      assignedAt: mmddhhmm(task.assignedAt),
      priority: { id: task.priority, label: PRIORITY[task.priority] },
      // 任务要求: 资源图例 (图标 + 名称 + 数值), tone 只改变图标底色与数值颜色.
      // 3 × 3: 录制代号 (等宽 + 复制) 与分配信息也在这里, 标题区不加说明句.
      req: [
        { ico: "hash", k: "录制代号", v: task.code, code: true },
        { ico: task.req.device === "pico" ? "headset" : "mocap", k: "输入设备", v: DEVICE[task.req.device] },
        { ico: "hand", k: "操作手", v: HANDS[task.req.hands] },
        { ico: "timer", k: "单段上限", v: task.req.maxSec ? `${task.req.maxSec} 秒` : "不限" },
        { ico: "mapPin", k: "场景", v: task.req.scene || "—" },
        { ico: "calendar", k: "截止日期", v: c.due ? c.due.long : "—",
          sub: c.due && c.due.overdue ? `已逾期 ${c.due.overdueDays} 天` : c.due && c.due.soon ? "今明截止" : "",
          tone: c.due && (c.due.overdue || c.due.soon) ? "warn" : "" },
        { ico: "flag", k: "优先级", v: PRIORITY[task.priority] },
        { ico: "user", k: "分配人", v: task.assignedBy },
        { ico: "clock", k: "分配时间", v: mmddhhmm(task.assignedAt) },
      ],
      instruction: task.instruction,
      refs: task.refs,
      refsOffline: !state.platformReachable,
      note: task.note,
      rows,
      primary: primaryOf(task, c.status),
      stale: state.sync.state !== "ok" && staleHours() >= 24,
    };
  }

  function reportView(b) {
    const r = b.report;
    switch (r.state) {
      case "local": return { label: "本地任务, 无需上报", tone: "neutral" };
      case "acked": return { label: `已上报 ${mmddhhmm(r.at)}`, tone: "ok" };
      case "sending": return { label: "上报中…", tone: "neutral", busy: true };
      case "pending": return { label: "待上报", tone: "neutral", title: "排队中, 稍后自动上报." };
      case "failed": return { label: "上报失败, 自动重试中", tone: "warn",
        title: `${r.error || "任务平台无法连接"}. 已重试 ${r.attempts || 1} 次, 下次重试 ${r.next ? hhmm(r.next) : "稍后"}.` };
      case "rejected": return { label: "平台拒收", tone: "err",
        title: `${r.error || "任务平台拒收"} 请联系采集负责人, 平台调整后可重新上报.` };
      default: return { label: "—", tone: "neutral" };
    }
  }

  function staleHours() {
    if (!state.sync.lastSuccess) return Infinity;
    return (now() - state.sync.lastSuccess) / 3600000;
  }

  // 快照里的 tasks 摘要 (AppSnapshot.tasks)
  function summary() {
    const l = list();
    const flagged = (id) => l.tabs.all.filter((c) => c.flags.some((f) => f.id === id)).length;
    const reportBatches = state.batches.filter(isUnresolved);
    const s = state.sync;
    let sync;
    const cache = s.lastSuccess ? (staleHours() >= 24 ? mmddhhmm(s.lastSuccess) : hhmm(s.lastSuccess)) : "";
    if (s.state === "signed_out") sync = { state: "signed_out", text: "未登录", tone: "muted", title: "未登录, 无法获取任务." };
    else if (s.state === "syncing") sync = { state: "syncing", text: "同步中…", tone: "muted", title: "正在从任务平台获取任务." };
    else if (s.state === "ok") sync = { state: "ok", text: `已同步 ${hhmm(s.lastSuccess)}`, tone: "ok", title: `上次同步 ${mmddhhmm(s.lastSuccess)}. 每 5 分钟自动同步.` };
    else if (staleHours() >= 24) sync = { state: "stale", text: `任务信息已 ${Math.floor(staleHours())} 小时未更新`, tone: "err",
      title: `${s.message} 任务列表来自 ${cache} 的缓存, 要求可能已在平台更新. 请尽快恢复网络或联系采集负责人确认.` };
    else sync = { state: s.state, text: `${s.state === "offline" ? "离线" : "同步失败"} · 使用 ${cache} 的缓存`, tone: "warn",
      title: `${s.message} 任务列表来自 ${cache} 的缓存, 可以继续采集已缓存的任务; 批次结果会在恢复后自动上报.` };
    return {
      account: state.signedIn ? state.account : null,
      operator: state.operator,
      connected: state.connected,
      sync,
      counts: {
        // 概览条筛选按任务计数, 等于点击后列表显示的任务数; 待上报另给批次数用于说明.
        dueSoon: flagged("due_soon"),
        overdue: flagged("overdue"),
        reportTasks: flagged("report"),
        pendingBatches: reportBatches.length,
        reportIssue: reportBatches.some((b) => b.report.state === "failed" || b.report.state === "rejected"),
      },
      home: state.batch.state === "open" || state.batch.state === "ending" ? "capture" : "tasks",
      batch: { ...state.batch, task: state.batch.taskId ? clone(state.batch.taskSnapshot) : null },
      captureLog: state.captureLog.slice(0, 6),
    };
  }

  // ---------------------------------------------------------------- 命令

  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  function captureLog(text, level) {
    state.captureLog.unshift({ time: hhmm(now()), source: "操作员 (任务页)", text, level: level || "info" });
  }

  // POST /api/v1/commands/task_select {task_id, from: "tasks"}
  async function selectTask(id) {
    await delay(450);
    const task = taskById(id);
    const c = task && card(task);
    const p = c && primaryOf(task, c.status);
    if (!task || !p || p.action !== "select" || !p.enabled) {
      emit();
      return { ok: false, error: p && p.reason ? p.reason : "任务不存在. 请同步任务后重试." };
    }
    const b = state.batch;
    const prev = b.trial ? "取消体验" : b.taskId ? `替换原任务 ${taskById(b.taskId).code}` : "";
    Object.assign(b, { taskId: id, trial: false, targetIsDefault: true });
    snapshotBatch(task);
    captureLog(`为本批次选择任务 ${task.title} (来自任务页)${prev ? `, ${prev}` : ""}.`, "ok");
    emit();
    return { ok: true };
  }

  // POST /api/v1/commands/trial_select
  async function selectTrial() {
    await delay(350);
    if (!state.connected) { emit(); return { ok: false, error: "后端连接中断, 正在重连…" }; }
    if (!state.operator || state.batch.state !== "draft") { emit(); return { ok: false, error: "当前不能体验一段." }; }
    Object.assign(state.batch, { taskId: null, trial: true, taskSnapshot: null, taskRevision: null, metaLocked: [], code: null, targetCount: 1 });
    captureLog(`体验一段: 本批次不绑定任务, 任务名 trial_${pad(now().getHours())}${pad(now().getMinutes())}${pad(now().getSeconds())}.`, "ok");
    emit();
    return { ok: true };
  }

  function snapshotBatch(task) {
    const b = state.batch;
    b.code = task.code;
    b.taskRevision = task.revision;
    b.taskSnapshot = clone(task);
    b.metaLocked = ["instruction", "scene", "hands", "maxSec"].filter((key) => {
      const value = key === "instruction" ? task.instruction : task.req[key];
      return value != null && value !== "";
    });
    if (b.targetIsDefault) b.targetCount = Math.max(0, task.target - progress(task).settled);
  }

  function reconcileBinding(task) {
    const b = state.batch;
    if (b.taskId !== task.id) return;
    const status = displayStatus(task, progress(task));
    if (b.state !== "draft") {
      captureLog(`任务 ${task.title} 的平台信息已更新. 本批次继续按开始时的要求采集.`, "warn");
      return;
    }
    if (["paused", "cancelled", "completed"].includes(status.id)) {
      Object.assign(b, { taskId: null, taskSnapshot: null, taskRevision: null, code: null, metaLocked: [], targetCount: null });
      captureLog(`任务 ${task.title} ${status.label}, 已从草稿批次移除. 请重新选择任务.`, "warn");
      return;
    }
    snapshotBatch(task);
    captureLog(`草稿任务 ${task.title} 已更新, 录制代号 ${task.code}, 计划 ${b.targetCount} 段.`, "info");
  }

  const unresolvedIds = (id) => batchesOf(id).filter(isUnresolved).map((b) => b.report.id);

  function checkpointFor(id, ids) {
    const remote = platformTasks.get(id);
    return { task: clone(remote.task), checkedReportIds: [...ids], acceptedReportIds: ids.filter((reportId) => remote.accepted.has(reportId)) };
  }

  // 镜像与确认集合在一次内存提交中更新, 完成前不 emit. 生产实现使用同一个 B10 事务.
  function applyCheckpoint(checkpoint, requestedIds) {
    const task = taskById(checkpoint.task.id);
    const checked = new Set(checkpoint.checkedReportIds);
    const accepted = new Set(checkpoint.acceptedReportIds);
    if (!task || checked.size !== requestedIds.length || !requestedIds.every((id) => checked.has(id)) ||
        [...accepted].some((id) => !checked.has(id) || !batchesOf(task.id).some((b) => b.report.id === id))) {
      throw new Error("平台报告确认范围不完整或归属不符.");
    }
    if (checkpoint.task.revision < task.revision) return false;
    if (checkpoint.task.revision === task.revision && JSON.stringify(checkpoint.task) !== JSON.stringify(task)) {
      throw new Error("平台同版本任务内容不一致.");
    }
    const changed = checkpoint.task.revision !== task.revision;
    Object.assign(task, clone(checkpoint.task));
    batchesOf(task.id).filter((b) => accepted.has(b.report.id)).forEach((b) => {
      b.report = { ...b.report, state: "acked", at: now() };
    });
    if (changed || accepted.size) reconcileBinding(task);
    return true;
  }

  function acceptOnPlatform(b) {
    const remote = platformTasks.get(b.taskId);
    // 已成功接收的报告先去重, 任务后续改变也不影响原报告的接收事实.
    if (!remote.accepted.has(b.report.id)) {
      if (remote.task.status === "cancelled" || (b.report.code && b.report.code !== remote.task.code)) return false;
      remote.task.platformDone += b.report.validCount;
      remote.task.revision += 1;
      remote.accepted.add(b.report.id);
    }
    return true;
  }

  function sendReport(b) {
    if (!acceptOnPlatform(b)) {
      b.report = { ...b.report, state: "rejected", error: "任务平台拒收: 任务已取消或录制代号不一致." };
      return;
    }
    const ids = unresolvedIds(b.taskId);
    applyCheckpoint(checkpointFor(b.taskId, ids), ids);
  }

  // POST /api/v1/tasks/sync. 原型用一个同步函数体模拟共享 platform_lock 内的请求与合并.
  async function sync() {
    if (!state.signedIn || state.sync.state === "syncing") return;
    const generation = state;
    const prev = state.sync;
    state.sync = { ...prev, state: "syncing" };
    emit();
    await delay(900);
    if (state !== generation) return;
    if (!state.platformReachable) {
      state.sync = { state: "offline", lastSuccess: prev.lastSuccess, message: "任务平台无法连接 (网络不可达)." };
    } else {
      platformTasks.forEach((_remote, id) => {
        const ids = unresolvedIds(id);
        applyCheckpoint(checkpointFor(id, ids), ids);
      });
      // 同步已确认的报告不会再次发送, 其余积压报告继续按原 ID 发送.
      state.batches.filter((b) => PENDING.has(b.report.state)).forEach(sendReport);
      state.sync = { state: "ok", lastSuccess: now(), message: "" };
    }
    emit();
  }

  // POST /api/v1/tasks/reports/{report_id}/retry
  async function retryReport(batchId) {
    const b = state.batches.find((x) => x.id === batchId);
    if (!b || !state.operator || !state.connected || b.report.state !== "rejected") return;
    const generation = state;
    b.report = { ...b.report, state: "sending" };
    emit();
    await delay(800);
    if (state !== generation) return;
    if (state.platformReachable) sendReport(b);
    else b.report = { ...b.report, state: "failed", attempts: 1, next: new Date(now().getTime() + 30000), error: "任务平台无法连接" };
    emit();
  }

  // ---------------------------------------------------------------- 演示事件 (模拟平台侧变化)

  const DEMO_EVENTS = [
    { id: "new_task", label: "平台下发新任务" },
    { id: "pause_selected", label: "平台暂停选中任务" },
    { id: "target_selected", label: "平台修改选中任务目标段数" },
    { id: "requirements_selected", label: "平台修改选中任务要求与代号" },
    { id: "complete_selected", label: "平台完成选中任务" },
    { id: "stale_response", label: "重放上次更新前的平台响应" },
    { id: "reject_report", label: "批次上报被平台拒收" },
  ];

  function demoEvent(id, selectedId) {
    const sel = taskById(selectedId);
    switch (id) {
      case "new_task": {
        newCount += 1;
        state.tasks.push({
          id: `t_new_${newCount}`, code: `grasp_bottle_${newCount}`, title: `抓取瓶子 (新任务 ${newCount})`, target: 20, platformDone: 0,
          status: "active", priority: "high", due: new Date(dayStart(now()) + DAY), assignedBy: "王组长", assignedAt: now(),
          req: { device: "pnlink", hands: "right", maxSec: 45, scene: "桌面 · 矿泉水瓶" },
          instruction: "右手抓起矿泉水瓶, 抬起后放回原处.", refs: [], note: "",
        });
        const added = state.tasks[state.tasks.length - 1];
        added.revision = 1;
        added.source = "platform";
        platformTasks.set(added.id, { task: clone(added), accepted: new Set() });
        state.sync = { state: "ok", lastSuccess: now(), message: "" };
        break;
      }
      case "pause_selected":
      case "target_selected":
      case "requirements_selected":
      case "complete_selected": {
        if (!sel || sel.source === "local") break;
        const remote = platformTasks.get(sel.id);
        const ids = unresolvedIds(sel.id);
        previousCheckpoint = checkpointFor(sel.id, ids);
        if (id === "pause_selected") remote.task.status = "paused";
        if (id === "complete_selected") {
          if (remote.task.status !== "completed") remote.task.completedAt = now();
          remote.task.status = "completed";
        }
        if (id === "target_selected") remote.task.target += 20;
        if (id === "requirements_selected") {
          remote.task.code += "_v2";
          remote.task.instruction = "更新后的任务指令: 完成动作后保持 3 秒.";
          remote.task.req = { device: "pico", hands: "left", maxSec: 30, scene: "更新后的场景" };
        }
        remote.task.revision += 1;
        applyCheckpoint(checkpointFor(sel.id, ids), ids);
        break;
      }
      case "stale_response":
        if (previousCheckpoint) applyCheckpoint(previousCheckpoint, previousCheckpoint.checkedReportIds);
        break;
      case "reject_report": {
        const taskId = sel && sel.source !== "local" ? sel.id : state.tasks.find((t) => t.source === "platform")?.id;
        if (!taskId) break;
        const pending = batchesOf(taskId).find((b) => PENDING.has(b.report.state) && !platformTasks.get(taskId).accepted.has(b.report.id));
        if (pending) pending.report = { ...pending.report, state: "rejected", error: "任务平台拒收: 该批次的录制代号与任务不一致." };
        else {
          rejectedCount += 1;
          const id = `b_rejected_${rejectedCount}`;
          state.batches.push({ id, name: `演示拒收批次 ${rejectedCount}`, taskId, startedAt: now(), wearer: "李明", valid: 4,
            report: { id: `r_${id}`, validCount: 4, state: "rejected", error: "任务平台拒收: 该批次的录制代号与任务不一致." } });
        }
        break;
      }
      default:
        break;
    }
    emit();
  }

  function setOperator(v) { state.operator = v; emit(); }
  function setConnected(v) { state.connected = v; emit(); }
  function setPlatformReachable(v) {
    state.platformReachable = v;
    if (!v && (state.sync.state === "ok" || state.sync.state === "syncing")) {
      state.sync = { state: "offline", lastSuccess: state.sync.lastSuccess, message: "任务平台无法连接 (网络不可达)." };
    }
    emit();
  }
  // 演示面板的勾选状态.
  const demoState = () => ({ readOnly: !state.operator, disconnected: !state.connected, offline: !state.platformReachable });
  function leaveCapture() { state.captureLog = []; }

  reset("normal");

  window.TasksMock = {
    SCENES, DEMO_EVENTS,
    reset, list, detail, summary, selectTask, selectTrial, sync, retryReport, demoEvent, setOperator, setConnected, setPlatformReachable, demoState, leaveCapture,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    get scene() { return state.scene; },
    get rev() { return rev; },
  };
})();
