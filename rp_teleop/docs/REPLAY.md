# 机器人录制拉取与回放

直接读取 WBC `capture_recorder` schema v6 的 session 目录，不需要先转 LeRobot。
支持 EGO H264 双目视频、机器人关节反馈、WBC 输出、身体参考、双手命令及 IMU。
传输通过 SSH 读取机器人上的文件；可视化离线读取本机文件，不加载 ROS、不发布机器人控制指令。

## 统一入口

在 `rp_teleop/` 使用 `./record`。不带子命令时打开菜单，可通过序号选择操作或本地录制：

```bash
cd /home/wsy/data/cwl/code/roboparty_teleop/rp_teleop
./record
```

菜单与下列命令使用同一套逻辑：

| 命令 | 行为 |
| --- | --- |
| `./record list` | 查看本地已有录制 |
| `./record list --remote` | 查看机器人录制，标出本地是否已有 |
| `./record pull` | 下载机器人最新一段已保存录制 |
| `./record pull <录制编号>` | 下载指定录制 |
| `./record pull --all` | 下载全部已保存录制 |
| `./record replay` | 回放本地最新一段已保存录制 |
| `./record replay <录制编号>` | 回放本地指定录制 |
| `./record pull --replay` | 下载最新一段，校验通过后直接回放 |

`pull` 只负责下载，`replay` 只负责本地回放，`--replay` 将两步串联。
省略录制编号时按 `session.json.start_time_ns` 选择最新一段 saved 录制，不按文件修改时间判断。
录制编号是完整目录名，例如 `20261103_110858_931f78f7`；菜单的序号只对当前展示的列表有效。
`list` 和 `replay` 不连接机器人。原始数据统一位于 `recordings/raw/`，
回放缓存自动使用 `recordings/replay/<录制编号>/`，默认打开本地 Rerun。
非交互环境中执行裸 `./record` 会输出帮助而不是等待输入；批处理应显式指定子命令。

日常最常用的两条命令：

```bash
# DJ06 左滑或键盘 S 停录，确认 saved 后下载并查看。
./record pull --replay

# 已经下载过，直接离线查看。
./record replay
```

## 从机器人拉取

正在录制、保存失败或元数据无法读取的目录不会被拉取。列表时长来自 session 开始/关闭时间，
回放报告时长来自第一条与最后一条 MCAP 消息，两者可能略有差异。
列表中的 `present` 仅表示本地目录存在，`partial` 表示待续传；列表本身不做哈希校验。
`--all` 遇到一段失败会继续其他录制，最后汇总失败项并返回非零退出码。

电脑需要 `/usr/bin/python3`、SSH 和 rsync，机器人需要 `python3` 和 rsync。
不需要 ROS、sudo 或提前激活 Python 环境。传输入口直接使用系统 Python 标准库，
不会为了下载数据安装可视化依赖。SSH 检查主机密钥，首次连接按正常 SSH 流程确认机器人身份。
支持密码登录；一次传输包含数次 SSH 操作，日常建议配置 SSH 密钥或 agent，避免反复输入密码。
自动化调用可加 `--batch-mode`：需要已配置主机信任和认证，否则直接报错。

默认配置在 `configs/recording_transfer.json`：

| 配置 | 默认值 |
| --- | --- |
| `host` | `robo@192.168.137.250`，也支持 SSH 配置别名 |
| `port` | `22` |
| `remote_root` | `/home/robo/rp1_deploy_wbc/recordings/raw` |
| `local_root` | `recordings`，配置中的相对路径以 rp_teleop 项目目录为准 |
| `connect_timeout` | SSH 建连超时 10 秒 |

路径以板端录制状态中的实际 `path` 为准；`remote_root` 填 session 的父目录且必须是绝对路径。
配置不保存密码。可用 `--config /absolute/path/config.json` 指定另一份配置，也可临时覆盖：

```bash
./record list --remote --host robo@192.168.137.250 --port 22 \
  --remote-root /home/robo/rp1_deploy_wbc/recordings/raw

./record pull --local-root /data/rp1/recordings --replay --mode web
```

命令行 `--local-root` 的相对路径以执行命令时的目录为准。配置选项可以放在子命令前或后。
通过 `--local-root` 临时指定其他存储位置后，后续 list/replay 也需使用同一个参数；
长期使用的路径可修改配置中的 `local_root`。`--all` 不能与录制编号或 `--replay` 同时使用。

### 传输与目录

```text
recordings/
  .incoming/<session>/     # 暂存与续传，尚未交付给回放
  raw/<session>/           # 校验完成的原始目录，保留 session.json 和 bag/
  replay/<session>/        # replay.rrd、report.json
  transfers/<session>.json # 最近一次传输结果、来源及完整文件哈希
```

传输前读取源端清单与 SHA256，通过 rsync 保留未完成数据；传输后重新读取源端哈希，
核对源录制没有变化，并逐文件比较本地清单、大小和 SHA256。全部通过后才将暂存目录
移动到 `raw/`。同一个本地 recordings 根目录一次只允许一个拉取进程。

网络中断或 Ctrl+C 后，重跑相同命令即可继续。正在接收的大文件可保留在暂存目录的
`.rsync-partial/`，成功传输后由 rsync 清理。既有完整录制仍会验证源端与本地哈希，
避免将损坏副本误当作完成；哈希验证需要读盘，但无需再次传输 MCAP。
若 `raw/<session>` 内容与源端不同，会报错并保留两端数据，先检查差异，或改用新的 `--local-root`。
暂存目录有额外文件也不会自动删除，清单不一致时应先检查后再重试。

不会删除机器人文件、修改源端元数据，也不会自动更改本地已有完整录制。
远端辅助代码通过 SSH 临时执行，不向机器人安装脚本。
传输 `complete` 只代表复制一致；录制质量仍要查看回放报告，不代表数据适合训练。

拉取并回放使用同一个 session 名生成 `raw/` 和 `replay/` 路径。
若回放失败，原始数据和传输结果保留，修复回放环境后可以直接运行：

```bash
./record replay 20261103_110858_931f78f7
```

## 回放选项

以下命令不需要机器人在线：

```bash
# 回放指定录制，缓存路径自动补齐。
./record replay 20261103_110858_931f78f7

# 仅生成或验证最新一段的缓存。
./record replay --save-only

# 使用网页查看器。
./record replay --mode web

# 查看命令参数。
./record --help
./record replay --help
```

首次运行自动安装锁定的 `replay` extra 到项目独立 `.venv-replay` / Python 3.10 环境，
解码完整录制并生成缓存，然后打开本地 Rerun 窗口。
使用 `--mode web` 时启动网页服务，打开终端打印的 `Viewer:` 完整地址。
网页端口默认 9090、数据端口 9876；被占用时自动选择后续空闲端口。
服务只监听本机 `127.0.0.1`，Ctrl+C 结束服务，缓存保留。
网页需要浏览器支持 WebGL2 或 WebGPU；若内嵌浏览器提示图形上下文不可用，使用外部浏览器或默认本地查看器。
再次执行同一命令会校验原文件、参数和缓存哈希，匹配则直接打开回放。

更改预览分辨率或断流阈值时，用 `--output` 指定新缓存目录，避免与旧参数的缓存冲突：

```bash
./record replay --preview-width 1920 --output recordings/replay/latest_fullres
```

不会改写 `session.json`、MCAP 或 metadata.yaml。不用先运行 `ros_humble` 或激活遥操环境。
回放脚本清除 Python/ROS 路径注入，独立管理离线依赖，不改变实时遥操 `.venv`。

### 旧脚本兼容

日常操作统一用 `./record`。`scripts/pull_recordings.sh` 与 `scripts/replay_recording.sh`
继续作为底层入口保留原有参数及默认值。已有原始录制位于其他目录时，可用旧入口显式传路径：

```bash
./scripts/replay_recording.sh /absolute/path/to/session --output /absolute/path/to/cache --mode local
```

旧回放脚本仍默认 web，省略 `--output` 时仍写入 `SESSION/replay`。
统一入口不自动移动或导入项目外已有的原始录制。

## 界面

- 上方双目视频、下方曲线与底部 `recording` 时间轴关联，可播放、暂停、拖动和缩放。
- `Left arm`、`Right arm`、`Left leg`、`Right leg`、`Waist` 按部位分组，每个关节单独比较三路位置，单位 rad。
- `reference`（绿色）是 `/tracking/current_reference` 的遥操目标；`wbc`（黄色）是 `/action`；`actual`（蓝色）是 `/joint_states`。
- `Hands` 显示左右手六路 counts，属于目标命令，不是实际手指反馈。
- `Root + IMU` 显示参考根位置/四元数、机器人 IMU、EGO 加速度与角速度。
- `Quality` 显示消息是否可用、接收间隔、设备序号缺口，以及接收时间与 header 时间差。
- `Session` 显示来源、任务、时长和检查告警。关节速度、effort 与额外时间差也写入回放，可在 Rerun 的 Blueprint 面板添加对应实体视图。

当前版不显示三维机器人、不做片段剪辑、不生成训练 action。

## 时间与数值

以 MCAP `log_time`（板端接收时间）建立相对时间轴，零点为第一条消息。
所有数值保留原始采样点，不统一降采样到视频帧率，也不取未来样本填充。
曲线之间的连线仅用于显示；手命令与可用性使用阶梯线。
H264 解码使用每包原始时间作为 PTS，并检查每个解码帧与包一一对应；不能对应时转换失败。

普通话题超过 100 ms、双手超过 250 ms 没有新样本后，质量状态变为 0、曲线插入空缺，
过期相机图像清除；数据恢复后继续显示。完全缺失的话题没有数值占位零，只有不可用状态。
阈值可用 `--stale-ms`、`--hand-stale-ms` 调整，只描述录制样本新鲜度，不代表硬件已停止。
IMU covariance 首元素为 -1 的对应字段显示为空缺，不将其当作有效姿态或速度。

`joint_1..28` 与 `action_1..28` 按当前 WBC 的 RP1 URDF 顺序解释；具名关节按名称重排。
身体参考布局固定为 root xyz + quaternion wxyz + 28 个 RP1 关节。
其他关节布局、未知话题或消息类型会明确报错，不静默丢弃。板端更改关节契约后需先更新映射。
`/action` 是平滑下发前的 WBC 目标，不等于最终电机命令。

此回放没有补偿设备时钟、通信延迟或做双目严格配对。接收时间一致不能证明物理同步；
保留设备时钟相对变化、header/接收时间差供排查，不自动推算校正。

## 缓存与检查

输出目录包含：

```text
replay.rrd   # 可独立打开的 Rerun 回放
report.json # 输入哈希、配置、每路统计、视频帧数、缺失与断流告警
```

预览图像默认等比例缩到最大宽度 960，JPEG 质量 80；所有视频帧都会解码。
预览有损压缩只影响 RRD，原始 H264/MCAP 保持不变。用 `--preview-width 1920` 可提高预览分辨率，
同时需要指定新的 `--output`，因为缓存参数改变时不会覆盖已有结果。
RRD 包含逐帧图像和原始频率曲线，可能大于源 H264 文件。

`report.json.status=complete` 表示回放缓存完整生成，不代表采集任务成功或数据适合训练。
报告核对 MCAP summary 与实际解码条数，逐路记录接收频率、最大间隔、序号缺口、无效数值和相机解码帧数。
`metadata.yaml` 缺失、为空、格式异常或总数/分文件条数不符时单独告警，
回放以实际 MCAP 内容及其 summary 校验为准，不修改原始清单。
源录制不是 saved、有写盘丢弃、缺失话题或断流时会提示告警。
失败时保留 `status=failed` 与错误；换新的输出目录重试，不把失败缓存当作完成结果。
旧版 CompressedImage + `/ego/imu` 录制不属于此入口支持范围。

## 验证命令

```bash
# 传输逻辑测试使用合成文件与本机 rsync，不连接机器人。
.venv-replay/bin/python -I -m pytest tests/test_transfer.py tests/test_record_cli.py -q

env -u PYTHONPATH -u PYTHONHOME -u VIRTUAL_ENV UV_PROJECT_ENVIRONMENT=.venv-replay \
  uv run --locked --extra replay python -I -m pytest tests/test_replay.py -q

.venv-replay/bin/rerun rrd verify recordings/replay/20261103_110858_931f78f7/replay.rrd
```
