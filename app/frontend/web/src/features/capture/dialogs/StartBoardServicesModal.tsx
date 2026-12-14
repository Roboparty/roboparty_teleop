import React, { useEffect, useState } from "react";
import type { BoardServiceView } from "../../../shared/api/generated/ws-stream";
import { Button } from "../../../shared/components/Button";
import { Modal } from "../../../shared/components/Modal";

export type BoardStartPayload = {
  ego: boolean;
  password?: string;
  require_password?: boolean;
};

const DEFAULT_BOARD_PASSWORD = "robo";

export function StartBoardServicesModal({
  open,
  onClose,
  boardServices,
  onSubmit,
}: {
  open: boolean;
  onClose: () => void;
  boardServices: BoardServiceView;
  onSubmit: (payload: BoardStartPayload) => void;
}): React.ReactElement {
  const { robot_user: robotUser, robot_host: robotHost } = boardServices;
  const defaultEgo = boardServices.default_ego ?? false;
  const requiresPassword = boardServices.requires_password ?? true;

  const [ego, setEgo] = useState(defaultEgo);
  const [password, setPassword] = useState(DEFAULT_BOARD_PASSWORD);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    setEgo(defaultEgo);
    setPassword(DEFAULT_BOARD_PASSWORD);
    setError("");
  }, [open, defaultEgo]);

  /** Never keep a typed password in state once the dialog is gone. */
  const close = () => {
    setPassword(DEFAULT_BOARD_PASSWORD);
    onClose();
  };

  const submit = (ev?: React.FormEvent) => {
    ev?.preventDefault();
    if (requiresPassword && !password) {
      setError(`请输入板端 SSH 用户 ${robotUser} 的密码.`);
      return;
    }
    const payload: BoardStartPayload = requiresPassword ? { ego, password, require_password: true } : { ego };
    close();
    onSubmit(payload);
  };

  return (
    <Modal
      open={open}
      onOpenChange={(next) => !next && close()}
      title="启动板端服务"
      focusCloseOnOpen={false}
      footer={
        <Button variant="primary" disabled={requiresPassword && !password} onClick={() => submit()}>
          启动板端服务
        </Button>
      }
    >
      <form className="board-start-form" onSubmit={submit}>
        <p className="help">启动前请确认机器人已物理支撑且周围无人。</p>

        <label className="board-start-form__field" htmlFor="dlg-board-host">
          <span className="board-start-form__label-row">
            <span>机器人 IP</span>
            <span className="board-start-form__meta">{robotUser}</span>
          </span>
          <input
            id="dlg-board-host"
            type="text"
            className="board-start-form__input board-start-form__input--readonly tnum"
            value={robotHost}
            readOnly
          />
        </label>

        {requiresPassword && (
          <label className="board-start-form__field" htmlFor="dlg-board-password">
            <span>密码</span>
            <input
              id="dlg-board-password"
              type="password"
              className="board-start-form__input"
              autoComplete="off"
              spellCheck={false}
              autoFocus
              value={password}
              placeholder={`输入 ${robotUser} 密码`}
              onChange={(ev) => {
                setPassword(ev.target.value);
                setError("");
              }}
            />
          </label>
        )}

        <label className="check board-start-form__check">
          <input type="checkbox" checked={ego} onChange={(ev) => setEgo(ev.target.checked)} />
          <span>启用 EGO 双目相机</span>
        </label>

        {ego && <p className="help">使用 EGO 相机时请先拔下 USB，待机器人上电启动完成后再插回，然后启动采集。</p>}

        {error && (
          <p className="help board-start-form__error" role="alert">
            {error}
          </p>
        )}
      </form>
    </Modal>
  );
}
