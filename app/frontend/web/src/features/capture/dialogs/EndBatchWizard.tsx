import React, { useState } from "react";
import { useNavigate } from "react-router-dom";
import type { BoardServiceView, WizardView } from "../../../shared/api/generated/ws-stream";
import { Button } from "../../../shared/components/Button";
import { Icon } from "../../../shared/components/Icon";
import { Modal } from "../../../shared/components/Modal";
import type { CommandOutcome } from "../../../shared/store/appStore";

type WizardCommand = (cmd: string, args?: Record<string, unknown>) => Promise<CommandOutcome>;

interface StepState {
  done: boolean;
  unlocked: boolean;
}

/** Steps run in a fixed order: each one unlocks only once everything before it is done. */
function stepStates(w: WizardView): StepState[] {
  const checked = w.step1.pass;
  const supported = Boolean(w.robot_supported);
  const exited = Boolean(w.exited);
  const boardClosed = Boolean(w.board_closed);
  return [
    { done: checked, unlocked: true },
    { done: supported, unlocked: checked },
    { done: exited, unlocked: checked && supported },
    { done: boardClosed, unlocked: exited },
    { done: false, unlocked: exited && boardClosed },
  ];
}

function WizardStep({
  n,
  state,
  title,
  tag,
  children,
}: {
  n: number;
  state: StepState;
  title: string;
  tag?: string;
  children: React.ReactNode;
}): React.ReactElement {
  const phase = state.done ? "is-done" : state.unlocked ? "is-current" : "is-locked";
  const tone = state.done ? "ok" : state.unlocked ? "active" : "warn";
  return (
    <li className={`wz-step ${phase} cl-tone--${tone}`}>
      <span className="cl-status" aria-hidden="true">
        {state.done ? <Icon name="check" className="ico--sm" /> : n}
      </span>
      <div>
        <h4>
          {title}
          {tag && (
            <>
              {" "}
              <span className="tag">{tag}</span>
            </>
          )}
        </h4>
        {children}
      </div>
    </li>
  );
}

function BoardStopActions({
  bs,
  state,
  onCommand,
}: {
  bs: BoardServiceView | null;
  state: StepState;
  onCommand: WizardCommand;
}): React.ReactElement | null {
  const stopping = bs?.busy_action === "stop";
  const checking = bs?.busy_action === "check";
  const result = bs?.last_result;
  const stopUnconfirmed = result?.action === "stop" && result.status !== "succeeded";
  const stopped = bs?.state === "stopped" && !bs.busy && !stopUnconfirmed;
  const showCheck = !stopped && (checking || !bs?.can_stop || stopUnconfirmed || result?.action === "check");
  const showResult = state.unlocked && !bs?.busy && (stopUnconfirmed || (result?.action === "check" && !stopped));

  return (
    <>
      {bs && state.unlocked && (
        <div className="wz-board-actions">
          {stopping ? (
            <Button variant="danger" size="sm" busy>
              正在停止板端服务…
            </Button>
          ) : stopped ? (
            <span className="wz-ok">已确认 4 个板端 screen 会话均已退出</span>
          ) : (
            <>
              {showCheck && (
                <Button size="sm" busy={checking} disabled={Boolean(bs.busy)} onClick={() => void onCommand("board_services_check")}>
                  重新检查板端会话
                </Button>
              )}
              {bs.can_stop && (
                <Button variant="danger" size="sm" disabled={Boolean(bs.busy)} onClick={() => void onCommand("board_services_stop")}>
                  停止板端服务
                </Button>
              )}
            </>
          )}
        </div>
      )}
      {result && showResult && (
        <p
          className={`help wz-result wz-result--${result.status}`}
          role={result.status === "succeeded" ? "status" : "alert"}
        >
          {result.label}: {result.message}
          {result.log_path && !result.message.includes(result.log_path) ? ` (日志: ${result.log_path})` : ""}
        </p>
      )}
    </>
  );
}

export function EndBatchWizard({
  wizard,
  onCommand,
}: {
  wizard: WizardView;
  onCommand: WizardCommand;
}): React.ReactElement {
  const navigate = useNavigate();
  const [closing, setClosing] = useState(false);

  const [s1, s2, s3, s4, s5] = stepStates(wizard);
  const sm = wizard.summary;
  const bs = wizard.board_services ?? null;
  const stoppingBoard = bs?.busy_action === "stop";
  const closeDisabled = stoppingBoard || closing;
  const canDismiss = !wizard.exited && !wizard.exiting && !stoppingBoard;

  const closeWizard = async (upload: boolean) => {
    if (closeDisabled) return;
    setClosing(true);
    try {
      const result = await onCommand("wizard_close");
      if (result.ok && upload) navigate(`/data?batch=${encodeURIComponent(sm.batch)}`);
    } finally {
      setClosing(false);
    }
  };

  const summaryRows: Array<[string, React.ReactNode]> = [
    ...(sm.task ? [["任务", `${sm.task}${sm.trial ? " (体验)" : ""}`] as [string, string]] : []),
    ["段数", sm.segments],
    ["成功 / 失败 / 中断", `${sm.success} / ${sm.failed} / ${sm.interrupted}`],
    ["待回传", sm.upload],
    ["待补记", sm.deferred],
    ["待重采", sm.redo],
  ];

  return (
    <Modal
      open
      onOpenChange={(next) => {
        if (!next && canDismiss) void closeWizard(false);
      }}
      wide
      dismissible={canDismiss}
      showClose={canDismiss}
      title={
        <>
          {sm.trial ? "结束体验" : "结束批次"} <span className="tag tag--seg">{sm.batch}</span>
        </>
      }
      footer={
        wizard.exited && (
          <>
            {s5.unlocked && (
              <Button variant="primary" disabled={closeDisabled} onClick={() => void closeWizard(true)}>
                去回传本批次
              </Button>
            )}
            <Button disabled={closeDisabled} onClick={() => void closeWizard(false)}>
              完成, 留在采集页
            </Button>
          </>
        )
      }
    >
      <p className="help">按固定顺序执行, 前一步未完成时后一步锁定. 退出顺序不能颠倒.</p>
      <ol className="wz">
        <WizardStep n={1} state={s1} title="核对录制" tag="自动">
          <p>{wizard.step1.text}</p>
          {wizard.step1.wrap_up && (
            <Button variant="primary" size="sm" onClick={() => void onCommand("wrap_up")}>
              一键收尾
            </Button>
          )}
        </WizardStep>

        <WizardStep n={2} state={s2} title="支撑机器人并失能" tag="人工">
          <label className="check">
            <input
              type="checkbox"
              checked={Boolean(wizard.robot_supported)}
              disabled={!s2.unlocked || Boolean(wizard.exited)}
              onChange={(ev) => void onCommand("wizard_set", { field: "robotSupported", value: ev.target.checked })}
            />
            <span>已按实机流程支撑机器人, 并用板端手柄停止推理, 失能</span>
          </label>
        </WizardStep>

        <WizardStep n={3} state={s3} title="退出遥操" tag="自动执行">
          <p className="help">退出遥操不会停止板端录制. 前置核对已保证没有进行中的录制.</p>
          {wizard.exited ? (
            <p className="wz-ok">已退出遥操</p>
          ) : (
            <Button
              variant="primary"
              size="sm"
              busy={Boolean(wizard.exiting)}
              disabled={!s3.unlocked}
              onClick={() => void onCommand("exit_teleop")}
            >
              {wizard.exiting ? "退出中…" : "退出遥操"}
            </Button>
          )}
        </WizardStep>

        <WizardStep n={4} state={s4} title="板端关闭采集服务" tag="网页停止 / 人工">
          <BoardStopActions bs={bs} state={s4} onCommand={onCommand} />
          <label className="check">
            <input
              type="checkbox"
              checked={Boolean(wizard.board_closed)}
              disabled={!s4.unlocked || stoppingBoard}
              onChange={(ev) => void onCommand("wizard_set", { field: "boardClosed", value: ev.target.checked })}
            />
            <span>板端已关闭遥操并退出采集服务</span>
          </label>
        </WizardStep>

        <WizardStep n={5} state={s5} title="本批次摘要">
          {s5.unlocked ? (
            <dl className="wz-sum">
              {summaryRows.map(([k, v]) => (
                <div key={k}>
                  <dt>{k}</dt>
                  <dd>{v}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className="help">完成前面各步后显示.</p>
          )}
          {s5.unlocked && sm.task_progress && (
            <p className={`help wz-task-progress${sm.task_progress.offline ? " is-warn" : ""}`}>{sm.task_progress.text}</p>
          )}
        </WizardStep>
      </ol>
    </Modal>
  );
}
