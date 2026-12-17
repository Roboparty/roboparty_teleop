import React, { Suspense, lazy, useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { useAuthStore } from "../features/auth/authStore";
import { CapturePage } from "../features/capture/CapturePage";
import { TasksPage } from "../features/tasks/TasksPage";
import { useAppStore } from "../shared/store/appStore";
import { AppShell } from "./AppShell";
import { LOGIN_PATH, LoginRoute, RequireAuth } from "./authRoutes";
import { FeaturePendingPage } from "./FeaturePendingPage";
import { SECTIONS, useHomeSection, type SectionId } from "./sections";

// The data pages load on first visit, keeping the capture page's initial bundle small.
const DataPage = lazy(() => import("../features/data/DataPage").then((m) => ({ default: m.DataPage })));
const QcPage = lazy(() => import("../features/data/QcPage").then((m) => ({ default: m.QcPage })));

function Loading(): React.ReactElement {
  return <p className="help" role="status" style={{ padding: 24 }}>正在加载…</p>;
}

const PAGES: Record<SectionId, React.ReactElement> = {
  tasks: <TasksPage />,
  capture: <CapturePage />,
  data: (
    <Suspense fallback={<Loading />}>
      <DataPage />
    </Suspense>
  ),
  settings: (
    <FeaturePendingPage
      title="设置与一键诊断"
      summary="一键自检与 DDS 网口修复, 常用默认值, 本地存储与后端连接配置."
    />
  ),
};

/** "/" and unknown paths: wait for the first snapshot so a running batch is not left for the task page. */
function HomeRedirect(): React.ReactElement {
  const ready = useAppStore((s) => s.snapshot !== null);
  const home = useHomeSection();
  if (!ready) {
    return (
      <main className="home-wait" aria-label="正在连接">
        <p role="status">
          <span className="spin" aria-hidden="true" /> 正在连接后端…
        </p>
      </main>
    );
  }
  return <Navigate to={home.path} replace />;
}

export function AppRoutes(): React.ReactElement {
  return (
    <Routes>
      <Route path={LOGIN_PATH} element={<LoginRoute />} />
      <Route
        element={
          <RequireAuth>
            <AppShell />
          </RequireAuth>
        }
      >
        {SECTIONS.map((s) => (
          <Route key={s.id} path={s.path} element={PAGES[s.id]} />
        ))}
        <Route path="/tasks/:taskId" element={PAGES.tasks} />
        <Route
          path="/data/:sessionId/qc"
          element={
            <Suspense fallback={<Loading />}>
              <QcPage />
            </Suspense>
          }
        />
        {/* "/" and unknown paths alike: home follows the backend (task page, or capture while a batch runs). */}
        <Route path="*" element={<HomeRedirect />} />
      </Route>
    </Routes>
  );
}

export function App(): React.ReactElement {
  const restore = useAuthStore((s) => s.restore);
  useEffect(() => void restore(), [restore]);

  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  );
}
