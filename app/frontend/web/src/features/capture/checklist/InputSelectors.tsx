import React from "react";
import type {
  AuxDeviceView,
  DeviceSelectView,
  EnableSelectView,
  PicoServiceView,
  RobotControlButton,
} from "../../../shared/api/generated/ws-stream";
import { handleRadioGroupKeyDown } from "../../../shared/a11y/radioGroup";
import { Button } from "../../../shared/components/Button";
import { Icon, type IconName } from "../../../shared/components/Icon";

type DeviceId = NonNullable<DeviceSelectView["value"]>;
type EnableMode = NonNullable<EnableSelectView["value"]>;
type RobotAction = RobotControlButton["action"];

interface Option<T extends string> {
  id: T;
  name: string;
  icon: IconName;
  sub: string;
}

const DEVICE_OPTS: Option<DeviceId>[] = [
  { id: "pnlink", name: "PN-Link", icon: "mocap", sub: "动捕服 + 手套 · 需标定" },
  { id: "pico", name: "PICO", icon: "headset", sub: "头显 + 手柄 · 头显内校准" },
];

const ENABLE_OPTS: Option<EnableMode>[] = [
  { id: "web", name: "网页使能", icon: "laptop", sub: "分步调用板端服务 + 现场人工确认" },
  { id: "board", name: "板端人工使能", icon: "cpu", sub: "由板端操作员手柄使能, 本页确认" },
];

const ROBOT_CONTROL_ROWS = [
  { group: "normal", variant: "primary", fallbackTitle: undefined },
  { group: "stop", variant: "danger", fallbackTitle: "独立通道, 不等于急停" },
] as const;

function SubStatus({
  text,
  tone,
  spinner = tone === "busy",
}: {
  text: string;
  tone: "busy" | "ok" | "warn";
  spinner?: boolean;
}): React.ReactElement {
  return (
    <span className={`dev__sub dev__sub--${tone}`}>
      {spinner ? <span className="spin" aria-hidden="true" /> : <i className="dev__dot" aria-hidden="true" />}
      {text}
    </span>
  );
}

/** Radio-card group; the checked card shows a live status line instead of its description. */
function OptionCards<T extends string>({
  label,
  options,
  value,
  disabled,
  status,
  onSelect,
}: {
  label: string;
  options: Option<T>[];
  value: T | null | undefined;
  disabled: boolean;
  status: (id: T) => React.ReactNode;
  onSelect: (id: T) => void;
}): React.ReactElement {
  const focusId = options.some((o) => o.id === value) ? value : options[0]?.id;
  return (
    <div className="dev-list" role="radiogroup" aria-label={label} onKeyDown={handleRadioGroupKeyDown}>
      {options.map((o) => {
        const checked = value === o.id;
        return (
          <button
            key={o.id}
            type="button"
            className="dev"
            role="radio"
            aria-checked={checked}
            tabIndex={o.id === focusId ? 0 : -1}
            disabled={disabled}
            onClick={() => onSelect(o.id)}
          >
            <span className="dev__ico">
              <Icon name={o.icon} className="ico--lg" />
            </span>
            <span className="dev__txt">
              <span className="dev__name">{o.name}</span>
              {checked ? status(o.id) : <span className="dev__sub">{o.sub}</span>}
            </span>
            <span className="dev__radio" aria-hidden="true" />
          </button>
        );
      })}
    </div>
  );
}

export function DeviceSelector({
  select,
  picoService,
  readOnly,
  onSelect,
}: {
  select: DeviceSelectView;
  picoService?: PicoServiceView | null;
  readOnly: boolean;
  onSelect: (device: DeviceId) => void;
}): React.ReactElement {
  // While the PICO start button already spins, the card status must not add a second spinner.
  const picoStarting = Boolean(picoService && (picoService.busy_action === "start" || picoService.state === "starting"));
  const picoButtonBusy = !readOnly && Boolean(picoService && (picoService.busy || picoService.state === "starting"));

  const status = (id: DeviceId) => {
    if (id === "pico" && picoStarting) return <SubStatus text="正在启动 PC Service…" tone="busy" spinner={readOnly} />;
    if (select.state === "connecting") {
      return <SubStatus text="正在连接…" tone="busy" spinner={!(id === "pico" && picoButtonBusy)} />;
    }
    if (select.ok) return <SubStatus text="已连接" tone="ok" />;
    if (select.state === "connected") return <SubStatus text="已连接 · 数据不完整" tone="warn" />;
    return <SubStatus text="启动失败或已断开" tone="warn" />;
  };

  return (
    <OptionCards
      label="输入设备"
      options={DEVICE_OPTS}
      value={select.value}
      disabled={Boolean(select.locked || readOnly)}
      status={status}
      onSelect={onSelect}
    />
  );
}

export function EnableSelector({
  select,
  readOnly,
  onSelect,
  onRobotControl,
}: {
  select: EnableSelectView;
  readOnly: boolean;
  onSelect: (mode: EnableMode) => void;
  onRobotControl: (action: RobotAction) => void;
}): React.ReactElement {
  const status = (id: EnableMode) => {
    if (id === "board") {
      return select.ok ? <SubStatus text="已确认" tone="ok" /> : <SubStatus text="等待板端操作员使能" tone="warn" />;
    }
    if (select.busy) return <SubStatus text="正在下发服务…" tone="busy" spinner={false} />;
    return select.ok ? <SubStatus text="已人工确认" tone="ok" /> : <SubStatus text="待分步下发并现场确认" tone="warn" />;
  };
  const controls = select.controls || [];

  return (
    <>
      <OptionCards
        label="机器人使能方式"
        options={ENABLE_OPTS}
        value={select.value}
        disabled={Boolean(select.locked || readOnly)}
        status={status}
        onSelect={onSelect}
      />
      {select.value === "web" && !readOnly && (
        <div className="robot-ctrl">
          {ROBOT_CONTROL_ROWS.map(({ group, variant, fallbackTitle }) => {
            const row = controls.filter((c) => c.group === group);
            if (row.length === 0) return null;
            return (
              <div key={group} className="robot-ctrl__row">
                {row.map((btn) => (
                  <Button
                    key={btn.action}
                    variant={variant}
                    size="sm"
                    busy={Boolean(btn.busy)}
                    disabled={!btn.enabled}
                    title={btn.reason || fallbackTitle}
                    onClick={() => onRobotControl(btn.action)}
                  >
                    {btn.label}
                  </Button>
                ))}
              </div>
            );
          })}
        </div>
      )}
    </>
  );
}

const AUX_STATE: Record<string, { cls: string; text: string }> = {
  connected: { cls: "is-ok", text: "已连接" },
  disconnected: { cls: "is-err", text: "连接断开" },
};

export function AuxDevices({ aux }: { aux: AuxDeviceView[] }): React.ReactElement {
  return (
    <div className="dev-aux">
      <span className="dev-aux__k">
        辅助设备 <span className="dev-aux__hint">自动识别</span>
      </span>
      {aux.map((a) => {
        const state = AUX_STATE[a.state] ?? { cls: "", text: "未连接" };
        return (
          <span key={a.name} className={`dev-aux__item ${state.cls}`}>
            <i className="dev__dot" aria-hidden="true" />
            <b>{a.name}</b>
            <span>{state.text}</span>
          </span>
        );
      })}
    </div>
  );
}
