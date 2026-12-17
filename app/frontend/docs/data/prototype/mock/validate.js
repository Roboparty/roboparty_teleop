// 提交校验规则: 写命令的服务端强校验与页面的就近提示共用同一份规则.
// 每个函数返回 { field: message }, 空对象表示通过.

export const OUTCOMES = ["成功", "失败", "中断"];

const RANGE = /^\d{1,2}:\d{2}(\.\d)?\s*-\s*\d{1,2}:\d{2}(\.\d)?$/;
const blank = (v) => !String(v ?? "").trim();

/** "00:12-00:18, 00:30-00:33" → ["00:12-00:18", "00:30-00:33"]. */
export const parseRanges = (text) => String(text || "").split(/[,，;；、\n]+/).map((r) => r.trim()).filter(Boolean);

export const hasErrors = (errors) => Object.keys(errors).length > 0;

/** 质检结论. warnings 为当前回放报告的告警 (含 acked). */
export function validateQc(warnings, p) {
  const err = {};
  if (!p.conclusion) err.conclusion = "请选择质检结论";
  if (p.conclusion === "passed" && warnings.some((w) => !w.acked)) err.conclusion = "存在未逐条确认\"已确认无影响\"的告警, 不能选择合格";
  if (p.conclusion && p.conclusion !== "passed" && blank(p.reason)) err.reason = p.conclusion === "rejected" ? "选择不合格时必须填写原因" : "选择有条件可用时必须填写原因";
  if (p.conclusion === "conditional") {
    const ranges = parseRanges(p.ranges);
    if (!ranges.length) err.ranges = "选择有条件可用时必须填写问题时间段, 如 00:12-00:18";
    else if (ranges.some((r) => !RANGE.test(r))) err.ranges = "时间段格式为 mm:ss-mm:ss, 多段用逗号分隔";
  }
  if (blank(p.operator)) err.operator = "请填写质检人";
  return err;
}

/** 标记已归档. */
export function validateArchive(p) {
  const err = {};
  if (!p.confirmed) err.confirmed = "请先勾选确认已留存到团队存储";
  if (blank(p.operator)) err.operator = "请填写归档人";
  return err;
}

/** 补填 / 修订记录单. */
export function validateSheet(p) {
  const err = {};
  if (!OUTCOMES.includes(p.outcome)) err.outcome = "请选择采集结论";
  if (blank(p.wearer)) err.wearer = "请填写穿戴者";
  return err;
}

/** 平滑参数 (sigma_ms, gap_ms 均为正数). */
export function validateSmooth(p) {
  const err = {};
  if (!(Number(p.sigma) > 0)) err.sigma = "请输入正数, 如 60";
  if (!(Number(p.gap) > 0)) err.gap = "请输入正数, 如 100";
  return err;
}
