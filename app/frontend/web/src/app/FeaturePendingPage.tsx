import React from "react";
import { Link } from "react-router-dom";
import styles from "./Shell.module.css";

export function FeaturePendingPage({
  title,
  summary,
}: {
  title: string;
  summary: string;
}): React.ReactElement {
  return (
    <main className={styles.placeholderPage} aria-label={title}>
      <h2>{title}</h2>
      <p>{summary}</p>
      <p>当前工程已先落地「侧边导航栏」与「采集页」及其对应后端; 本页面按 Part VI 实施计划在后续分期补齐。</p>
      <Link to="/capture" className="btn btn--secondary btn--sm">
        返回采集页
      </Link>
    </main>
  );
}
