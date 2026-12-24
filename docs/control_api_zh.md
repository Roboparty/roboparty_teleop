# 控制/状态 API（`control:`）

本文档说明 teleop 对外提供的本机控制/状态接口。上层编排进程（robodata）可通过它驱动遥操作，无需注入 stdin 按键或解析日志。录制由 robodata 负责，teleop 不再启停录制。

## 1. 启用条件

```yaml
runtime:
  supervision: true          # 必需：API 作用于同进程监督输出线程
control:
  enabled: true
  command_endpoint: tcp://127.0.0.1:5590   # 命令通道 REQ/REP
  status_endpoint: tcp://127.0.0.1:5591    # 状态与事件 PUB
  status_rate_hz: 10                       # 状态快照心跳频率
  publish_on_start: false                  # 启动时是否已持有发布许可 E
  lease_timeout_ms: 0                      # 控制权租约超时；0 = 关闭（默认），启用时 >= 100
```

- 需要安装 `pyzmq`（`uv sync --extra zmq`）。
- 不支持 `ros2_ufo_latent` 输出。PICO 不能设置 `runtime.controller_stop: false`，否则会失去本地 X 停止通道。
- PICO 省略 `input.capture` 时自动采集 `primary`、`secondary` 和 `axis_click`。显式指定采集矩阵时仅转发已开启的字段；绑定 B/Y 需要 `controllers.secondary: true`。
- `control.enabled: false`（默认）时，行为与旧版完全相同：没有 API，始终允许发布。
- 默认只绑定 `127.0.0.1`。接口没有鉴权，请不要绑定到对外网卡。

## 2. 发布许可 E

E 是最终输出的总开关。它保留了 robodata 原有的安全模型：机器人就绪（robotReady）之后才开始发布。

| 状态 | 含义 |
| --- | --- |
| `off` | 所有最终输出（**包括站姿**）都不发布。follow、PICO 右 A 和键盘 A 都会被拒绝或忽略。`/start_teleop` 也会被拒绝。 |
| `on` | 正常发布。有 deploy 时先发布站姿，收到 follow 后才进入跟随。 |
| `off_pending` | 跟随中收到 `publish enabled=false`：先平滑退回站姿，到站后自动变为 `off`。在此期间拒绝 follow。 |

- `control.enabled: true` 时，E 的初始值由 `publish_on_start` 决定，默认 `off`。
- 重复发送 `publish enabled=false` 或 `restore` 不会重置回站进度。`off_pending` 期间重新授予 E 会取消关闸，继续回站，不会自动跟随。即使 `transition_steps: 0`，仍先发出最终站姿帧再关闸。
- 没有 deploy 站姿状态机的配置（仅 supervision）：授予 E 时（包括 `publish_on_start: true`）会进入 `MANUAL_STOP`，必须再发一次 follow 才会输出，避免一授予 E 就直接发布实时重定向结果。

## 3. 输入锁定 `input_lock`

- 锁定后，本地的"开始跟随"输入（PICO 右 A、键盘 A）被屏蔽。锁定时尚在等首帧的本地启动会被取消。锁定期间按下的那一次会被消耗掉，解锁后即使仍按着也**不会**补触发。
- **停止路径永远不受影响**：PICO 左 X、键盘 X 在任何状态下都生效。X 与 A 同时按下时 X 优先；X 按住时 API 跟随返回 `stop_held`，ROS 启动服务同样拒绝。
- 锁定只作用于本地输入。API 的 follow 和 restore 不受影响。
- 无论是否锁定，PICO 按键边沿都会照常从事件流发出，供 robodata 自行绑定（例如录制开停）。

> 未启用租约时，`robodata` 退出不会自动撤销 E（启用方式见第 3a 节）。DJ06/Xbox 映射也会失效。使用 PICO 左 X 或 teleop 前台终端 X 停止跟随（deploy 回站；仅 supervision 停发）。键盘监听需要交互式 TTY，以管道启动的子进程不能依赖键盘 X。

## 3a. 控制权租约（`lease_timeout_ms`）

租约用于覆盖上层进程卡死、崩溃或重启的情况。默认关闭（`0`），此时行为与上文完全相同。

启用后：

- 持有者用 `lease {"action": "acquire", "token": ...}` 取得租约，再用 `renew` 定期续约（建议间隔为超时的 1/3）。`token` 由持有者生成，每次进程启动应不同（例如 UUID）。
- `publish enabled=true` 和 `follow` 必须携带当前有效的 `token`，否则返回 `lease_required`。
- `publish enabled=false`、`restore`、`input_lock`、`pn`、`status`、`ping` 不需要租约；PICO 左 X 和键盘 X 也始终有效。
- **失去租约即撤销 E**，效果等同于 `publish enabled=false`：跟随中先平滑回站姿（`off_pending`），到站并发出最后一帧站姿后变为 `off`。仅 supervision 配置没有站姿，会立即进入 `MANUAL_STOP` 并停发。以下三种情况都算失去租约：
  - **超时**：超过 `lease_timeout_ms` 没有续约。控制服务线程每轮（≤ 20 ms）检查一次，不依赖是否有请求。
  - **释放**：持有者发送 `release`。
  - **接管**：另一个 `token` 发送 `acquire`（例如 robodata 在超时前就重启了）。新持有者拿到租约，但不会继承 E 或正在进行的跟随。
- 失去租约后旧 `token` 失效。**E 不会自动恢复**：新的（或重新 acquire 的）持有者必须重新发送 `publish enabled=true`，再发送 `follow`。
- 同一个 `token` 重复 `acquire` 等同于续约，不影响 E。
- `lease_timeout_ms > 0` 时不允许 `publish_on_start: true`（E 只能由租约持有者授予）。
- teleop 重启后租约状态也会清空（新的 `boot_id`），持有者的 `renew` 会得到 `lease_required`，需要重新 acquire 并重新授权。

超时的取值要大于上层进程的正常卡顿（GC、磁盘 I/O）。建议 1000–2000 ms。超时后还要再加上 deploy 回站过渡时间，才会关闭 E。

## 4. 命令（REQ/REP）

请求和回复各为一帧 JSON 对象。以下两行依次是请求和回复：

```json
{"v": 1, "id": "c-42", "cmd": "follow", "args": {}}
{"v": 1, "id": "c-42", "ok": true, "code": "ok", "message": "follow requested", "result": {"mode": "transition"}}
```

回复会原样带回 `id`。REQ 套接字超时后必须重建（参考实现见 `roboparty_teleop/control/client.py`）。

| `cmd` | `args` | 说明 |
| --- | --- | --- |
| `ping` | — | 返回 `boot_id`，用于检测 teleop 是否重启 |
| `status` | — | 返回状态快照（不含 PUB 传输序号 `seq`） |
| `follow` | 启用租约时 `{"token": str}` | 从站姿切入跟随。E 未开启时返回 `publish_disabled`，没有新鲜参考帧时返回 `no_fresh_frame`（不会排队等待） |
| `restore` | — | 平滑回到站姿（仅 supervision 配置下进入 `MANUAL_STOP`）。任何时候都允许 |
| `publish` | `{"enabled": bool}`；启用租约且 `enabled=true` 时需加 `"token"` | 设置发布许可 E，结果为 `on` / `off` / `off_pending` |
| `input_lock` | `{"locked": bool}` | 设置输入锁定 |
| `pn` | `{"action": ...}` | PN-Link 命令，仅在 `source: pnlink` 下可用，**必须在站姿下执行**，否则返回 `not_in_stand` |
| `lease` | `{"action": "acquire\|renew\|release", "token": str}` | 控制权租约（第 3a 节）。未启用时返回 `unsupported`；`token` 不匹配或租约已失效返回 `lease_required`。`acquire` 的结果带 `timeout_ms`、`remaining_ms`、`publish`、`took_over` |

`pn` 的 `action` 取值：`start_capture`、`stop_capture`、`calibrate`、`clear_drift`、`reset_posture`、`reset_hands`、`zero_position`。这些命令都可能让参考跳变，因此全部要求先回到站姿：deploy 必须已稳定在站姿；仅 supervision 时要求当前没有实时输出。

PN 命令入队期间禁止开始跟随（并发调用可返回 `pn_busy`），不会暂停站姿发布。`ok` 只表示 SDK 已接受入队，不代表设备完成标定。SDK 未就绪或无法入队时，不推进 `generation`。`id` 用于关联回执，不用于去重，超时后请先查状态，不要自动重放 PN 命令。

回复码：`ok`、`stop_held`、`pn_busy`、`bad_request`、`unknown_command`、`publish_disabled`、`not_in_stand`、`no_fresh_frame`、`lease_required`、`unsupported`、`internal_error`。

## 5. 状态与事件（PUB）

消息是两帧 `[topic, json]`。每条负载都带 `schema`、`boot_id` 和 `seq`（进程内单调递增），用来检测丢包和重启。

`seq` 由两个话题共享。单独订阅某一话题时跳号不一定是丢包；断线恢复后用 `status` 校准状态，不要补发按键。`reference.state` 描述参考流健康度，不是跟随标志；请结合 `mode` 和 `publish` 判断实际输出。

**`status`**：周期发送（`status_rate_hz`）；`mode`、`publish`、`input_lock`、参考状态、PN 代数或租约是否有效变化时立即补发。

```json
{
  "schema": "roboparty_teleop.status/1", "seq": 118, "boot_id": "…", "wall_time": 1766565000.1,
  "mode": "stand | transition | waiting | follow | stopped",
  "in_stand": true,
  "publish": "off | on | off_pending",
  "input_lock": false,
  "source": "pico | pnlink",
  "reference": {"state": "starting|live|delayed|stale|wait_rearm|manual_stop", "age_ms": 8.1, "rate_hz": 50.0, "sequence": 1234},
  "pn": {"generation": 3},
  "lease": {"enabled": true, "active": true, "timeout_ms": 1500.0, "remaining_ms": 1120.4, "expired_count": 0},
  "last_command": {"id": "c-42", "cmd": "follow", "code": "ok", "wall_time": 1766564999.9},
  "build": {"version": "0.1.0", "commit": "…", "dirty": false, "config_sha256": "…"}
}
```

`build.commit` 和 `build.config_sha256`（生效配置的哈希）用于写入录制会话元数据，方便事后定位是哪个 teleop 版本、哪份配置产出的数据。

**`event`**：

- `{"type": "button", "origin": "pico", "side": "left|right", "button": "primary|secondary|axis_click", "pressed": bool}`：PICO 按键的原始边沿，不受 `input_lock` 影响。
- `{"type": "command", "id", "cmd", "code", "message"}`：每条改变状态的命令执行后发出的回执（成功的 `lease renew` 心跳除外）。
- `{"type": "lease", "state": "expired|released|takeover", "publish": "off|off_pending"}`：失去租约、开始撤销 E 时发出。

## 6. 命令行调试

```bash
.venv/bin/python -m roboparty_teleop.control status
.venv/bin/python -m roboparty_teleop.control publish enabled=true
.venv/bin/python -m roboparty_teleop.control follow
.venv/bin/python -m roboparty_teleop.control input_lock locked=true
.venv/bin/python -m roboparty_teleop.control pn action=calibrate
.venv/bin/python -m roboparty_teleop.control watch      # 打印 status/event 流
# 启用租约时：在一个终端保持租约（Ctrl-C 释放并撤销 E），另一个终端带同一 token 发命令
.venv/bin/python -m roboparty_teleop.control hold token=me
.venv/bin/python -m roboparty_teleop.control publish enabled=true token=me
.venv/bin/python -m roboparty_teleop.control follow token=me
```

## 7. 旧配置兼容（`recording:`）

- `recording:` 不存在、为空或 `enabled: false`：静默接受并忽略。
- `recording.enabled: true`：加载时报错，并提示迁移方法（删除该块，在 robodata 侧绑定开停录；需要 PICO B/Y 时订阅本 API 的 `event` 流）。
