import React from "react";
import { useNavigate } from "react-router-dom";
import type {
  ActionSpec,
  BoardServiceView,
  ChecklistItemView,
  DeviceSelectView,
  EnableSelectView,
  PicoServiceView,
  RobotControlButton,
} from "../../shared/api/generated/ws-stream";

type RobotControlActionId = RobotControlButton["action"];
import { Icon, type IconName } from "../../shared/components/Icon";
import { handleRadioGroupKeyDown } from "../../shared/components/RadioKeyNav";

const DEVICE_OPTS: Array<{ id: "pnlink" | "pico"; name: string; icon: IconName; sub: string }> = [
  { id: "pnlink", name: "PN-Link", icon: "mocap", sub: "动捕服 + 手套 · 需标定" },
  { id: "pico", name: "PICO", icon: "headset", sub: "头显 + 手柄 · 头显内校准" },
];

const ENABLE_OPTS: Array<{ id: "web" | "board"; name: string; icon: IconName; sub: string }> = [
  { id: "web", name: "网页使能", icon: "laptop", sub: "分步调用板端服务 + 现场人工确认" },
  { id: "board", name: "板端人工使能", icon: "cpu", sub: "由板端操作员手柄使能, 本页确认" },
];

const STATUS_SR: Record<string, string> = { ok: "已通过", active: "进行中", warn: "待处理" };

function SubStatus({
  text,
  tone,
  spinner,
}: {
  text: string;
  tone?: "busy" | "ok" | "warn";
  spinner?: boolean;
}): React.ReactElement {
  const showSpinner = spinner ?? tone === "busy";
  return (
    <span className={`dev__sub${tone ? ` dev__sub--${tone}` : ""}`}>
      {showSpinner ? <span className="spin" aria-hidden="true" /> : tone ? <i className="dev__dot" aria-hidden="true" /> : null}
      {text}
    </span>
  );
}

function DeviceSelector({
  select,
  picoService,
  readOnly,
  onSelectDevice,
}: {
  select: DeviceSelectView;
  picoService?: PicoServiceView | null;
  readOnly: boolean;
  onSelectDevice: (device: "pnlink" | "pico") => void;
}): React.ReactElement {
  const locked = Boolean(select.locked || readOnly);
  const hasValue = DEVICE_OPTS.some((o) => o.id === select.value);

  return (
    <div className="dev-list" role="radiogroup" aria-label="输入设备" onKeyDown={handleRadioGroupKeyDown}>
      {DEVICE_OPTS.map((o, idx) => {
        const checked = select.value === o.id;
        const isPico = o.id === "pico";
        const picoStarting =
          isPico && Boolean(picoService && (picoService.busy_action === "start" || picoService.state === "starting"));
        const picoButtonBusy =
          !readOnly && isPico && Boolean(picoService && (picoService.busy || picoService.state === "starting"));
        return (
          <button
            key={o.id}
            type="button"
            className="dev"
            role="radio"
            aria-checked={checked}
            tabIndex={hasValue ? (checked ? 0 : -1) : idx === 0 ? 0 : -1}
            disabled={locked}
            onClick={() => onSelectDevice(o.id)}
          >
            <span className="dev__ico">
              <Icon name={o.icon} className="ico--lg" />
            </span>
            <span className="dev__txt">
              <span className="dev__name">{o.name}</span>
              {checked ? (
                picoStarting ? (
                  <SubStatus text="正在启动 PC Service…" tone="busy" spinner={readOnly} />
                ) : select.state === "connecting" ? (
                  <SubStatus text="正在连接…" tone="busy" spinner={!picoButtonBusy} />
                ) : select.ok ? (
                  <SubStatus text="已连接" tone="ok" />
                ) : select.state === "connected" ? (
                  <SubStatus text="已连接 · 数据不完整" tone="warn" />
                ) : (
                  <SubStatus text="启动失败或已断开" tone="warn" />
                )
              ) : (
                <span className="dev__sub">{o.sub}</span>
              )}
            </span>
            <span className="dev__radio" aria-hidden="true" />
          </button>
        );
      })}
    </div>
  );
}

function EnableSelector({
  select,
  readOnly,
  onSelectMode,
  onRobotControl,
}: {
  select: EnableSelectView;
  readOnly: boolean;
  onSelectMode: (mode: "web" | "board") => void;
  onRobotControl: (action: RobotControlActionId) => void;
}): React.ReactElement {
  const locked = Boolean(select.locked || readOnly);
  const hasValue = ENABLE_OPTS.some((o) => o.id === select.value);
  const normalBtns = (select.controls || []).filter((c) => c.group === "normal");
  const stopBtns = (select.controls || []).filter((c) => c.group === "stop");

  return (
    <>
      <div className="dev-list" role="radiogroup" aria-label="机器人使能方式" onKeyDown={handleRadioGroupKeyDown}>
        {ENABLE_OPTS.map((o, idx) => {
          const checked = select.value === o.id;
          return (
            <button
              key={o.id}
              type="button"
              className="dev"
              role="radio"
              aria-checked={checked}
              tabIndex={hasValue ? (checked ? 0 : -1) : idx === 0 ? 0 : -1}
              disabled={locked}
              onClick={() => onSelectMode(o.id)}
            >
              <span className="dev__ico">
                <Icon name={o.icon} className="ico--lg" />
              </span>
              <span className="dev__txt">
                <span className="dev__name">{o.name}</span>
                {checked ? (
                  o.id === "web" ? (
                    select.busy ? (
                      <SubStatus text="正在下发服务…" tone="busy" spinner={false} />
                    ) : select.ok ? (
                      <SubStatus text="已人工确认" tone="ok" />
                    ) : (
                      <SubStatus text="待分步下发并现场确认" tone="warn" />
                    )
                  ) : select.ok ? (
                    <SubStatus text="已确认" tone="ok" />
                  ) : (
                    <SubStatus text="等待板端操作员使能" tone="warn" />
                  )
                ) : (
                  <span className="dev__sub">{o.sub}</span>
                )}
              </span>
              <span className="dev__radio" aria-hidden="true" />
            </button>
          );
        })}
      </div>

      {select.value === "web" && !readOnly && (
        <div className="robot-ctrl">
          <div className="robot-ctrl__row">
            {normalBtns.map((btn) => (
              <button
                key={btn.action}
                type="button"
                className={`btn btn--primary btn--sm${btn.busy ? " is-busy" : ""}`}
                disabled={!btn.enabled || btn.busy}
                title={btn.reason || undefined}
                onClick={() => onRobotControl(btn.action)}
              >
                {btn.busy && <span className="spin" aria-hidden="true" />}
                {btn.label}
              </button>
            ))}
          </div>
          {stopBtns.length > 0 && (
            <div className="robot-ctrl__row">
              {stopBtns.map((btn) => (
                <button
                  key={btn.action}
                  type="button"
                  className={`btn btn--danger btn--sm${btn.busy ? " is-busy" : ""}`}
                  disabled={!btn.enabled || btn.busy}
                  title={btn.reason || "独立通道, 不等于急停"}
                  onClick={() => onRobotControl(btn.action)}
                >
                  {btn.busy && <span className="spin" aria-hidden="true" />}
                  {btn.label}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </>
  );
}

function PicoServicePanel({
  ps,
  readOnly,
  onStart,
  onCheck,
}: {
  ps: PicoServiceView;
  readOnly: boolean;
  onStart: () => void;
  onCheck: () => void;
}): React.ReactElement {
  const isStarting = ps.busy_action === "start" || ps.state === "starting";
  const isRunning = ps.state === "running" && !isStarting;
  const isErr = ps.state === "failed" || ps.state === "not_installed";
  const pillCls = isRunning
    ? "board-svc__pill is-ok"
    : isErr
      ? "board-svc__pill is-err"
      : isStarting
        ? "board-svc__pill is-busy"
        : "board-svc__pill is-warn";
  const stateLabel = isStarting
    ? "正在启动…"
    : isRunning
      ? ps.managed_by_app
        ? "运行中 · 应用已拉起"
        : "运行中"
      : ps.state === "not_installed"
        ? "未安装"
        : ps.state === "failed"
          ? "启动失败"
          : ps.state === "stopped"
            ? "未运行"
            : "状态未知";
  const startLabel = isStarting
    ? "正在启动 PC Service…"
    : isErr
      ? "重试启动 PC Service"
      : "启动 PC Service";
  const ips = ps.pc_server_ips || [];
  const [recommendedIp, ...alternateIps] = ips;

  return (
    <div className="robot-ctrl pico-svc" aria-label="PICO PC Service 状态">
      <div className="pico-svc__head">
        <span className={pillCls}>
          <i className="dev__dot" aria-hidden="true" />
          <span>XRoboToolkit PC Service · {stateLabel}</span>
        </span>
        {recommendedIp && (
          <span className="board-svc__pill pico-svc__ip" title="在头显的 PC Server 设置中优先尝试此地址">
            <span>推荐 PC Server IP</span> <code>{recommendedIp}</code>
          </span>
        )}
      </div>
      {alternateIps.length > 0 && (
        <div className="pico-svc__head">
          <span className="help">备用 IP</span>
          {alternateIps.map((ip) => (
            <span key={ip} className="board-svc__pill pico-svc__ip"><code>{ip}</code></span>
          ))}
        </div>
      )}
      {!recommendedIp && (
        <p className="help">未检测到可推荐的地址，请确认采集机和头显已接入同一局域网。</p>
      )}

      {!readOnly && (
        <div className="robot-ctrl__row">
          {(!isRunning || isStarting) && (
            <button
              type="button"
              className={`btn btn--primary btn--sm${isStarting ? " is-busy" : ""}`}
              disabled={!ps.can_start || Boolean(ps.busy)}
              title={ps.start_reason || ps.message || undefined}
              onClick={onStart}
            >
              {isStarting && <span className="spin" aria-hidden="true" />}
              {startLabel}
            </button>
          )}

          <button
            type="button"
            className={`btn btn--secondary btn--sm${ps.busy_action === "check" ? " is-busy" : ""}`}
            disabled={Boolean(ps.busy)}
            onClick={onCheck}
          >
            {ps.busy_action === "check" && <span className="spin" aria-hidden="true" />}
            重新检查
          </button>
        </div>
      )}
    </div>
  );
}

function BoardServicesPanel({
  bs,
  readOnly,
  onOpenStart,
  onCheck,
  onStop,
}: {
  bs: BoardServiceView;
  readOnly: boolean;
  onOpenStart?: () => void;
  onCheck: () => void;
  onStop: () => void;
}): React.ReactElement {
  const isStarting = bs.busy_action === "start";
  const isStopping = bs.busy_action === "stop";
  const isChecking = bs.busy_action === "check";
  const isRunning = bs.state === "running" && !isStarting && !isStopping;
  const isErr = bs.state === "unknown" && !bs.busy;
  const pillCls =
    isStarting || isStopping || isChecking
      ? "board-svc__pill is-busy"
      : isRunning
        ? "board-svc__pill is-ok"
        : isErr
          ? "board-svc__pill is-err"
          : "board-svc__pill is-warn";
  const sessions = bs.sessions || [];
  const aliveCount = sessions.filter((s) => s.alive).length;
  const totalCount = sessions.length || 4;
  const stateLabel = isStarting
    ? "正在启动…"
    : isStopping
      ? "正在停止…"
      : isChecking
        ? "正在检查…"
        : bs.state === "running"
          ? `运行中 (${aliveCount}/${totalCount})`
          : bs.state === "partial"
            ? `部分残留 (${aliveCount}/${totalCount})`
            : bs.state === "stopped"
              ? "未启动 (SSH 已连通)"
              : "SSH 未连通";
  const showStop = bs.state === "running" || bs.state === "partial" || Boolean(bs.can_stop) || isStopping;

  return (
    <div className="robot-ctrl board-svc" aria-label="板端服务状态">
      <div className="pico-svc__head">
        <span className={pillCls}>
          <i className="dev__dot" aria-hidden="true" />
          <span>板端服务 · {stateLabel}</span>
        </span>
      </div>
      {!readOnly && (
        <div className="robot-ctrl__row">
          <button
            type="button"
            className={`btn btn--primary btn--sm${isStarting ? " is-busy" : ""}`}
            disabled={!bs.can_start || Boolean(bs.busy)}
            title={bs.start_reason || undefined}
            onClick={() => onOpenStart?.()}
          >
            {isStarting && <span className="spin" aria-hidden="true" />}
            {isStarting ? "正在启动板端服务…" : "启动板端服务"}
          </button>

          <button
            type="button"
            className={`btn btn--secondary btn--sm${isChecking ? " is-busy" : ""}`}
            disabled={Boolean(bs.busy)}
            onClick={onCheck}
          >
            {isChecking && <span className="spin" aria-hidden="true" />}
            重新检查
          </button>

          {showStop && (
            <button
              type="button"
              className={`btn btn--danger btn--sm${isStopping ? " is-busy" : ""}`}
              disabled={!bs.can_stop || Boolean(bs.busy)}
              title={bs.stop_reason || "停止板端全部 teleop/capture 会话"}
              onClick={onStop}
            >
              {isStopping && <span className="spin" aria-hidden="true" />}
              {isStopping ? "正在停止…" : "停止板端服务"}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export function ChecklistItems({
  checks,
  openId,
  activeId,
  inDialog = false,
  onToggleOpen,
  onCommand,
  onOpenFloatPreview,
  onOpenStartBoard,
}: {
  checks: ChecklistItemView[];
  openId: string | null;
  activeId: string | null;
  inDialog?: boolean;
  onToggleOpen?: (id: string) => void;
  onCommand: (cmd: string, args?: Record<string, unknown>) => void;
  onOpenFloatPreview: () => void;
  onOpenStartBoard?: () => void;
}): React.ReactElement {
  const navigate = useNavigate();
  const tones = checks.map((c) => (c.pass ? "ok" : activeId === c.id ? "active" : "warn"));

  const renderAction = (a: ActionSpec, idx: number) => {
    const busy = Boolean(a.busy);
    const disabled = Boolean(a.disabled || busy);
    const cls = `btn ${a.primary ? "btn--primary" : "btn--secondary"}${busy ? " is-busy" : ""}`;
    const kbd = !busy ? a.keys?.find((k) => k.dev === "键盘")?.key : undefined;
    const title = a.title || undefined;
    if (a.act === "cmd" && a.cmd) {
      return (
        <button
          key={idx}
          type="button"
          className={cls}
          disabled={disabled}
          title={title}
          aria-keyshortcuts={kbd}
          onClick={() => onCommand(a.cmd!)}
        >
          {busy && <span className="spin" aria-hidden="true" />}
          {a.label}
          {kbd && <kbd aria-hidden="true">{kbd}</kbd>}
        </button>
      );
    }
    if (a.act === "nav" && a.target) {
      return (
        <button key={idx} type="button" className={cls} title={title} onClick={() => navigate(a.target!)}>
          {a.label}
        </button>
      );
    }
    if (a.act === "ui" && a.ui === "float-open") {
      return (
        <button key={idx} type="button" className={cls} title={title} onClick={onOpenFloatPreview}>
          {a.label}
        </button>
      );
    }
    return null;
  };

  return (
    <ol className="cl">
      {checks.map((c, i) => {
        const state = c.pass ? "pass" : c.blocked ? "blocked" : "fail";
        const expanded = inDialog || c.id === openId;
        const isActive = activeId === c.id;
        const tone = tones[i];
        const nextTone = tones[i + 1];
        const statusSr = c.blocked && !c.pass ? "等待前置" : STATUS_SR[tone];
        const summary =
          expanded && (c.blocked || (c.pass && !c.check && !c.device_select && !c.enable_select))
            ? ""
            : c.pass
              ? c.summary
              : c.blocked || "";

        return (
          <li
            key={c.id}
            className={`cl-item cl-item--${state} cl-tone--${tone}${nextTone ? ` cl-next--${nextTone}` : ""}${isActive ? " is-active" : ""}${expanded ? " is-open" : ""}`}
            aria-current={isActive ? "step" : undefined}
          >
            <button
              type="button"
              className="cl-head"
              aria-expanded={expanded}
              disabled={inDialog}
              onClick={() => onToggleOpen?.(c.id)}
            >
              <span className="cl-status" aria-hidden="true">
                {c.pass ? <Icon name="check" className="ico--sm" /> : c.no}
              </span>
              <span className="cl-name">{c.name}</span>
              <span className="sr-only">, {statusSr}</span>
              <span className="cl-method">{c.method}</span>
              <span className="cl-summary">{summary}</span>
              {!inDialog && <Icon name="chevron" className="cl-chev" />}
            </button>

            {expanded && (
              <div className="cl-body">
                {c.blocked && <p className="help">{c.blocked}</p>}
                {c.pass && c.summary && !c.check && !c.device_select && !c.enable_select && !c.board_services && (
                  <p className="help">{c.summary}</p>
                )}

                {c.board_services && (
                  <>
                    {c.pass && c.summary && <p className="help">{c.summary}</p>}
                    <BoardServicesPanel
                      bs={c.board_services}
                      readOnly={inDialog}
                      onOpenStart={onOpenStartBoard}
                      onCheck={() => onCommand("board_services_check")}
                      onStop={() => onCommand("board_services_stop")}
                    />
                  </>
                )}

                {c.device_select && (
                  <>
                    <DeviceSelector
                      select={c.device_select}
                      picoService={c.pico_service}
                      readOnly={inDialog}
                      onSelectDevice={(device) => onCommand("select_device", { device })}
                    />
                    {c.pico_service && (
                      <PicoServicePanel
                        ps={c.pico_service}
                        readOnly={inDialog}
                        onStart={() => onCommand("pico_service_start")}
                        onCheck={() => onCommand("pico_service_check")}
                      />
                    )}
                    {!inDialog && (
                      <p className="help">
                        {c.device_select.locked
                          ? c.device_select.lock_reason
                          : "二选一. 更换设备后, 标定与预览核对需重新完成."}
                      </p>
                    )}
                    {c.aux && c.aux.length > 0 && (
                      <div className="dev-aux">
                        <span className="dev-aux__k">
                          辅助设备 <span className="dev-aux__hint">自动识别</span>
                        </span>
                        {c.aux.map((a) => (
                          <span
                            key={a.name}
                            className={`dev-aux__item ${
                              a.state === "connected" ? "is-ok" : a.state === "disconnected" ? "is-err" : ""
                            }`}
                          >
                            <i className="dev__dot" aria-hidden="true" />
                            <b>{a.name}</b>
                            <span>
                              {a.state === "connected" ? "已连接" : a.state === "disconnected" ? "连接断开" : "未连接"}
                            </span>
                          </span>
                        ))}
                      </div>
                    )}
                  </>
                )}

                {c.enable_select && (
                  <EnableSelector
                    select={c.enable_select}
                    readOnly={inDialog}
                    onSelectMode={(mode) => onCommand("select_robot_mode", { mode })}
                    onRobotControl={(action) => onCommand("robot_control", { action })}
                  />
                )}

                {c.check && (
                  <label className="check">
                    <input
                      type="checkbox"
                      checked={c.check.checked}
                      disabled={Boolean(inDialog || c.check.disabled)}
                      onChange={(ev) => onCommand("set_check", { field: c.check!.field, value: ev.target.checked })}
                    />
                    <span>{c.check.label}</span>
                  </label>
                )}

                {c.hint && !inDialog && <p className="help">{c.hint}</p>}

                {c.actions && c.actions.length > 0 && !inDialog && (
                  <div className="cl-actions">{c.actions.map(renderAction)}</div>
                )}
              </div>
            )}
          </li>
        );
      })}
    </ol>
  );
}

export function ChecklistCard({
  checks,
  passCount,
  openId,
  activeId,
  nextStage,
  busy,
  onToggleOpen,
  onEnterPrecheck,
  onStartTrial,
  onCommand,
  onOpenFloatPreview,
  onOpenStartBoard,
}: {
  checks: ChecklistItemView[];
  passCount: number;
  openId: string | null;
  activeId: string | null;
  nextStage: "precheck" | "trial" | null;
  busy: boolean;
  onToggleOpen: (id: string) => void;
  onEnterPrecheck: () => void;
  onStartTrial: () => void;
  onCommand: (cmd: string, args?: Record<string, unknown>) => void;
  onOpenFloatPreview: () => void;
  onOpenStartBoard?: () => void;
}): React.ReactElement {
  return (
    <section className="card checklist" aria-labelledby="cl-title">
      <header className="panel-hero">
        <div className="panel-hero__row">
          <h3 className="card__title" id="cl-title">
            准备清单
          </h3>
          <span className="spacer" />
          <div className={`cl-count tnum${passCount === checks.length ? " cl-count--done" : ""}`}>
            <span id="cl-progress-label">
              已通过 <b>{passCount}</b> / {checks.length}
            </span>
            <progress className="cl-meter" value={passCount} max={checks.length} aria-labelledby="cl-progress-label" />
          </div>
        </div>
      </header>

      <div className="panel__body">
        <ChecklistItems
          checks={checks}
          openId={openId}
          activeId={activeId}
          onToggleOpen={onToggleOpen}
          onCommand={onCommand}
          onOpenFloatPreview={onOpenFloatPreview}
          onOpenStartBoard={onOpenStartBoard}
        />
      </div>

      {nextStage && (
        <footer className="panel__foot checklist__foot">
          {nextStage === "trial" ? (
            <button
              type="button"
              className={`btn btn--primary btn--xl btn--center${busy ? " is-busy" : ""}`}
              disabled={busy}
              onClick={onStartTrial}
            >
              <span className="btn__label">
                {busy ? <span className="spin" aria-hidden="true" /> : <Icon name="play" className="ico--fill" />}
                开始体验
              </span>
            </button>
          ) : (
            <button
              type="button"
              className="btn btn--primary btn--xl btn--center"
              onClick={onEnterPrecheck}
            >
              <span className="btn__label">
                <Icon name="next" className="ico--lead" />
                进入批次前检查
              </span>
            </button>
          )}
        </footer>
      )}
    </section>
  );
}
