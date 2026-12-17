import React, { Suspense, lazy, useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { useAuthStore } from "../features/auth/authStore";
import { CapturePage } from "../features/capture/CapturePage";
import { AppShell } from "./AppShell";
import { LOGIN_PATH, LoginRoute, RequireAuth } from "./authRoutes";
import { FeaturePendingPage } from "./FeaturePendingPage";
import { HOME_SECTION, SECTIONS, type SectionId } from "./sections";

// The data pages load on first visit, keeping the capture page's initial bundle small.
const DataPage = lazy(() => import("../features/data/DataPage").then((m) => ({ default: m.DataPage })));
const QcPage = lazy(() => import("../features/data/QcPage").then((m) => ({ default: m.QcPage })));

function Loading(): React.ReactElement {
  return <p className="help" role="status" style={{ padding: 24 }}>正在加载…</p>;
}

const PAGES: Record<SectionId, React.ReactElement> = {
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
        <Route
          path="/data/:sessionId/qc"
          element={
            <Suspense fallback={<Loading />}>
              <QcPage />
            </Suspense>
          }
        />
        {/* "/" and unknown paths alike. */}
        <Route path="*" element={<Navigate to={HOME_SECTION.path} replace />} />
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
