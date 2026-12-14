import React from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { CapturePage } from "../features/capture/CapturePage";
import { AppShell } from "./AppShell";
import { FeaturePendingPage } from "./FeaturePendingPage";
import { HOME_SECTION, SECTIONS, type SectionId } from "./sections";

const PAGES: Record<SectionId, React.ReactElement> = {
  capture: <CapturePage />,
  data: (
    <FeaturePendingPage
      title="数据管理"
      summary="覆盖回传 → 质检工作区 → 标记归档 → 两阶段清理与追溯时间线 (Part IV 4.5 / Part V B7-B9)."
    />
  ),
  settings: (
    <FeaturePendingPage
      title="设置与一键诊断"
      summary="覆盖一键自检与 DDS 网口修复、常用默认值、本地存储与连接配置 (Part IV 4.6 / Part V B5 & B10)."
    />
  ),
};

const toHome = <Navigate to={HOME_SECTION.path} replace />;

export function AppRoutes(): React.ReactElement {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route path="/" element={toHome} />
        {SECTIONS.map((s) => (
          <Route key={s.id} path={s.path} element={PAGES[s.id]} />
        ))}
        <Route path="*" element={toHome} />
      </Route>
    </Routes>
  );
}

export function App(): React.ReactElement {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  );
}
