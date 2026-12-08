import { CHANNELS } from "./config.js";
import { checklist } from "./readiness.js";
import { inTransition, recordingLike } from "./teleop-state.js";

// ---------- 守卫 (5.8): 硬限制返回 hard, 软限制返回 soft ----------
const hard = (text, code) => ({ hard: text, code });
const soft = (code, title, text, confirmLabel) => ({ soft: { code, title, text, confirmLabel } });
// 需要先处理别的事: 弹窗给出处理命令, 处理后不自动重发原命令.
const resolve = (code, title, text, confirmLabel, cmd) => ({ resolve: { code, title, text, confirmLabel, cmd } });

// 孤立录制 (4.4.7 #7): 在拦住采集流程的操作上提供处理入口, 处理后由操作员重试.
function orphanResolve(state, action) {
  if (state.pending.orphan_stop || state.pending.orphan_refresh) return hard("正在处理板端录制, 请等待结果");
  const o = state.orphan;
  const head = `板端有一段进行中的录制 ${o.id}, 需先处理才能${action}.`;
  return o.takeover
    ? resolve("ORPHAN_RECORDING", "板端已有进行中的录制", `${head} 这段录制请到数据页补记. 保存完成后, 请再次点击「${action}」.`, "停止并保存这段录制", "orphan_stop")
    : resolve("ORPHAN_RECORDING", "板端已有进行中的录制", `${head} 页面无法接管. 请在板端停止并确认保存结果, 刷新状态后再点击「${action}」.`, "已在板端处理, 刷新状态", "orphan_refresh");
}
// 重启遥操的操作 (5.16) 要求无进行中的录制.
const orphanHard = (state, what) => state.orphan ? hard(`板端有一段进行中的录制 ${state.orphan.id}, ${what}. 按开录时可处理这段录制`, "ORPHAN_RECORDING") : null;

const trialDone = (state) => !!(state.batch && state.batch.trial && state.batch.segments.length > 0);

export function guard(state, cmd, args = {}) {
  const r = state.rec.state;
  if (state.pending[cmd]) return hard("处理中, 请等待结果");
  switch (cmd) {
    case "record_start": {
      if (state.review) return hard("请先确认上一段", "PENDING_ACCEPT");
      if (state.resultUnknown) return hard("开录结果未知, 只能刷新状态", "RESULT_UNKNOWN");
      if (r === "unknown") return hard("无法读取录制状态, 请检查机器人连接", "RECORD_UNKNOWN");
      if (r === "starting") return hard("正在开始录制");
      if (r === "recording") return hard("正在录制中");
      if (r === "saving") return hard("正在保存, 请等待最终结果");
      const fail = checklist(state).find((c) => !c.pass);
      if (fail) return hard(`尚未就绪: ${fail.name}未通过`, "NOT_READY");
      if (!state.batch || state.batch.state !== "open") return hard("请先开始本批次");
      if (state.batchApplying) return hard("正在应用任务名");
      if (trialDone(state)) return hard("体验批次只含一段, 请结束体验", "TRIAL_DONE");
      if (state.orphan) return orphanResolve(state, "开录");
      if (state.teleop === "restoring") return hard("正在复原, 请等待过渡结束");
      if (inTransition(state)) return hard("跟随过渡中, 请保持站稳, 过渡结束后再开始录制");
      if (state.teleop !== "following") return soft("RECORD_BEFORE_FOLLOW", "尚未跟随", "尚未跟随, 开录后到开始跟随之间录到的是站姿静止数据. 仍要开始录制?", "仍要开始录制");
      return null;
    }
    case "robot_enable": {
      if (!state.robotLink || r === "unknown") return hard("未连接到机器人, 无法下发使能");
      if (state.robotEnable === "enabled") return hard("机器人已使能");
      if (state.robotEnable === "enabling") return hard("正在使能");
      return soft("ROBOT_ENABLE", "网页使能", "机器人将使能并启动推理, 随后会进入站姿. 请确认机器人周围无人, 吊架或支撑已就位.", "确认并使能");
    }
    case "follow": {
      if (state.deviceState !== "connected") return hard("尚未连接输入设备");
      if (state.inputFault) return hard(`${CHANNELS[state.inputFault.ch]}输入已超时, 无法开始跟随`, "NO_FRESH_INPUT");
      if (state.device === "pico" && !state.picoHands) return hard("左右手柄无数据, 无法开始跟随", "NO_FRESH_INPUT");
      if (state.teleop === "following") return hard("已在跟随");
      if (state.teleop === "restoring") return hard("正在复原, 请等待过渡结束");
      if (r === "saving") return hard("正在保存, 请等待最终结果");
      if (state.teleop === "standby" && !recordingLike(state) && r !== "starting") {
        // 一段从"开始跟随"起算: 与开录同样的前置条件在这里检查 (跟随不再晚于开录).
        if (state.review) return hard("请先确认上一段", "PENDING_ACCEPT");
        if (r === "unknown") return hard("无法读取录制状态, 请检查机器人连接", "RECORD_UNKNOWN");
        const fail = checklist(state).find((c) => !c.pass);
        if (fail) return hard(`尚未就绪: ${fail.name}未通过`, "NOT_READY");
        if (!state.batch || state.batch.state !== "open") return hard("请先开始本批次");
        if (state.batchApplying) return hard("正在应用任务名");
        if (trialDone(state)) return hard("体验批次只含一段, 请结束体验", "TRIAL_DONE");
      }
      if (!state.publish) return soft("PUBLISH_OFF", "发布许可已关闭", "发布许可已关闭, 目标不会发给机器人. 仍要跟随?", "仍要跟随");
      return null;
    }
    case "restore": {
      if (state.teleop === "restoring") return hard("正在复原");
      if (state.teleop === "standby") return hard("目标已在站姿");
      return null;
    }
    case "stop_save": {
      if (r === "starting") return hard("正在开始录制, 请等待确认");
      if (r === "saving") return hard("正在保存, 请等待最终结果");
      if (!recordingLike(state)) return hard("当前没有进行中的录制");
      return null;
    }
    case "wrap_up": {
      if (r === "saving") return hard("正在保存, 请等待最终结果");
      if (!recordingLike(state)) return hard("当前没有进行中的录制");
      return null;
    }
    case "mark":
      if (!recordingLike(state)) return hard("仅在录制中可标记");
      return null;
    // 标定的所有入口 (准备清单"开始标定 / 重新标定", 更多菜单"重新标定", 快捷键 C) 共用同一条守卫.
    case "calib_open":
    case "recalibrate":
    case "change_wearer":
      if (r !== "idle" && r !== "error") return hard("录制期间不可执行, 请先停止并保存", "RECORDING_ACTIVE");
      if (state.review) return hard("请先确认上一段", "PENDING_ACCEPT");
      if (state.teleop !== "standby" && cmd === "change_wearer") return hard("目标仍在跟随, 请先复原");
      if (cmd === "change_wearer") return orphanHard(state, "处理后才能更换穿戴者");
      if (cmd !== "change_wearer" && !state.device) return hard("请先选择输入设备");
      return null;
    case "accept":
    case "defer":
    case "redo":
      // 停录不会停止跟随. 复原是建议 (下一段从站姿开始), 不强制: 验收不受跟随状态限制.
      if (!state.review) return hard("没有待验收的段");
      if (state.pending.accept || state.pending.defer || state.pending.redo) return hard("处理中, 请等待结果");
      return null;
    case "select_device":
      if (state.orphan && state.batch?.state === "draft") return orphanResolve(state, "选择输入设备");
      return orphanHard(state, "处理后才能更换输入设备");
    // 任务只能在草稿批次中选择 / 改选; 开始本批次 (或开始体验) 后锁定.
    case "task_select":
    case "trial_select":
    case "trial_cancel":
      if (!state.batch) return hard("当前没有批次");
      if (state.batch.state !== "draft") return hard(state.batch.trial ? "体验已开始, 不可再选择任务. 结束体验后在新批次中选择" : "本批次已绑定任务, 不可更换");
      if (state.batchApplying) return hard("正在开始本批次, 请等待结果");
      return null;
    case "batch_start": {
      const b = state.batch;
      if (!b || b.state !== "draft") return hard("本批次已开始");
      if (state.batchApplying) return hard("正在开始本批次, 请等待结果");
      if (state.wizard) return hard("结束批次向导已打开, 请先关闭向导");
      if (!b.taskId && !b.trial) return hard("请先在任务栏为本批次选择任务");
      const restart = b.task !== state.teleopTask;
      const wearerChanged = args.wearer && args.wearer !== state.lastWearer;
      if (state.orphan && (restart || wearerChanged)) return orphanResolve(state, b.trial ? "开始体验" : "开始本批次");
      return null;
    }
    case "orphan_stop":
      if (!state.orphan) return hard("板端已无进行中的录制");
      if (!state.orphan.takeover) return hard("页面无法接管这段录制, 请在板端处理");
      return null;
    case "orphan_refresh":
      if (!state.orphan) return hard("板端已无进行中的录制");
      return null;
    case "wizard_open":
      if (!state.batch) return hard("当前没有批次");
      if (state.batchApplying) return hard(state.batchApplying);
      return null;
    case "wizard_close":
      if (state.pending.exit_teleop) return hard("正在退出遥操, 请等待结果");
      return null;
    default:
      return null;
  }
}
