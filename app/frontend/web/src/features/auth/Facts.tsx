import React from "react";
import { cx } from "../../shared/lib/cx";
import styles from "./Facts.module.css";

type Tone = "ok" | "warn";

/** Label / value pairs about a login session (account menu, "已在另一处登录" dialog). */
export function Facts({
  rows,
  boxed = false,
}: {
  rows: ReadonlyArray<readonly [label: string, value: React.ReactNode]>;
  /** Inset group look (light fill, hairline, 12 px radius) used inside dialogs. */
  boxed?: boolean;
}): React.ReactElement {
  return (
    <dl className={cx(styles.facts, boxed && styles.boxed)}>
      {rows.map(([label, value]) => (
        <React.Fragment key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </React.Fragment>
      ))}
    </dl>
  );
}

/** Coloured status with a leading dot; `tag` draws it as a filled tag. Colour never stands alone. */
export function Status({ tone, tag = false, children }: { tone: Tone; tag?: boolean; children: React.ReactNode }): React.ReactElement {
  return (
    <span className={cx(styles.status, styles[tone], tag && styles.tag)}>
      <span className={styles.dot} aria-hidden="true" />
      {children}
    </span>
  );
}
