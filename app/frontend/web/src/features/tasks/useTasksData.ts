import { useEffect, useRef, useState } from "react";
import type { ErrorDetail, TaskDetailView, TaskListView } from "../../shared/api/generated/ws-stream";
import { fetchMyTasks, fetchTaskDetail } from "../../shared/api/http";
import { useAppStore } from "../../shared/store/appStore";

/** Debounce for refetching after a `tasks.rev` change (backend/docs/tasks.md §7.2). */
export const REFETCH_DEBOUNCE_MS = 150;

export interface TasksData {
  list: TaskListView | null;
  listError: ErrorDetail | null;
  detail: TaskDetailView | null;
  /** Id of the task whose detail came back 404 (withdrawn between list and detail). */
  missingId: string | null;
}

/**
 * The list is not in the snapshot: refetch it (and the open detail) whenever the summary's `rev`
 * moves, the operator lease changes, or the connection comes back. Late responses never
 * overwrite newer ones.
 */
export function useTasksData(selected: string | null, reloadKey = 0): TasksData {
  const rev = useAppStore((s) => s.snapshot?.tasks?.rev ?? null);
  const holder = useAppStore((s) => s.snapshot?.operator?.holder_id ?? null);
  const clientId = useAppStore((s) => s.clientId);
  const connected = useAppStore((s) => s.connection === "connected");
  const [list, setList] = useState<TaskListView | null>(null);
  const [listError, setListError] = useState<ErrorDetail | null>(null);
  const [detail, setDetail] = useState<TaskDetailView | null>(null);
  const [missingId, setMissingId] = useState<string | null>(null);
  const listSeq = useRef(0);
  const detailSeq = useRef(0);
  const first = useRef(true);
  const isOperator = holder === null || holder === clientId;

  useEffect(() => {
    const seq = ++listSeq.current;
    const load = async () => {
      const res = await fetchMyTasks();
      if (seq !== listSeq.current) return;
      if (res.kind === "ok") {
        setList(res.data);
        setListError(null);
      } else {
        setListError(res.detail);
      }
    };
    if (first.current) {
      first.current = false;
      void load();
      return;
    }
    const timer = setTimeout(() => void load(), REFETCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [rev, connected, reloadKey]);

  const lastSelected = useRef<string | null>(null);
  useEffect(() => {
    const seq = ++detailSeq.current;
    const switched = lastSelected.current !== selected;
    lastSelected.current = selected;
    if (!selected) {
      setDetail(null);
      return;
    }
    const load = async () => {
      const res = await fetchTaskDetail(selected);
      if (seq !== detailSeq.current) return;
      if (res.kind === "ok") {
        setDetail(res.data);
      } else if (res.status === 404) {
        setDetail(null);
        setMissingId(selected);
      }
    };
    // A new selection loads at once; pushes for the same task are debounced with the list.
    if (switched) {
      void load();
      return;
    }
    const timer = setTimeout(() => void load(), REFETCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [selected, rev, isOperator, connected]);

  return { list, listError, detail: detail && detail.id === selected ? detail : null, missingId };
}
