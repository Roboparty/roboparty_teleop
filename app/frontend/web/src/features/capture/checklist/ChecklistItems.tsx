import React from "react";
import { useNavigate } from "react-router-dom";
import type { ActionSpec, ChecklistItemView } from "../../../shared/api/generated/ws-stream";
import { Button } from "../../../shared/components/Button";
import { Icon } from "../../../shared/components/Icon";
import { cx } from "../../../shared/lib/cx";
import { keyboardKey, type RunCommand } from "../captureView";
import { AuxDevices, DeviceSelector, EnableSelector } from "./InputSelectors";
import { BoardServicesPanel, PicoServicePanel } from "./ServicePanels";

type Tone = "ok" | "active" | "warn";

const STATUS_SR: Record<Tone, string> = { ok: "已通过", active: "进行中", warn: "待处理" };

function ItemAction({
  action,
  onCommand,
  onOpenFloatPreview,
}: {
  action: ActionSpec;
  onCommand: RunCommand;
  onOpenFloatPreview: () => void;
}): React.ReactElement | null {
  const navigate = useNavigate();
  const busy = Boolean(action.busy);
  const common = { variant: action.primary ? "primary" : "secondary", title: action.title || undefined } as const;

  if (action.act === "cmd" && action.cmd) {
    const cmd = action.cmd;
    const kbd = busy ? undefined : keyboardKey(action.keys);
    return (
      <Button {...common} busy={busy} disabled={Boolean(action.disabled)} aria-keyshortcuts={kbd} onClick={() => onCommand(cmd)}>
        {action.label}
        {kbd && <kbd aria-hidden="true">{kbd}</kbd>}
      </Button>
    );
  }
  if (action.act === "nav" && action.target) {
    const target = action.target;
    return (
      <Button {...common} onClick={() => navigate(target)}>
        {action.label}
      </Button>
    );
  }
  if (action.act === "ui" && action.ui === "float-open") {
    return (
      <Button {...common} onClick={onOpenFloatPreview}>
        {action.label}
      </Button>
    );
  }
  return null;
}

function ItemBody({
  item: c,
  readOnly,
  onCommand,
  onOpenFloatPreview,
  onOpenStartBoard,
}: {
  item: ChecklistItemView;
  readOnly: boolean;
  onCommand: RunCommand;
  onOpenFloatPreview: () => void;
  onOpenStartBoard?: () => void;
}): React.ReactElement {
  const hasWidget = Boolean(c.check || c.device_select || c.enable_select);
  const check = c.check;

  return (
    <div className="cl-body">
      {c.blocked && <p className="help">{c.blocked}</p>}
      {c.pass && c.summary && (c.board_services || !hasWidget) && <p className="help">{c.summary}</p>}

      {c.board_services && (
        <BoardServicesPanel
          bs={c.board_services}
          readOnly={readOnly}
          onStart={onOpenStartBoard}
          onCheck={() => onCommand("board_services_check")}
          onStop={() => onCommand("board_services_stop")}
        />
      )}

      {c.device_select && (
        <>
          <DeviceSelector
            select={c.device_select}
            picoService={c.pico_service}
            readOnly={readOnly}
            onSelect={(device) => onCommand("select_device", { device })}
          />
          {c.pico_service && (
            <PicoServicePanel
              ps={c.pico_service}
              readOnly={readOnly}
              onStart={() => onCommand("pico_service_start")}
              onCheck={() => onCommand("pico_service_check")}
            />
          )}
          {!readOnly && (
            <p className="help">
              {c.device_select.locked ? c.device_select.lock_reason : "二选一. 更换设备后, 标定与预览核对需重新完成."}
            </p>
          )}
          {c.aux && c.aux.length > 0 && <AuxDevices aux={c.aux} />}
        </>
      )}

      {c.enable_select && (
        <EnableSelector
          select={c.enable_select}
          readOnly={readOnly}
          onSelect={(mode) => onCommand("select_robot_mode", { mode })}
          onRobotControl={(action) => onCommand("robot_control", { action })}
        />
      )}

      {check && (
        <label className="check">
          <input
            type="checkbox"
            checked={check.checked}
            disabled={readOnly || Boolean(check.disabled)}
            onChange={(ev) => onCommand("set_check", { field: check.field, value: ev.target.checked })}
          />
          <span>{check.label}</span>
        </label>
      )}

      {c.hint && !readOnly && <p className="help">{c.hint}</p>}

      {c.actions && c.actions.length > 0 && !readOnly && (
        <div className="cl-actions">
          {c.actions.map((a, i) => (
            <ItemAction key={i} action={a} onCommand={onCommand} onOpenFloatPreview={onOpenFloatPreview} />
          ))}
        </div>
      )}
    </div>
  );
}

/**
 * Accordion checklist. `inDialog` renders the read-only recheck view: every item expanded,
 * no toggling, and no controls that change state.
 */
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
  onCommand: RunCommand;
  onOpenFloatPreview: () => void;
  onOpenStartBoard?: () => void;
}): React.ReactElement {
  const tones: Tone[] = checks.map((c) => (c.pass ? "ok" : activeId === c.id ? "active" : "warn"));

  return (
    <ol className="cl">
      {checks.map((c, i) => {
        const tone = tones[i];
        const nextTone = tones[i + 1];
        const expanded = inDialog || c.id === openId;
        const isActive = activeId === c.id;
        const hasWidget = Boolean(c.check || c.device_select || c.enable_select);
        // The body repeats blocked/pass text, so the head summary steps aside while it is open.
        const summary =
          expanded && (c.blocked || (c.pass && !hasWidget)) ? "" : c.pass ? c.summary : c.blocked || "";

        return (
          <li
            key={c.id}
            className={cx(
              "cl-item",
              `cl-item--${c.pass ? "pass" : c.blocked ? "blocked" : "fail"}`,
              `cl-tone--${tone}`,
              nextTone && `cl-next--${nextTone}`,
              isActive && "is-active",
              expanded && "is-open",
            )}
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
              <span className="sr-only">, {c.blocked && !c.pass ? "等待前置" : STATUS_SR[tone]}</span>
              <span className="cl-method">{c.method}</span>
              <span className="cl-summary">{summary}</span>
              {!inDialog && <Icon name="chevron" className="cl-chev" />}
            </button>

            {expanded && (
              <ItemBody
                item={c}
                readOnly={inDialog}
                onCommand={onCommand}
                onOpenFloatPreview={onOpenFloatPreview}
                onOpenStartBoard={onOpenStartBoard}
              />
            )}
          </li>
        );
      })}
    </ol>
  );
}
