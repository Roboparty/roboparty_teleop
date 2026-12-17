import { act } from "@testing-library/react";
import { afterEach, beforeEach, vi, type Mock } from "vitest";
import { useAuthStore } from "@src/features/auth/authStore";
import type { CaptureStateView } from "@src/shared/api/generated/ws-stream";
import { useAppStore } from "@src/shared/store/appStore";
import { makeBaseSnapshot, makeSession } from "./fixtures";

type AppState = ReturnType<typeof useAppStore.getState>;

export interface StoreMocks {
  sendCommand: Mock<AppState["sendCommand"]>;
  logLocalNote: Mock<AppState["logLocalNote"]>;
  claimControl: Mock<AppState["claimControl"]>;
  connect: Mock<AppState["connect"]>;
}

const initialState = useAppStore.getState();
const initialAuthState = useAuthStore.getState();

/**
 * Seed every test with a logged-in, connected operator (active `admin` session), the base snapshot
 * and mocked store actions, then restore the pristine stores. Mocks are rebuilt per test so queued
 * `*Once` behaviour cannot leak.
 *
 * Opt-in rather than global: suites that mock the transport must load the store after their mocks.
 */
export function setupAppStore(): StoreMocks {
  const mocks = {} as StoreMocks;
  beforeEach(() => {
    Object.assign(mocks, {
      sendCommand: vi.fn<AppState["sendCommand"]>().mockResolvedValue({ ok: true }),
      logLocalNote: vi.fn<AppState["logLocalNote"]>().mockResolvedValue(undefined),
      claimControl: vi.fn<AppState["claimControl"]>().mockResolvedValue(undefined),
      connect: vi.fn<AppState["connect"]>(() => () => {}),
    } satisfies StoreMocks);
    useAppStore.setState({
      ...initialState,
      ...mocks,
      clientId: "cli-test",
      connection: "connected",
      snapshot: makeBaseSnapshot(),
    });
    useAuthStore.setState({ ...initialAuthState, status: "authenticated", session: makeSession() });
  });
  afterEach(() => {
    useAppStore.setState(initialState, true);
    useAuthStore.setState(initialAuthState, true);
  });
  return mocks;
}

/** Simulate a capture delta arriving from the backend. */
export function patchCapture(patch: Partial<CaptureStateView>): void {
  act(() =>
    useAppStore.setState((state) => ({
      snapshot: { ...state.snapshot!, capture: { ...state.snapshot!.capture, ...patch } },
    })),
  );
}
