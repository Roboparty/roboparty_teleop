import { attr, esc, icon, spin, TONE, actionButton } from "./markup.js";

function pill({ k, text, tone, cls = "", act, title, extra = "" }) { // 键 (.k) 为次文字, 值 (.v) 为正文色; 不加粗, 状态由颜色表达
  const tag = act ? "button" : "span";
  const toneCls = TONE[tone] || "";
  const lead = tone === "busy" ? spin : `<span class="sb-dot" aria-hidden="true"></span>`;
  return `<${tag} class="sb-pill ${toneCls} ${cls}"${act ? ` type="button" ${act}` : ""}${attr(title, "title", title)}>${lead}${k ? `<span class="k">${esc(k)}</span>` : ""}<span class="v">${esc(text)}</span>${extra}</${tag}>`;
}
export function renderStatusbar(v) {
  const sb = v.statusbar;
  const rec = sb.recording;
  const recExtra = rec.timer ? ` <span class="tnum${rec.stale ? " is-stale" : ""}" data-live="rec-elapsed">00:00</span>` : "";
  const readyAct = `data-act="ui" data-ui="recheck" data-k="sb-ready"`;
  return `<div class="sb" role="group" aria-label="全局状态栏">
    ${pill({ text: sb.ready.text, tone: sb.ready.tone, cls: "sb-pill--lead", act: readyAct, title: "点击查看全部检查项" })}
    <span class="sb-sep" aria-hidden="true"></span>
    ${pill({ k: "机器人", text: sb.robot.text, tone: sb.robot.tone })}
    ${pill({ k: sb.input.name, text: sb.input.text, tone: sb.input.tone })}
    ${sb.aux ? pill({ k: sb.aux.name, text: sb.aux.text, tone: sb.aux.tone }) : ""}
    ${pill({ k: "遥操作", text: sb.teleop.text, tone: sb.teleop.tone })}
    ${pill({ k: "录制", text: rec.text, tone: rec.tone, extra: recExtra })}
    ${pill({ k: "遥测", text: sb.telemetry.text, tone: sb.telemetry.tone })}
    <span class="sb-sep" aria-hidden="true"></span>
    <span class="sb-switch${sb.publish.on ? "" : " is-off"}" title="是否向机器人发送目标, 不等于停机">
      <span id="sb-publish-label">发布许可</span>
      <button type="button" class="switch" role="switch" aria-checked="${sb.publish.on}" aria-labelledby="sb-publish-label" aria-describedby="sb-publish-note" aria-keyshortcuts="E" data-act="cmd" data-cmd="publish_toggle" data-k="sb-publish"${attr(sb.publish.processing, "disabled")}></button>
      <span class="sb-switch__state" aria-hidden="true">${sb.publish.on ? "开" : "关"}</span>
      <span class="sb-switch__note" id="sb-publish-note">不等于停机</span>
    </span>
    <span class="sb-spacer" aria-hidden="true"></span>
    <button type="button" class="sb-pill sb-pill--nav" data-act="nav-closed" data-target="任务中心">${icon("list", "ico--sm")}任务中心</button>
    <button type="button" class="sb-pill sb-pill--nav" data-act="nav-closed" data-target="数据页的待处理标签" title="待回传 + 待质检 + 待补记 + 可清理">待办 <span class="sb-count">${sb.todo}</span></button>
  </div>`;
}

export function renderBanners(v) {
  return v.banners.map((b) => `<div class="banner banner--${b.level}" role="${b.level === "error" ? "alert" : "status"}">
    ${icon(b.level === "error" ? "error" : "alert", "ico--lg")}
    <div class="banner__body">
      <p class="banner__text"><b>${esc(b.object)}</b> ${esc(b.problem)}${b.liveAge ? ` <span class="tnum">(距今 <span data-live="fault-age">—</span>)</span>` : ""}</p>
      <p class="banner__next">${esc(b.next)}</p>
    </div>
    ${b.actions && b.actions.length ? `<div class="banner__actions">${b.actions.map((a) => actionButton(a)).join("")}</div>` : ""}
  </div>`).join("");
}
