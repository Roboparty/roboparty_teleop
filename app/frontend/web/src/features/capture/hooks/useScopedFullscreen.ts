import { useEffect, useState, type RefObject } from "react";

function ownsFullscreen(ref: RefObject<HTMLElement | null>): boolean {
  const el = document.fullscreenElement;
  return Boolean(el && ref.current?.contains(el));
}

/** Fullscreen for one container; it is left automatically once `allowed` turns false. */
export function useScopedFullscreen(
  ref: RefObject<HTMLElement | null>,
  allowed: boolean,
): { isFullscreen: boolean; toggle: () => void } {
  const [isFullscreen, setIsFullscreen] = useState(false);

  useEffect(() => {
    const sync = () => setIsFullscreen(ownsFullscreen(ref));
    document.addEventListener("fullscreenchange", sync);
    return () => document.removeEventListener("fullscreenchange", sync);
  }, [ref]);

  useEffect(() => {
    if (!allowed && ownsFullscreen(ref)) void document.exitFullscreen?.();
  }, [allowed, ref]);

  const toggle = () => {
    if (document.fullscreenElement) void document.exitFullscreen?.();
    else void ref.current?.requestFullscreen?.();
  };

  return { isFullscreen, toggle };
}
