import React, { useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { useAuthStore } from "../features/auth/authStore";
import { CapturePage } from "../features/capture/CapturePage";
import { AppShell } from "./AppShell";
import { LOGIN_PATH, LoginRoute, RequireAuth } from "./authRoutes";
import { FeaturePendingPage } from "./FeaturePendingPage";
import { HOME_SECTION, SECTIONS, type SectionId } from "./sections";

const PAGES: Record<SectionId, React.ReactElement> = {
  capture: <CapturePage />,
  data: (
    <FeaturePendingPage
      title="数据管理"
      summary="回传录制数据, 质检, 标记归档, 两阶段清理, 以及数据的追溯时间线."
    />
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
