// 视图模型中的展示文案与色调 (设计 §3.3): 阶段胶囊, 进度四格, 位置摘要, 质检结论.
// 只依据 rules.js 的规范化事实生成, 前端直接渲染, 不再自行映射.

/** 质检结论选项 (顺序即表单顺序). */
export const QC_CONCLUSIONS = [
  { id: "passed", label: "合格", tone: "ok" },
  { id: "conditional", label: "有条件可用", tone: "warn" },
  { id: "rejected", label: "不合格", tone: "err" },
];
const QC = Object.fromEntries(QC_CONCLUSIONS.map((c) => [c.id, c]));
export const qcText = (c) => QC[c]?.label || "待质检";
export const qcTone = (c) => QC[c]?.tone || "neutral";

const abnormalKind = (x) => (x.eff === "unfinalized" ? "unfinalized" : x.eff === "incomplete" ? "incomplete" : x.legacy ? "legacy" : x.cacheOnly ? "cache_only" : "partial");

/** 阶段胶囊: 文案 + 色调. */
export function stagePill(x, stage) {
  switch (stage) {
    case "in_progress": return { text: x.statusUnknown ? "状态未知" : x.eff === "saving" ? "保存中" : "录制中", tone: x.statusUnknown ? "warn" : "primary" };
    case "corrupted": return { text: "元数据损坏", tone: "err" };
    case "abnormal": return {
      unfinalized: { text: "未正常收尾", tone: "err" },
      incomplete: { text: "保存不完整", tone: "err" },
      legacy: { text: "旧格式", tone: "warn" },
      cache_only: { text: "孤立缓存", tone: "warn" },
      partial: { text: x.eff === "saved" ? "回传中断" : "未完成下载", tone: "warn" },
    }[abnormalKind(x)];
    case "transferring": return { text: "回传中", tone: "primary" };
    case "pending_transfer": return { text: "待回传", tone: "neutral" };
    case "pending_qc": return { text: "待质检", tone: "neutral" };
    case "pending_archive": {
      const c = x.qcLatest.conclusion;
      if (c === "rejected") return { text: "待重采", tone: "err" };
      return c === "conditional" ? { text: "待归档 · 有告警", tone: "warn" } : { text: "待归档", tone: "ok" };
    }
    case "archived": return { text: x.hasCopy ? "已归档 · 可清理" : "已归档", tone: "ok" };
    default: return { text: "副本已清理", tone: "neutral" };
  }
}

/** 进度四格 [已保存, 已回传, 已质检, 已归档]: pending | active | done | error (+ 色调 / 短标). */
export function progressCells(x, stage) {
  const cell = (state, label, extra = {}) => ({ state, label, ...extra });
  const job = x.transferJob?.item;
  const saved = x.inProgress ? cell("active", x.eff === "saving" ? "保存中" : "录制中")
    : x.unreadable ? cell("error", "元数据损坏")
      : x.eff === "incomplete" ? cell("error", "不完整")
        : x.eff === "unfinalized" ? cell("error", "未收尾")
          : x.cacheOnly ? cell("pending", "无原始数据")
            : cell("done", x.legacy ? "旧格式" : "已保存");
  const transferred = x.localState === "present" ? cell("done", x.localVerified ? "下载时已校验" : "本机存在 · 未校验", x.localVerified ? {} : { tone: "warn" })
    : job ? cell("active", job.stage, { progress: job.progress })
      : x.partial ? cell("error", x.eff === "saved" ? "回传中断" : "未完成下载", { tone: "warn" })
        : x.cacheOnly ? cell("error", "孤立缓存", { tone: "warn" })
          : !x.hasCopy && (x.archived || x.qcLatest) ? cell("done", "已回传") : cell("pending", "未回传");
  const c = x.qcLatest?.conclusion;
  const qc = c ? cell(c === "rejected" ? "error" : "done", qcText(c), { tone: qcTone(c) })
    : x.legacy ? cell("pending", "不适用") : cell("pending", "未质检");
  const arch = x.archived ? cell("done", "已归档") : cell("pending", "未归档");
  if (stage === "archived" || stage === "gone") arch.tone = "ok";
  return [saved, transferred, qc, arch];
}

const EFF_TEXT = { saved: "已保存 (saved)", incomplete: "保存不完整 (incomplete)", unfinalized: "未正常收尾", recording: "录制中", saving: "保存中", unreadable: "元数据损坏" };

/** 位置与校验摘要. 禁止使用"完整""正常"描述下载校验 (Part II 2.12). */
export function location(x) {
  const robotSub = x.f.robot ? (x.robotOnline ? "板端保留" : "板端未连接")
    : x.f.transfer || x.f.events.some((e) => e.kind === "cleanup" && e.scope === "robot") ? "板端已清理" : "";
  const effText = EFF_TEXT[x.eff] || x.eff;
  if (x.transferJob) return { main: "板端 → 本机", sub: x.transferJob.item.stageText, tone: "primary" };
  if (x.localState === "present") {
    if (x.unreadable) return { main: "本机 · 元数据损坏", sub: robotSub, tone: "err" };
    return x.localVerified ? { main: "本机 · 下载时已校验", sub: robotSub, tone: "ok" } : { main: "本机存在 · 未经系统回传校验", sub: robotSub, tone: "warn" };
  }
  if (x.localState === "partial") return { main: x.eff === "saved" ? "本机暂存 (可续传)" : "本机暂存 (未完成下载)", sub: robotSub, tone: "warn" };
  if (x.f.robot) {
    if (!x.robotOnline) return { main: "仅板端", sub: `板端未连接 · 上次: ${effText}`, tone: "neutral" };
    return { main: "仅板端", sub: effText, tone: ["incomplete", "unfinalized", "unreadable"].includes(x.eff) ? "err" : "neutral" };
  }
  if (x.cacheOnly) return { main: "仅缓存 (孤立)", sub: "无原始数据", tone: "warn" };
  return { main: "副本已清理", sub: x.archived ? "仅保留记录" : "", tone: "neutral" };
}
