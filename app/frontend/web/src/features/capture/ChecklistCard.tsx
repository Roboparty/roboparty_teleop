import React from "react";
import { useNavigate } from "react-router-dom";
import type {
  ActionSpec,
  BoardServiceView,
  ChecklistItemView,
  DeviceSelectView,
  EnableSelectView,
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

function SubStatus({ text, tone }: { text: string; tone?: "busy" | "ok" | "warn" }): React.ReactElement {
  return (
    <span className={`dev__sub${tone ? ` dev__sub--${tone}` : ""}`}>
      {tone === "busy" ? <span className="spin" aria-hidden="true" /> : tone ? <i className="dev__dot" aria-hidden="true" /> : null}
      {text}
    </span>
  );
}

function DeviceSelector({
  select,
  readOnly,
  onSelectDevice,
}: {
  select: DeviceSelectView;
  readOnly: boolean;
  onSelectDevice: (device: "pnlink" | "pico") => void;
}): React.ReactElement {
  const locked = Boolean(select.locked || readOnly);
  const hasValue = DEVICE_OPTS.some((o) => o.id === select.value);

  return (
    <div className="dev-list" role="radiogroup" aria-label="输入设备" onKeyDown={handleRadioGroupKeyDown}>
      {DEVICE_OPTS.map((o, idx) => {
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
            onClick={() => onSelectDevice(o.id)}
          >
            <span className="dev__ico">
              <Icon name={o.icon} className="ico--lg" />
            </span>
            <span className="dev__txt">
              <span className="dev__name">{o.name}</span>
              {checked ? (
                select.state === "connecting" ? (
                  <SubStatus text="正在连接…" tone="busy" />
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
  const lr = select.last_result;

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
                      <SubStatus text="正在下发服务…" tone="busy" />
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
          {lr && (
            <div
              className={`robot-ctrl__receipt ${
                lr.status === "succeeded"
                  ? "robot-ctrl__receipt--ok"
                  : lr.status === "unknown"
                    ? "robot-ctrl__receipt--warn"
                    : "robot-ctrl__receipt--err"
              }`}
              role="status"
            >
              <div>
                <strong>上次服务回执 ({lr.label}, 非实时状态):</strong> {lr.message}
              </div>
              {lr.steps && lr.steps.length > 0 && (
                <ul className="robot-ctrl__steps">
                  {lr.steps.map((s) => (
                    <li key={s.service}>
                      {s.label}: {s.message}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}
    </>
  );
}

const SESSION_LABELS: Record<string, string> = {
  inference_session: "推理 (WBC)",
  joy_session: "手柄",
  dexhand_session: "灵巧手",
  capture_session: "录制采集",
};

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
  const lr = bs.last_result;
  const showStop = bs.state === "running" || bs.state === "partial" || Boolean(bs.can_stop);

  return (
    <div className="robot-ctrl board-svc">
      {bs.sessions && bs.sessions.length > 0 && (
        <div className="board-svc__sessions" aria-label="板端 screen 会话状态">
          {bs.sessions.map((s) => (
            <span key={s.name} className={`board-svc__pill${s.alive ? " is-ok" : ""}`} title={s.name}>
              <i className="dev__dot" aria-hidden="true" />
              <span>{SESSION_LABELS[s.name] ?? s.name}</span>
            </span>
          ))}
        </div>
      )}

      {!readOnly && (
        <div className="robot-ctrl__row">
          <button
            type="button"
            className={`btn btn--primary btn--sm${bs.busy_action === "start" ? " is-busy" : ""}`}
            disabled={!bs.can_start || Boolean(bs.busy)}
            title={bs.start_reason || undefined}
            onClick={() => onOpenStart?.()}
          >
            {bs.busy_action === "start" && <span className="spin" aria-hidden="true" />}
            {bs.busy_action === "start" ? "正在启动板端服务…" : "启动板端服务"}
          </button>

          <button
            type="button"
            className={`btn btn--secondary btn--sm${bs.busy_action === "check" ? " is-busy" : ""}`}
            disabled={Boolean(bs.busy)}
            onClick={onCheck}
          >
            {bs.busy_action === "check" && <span className="spin" aria-hidden="true" />}
            重新检查
          </button>

          {showStop && (
            <button
              type="button"
              className={`btn btn--danger btn--sm${bs.busy_action === "stop" ? " is-busy" : ""}`}
              disabled={!bs.can_stop || Boolean(bs.busy)}
              title={bs.stop_reason || "停止板端全部 teleop/capture 会话"}
              onClick={onStop}
            >
              {bs.busy_action === "stop" && <span className="spin" aria-hidden="true" />}
              {bs.busy_action === "stop" ? "正在停止…" : "停止板端服务"}
            </button>
          )}
        </div>
      )}

      <p className="help" style={{ margin: 0 }}>
        screen 会话仅作重复启动保护, 不代表组件健康; 需等待录制状态就绪.
      </p>

      {lr && (
        <div
          className={`robot-ctrl__receipt ${
            lr.status === "succeeded"
              ? "robot-ctrl__receipt--ok"
              : lr.status === "unknown"
                ? "robot-ctrl__receipt--warn"
                : "robot-ctrl__receipt--err"
          }`}
          role="status"
        >
          <div>
            <strong>{lr.label}:</strong> {lr.message}
          </div>
          {lr.log_path && <div className="board-svc__log">日志: {lr.log_path}</div>}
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
    const cls = `btn ${a.primary ? "btn--primary" : "btn--secondary"}`;
    const kbd = a.keys?.find((k) => k.dev === "键盘")?.key;
    if (a.act === "cmd" && a.cmd) {
      return (
        <button
          key={idx}
          type="button"
          className={cls}
          aria-keyshortcuts={kbd}
          onClick={() => onCommand(a.cmd!)}
        >
          {a.label}
          {kbd && <kbd aria-hidden="true">{kbd}</kbd>}
        </button>
      );
    }
    if (a.act === "nav" && a.target) {
      return (
        <button key={idx} type="button" className={cls} onClick={() => navigate(a.target!)}>
          {a.label}
        </button>
      );
    }
    if (a.act === "ui" && a.ui === "float-open") {
      return (
        <button key={idx} type="button" className={cls} onClick={onOpenFloatPreview}>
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
                {c.problem && !(c.device_select && !inDialog) && (
                  <p className={`cl-problem${c.problem.processing ? " is-busy" : ""}`}>
                    {c.problem.processing && <span className="spin" aria-hidden="true" />}
                    <span>
                      {c.problem.object && <b>{c.problem.object} </b>}
                      {c.problem.text}
                    </span>
                  </p>
                )}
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
                      readOnly={inDialog}
                      onSelectDevice={(device) => onCommand("select_device", { device })}
                    />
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
