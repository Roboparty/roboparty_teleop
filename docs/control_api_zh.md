# 本机控制 API（v1）

`control.enabled` 默认关闭。独立启动方式见 README；RoboData 使用 `configs/rp1_deploy/teleop_ros2_28dof.yaml` 生成覆盖配置，开启两路手柄驱动的灵巧手、原始 PICO 话题和必需的本机预览。业务任务、按键绑定、开停录和回放都在 RoboData，不在 teleop。控制开关不影响原始话题，发布许可 E 只控制发往机器人的最终参考。

**PICO SDK 只由 teleop 打开一次。** teleop 直接读取跟踪数据、处理重定向、监督输出和本地停止；原始话题与预览复用这份输入。RoboData 可以启动、检查 PC Service，但不再建立另一条 SDK 连接。业务控制用 ZMQ，需要的采集数据通过 ROS 订阅，是否落盘由录制器配置决定。仅打开 PC Service 不表示头显或手柄已连接：面向机器人输出时，若某只手柄的位姿无效，即使 trigger/grip 返回零，也不能据此把该手判为可用。

## 建立会话

仅在可信本机使用。默认命令端点 `tcp://127.0.0.1:5590`（REQ/REP），状态端点 `tcp://127.0.0.1:5591`（PUB/SUB）。身份字段用来避免误连，不是网络鉴权。两进程共享本机单调时钟。

1. RoboData 每次拉起子进程都注入随机 `RP_TELEOP_LAUNCH_ID`。等待 `status`，再用 REQ 查询 `status`，确认两端 `schema`、`source=pico`、`launch_id`、`boot_id` 一致，租约参数正确且空闲、E 为 `off`，否则不获取控制权。
2. 请求是单帧 JSON，例如 `{"v":1,"id":"r1","boot_id":"本次实例ID","cmd":"lease","args":{"action":"acquire","token":"私有随机值"}}`。回复含 `v/id/ok/code/message/result`。有启动标识时，除 `ping`、`status`、`restore` 外必须带本实例的 `boot_id`。客户端核对协议和请求 ID；不要把 token 记入日志。
3. 获租后锁定输入；只在机器人就绪后授予 E。确认 PUB 中 `last_command.id`、租约、锁和 E 对应本次命令，再报告启动成功。心跳不能代替状态流。

## 命令与安全边界

| cmd | args | 行为 |
| --- | --- | --- |
| `ping` / `status` | `{}` | 返回启动 ID `boot_id` / 完整状态 |
| `lease` | `action: acquire / renew / release`, `token` | `lease_timeout_ms > 0` 时独占，其他 token 不可接管。同 token 重复 acquire 为续租。 |
| `publish` | `enabled: bool` | 开启需要持有者 token；撤销不需要。deploy 模式先平滑回站（`off_pending`），完成才停发（`off`）。回站中不能用新授权取消撤销，此时申请开启会返回 `not_in_stand`，等 `publish` 变为 `off` 后再申请。 |
| `input_lock` | `locked: bool` | 上锁不需要 token，解锁需要持有者 token。输入锁不是授权：即使解锁，本地 A、终端、Viser 和 ROS 启动服务也不能启动托管跟随。 |
| `follow` | `token` | 需持有租约、E 已开、参考新鲜且 X 未按住。PN-Link 输入未在采集，或正在执行 N/F/C/R 命令（如标定）时返回 `pn_busy`，与本地 A 键和启动服务同一道检查。接受请求不等于过渡完成。 |
| `restore` | `{}` | 无需租约。X 和 `/stop_teleop` 也可直接停止，不依赖 RoboData。 |

上述 token 要求针对启用租约的配置；`lease_timeout_ms: 0` 是独立模式。托管时 `publish_on_start` 必须为 false。RoboData 默认每 500 ms 续一次 1500 ms 租约。释放或过期后重新上锁、撤销 E。控制线程和输出周期都检查过期；状态丢失、续租失败后 RoboData 停止续租、撤销会话，必须显式重启，不会自动夺回或重新开启 E。软件复位不等于电机急停。

## 状态与事件

PUB 为 `[topic, JSON]`，同一实例的两类消息共享递增 `seq`，含 `boot_id` 和 `monotonic_s`。过滤旧实例、乱序和积压包。默认状态心跳 10 Hz，关键变化另行推送。

- `status`：`schema=roboparty_teleop.status/1`，含 `launch_id`、`source`、`build`、`mode`、`released`、`in_stand`、`publish`、`input_lock`、`lease`、`last_command`。`released` 表示身体监督器已放行，`mode` 表示实际输出阶段。`reference` 与 `hands.left/right` 各有 `state/fresh/age_ms/rate_hz`。新鲜度与授权分开；`wait_start`、`manual_stop`、`wait_rearm` 均可能有新鲜帧。断流后重新来帧不会自动跟随。
- `event`：`schema=roboparty_teleop.event/1`，`type` 为 `command`、`lease` 或 `button`。PICO 按键含 `origin=pico`、`side`、`button`、`pressed`。托管时右主键 A 交给 RoboData 的业务门禁；左主键 X 本地优先停止；右副键 B、左副键 Y 由 RoboData 处理录制。

RoboData 选择 `deploy.hand_stop: hold`：启动和停止时不主动张手，首次跟随时无法从未知手姿插值。若单手数据失效，该手停止，恢复后需重新授权；托管模式下身体回站也会停止双手。
