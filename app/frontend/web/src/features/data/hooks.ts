import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { dataApi, type DataError, type ListParams, type ListView, type Loc, type Result, type Sub, type Tab } from "./api";
import { useLibraryRev } from "./context";

export const SUB_LABELS: Record<Sub, string> = { transfer: "待回传", qc: "待质检", deferred: "待补记", cleanup: "可清理" };
const TABS: Tab[] = ["pending", "all", "abnormal"];
const LOCS: Loc[] = ["all", "local", "remote"];

/** List filters and the open drawer live in the URL (`/data?tab=all&sub=qc&loc=local&batch=…&q=…&id=…`). */
export function useListParams() {
  const [sp, setSp] = useSearchParams();
  const tab = (TABS.includes(sp.get("tab") as Tab) ? sp.get("tab") : "pending") as Tab;
  const sub = sp.get("sub") as Sub | null;
  const loc = sp.get("loc") as Loc | null;
  const params: ListParams = {
    tab,
    subfilter: tab === "pending" && sub && sub in SUB_LABELS ? sub : null,
    location: loc && LOCS.includes(loc) ? loc : "all",
    batch: sp.get("batch") || "",
    q: sp.get("q") || "",
  };
  const drawerId = sp.get("id");

  const update = useCallback((patch: Partial<ListParams> & { id?: string | null }) => {
    setSp((prev) => {
      const next = new URLSearchParams(prev);
      const set = (k: string, v: string | null | undefined) => (v ? next.set(k, v) : next.delete(k));
      if ("tab" in patch) set("tab", patch.tab === "pending" ? null : patch.tab);
      if ("subfilter" in patch) set("sub", patch.subfilter);
      if ("location" in patch) set("loc", patch.location === "all" ? null : patch.location);
      if ("batch" in patch) set("batch", patch.batch);
      if ("q" in patch) set("q", patch.q);
      if ("id" in patch) set("id", patch.id);
      return next;
    }, { replace: true });
  }, [setSp]);

  return { params, drawerId, update };
}

/** Fetch `fetcher()` now and whenever the library revision or `deps` change; keeps the last good value. */
export function useLive<T>(fetcher: (() => Promise<Result<T>>) | null, deps: unknown[]) {
  const rev = useLibraryRev();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<DataError | null>(null);
  const seq = useRef(0);
  const depKey = JSON.stringify(deps);
  const lastKey = useRef<string | null>(null);

  const load = useCallback(async () => {
    if (!fetcher) return;
    const mine = ++seq.current;
    const res = await fetcher();
    if (mine !== seq.current) return; // a newer request superseded this one
    if (res.ok) {
      setData(res.data);
      setError(null);
    } else setError(res.error);
  }, [depKey, fetcher === null]);

  useEffect(() => {
    if (lastKey.current !== depKey) {
      lastKey.current = depKey;
      setError(null);
    }
    const t = setTimeout(() => void load(), 60); // coalesce bursts of pushed revisions
    return () => clearTimeout(t);
  }, [load, rev, depKey]);

  return { data, error, reload: load, setData };
}

export function useListView(params: ListParams) {
  return useLive<ListView>(() => dataApi.list(params), [params]);
}
