import React from "react";
import type { BoardServiceView, PicoServiceView } from "../../../shared/api/generated/ws-stream";
import { Button } from "../../../shared/components/Button";

type Tone = "ok" | "warn" | "err" | "busy";

const PICO_STATES: Record<NonNullable<PicoServiceView["state"]>, { label: string; tone: Tone }> = {
  starting: { label: "正在启动…", tone: "busy" },
  running: { label: "运行中", tone: "ok" },
  not_installed: { label: "未安装", tone: "err" },
  failed: { label: "启动失败", tone: "err" },
  stopped: { label: "未运行", tone: "warn" },
  unknown: { label: "状态未知", tone: "warn" },
};

const BOARD_BUSY_LABELS: Record<NonNullable<BoardServiceView["busy_action"]>, string> = {
  start: "正在启动…",
  stop: "正在停止…",
  check: "正在检查…",
};

/** Number of screen sessions the board start script launches. */
const BOARD_SESSION_COUNT = 4;

function StatePill({ tone, children }: { tone: Tone; children: React.ReactNode }): React.ReactElement {
  return (
    <span className={`board-svc__pill is-${tone}`}>
      <i className="dev__dot" aria-hidden="true" />
      <span>{children}</span>
    </span>
  );
}

export function PicoServicePanel({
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
  const state = PICO_STATES[isStarting ? "starting" : (ps.state ?? "unknown")];
  const label = state.tone === "ok" && ps.managed_by_app ? `${state.label} · 应用已拉起` : state.label;
  const [recommendedIp, ...alternateIps] = ps.pc_server_ips || [];

  return (
    <div className="robot-ctrl pico-svc" aria-label="PICO PC Service 状态">
      <div className="pico-svc__head">
        <StatePill tone={state.tone}>XRoboToolkit PC Service · {label}</StatePill>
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
            <span key={ip} className="board-svc__pill pico-svc__ip">
              <code>{ip}</code>
            </span>
          ))}
        </div>
      )}
      {!recommendedIp && <p className="help">未检测到可推荐的地址，请确认采集机和头显已接入同一局域网。</p>}

      {!readOnly && (
        <div className="robot-ctrl__row">
          {state.tone !== "ok" && (
            <Button
              variant="primary"
              size="sm"
              busy={isStarting}
              disabled={!ps.can_start || Boolean(ps.busy)}
              title={ps.start_reason || ps.message || undefined}
              onClick={onStart}
            >
              {isStarting ? "正在启动 PC Service…" : state.tone === "err" ? "重试启动 PC Service" : "启动 PC Service"}
            </Button>
          )}
          <Button size="sm" busy={ps.busy_action === "check"} disabled={Boolean(ps.busy)} onClick={onCheck}>
            重新检查
          </Button>
        </div>
      )}
    </div>
  );
}

export function BoardServicesPanel({
  bs,
  readOnly,
  onStart,
  onCheck,
  onStop,
}: {
  bs: BoardServiceView;
  readOnly: boolean;
  onStart?: () => void;
  onCheck: () => void;
  onStop: () => void;
}): React.ReactElement {
  const action = bs.busy_action ?? null;
  const sessions = bs.sessions || [];
  const count = `${sessions.filter((s) => s.alive).length}/${sessions.length || BOARD_SESSION_COUNT}`;
  const tone: Tone = action ? "busy" : bs.state === "running" ? "ok" : bs.state === "unknown" && !bs.busy ? "err" : "warn";
  const label = action
    ? BOARD_BUSY_LABELS[action]
    : bs.state === "running"
      ? `运行中 (${count})`
      : bs.state === "partial"
        ? `部分残留 (${count})`
        : bs.state === "stopped"
          ? "未启动 (SSH 已连通)"
          : "SSH 未连通";
  const showStop = bs.state === "running" || bs.state === "partial" || Boolean(bs.can_stop) || action === "stop";

  return (
    <div className="robot-ctrl board-svc" aria-label="板端服务状态">
      <div className="pico-svc__head">
        <StatePill tone={tone}>板端服务 · {label}</StatePill>
      </div>
      {!readOnly && (
        <div className="robot-ctrl__row">
          <Button
            variant="primary"
            size="sm"
            busy={action === "start"}
            disabled={!bs.can_start || Boolean(bs.busy)}
            title={bs.start_reason || undefined}
            onClick={() => onStart?.()}
          >
            {action === "start" ? "正在启动板端服务…" : "启动板端服务"}
          </Button>
          <Button size="sm" busy={action === "check"} disabled={Boolean(bs.busy)} onClick={onCheck}>
            重新检查
          </Button>
          {showStop && (
            <Button
              variant="danger"
              size="sm"
              busy={action === "stop"}
              disabled={!bs.can_stop || Boolean(bs.busy)}
              title={bs.stop_reason || "停止板端全部 teleop/capture 会话"}
              onClick={onStop}
            >
              {action === "stop" ? "正在停止…" : "停止板端服务"}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
