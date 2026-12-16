import React from "react";
import { Link } from "react-router-dom";
import { useHomeSection } from "./sections";
import styles from "./FeaturePendingPage.module.css";

/** Placeholder for a section that is not available yet: what it will offer and a way back home. */
export function FeaturePendingPage({
  title,
  summary,
}: {
  title: string;
  summary: string;
}): React.ReactElement {
  const home = useHomeSection();
  return (
    <main className={styles.page} aria-label={title}>
      <h2>{title}</h2>
      <p>{summary}</p>
      <p>此页面暂未开放, 将在后续版本提供.</p>
      <Link to={home.path} className="btn btn--secondary btn--sm">
        返回{home.label}页
      </Link>
    </main>
  );
}
