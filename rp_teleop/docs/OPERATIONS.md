# 运行手册

本页负责设备准备、日常操作与排查。算法和调参见[重定向与参数](RETARGETING.md)，
进程与输出契约见[架构](ARCHITECTURE.md)，测试命令见[开发指南](DEVELOPMENT.md)。
以下命令均在项目目录 `rp_teleop/` 执行。

## 环境与启动

使用 Ubuntu 22.04、ROS 2 Humble 和项目 uv / Python 3.10 环境。
默认终端可能激活 Python 3.11，不能据此运行 ROS 二进制包。
启动脚本自动加载 `/opt/ros/humble/setup.bash`，使用项目环境安装相应 extra，
并通过 `--inexact` 保留单独安装的设备 SDK。手工运行 ROS 前执行 `ros_humble`；
ROS 命令不加 `python -I`，普通离线测试才使用隔离模式。

路径相对于声明它的 YAML 解析。配置、SDK 或代码修改后需重启进程。
同一设备只运行一个采集 session；重启前核对进程命令行和端口。

### PN-Link

网络地址在 [pnlink.yaml](../configs/teleop/pnlink.yaml) 的 pn 中配置。
当前本地 UDP 为 `10.42.0.101:8002`，设备为 `10.42.0.202:8080`；
按现场网络修改并确保没有其他 PN 客户端占用端口。

```bash
./scripts/run_pnlink.sh
```

默认预览 [http://127.0.0.1:8083](http://127.0.0.1:8083)。
SDK wrapper、x86/arm64 原生库及标定文件随项目携带。
PN 不依赖 GMR，启动脚本仅选择 pn、dexpilot extra。

无 PN 设备时，可用项目内 JSONL 样例检查运行链路。该配置仍启用 ROS，
以下命令加载 ROS 并将通信限制在本机测试 domain；它不是通用录制回放产品：

```bash
ros_humble
uv sync --locked --inexact --extra pn --extra dexpilot
ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=166 uv run --locked --no-sync python -m rp_teleop \
  --config configs/teleop/pn_demo.yaml
```

### PICO

完整现场流程（追踪器佩戴、头显校准、连接、两端启动与录制）见 [PICO 遥操与录制 SOP](PICO_SOP_ZH.md)。

先准备 PC Service、PICO 连接和匹配 Python 3.10 ABI 的 XRobot SDK。
安装脚本参数为 SDK 目录，需替换为本机实际路径：

```bash
uv sync --locked --extra gmr --extra dexpilot
uv run --locked --no-sync python -I scripts/install_xrobot.py /path/to/sdk/directory
```

两种模式任选其一：

```bash
./scripts/run_pico_controller.sh
# 或使用 26 点骨骼手：
./scripts/run_pico_skeleton.sh
```

默认预览 [http://127.0.0.1:8082](http://127.0.0.1:8082)。
controller 使用 trigger/grip 手势映射；skeleton 使用 DexPilot。
骨骼手失效不会回退到 controller 预设。两种模式都启动完整身体链路，需要 GMR。
默认采用 callback；callback API 不可用时启动报错，也可在输入配置中显式选择 polling。

### 启动选项

三个实时脚本使用相同选项，支持追加 `--host`、`--port`。
端口被占用时以终端实际地址为准。

| 选项 | 含义 |
| --- | --- |
| 不加选项 | E 发布许可关闭；DJ06、游戏手柄和机器人录制功能关闭 |
| `--publish` / `--no-publish` | 设置 E 的初始状态；运行中仍可按 E 切换 |
| `--dj06` / `--no-dj06` | 启用/关闭 DJ06，键盘始终保留 |
| `--gamepad` / `--no-gamepad` | 启用/关闭电脑端蓝牙游戏手柄，键盘始终保留 |
| `--recording` / `--no-recording` | 启用/关闭机器人录制控制，不自动开始录制 |

`ros.body/left/right.enabled: true` 会创建 publisher，E 决定是否实际发送目标。
`--publish` 启动时即可发送站姿，按 A 后接入有效跟随目标。
录制必须显式使用 `--recording`；即使 YAML 写为 enabled，也不能替代该选项。

```bash
./scripts/run_pnlink.sh --dj06
# 需要启动即发布并启用录制控制时：
./scripts/run_pnlink.sh --dj06 --publish --recording
```

## 控制与恢复

| 终端键 | 操作 |
| --- | --- |
| A | 接入当前有效的身体与双手候选 |
| X | 原地恢复站姿和张手，默认保持目标 XY/yaw |
| E | 切换外部目标发布许可 |
| B / S | 请求开始机器人录制 / 停止并保存，需启用录制功能 |
| H | 再次显示按键表、启用的设备映射和开关 |
| Esc | 退出；终端 Ctrl+C 也可停止 |
| N / F | PN 开始/停止动捕采集 |
| C | PN 身体标定，只在复原状态接受 |
| R | 恢复 PN 原始手姿态 |

A/X 不改变 E。关闭 E 后，采集、计算和画面仍更新。
某路失效后保持该路目标并停止跟随发布；输入恢复后人体和候选先恢复，需新的 A 才继续跟随。
无有效输入时按 A 不预约后续恢复；正常跟随中重复 A 不打断动作。

PICO 右 A 跟随、左 X 复原，右 B 开始录制、左 Y 停止并保存。
手柄不绑定发布切换或退出。启动时已经按住的键需要松开再按。
裸手追踪可使用终端按键，不要求同时持有手柄。

### DJ06

使用 `--dj06` 启用，映射由公共 [dj06.yaml](../configs/controls/dj06.yaml) 管理。
先在操作系统连接设备，确保当前用户可读取对应 `/dev/input/event*`。
按设备完整名称（区分大小写）匹配，默认 name 为 DJ-06，更换同名设备无需修改配置；使用时只连接一只 DJ-06。

| 操作 | 功能 |
| --- | --- |
| 实体 A，Linux 键码 114 | A 跟随 |
| 实体 B 短按，键码 116 | X 复原 |
| 下滑 | C，PN 准备后标定；PICO 提示不支持 |
| 左滑 / 右滑 | 停止机器人录制并保存 / 开始机器人录制 |
| 上滑、触摸单击 | 不绑定 |

`buttons` 配置实体键码，`mapping` 配置滑动；
穿戴方向不同可调整 `swipe_invert_x/y`。
启动和操作日志会打印实际映射、键码与方向。
找不到或读不到设备时键盘仍可用；蓝牙连接或重连后需重启遥操以重新识别。

### 蓝牙游戏手柄（Xbox）

电脑端游戏手柄使用 `--gamepad` 启用，与 DJ06 一样发送统一控制事件。
通过 Python `evdev` 库读取 Linux 输入，蓝牙配对和连接由操作系统负责。
公共映射位于 [gamepad.yaml](../configs/controls/gamepad.yaml)，按设备完整名称（区分大小写）选择设备，
不依赖会随重连变化的 `/dev/input/event*` 编号。
默认按名称 Xbox Wireless Controller 匹配，更换同名手柄无需修改配置，不再使用 address。
多只同名设备同时连接时提示只连接一只；按键检查和断线重连沿用现有逻辑。

| 实体键 | Linux 键码 | 功能 |
| --- | --- | --- |
| A | 304 | 跟随 |
| X | 307 | 复原站姿并张手 |
| B | 305 | 开始机器人录制，需 `--recording` |
| Y | 308 | 停止录制并保存，需 `--recording` |
| 方向键下 | `ABS_HAT0Y=1` / 545 | PN 标定，需先 X 复原；PICO 不支持 |

摇杆、方向键其余方向、Home、扳机和肩键默认不绑定。发布许可仍由键盘 E 或启动参数 `--publish` 控制。
方向键下的轴事件统一映射为 `BTN_DPAD_DOWN`（545），也支持直接上报该键码的手柄。

```bash
# 只检查按键，不启动动捕、ROS 或录制；Ctrl+C 退出
uv run --locked --inexact python scripts/check_gamepad.py
# 也可以指定检查时长：追加 --seconds 30

# PN 遥操：开启发布许可和录制控制，按 B 才开始录制
./scripts/run_pnlink.sh --gamepad --publish --recording
```

PICO 两个启动脚本也接受 `--gamepad`。程序按下时触发一次，长按不重复；
启动或重连时已按住的键需松开再按。当前用户需有输入设备的读取权限。
遥操运行时独占手柄，避免 Home 等按键同时触发桌面或其他程序；检查脚本非独占读取。
蓝牙断开后每秒重新查找设备，重连后自动恢复读取。
断连不会自动复原或停止录制，可用原终端 X 复原、S 停录并确认保存。
正常顺序为 X 复原、方向键下标定、B 开录、A 跟随、X 复原、Y 停录，等待 `saved`。

## PN 标定

PN 默认自动开始动捕采集，和机器人录制开关无关。
`pn.auto_start_capture: false` 可改为手动；F 停止后不会自动重新开始，用 N 恢复。

1. 穿戴好并确认采集启动，按 X 进入复原状态。
2. 按 C 或 DJ06 下滑。终端先倒计时，准备时间由 `pn.calibration_delay_s` 配置。
3. 摆好设备要求的标准姿态，等待动作名称、准备状态、设备倒计时和进度提示。
4. 进度到 100% 后继续等待 SDK 最终结果；确认成功后重新按 A。

未穿戴时不要发起标定。跟随状态下 C 会提示先 X。
标定命令持续等待设备确认，没有固定 120 秒超时；其他设备命令保留各自超时。
标定后的脚底高度和手势方向需现场检查，高度调整见[PN 身体参数](RETARGETING.md#pn-身体)。

## 机器人录制

两端启动命令、板端手柄初始化、DJ06 操作与逐段验收见[PN-Link 遥操与录制 SOP](PNLINK_SOP_ZH.md)。

公共配置为 [recording/rp1.yaml](../configs/recording/rp1.yaml)。
机器人先启动 capture_recorder；两端 ROS domain、网络及消息定义需匹配。
本机使用 ROS 2 Humble 和系统 Python 3.10，在仓库根目录构建与板端一致的接口：

```bash
bash scripts/build_capture_interfaces.sh
```

构建会验证三种消息、两种服务及其 ROS 类型支持。默认安装位于仓库的
`install/capture_interfaces/`，PNLink、PICO 和 App 启动器会自动加载。
自定义安装位置时，显式指定完整的本机 `setup.bash`：

```bash
CAPTURE_SETUP=/absolute/path/to/setup.bash ./rp_teleop/scripts/run_pnlink.sh --dj06 --recording
```

接口需按采集电脑本机的 ROS 发行版、Python ABI 与架构构建，不能直接复用板端 ARM64 安装目录。

配置中的 task 指定任务名，start_service、stop_service、status_topic 指定服务及状态话题，
默认是 /recording/start、/recording/stop、/recording/status。
接口缺失或服务未连接时显示原因，采集和预览继续运行。

正常流程：B/右滑请求开始，等 recording；A 跟随；X 复原；S/左滑停止，等 saved 或 incomplete。
PICO 对应右 B、右 A、左 X、左 Y。
终端显示请求和保存结果；页面的机器人录制状态区显示状态、时长、保存路径、异常和缺失话题。
文件保存在机器人返回的路径；确认 saved 后用拉取脚本复制到本机。

重复开始/停止不会重复创建录制；开始未确认时请求停止，会等确认后使用同一 request ID。
超时表示结果未知，不自动换 ID 重开；可对同一请求重试停止。
停止服务回复成功后仍需等待最终状态，不能据此认为保存完成。
客户端只停止自己发起的录制，其他客户端的录制只展示状态。

Esc/Ctrl+C 退出遥操不会自动停止机器人录制；退出前先请求停止并确认保存结果。

在 `rp_teleop/` 执行 `./record` 打开交互菜单，所有录制管理操作均在菜单内完成。
支持按序号选择录制、批量下载、续传与 SHA256 校验；下载保留机器人源文件。
菜单先选机器人或本机入口，展示列表后先选功能，再选录制。机器人入口支持下载、下载并回放、删除；本机入口支持回放、删除整段数据、仅清理回放缓存。
下载、删除和清理支持多选序号、范围及 `all`。删除前展示路径和空间，提示 `确认删除？[y/N]`，输入 `y` 确认，直接回车取消。
两端分别删除，正在录制或保存中的原始数据禁止删除。本机整段删除包含默认缓存、下载暂存和传输记录；仅清缓存保留原始数据。完整范围与限制见[录制管理说明](REPLAY.md#删除与清理)。
无需先转训练数据；配置和双目视频、曲线、质量检查见[机器人录制拉取与回放](REPLAY.md)。

## 实时可视化

默认显示蓝色人体骨架与透明度 0.45 的唯一机器人（包含双手）。人体是进入重定向的
预处理输入，不是设备原始坐标；机器人是最终目标，E 关闭时仍会更新，不代表机器人已收到指令。
页面是只读观察端，A/X/E 和 PN 标定仍在运行终端操作。

- `对照布局 / 布局`：`叠加对照` 保留机器人世界坐标，仅平移人体骨盆到机器人根部。
  默认 `XY` 对齐，保留高度差；`XYZ` 同时对齐高度，不改变旋转或比例。
- `前后对照`（默认）：人体和机器人分别消除根部 XY，人体沿前向 X 轴增加 `间距 (m)`，
  在机器人前方排列，Y 方向保持对齐，不做左右分列。
  保留各自高度与朝向，原点标为 `展示原点`。
- `世界位置`：保留所有输入层与目标的运行时坐标。与叠加对照一样，`世界原点` 固定在世界零点。
- `图层`：统一控制人体骨骼、手指及机器人身体和双手；缩放目标、机器人 FK、根部标记和地面投影默认关闭。
- `人体手指`：默认显示 PN 人体双手，每手 25 点、24 条细线，只突出五个指尖。
  手腕与人体共用位置和朝向，随对照布局一起变换；手部相机也包含人体手骨架。
  显示骨架保留采集骨长，指尖可能由末节估算；与求解六点的区别见[骨骼手输入](RETARGETING.md#骨骼手输入)。
  人体双手无需 A/E 即可显示，任一侧无效、过期或换代时单独隐藏，恢复后自动出现；身体过期时一并隐藏。
  开关配置为 `visualization.layers.human_hands`；目前完整手骨架来自 PN，PICO 的六点输入不会补造 25 点。
  缩放目标沿用人体的显示对齐规则，机器人 FK 在叠加对照/世界位置中保留自身世界坐标。
- `模型与视角`：透明度、全身、正面、侧面、俯视、双手及单手近景；`重新取景` 恢复完整视图。
  连接页面、首次出现人体、切换布局或对齐方式时自动取景，连续运动不会覆盖手动相机。
- `坐标` 默认只显示原点轴，可开启机器人根部、手腕轴和地面投影，
  数值始终显示真实目标世界 XYZ/Yaw，不受比较视图影响。
- `高度诊断` 显示人体骨盆、人体最低骨骼点和机器人目标根部 Z；使用布局变换前的运行时坐标。
- 顶部显示运行模式、发布许可、三个通道和录制状态；`实时链路` 默认展开。
  显示三路输入 Hz、输入距今 ms、发布 Hz、本机发布延迟及输出状态，面板以 5 Hz 刷新。
  频率按一秒窗口的源帧序号增量和成功发布次数计算，换代或失效后重新统计；`--` 表示尚无有效测量。
  本机发布延迟为最近一次成功发布对应的输入接收时间到调用 publish 的时间，不包含设备无线传输、
  浏览器渲染或机器人接收执行。过渡、站姿和停发不显示延迟；主控快照超过一秒未更新时标为过期。
  发布许可及成功调用 publish 均不表示机器人已经收到指令。原始错误继续保留在终端或日志中。

启动 YAML 的 `visualization` 可配置 `display_mode: overlay|centered|world`、
`overlay_alignment: xy|xyz`、`robot_opacity: 0.45`、`comparison_spacing_m: 1.3`。
其中 `centered` 对应默认的前后对照，配置键不变。页面调整只影响观察视图，不写回 YAML，
也不改变求解、目标或 ROS 输出。当前不提供离线回放与轨迹。

## 日志与排查

启动时打印开关和完整按键表，H 可重显。重定向日志不带 ANSI 颜色，
`NO_COLOR=1` 也可关闭颜色。

| 现象 | 检查位置 |
| --- | --- |
| PICO 按键无响应 | control-received 表示已入队；没有该日志时检查 SDK、初始按住状态和 getter |
| 已收到按键但不跟随 | control 日志中的处理结果与通道阻断原因；state 的 requires-A 表示需重新 A |
| 人体恢复但机器人目标不动 | 检查候选是否有效及恢复锁存；新鲜度与输出规则见架构 |
| 静止 PICO 手柄被判过期 | 检查 SDK 是否提供该侧独立时间戳，见下文 |
| PN 无数据 | 地址、端口占用、SDK 错误、采集开关及设备连接 |
| 录制无响应 | 显式启动选项、接口环境、服务连接和最终状态 |
| ROS 导入失败 | 使用启动脚本或先 ros_humble，确认项目 Python 3.10，ROS 入口不加 -I |

`logging.control_debug: true` 增加按键边沿日志。PICO 优先使用独立 getter，
缺少某个 getter 时从 callback 提取该键，一个键只采用一个边沿来源。
异常身体帧不会吞掉同快照按键；两次读取之间完成的短按是否可见取决于 SDK。

旧版 XRobot callback 是全缓存快照，共享时间戳可能被头显更新，不能替单手续期。
适配优先使用每侧 timestamp_ns 或独立 controller timestamp getter；
缺失时根据该侧 pose、trigger/grip、按键变化判新，并提示 legacy SDK: payload evidence only。
完全静止时可能被保守判过期。此分支服务于实际 SDK 的元数据限制；
可靠在线状态仍需 SDK 元数据或现场验证。源时钟倒退、断流恢复会增加代次；
SDK 未暴露的标定事件需通过重启处理。

### 性能日志

实时配置启用 `logging.performance: true` 时，每个进程每秒将汇总写入
`logs/performance/{source,body,left,right,runtime}.log`，不增加终端输出。
`logging.performance_dir` 相对于启动 YAML 解析；设 `performance: false` 可关闭。
每个文件最多 5 MiB，保留两份轮转备份，日志目录不进入 Git。
runtime 的 `publish` 流记录每轮三路消息校验、构造及 ROS 调用耗时，不代表机器人接收延迟。

- source 的 `sdk_snapshot` 是 SDK 回调/轮询快照频率；body/left/right 是接纳的有效更新频率。
  手柄缺少独立时间戳时按内容变化判新，保持静止可能显示低频，不能直接判为网络丢包。
- body/left/right 的 `prepare.mean_ms/max_ms` 是输入转换和预览准备耗时，
  `solve.mean_ms/max_ms` 是求解及结果映射/FK 耗时，
  `result.mean_ms/max_ms` 是本机收到输入到结果完成的时间，包含等待。
- `hz` 为本统计窗口频率，`max_gap_ms` 为窗口内新更新与上次更新的最大间隔，
  `age_ms` 为最后更新距当前的时间；无新帧时主要观察 age。
- runtime 的 `tick` 是主循环频率，不是浏览器实际帧率。日志不能直接测量设备到电脑的网络延迟。

重启遥操后生效，排查时可运行 `tail -f logs/performance/*.log`。

调度原理见[进程与数据流](ARCHITECTURE.md#进程与数据流)，历史测量见[档案](archive/README.md)。
