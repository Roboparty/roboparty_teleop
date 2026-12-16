import React from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { CapturePage } from "../features/capture/CapturePage";
import { TasksPage } from "../features/tasks/TasksPage";
import { useAppStore } from "../shared/store/appStore";
import { AppShell } from "./AppShell";
import { FeaturePendingPage } from "./FeaturePendingPage";
import { SECTIONS, useHomeSection, type SectionId } from "./sections";

const PAGES: Record<SectionId, React.ReactElement> = {
  tasks: <TasksPage />,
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
      <Route element={<AppShell />}>
        {SECTIONS.map((s) => (
          <Route key={s.id} path={s.path} element={PAGES[s.id]} />
        ))}
        <Route path="/tasks/:taskId" element={PAGES.tasks} />
        <Route path="*" element={<HomeRedirect />} />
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
