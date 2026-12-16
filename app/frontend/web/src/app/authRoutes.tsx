import React from "react";
import { Navigate, useLocation, useSearchParams } from "react-router-dom";
import { useAuthStore } from "../features/auth/authStore";
import { LoginPage } from "../features/auth/LoginPage";
import type { LeaveReason } from "../features/auth/sessionEvents";
import { HOME_SECTION } from "./sections";

/* Login gate (auth/design.md §3): only the login page is reachable without a session, and the
   page the user wanted is remembered in `?next=` (auth.md §10). */

export const LOGIN_PATH = "/login";

const LEAVE_REASONS: readonly LeaveReason[] = ["expired", "logout", "kicked", "invalid", "unavailable"];

/** Only same-app paths are followed after login; anything else goes home. */
function safeNext(raw: string | null): string {
  if (!raw || !raw.startsWith("/") || raw.startsWith("//") || raw.startsWith(LOGIN_PATH)) return HOME_SECTION.path;
  return raw;
}

/** Renders its children only with a session; otherwise sends the user to log in and come back. */
export function RequireAuth({ children }: { children: React.ReactElement }): React.ReactElement | null {
  const status = useAuthStore((s) => s.status);
  const reason = useAuthStore((s) => s.leaveReason);
  const { pathname, search, hash } = useLocation();

  if (status === "unknown") return null; // Checking the saved session; usually a few milliseconds.
  if (status === "authenticated") return children;

  const params = new URLSearchParams();
  if (reason) params.set("reason", reason);
  params.set("next", pathname + search + hash);
  return <Navigate to={`${LOGIN_PATH}?${params.toString()}`} replace />;
}

/** The login page, or straight on to `next` once a session exists. */
export function LoginRoute(): React.ReactElement | null {
  const status = useAuthStore((s) => s.status);
  const [params] = useSearchParams();

  if (status === "unknown") return null;
  if (status === "authenticated") return <Navigate to={safeNext(params.get("next"))} replace />;

  const raw = params.get("reason");
  const reason = LEAVE_REASONS.find((r) => r === raw) ?? null;
  return <LoginPage reason={reason} />;
}
