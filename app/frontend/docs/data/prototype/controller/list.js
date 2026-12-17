// 首页列表 (设计 §3): 行主按钮与"更多"菜单, 多选与批量, 标签 / 子筛选 / 位置 / 批次 / 关键字, 刷新, 导出, 批量汇总条.
import { downloadText } from "./browser.js";
import { errText } from "./runtime.js";

export function createList({ backend, ui, render, navigate, qcHash, getView, run, toast, setParams, drawer, dialogs }) {
  let searchTimer = 0;
  const rows = () => getView()?.rows || [];
  const selected = () => rows().map((r) => r.session_id).filter((id) => ui.selection.has(id));

  /** 行动作 (主按钮, "更多"菜单, 抽屉与质检页中的同名按钮). 禁用项只提示原因. */
  function onAction(btn) {
    const { action, id, derived } = btn.dataset;
    if (btn.getAttribute("aria-disabled") === "true") {
      const reason = btn.title || btn.querySelector("span")?.textContent || "当前不可用";
      return toast(`${reason}${btn.dataset.diag ? ". 可点击概览条的\"查看诊断\"" : ""}`, "warn");
    }
    ui.menu = null;
    switch (action) {
      case "transfer":
      case "resume_transfer":
        return run("transfer", { targets: [id] }, { key: `transfer-${id}` });
      case "cancel_transfer":
      case "cancel_job":
        return run("cancel_job", { sessionId: id }, {
          key: `cancel-${id}`,
          onOk: () => toast(action === "cancel_transfer" ? "已取消回传 · 已传部分保留在本机暂存, 可点击\"继续\"续传" : "已取消", "info"),
        });
      case "qc": return navigate(qcHash(id));
      case "view_warnings": return drawer.open(id, { section: "replay", tl: "qc" });
      case "forensic": return drawer.open(id, { section: "forensic" });
      case "detail": return drawer.open(id);
      case "derived_detail": return drawer.open(id, { section: "derived" });
      case "supplement": return drawer.open(id, { section: "sheet", sheet: true });
      case "archive": return dialogs.openArchive(id);
      case "smooth": return dialogs.openSmooth(id);
      case "redo":
        return run("redo", { id }, {
          key: `redo-${id}`,
          onOk: (r) => toast(`${r.already ? "已登记过重采需求" : "已安排重采"}，批次「${r.batch}」待重采 ${r.redo} 段${r.batch_closed ? "。原批次已关闭，请新建批次补采" : "，采集页批次条同步显示"}`, "ok"),
        });
      case "cleanup": return dialogs.openCleanup([id]);
      case "cleanup_cache": return dialogs.openCleanup([id], { scope: "cache" });
      case "cleanup_incoming": return dialogs.openCleanup([id], { scope: "local" });
      case "cleanup_processed": return dialogs.openCleanup([id], { scope: "processed", derivedIds: [derived] });
      default: return null;
    }
  }

  async function refresh() {
    ui.refreshing = true;
    render();
    await backend.command("refresh", {});
    setTimeout(() => {
      ui.refreshing = false;
      toast(getView()?.robot_online ? "已刷新: 本机目录已重新扫描, 板端清单已重新读取" : "已刷新本机目录; 板端未连接, 板端行显示上次缓存", "info");
    }, 500);
  }

  function exportCsv() {
    const batch = getView()?.batches.find((b) => b.id === ui.params.batch || b.name === ui.params.batch);
    const name = batch ? batch.name.replace(/\s+/g, "_") : new Date().toISOString().slice(0, 10);
    downloadText(backend.exportCsv(ui.params), `记录单_${name}.csv`, "text/csv;charset=utf-8");
    toast(`已导出 ${rows().length} 条记录单 (CSV, UTF-8 带 BOM)`, "ok");
  }

  function selectTransferable() {
    const ok = rows().filter((r) => r.next_action?.id === "transfer" && r.next_action.enabled && r.selectable_for_batch);
    for (const r of ok) ui.selection.add(r.session_id);
    if (!ok.length) toast("当前列表没有允许回传的待回传录制", "info");
    render();
  }

  function bulkTransfer() {
    return run("transfer", { targets: selected() }, {
      key: "bulk-transfer",
      onOk: (r) => { ui.selection.clear(); toast(`已提交 ${r.accepted} 段回传, 逐段执行${r.skipped.length ? `; ${r.skipped.length} 段不满足条件已跳过, 完成后在汇总中列出原因` : ""}`, "ok"); },
      onError: (e) => toast(`${errText(e)}${e.skipped?.length > 1 ? ` (共 ${e.skipped.length} 段均不满足条件)` : ""}`, "warn"),
    });
  }

  const actions = {
    action: onAction,
    select: (el) => {
      if (el.checked) ui.selection.add(el.dataset.id);
      else ui.selection.delete(el.dataset.id);
      render();
    },
    subfilter: (el) => {
      const sub = el.dataset.sub;
      const off = ui.params.tab === "pending" && ui.params.subfilter === sub;
      setParams({ tab: "pending", subfilter: off ? null : sub });
    },
    tab: (el) => setParams({ tab: el.dataset.tab, subfilter: el.dataset.tab === "pending" ? ui.params.subfilter : null }),
    location: (el) => setParams({ location: el.dataset.loc }),
    "batch-pick": (el) => {
      ui.menu = null;
      setParams({ batch: el.dataset.batch });
      document.querySelector('[data-k="tb-batch"]')?.focus();
    },
    "clear-filters": () => setParams({ subfilter: null, batch: "", q: "", location: "all" }),
    refresh,
    export: exportCsv,
    "select-transfer": selectTransferable,
    "select-none": () => { ui.selection.clear(); render(); },
    "bulk-transfer": bulkTransfer,
    "bulk-cleanup": () => dialogs.openCleanup(selected()),
    "notice-toggle": (el) => { ui.noticeOpen[el.dataset.notice] = !ui.noticeOpen[el.dataset.notice]; render(); },
    "notice-dismiss": (el) => backend.command("dismiss_notice", { id: el.dataset.notice }),
    "retry-failed": (el) => run("retry_failed", { noticeId: el.dataset.notice }, { onOk: (r) => toast(`已重新提交 ${r.accepted} 段回传`, "ok") }),
  };
  const inputs = {
    search: (t) => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => setParams({ q: t.value }), 200);
    },
  };
  const changes = {};

  return { actions, inputs, changes };
}
