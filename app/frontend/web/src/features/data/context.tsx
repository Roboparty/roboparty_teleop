// Page-level services for the data feature: toasts, command runner with double-submit guard,
// and the library revision that tells views when to reload.
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { useAppStore } from "../../shared/store/appStore";
import { errText, type DataError, type Result } from "./api";
import { Ico } from "./ui";

export type ToastLevel = "ok" | "info" | "warn" | "error";
interface ToastState {
  text: string;
  level: ToastLevel;
}

interface RunOptions<T> {
  onOk?: (data: T) => void;
  /** Handles errors other than NOT_OPERATOR (that one always toasts). Return nothing. */
  onError?: (e: DataError) => void;
}

interface DataServices {
  toast: (text: string, level?: ToastLevel) => void;
  run: <T>(key: string, call: () => Promise<Result<T>>, opts?: RunOptions<T>) => Promise<Result<T> | null>;
  busy: (key: string) => boolean;
  /** Bumped after local writes so lists reload immediately, on top of the pushed library rev. */
  localRev: number;
  bump: () => void;
}

const Ctx = createContext<DataServices | null>(null);

export function useData(): DataServices {
  const v = useContext(Ctx);
  if (!v) throw new Error("useData outside DataProvider");
  return v;
}

/** Library revision pushed over WS (`data` delta) plus local bumps. */
export function useLibraryRev(): number {
  const pushed = useAppStore((s) => s.snapshot?.data?.library_rev ?? 0);
  const { localRev } = useData();
  return pushed * 1000 + localRev;
}

export function useReadOnly(): boolean {
  const clientId = useAppStore((s) => s.clientId);
  const holder = useAppStore((s) => s.snapshot?.operator?.holder_id ?? null);
  return Boolean(holder && holder !== clientId);
}

const TOAST_ICON: Record<ToastLevel, "okCircle" | "info" | "alert"> = { ok: "okCircle", info: "info", warn: "alert", error: "alert" };

export function DataProvider({ children }: { children: React.ReactNode }) {
  const [toastState, setToast] = useState<ToastState | null>(null);
  const [busyKeys, setBusy] = useState<ReadonlySet<string>>(new Set());
  const busyRef = useRef(new Set<string>());
  const [localRev, setLocalRev] = useState(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const toast = useCallback((text: string, level: ToastLevel = "info") => {
    setToast({ text, level });
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setToast(null), 4500);
  }, []);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);

  const bump = useCallback(() => setLocalRev((n) => n + 1), []);

  const run = useCallback(async <T,>(key: string, call: () => Promise<Result<T>>, opts: RunOptions<T> = {}) => {
    if (busyRef.current.has(key)) return null;
    busyRef.current.add(key);
    setBusy(new Set(busyRef.current));
    try {
      const res = await call();
      if (res.ok) {
        opts.onOk?.(res.data);
        bump();
      } else if (res.error.code !== "NOT_OPERATOR" && opts.onError) opts.onError(res.error);
      else toast(errText(res.error), res.error.code === "NOT_OPERATOR" ? "warn" : "error");
      return res;
    } finally {
      busyRef.current.delete(key);
      setBusy(new Set(busyRef.current));
    }
  }, [bump, toast]);

  const value = useMemo<DataServices>(() => ({
    toast, run, busy: (k) => busyKeys.has(k), localRev, bump,
  }), [toast, run, busyKeys, localRev, bump]);

  return (
    <Ctx.Provider value={value}>
      {children}
      <div className="rp-data">
        <div className="toast-region" aria-live="polite">
          {toastState && (
          <div className={`toast is-${toastState.level}`} role={toastState.level === "error" ? "alert" : "status"}>
            <Ico name={TOAST_ICON[toastState.level]} className="ico--sm" />
            <span>{toastState.text}</span>
          </div>
          )}
        </div>
      </div>
    </Ctx.Provider>
  );
}
