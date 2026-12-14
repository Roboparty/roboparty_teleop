import { useEffect, useState } from "react";

export function formatMmss(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const m = String(Math.floor(total / 60)).padStart(2, "0");
  const s = String(total % 60).padStart(2, "0");
  return `${m}:${s}`;
}

/**
 * Smooth client-side timer interpolated from backend elapsed_s + elapsed_at_ms
 * without causing backend spam or parent re-renders.
 */
export function useLiveElapsed(elapsedS: number, elapsedAtMs: number | null | undefined, running: boolean): string {
  const [nowMs, setNowMs] = useState(() => Date.now());

  useEffect(() => {
    if (!running) return;
    const id = window.setInterval(() => setNowMs(Date.now()), 200);
    return () => window.clearInterval(id);
  }, [running]);

  const extra = running && elapsedAtMs ? Math.max(0, (nowMs - elapsedAtMs) / 1000) : 0;
  return formatMmss(elapsedS + extra);
}
