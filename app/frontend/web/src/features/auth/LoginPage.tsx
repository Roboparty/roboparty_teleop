import React, { useEffect, useRef, useState } from "react";
import brandLogoBlue from "@assets/logo/logo矢量_蓝色.svg";
import type { SessionView } from "../../shared/api/generated/ws-stream";
import { fetchSession, login, logout } from "../../shared/api/http";
import { Button } from "../../shared/components/Button";
import { Icon } from "../../shared/components/Icon";
import { APP_NAME } from "../../shared/lib/appName";
import { cx } from "../../shared/lib/cx";
import { rememberedAccount, useAuthStore } from "./authStore";
import { InUseDialog } from "./InUseDialog";
import type { LeaveReason } from "./sessionEvents";
import styles from "./LoginPage.module.css";

/** One-line notice for how the user got here (auth/design.md §4.3). */
const NOTICES: Record<LeaveReason, { text: string; warn?: boolean }> = {
  expired: { text: "登录已过期, 请重新登录." },
  logout: { text: "已退出登录." },
  kicked: { text: "当前登录已被服务端下线, 请重新登录.", warn: true },
  invalid: { text: "登录状态已失效, 请重新登录." },
  unavailable: { text: "无法连接后端服务, 暂时无法恢复登录. 请确认后端已启动后刷新页面重试.", warn: true },
};

type Field = "username" | "password";

/**
 * Login card. A successful login either enters the app (`adopt`) or, when the account is in use
 * elsewhere, asks first. Where to go afterwards is the router's business.
 */
export function LoginPage({ reason }: { reason: LeaveReason | null }): React.ReactElement {
  const adopt = useAuthStore((s) => s.adopt);
  const userRef = useRef<HTMLInputElement | null>(null);
  const passRef = useRef<HTMLInputElement | null>(null);
  const [username, setUsername] = useState(rememberedAccount);
  const [password, setPassword] = useState("");
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<Field, string>>>({});
  const [formError, setFormError] = useState("");
  const [busy, setBusy] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [capsLock, setCapsLock] = useState(false);
  const [pending, setPending] = useState<SessionView | null>(null);
  const [pendingError, setPendingError] = useState("");
  const pendingId = pending?.session_id;
  const notice = reason ? NOTICES[reason] : null;

  useEffect(() => {
    document.title = `登录 · ${APP_NAME}`;
    // A remembered account goes straight to the password.
    (userRef.current?.value ? passRef : userRef).current?.focus();
  }, []);

  useEffect(() => {
    if (!pendingId) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      const res = await fetchSession();
      if (!active) return;
      if (res.kind === "ok" && res.data.session_id === pendingId) {
        setPending(res.data);
        setPendingError("");
      } else if (res.kind === "ok" || res.status === 401) {
        setPending(null);
        setPassword("");
        setFormError("登录状态已变化，请重新登录。");
        return;
      } else {
        setPendingError("无法更新账号占用状态，请确认后端连接。");
      }
      timer = setTimeout(() => void refresh(), 1000);
    };
    setPendingError("");
    timer = setTimeout(() => void refresh(), 1000);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [pendingId]);

  const edit = (field: Field, value: string) => {
    (field === "username" ? setUsername : setPassword)(value);
    setFieldErrors((e) => ({ ...e, [field]: undefined }));
    setFormError("");
  };

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault();
    if (busy) return;
    const account = username.trim();
    if (!account) {
      setFieldErrors({ username: "请输入账号" });
      return userRef.current?.focus();
    }
    if (!password) {
      setFieldErrors({ password: "请输入密码" });
      return passRef.current?.focus();
    }
    setFieldErrors({});
    setFormError("");
    setBusy(true);
    const res = await login(account, password);
    setBusy(false);

    if (res.kind === "ok") {
      if (res.data.mode === "watch") setPending(res.data);
      else adopt(res.data);
      return;
    }
    if (res.status === 0) {
      setFormError("无法连接后端服务. 请确认后端已启动后重试.");
      return;
    }
    const { code, object, problem, next_step: nextStep } = res.detail;
    setFormError(code === "AUTH_PROVIDER_UNAVAILABLE" ? `${object}${problem} ${nextStep}` : `${problem} ${nextStep}`);
    if (code === "AUTH_INVALID_CREDENTIALS") {
      setPassword("");
      passRef.current?.focus();
    }
  };

  const enterReadOnly = () => {
    const session = pending;
    setPending(null);
    if (session) adopt(session);
  };

  /** Drop the read-only session just created and go back to the form for another account. */
  const switchAccount = async () => {
    setPending(null);
    setPassword("");
    // Finish clearing the old cookie before another login can set a new one.
    setBusy(true);
    const res = await logout();
    setBusy(false);
    if (res.kind === "error") setFormError("退出此前登录失败，请确认后端连接后重试。");
  };

  const capsId = "login-caps";

  return (
    <main className={styles.page}>
      <div className={styles.card}>
        <header className={styles.head}>
          <img className={styles.logo} src={brandLogoBlue} alt="RoboParty" />
          <h1 className={styles.title}>{APP_NAME}</h1>
          <p className={styles.subtitle}>使用分配给你的账号登录</p>
        </header>

        {notice && (
          <p className={cx(styles.notice, notice.warn && styles.noticeWarn)} role="status">
            {notice.text}
          </p>
        )}

        <form className={styles.form} noValidate onSubmit={(ev) => void submit(ev)}>
          <div className={styles.field}>
            <label className={styles.label} htmlFor="login-username">
              账号
            </label>
            <input
              ref={userRef}
              id="login-username"
              name="username"
              className={styles.input}
              autoComplete="username"
              autoCapitalize="off"
              autoCorrect="off"
              spellCheck={false}
              value={username}
              readOnly={busy}
              aria-invalid={Boolean(fieldErrors.username)}
              aria-describedby={fieldErrors.username ? "login-username-error" : undefined}
              onChange={(ev) => edit("username", ev.target.value)}
            />
            {fieldErrors.username && (
              <p className={styles.fieldError} id="login-username-error">
                {fieldErrors.username}
              </p>
            )}
          </div>

          <div className={styles.field}>
            <label className={styles.label} htmlFor="login-password">
              密码
            </label>
            <div className={styles.control}>
              <input
                ref={passRef}
                id="login-password"
                name="password"
                type={showPassword ? "text" : "password"}
                className={cx(styles.input, styles.inputWithToggle)}
                autoComplete="current-password"
                value={password}
                readOnly={busy}
                aria-invalid={Boolean(fieldErrors.password)}
                aria-describedby={cx(fieldErrors.password && "login-password-error", capsLock && capsId) || undefined}
                onChange={(ev) => edit("password", ev.target.value)}
                onKeyDown={(ev) => setCapsLock(ev.getModifierState("CapsLock"))}
                onKeyUp={(ev) => setCapsLock(ev.getModifierState("CapsLock"))}
                onBlur={() => setCapsLock(false)}
              />
              <button
                type="button"
                className={styles.toggle}
                aria-pressed={showPassword}
                aria-label={showPassword ? "隐藏密码" : "显示密码"}
                title={showPassword ? "隐藏密码" : "显示密码"}
                onClick={() => {
                  setShowPassword((v) => !v);
                  passRef.current?.focus();
                }}
              >
                <Icon name={showPassword ? "eyeOff" : "eye"} />
              </button>
            </div>
            {capsLock && (
              <p className={styles.help} id={capsId}>
                大写锁定已开启
              </p>
            )}
            {fieldErrors.password && (
              <p className={styles.fieldError} id="login-password-error">
                {fieldErrors.password}
              </p>
            )}
          </div>

          <p className={styles.formError} role="alert">
            {formError}
          </p>
          <Button type="submit" variant="primary" className={styles.submit} busy={busy}>
            {busy ? "登录中…" : "登录"}
          </Button>
        </form>

        <p className={styles.foot}>账号由管理员统一分配. 忘记密码或需要新账号, 请联系管理员.</p>
      </div>

      <InUseDialog session={pending} error={pendingError} onEnter={enterReadOnly} onSwitchAccount={switchAccount} returnFocusRef={userRef} />
    </main>
  );
}
