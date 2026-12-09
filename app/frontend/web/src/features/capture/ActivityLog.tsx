import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { ActivityLogEntryView } from "../../shared/api/generated/ws-stream";
import { handleRadioGroupKeyDown } from "../../shared/components/RadioKeyNav";

const LOG_LEVEL_LABEL: Record<string, string> = {
  info: "信息",
  ok: "成功",
  warn: "警告",
  error: "错误",
};

const VISIBLE_ROWS = 3;

export function ActivityLog({ entries }: { entries: ActivityLogEntryView[] }): React.ReactElement {
  const [filter, setFilter] = useState<"all" | "attn">("all");
  const listRef = useRef<HTMLOListElement | null>(null);

  const nWarn = entries.filter((e) => e.level === "warn").length;
  const nErr = entries.filter((e) => e.level === "error").length;
  const nAttn = nWarn + nErr;
  const rows = filter === "attn" ? entries.filter((e) => e.level === "warn" || e.level === "error") : entries;

  const syncFadeAndHeight = () => {
    const list = listRef.current;
    if (!list) return;
    const kids = Array.from(list.children).slice(0, VISIBLE_ROWS) as HTMLElement[];
    const h = kids.reduce((sum, el) => sum + el.offsetHeight, 0);
    if (h > 0) list.style.maxHeight = `${h}px`;
    const more = list.scrollHeight - list.clientHeight - list.scrollTop > 1;
    list.classList.toggle("is-more", more);
    list.classList.toggle("is-scrolled", list.scrollTop > 1);
  };

  useLayoutEffect(syncFadeAndHeight, [rows.length, filter]);

  useEffect(() => {
    window.addEventListener("resize", syncFadeAndHeight);
    return () => window.removeEventListener("resize", syncFadeAndHeight);
  }, []);

  return (
    <section className="cp-log" aria-label="最近操作">
      <header className="lg-head">
        <h3 className="lg-title" id="lg-title">
          最近操作
        </h3>
        <span className="lg-sum tnum">
          共 {entries.length} 条
          {nErr > 0 && <span className="lg-sum__n lg-sum__n--error">{nErr} 错误</span>}
          {nWarn > 0 && <span className="lg-sum__n lg-sum__n--warn">{nWarn} 警告</span>}
        </span>
        <div className="lg-filter" role="radiogroup" aria-label="筛选" onKeyDown={handleRadioGroupKeyDown}>
          <button
            type="button"
            className="chip"
            role="radio"
            aria-checked={filter === "all"}
            tabIndex={filter === "all" ? 0 : -1}
            onClick={() => setFilter("all")}
          >
            全部
          </button>
          <button
            type="button"
            className="chip"
            role="radio"
            aria-checked={filter === "attn"}
            tabIndex={filter === "attn" ? 0 : -1}
            onClick={() => setFilter("attn")}
          >
            警告与错误{nAttn > 0 ? ` ${nAttn}` : ""}
          </button>
        </div>
      </header>
      <ol
        ref={listRef}
        className="lg-list"
        role="log"
        aria-labelledby="lg-title"
        tabIndex={0}
        onScroll={syncFadeAndHeight}
      >
        {rows.length > 0 ? (
          rows.map((e) => (
            <li key={e.id} className={`lg-row lg-row--${e.level}`}>
              <time className="lg-t">{e.time}</time>
              <span className="lg-lv">{LOG_LEVEL_LABEL[e.level] || "信息"}</span>
              <span className="lg-who">{e.who}</span>
              <span className="lg-text">{e.text}</span>
            </li>
          ))
        ) : (
          <li className="lg-empty">{entries.length > 0 ? "没有警告或错误" : "暂无操作"}</li>
        )}
      </ol>
    </section>
  );
}
