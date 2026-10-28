# rp_teleop

RoboParty 全身与灵巧手遥操项目。支持 28 自由度 RP1 身体与
rphand 双手的目标可视化。当前已实现 PICO 与 PN-Link 采集、PN 身体标定适配、GMR、
controller 手势映射、PICO/PN 骨骼手的 DexPilot 重定向、A/X/E/Esc 运行策略与可选
ROS 输出、RP1 远端录制控制；真实穿戴动作、手势方向和机器人联调仍需现场验收。

本目录是完整项目边界，可以整体搬出旧仓库独立开发，不需要旧项目的 Python 包、
虚拟环境或资源目录。Python 包名为 `rp_teleop`，安装分发名为 `rp-teleop`。

## 开始使用

开发环境使用 Python 3.10（当前验证版本 3.10.16），由 `.python-version` 指定。
在本目录执行：

```bash
uv sync --locked
uv run --locked python scripts/preview.py --port 8081
```

浏览器打开 http://127.0.0.1:8081。提供双手预设、逐关节调节、循环动画和视角切换。
Ctrl+C 停止服务；其他机器访问时传入 `--host 0.0.0.0`，使用开发机 IP 和实际端口。

只读预览与测试：

```bash
uv run --locked rp-teleop --config configs/teleop/preview.yaml
uv run --locked python -I -m pytest -q
```

同一入口也可以通过 `python -m rp_teleop --config ...` 调用。安装后可从任意目录
执行 `rp-teleop --config /绝对路径/configs/teleop/preview.yaml`；脚本的默认配置
相对于脚本本身定位，不依赖当前工作目录。
测试使用 Python `-I` 隔离模式，避免当前终端的 `PYTHONPATH` 或用户 site-packages
注入 ROS 等额外插件；测试导入的是独立环境中安装的本项目。

## 目录

PICO 实时启动：

```bash
uv sync --locked --extra gmr
# XRobot 原生绑定需单独安装到当前环境，见 docs/STAGE2.md。
uv run --locked --extra gmr python -I -m rp_teleop --config configs/teleop/pico.yaml
```

`pico.yaml` 使用 trigger/grip controller 模式。使用 PICO 26 点手部骨骼时，安装
DexPilot 依赖并选择 `pico_skeleton.yaml`：

```bash
uv sync --locked --extra gmr --extra dexpilot
uv run --locked --extra gmr --extra dexpilot python -I -m rp_teleop \
  --config configs/teleop/pico_skeleton.yaml
```

两种模式共用左右手独立计算进程和六路 counts 输出契约；skeleton 输入无效或过期时，
该侧停止跟随并等待新的 `A`，不会回退到 controller 预设。

也可以直接使用启动脚本（在本目录执行，两种模式任选其一）：

```bash
./scripts/run_pico_controller.sh
./scripts/run_pico_skeleton.sh
```

脚本自动定位本项目的 uv 环境、安装所需 extra，并保留单独安装的 XRobot SDK；
SDK 与 PC Service 需按 PICO 运行文档预先准备。支持追加 `--host`、`--port` 参数。
所有实时配置默认 `ros.enabled: true`；启动默认不发布机器人目标、不读取 DJ06、不启用机器人录制功能。
需要时显式添加 `--publish`、`--dj06`、`--recording`，三个启动脚本使用相同选项：

```bash
./scripts/run_pico_controller.sh --publish
./scripts/run_pico_skeleton.sh --dj06 --publish
./scripts/run_pnlink.sh --dj06
./scripts/run_pnlink.sh --dj06 --publish --recording
```

`--publish` 将 E 发布开关初始设为开启，启动时会发送站姿；输入有效后按 A 开始跟随，X 恢复站姿。
不加此选项或使用 `--no-publish` 时，E 初始关闭，运行中仍可按 E 开启；录制功能通过 `--recording` 独立开启。
`--dj06` 读取公共 `configs/controls/dj06.yaml`，PICO 和 PN 使用相同映射；`--no-dj06` 关闭遥控器。
`--recording` 只启用机器人录制控制，仍需按键开始录制；未开启时录制按键无效，终端会提示所需参数。
PN 动捕服仍默认自动开始采集，N/F 与机器人录制开关无关。
启动时用颜色打印当前开关、全部键盘快捷键及启用的 PICO/DJ06 映射，H 可再次显示。
重定向日志时不含 ANSI 颜色；`NO_COLOR=1` 也可关闭颜色。
启动脚本自动加载 `/opt/ros/humble/setup.bash`，使用项目的 Python 3.10 环境，
保留 ROS 的 `PYTHONPATH`；ROS 启动不可使用会忽略该路径的 `python -I`。

PICO 采集适配器、PN 手部 worker 各自生成手腕与五指尖六点，复用 DexPilot 与硬件映射。
坐标约定、可调参数和验收步骤见 [手部接口](docs/HANDS.md)。

默认预览地址为 http://127.0.0.1:8082。终端 A 跟随、X 复原、B 开始机器人录制、S 停止并保存，
E 切换发布许可，A/X 不改变 E 状态，Esc 退出。PICO 右 A 跟随、左 X 复原，
右 B 开始录制、左 Y 停止并保存；手柄不再绑定发布切换或退出。
跟踪恢复后人体骨架先恢复，内部候选继续计算，唯一机器人对应目标保持，重新按 A 后才平滑继续；
显式关闭 E 后，后续 A 不会重新打开 E。X 默认原地恢复站姿并保持 XY/yaw；进入 A 时对齐当前目标，
之后跟随相对移动和转身。正常跟随中再次 A 不打断动作。
画面仅一个机器人、人体骨架和同 qpos 的 robot FK 点，默认不加 `--publish` 即可调试最终重定向目标。
PICO 默认启动预处理后固定地面，重连会重新估计；PN 使用独立的标定目标构造。
当前采用主进程、输入、身体、左手、右手共五个应用进程，终端默认打印按键接收、
处理结果及通道状态变化。启动时已按住的键需松开再按；`logging.control_debug: true`
可打印详细按键变化。A/X 软件修正已完成，仍需真实 PICO 按键确认效果。

运行参数在 `configs/teleop/pico.yaml`，身体/GMR/双手参数由该文件引用；
`configs/hands/controller.yaml` 支持公共参数与 `left` / `right` 独立覆盖。
配置修改后需重启。安装与按键排查详见 [PICO 运行说明](docs/STAGE2.md)。

## PN-Link 身体与骨骼手

PN-Link 的身体、左右局部手骨骼由同一个新项目采集 owner 分流。启动前确认只有一个
PN 客户端占用 UDP `10.42.0.101:8002`，并确认设备为 `10.42.0.202:8080`：

```bash
uv sync --locked --extra pn --extra dexpilot
./scripts/run_pnlink.sh --dj06
```

PN 默认只用键盘，显式 `--dj06` 才启用 DJ06；两种模式都保留终端按键。
先连接蓝牙地址 `68:89:75:D6:69:CA`，并确保当前用户可读取 `/dev/input/event*`。
未找到或无法读取 DJ06 时会打印原因，键盘仍可用；连接或重连后需重启程序以重新识别。

DJ06 公共映射如下（PICO 与 PN 使用同一份配置）：

| 操作 | 功能 |
| --- | --- |
| 实体键 A：旧 demo 的音量减键，代码 114 | A，身体和双手跟随 |
| 实体键 B：旧 demo 的电源键短按，代码 116 | X，身体回站姿、双手复原 |
| 上滑、触摸单击 | 不绑定 |
| 下滑 | C，PN 准备 10 秒后自动标定；PICO 提示不支持 |
| 左滑 | 停止机器人录制并保存 |
| 右滑 | 开始机器人录制 |

标定只在复原状态接受；跟随时下滑会提示先按实体键 B 或键盘 X。键盘 C 使用同一限制。
N/F 开始/停止 PN 采集、R 恢复手姿和 Esc 退出保留在键盘。
公共文件中的 `buttons` 按 Linux 键码配置实体键，`mapping` 配置滑动；
`swipe_invert_x: true` 对齐旧 DJ06 demo 的左右方向，穿戴方向不同可调整两个轴的反转配置。
启动会打印映射，操作时打印实际键码/方向和命令，便于首次穿戴核对。

`configs/teleop/pnlink.yaml` 默认 `ros.enabled: true`，按 E 开启动作发布，或用 `--publish` 在启动时开启。
SDK 打开后默认自动发送开始采集命令，带或不带 DJ06 均生效，
无需先按 N 或上滑；`pn.auto_start_capture: false` 可改回手动采集。
按 `F` 停止后不会自动重启采集，可按 `N` 恢复；`R` 恢复 PN 原始手姿态。
穿戴好并等采集启动后按 `C` 或下滑，终端先倒计时 10 秒，供用户摆好标准姿态，
随后自动发送 PN 身体标定命令。准备时间由 `pn.calibration_delay_s` 配置；
标定命令发送后，完成时间由 PN 设备决定。
终端按旧 demo 的方式显示每个标定动作的名称、准备状态、设备倒计时和进度百分比，状态变化时打印。
进度到 100% 后仍需等待 SDK 的最终结果；最后显示标定完成或失败原因。
标定 C 不设 120 秒超时，持续等待设备确认；其他设备命令保留原有超时。
标定完成后重新按 `A` 跟随。`A/X/E/Esc` 由公共运行策略处理。身体入口为
`configs/processors/pn.yaml`，使用 `configs/processors/pn/pn_axis_to_rp1_28dof_current.json`
的机器人根参考、分段标定、躯干补偿和单步约束 IK，默认最多 50 Hz。
PN 直接使用 MuJoCo/mink，不依赖 GMR，也不经过 PICO 的最低点 bootstrap 或额外身高缩放；
求解后 live 根高度偏移为旧 demo 的 -0.04 m。
双手沿用 hand_demo 的原生轴 FK、basis 和六路 counts，独立配置
`configs/hands/pn_hand_dexpilot.yaml` 的滤波系数为 0.35。
参数作用、旧 demo 数值对照和高度限制见 [PN 迁移说明](docs/PN_MIGRATION.md)。

无设备时可用同一条链路做离线检查：

```bash
uv run --locked --extra pn --extra dexpilot python -I -m rp_teleop \
  --config configs/teleop/pn_demo.yaml
```

PN SDK Python wrapper、x86/arm64 原生库和 PN 标定副本均在本项目目录内；整体搬出时不依赖
旧 `roboparty_pnlink`、`unified_teleop` 或 `nyt/hand_demo`。真实设备的服装尺寸、手指方向、
传感器灯状态和穿戴后的 `C` 标定效果仍需用户验收。

## 机器人录制

实时配置共用 `configs/recording/rp1.yaml`。机器人录制功能默认关闭，独立于动作发布。
必须显式添加 `--recording` 才创建录制客户端并启用相关按键；`--no-recording` 关闭该功能。
启动参数覆盖配置中的 `enabled`；即使 YAML 改成 `true`，省略 `--recording` 仍不启用。
开启功能后也不会自动开始录制，需要按 B、PICO 右 B 或 DJ06 右滑。
`task` 配置任务名称，`start_service` / `stop_service` / `status_topic` 默认对应
`/recording/start`、`/recording/stop`、`/recording/status`；可配置请求和状态超时。
机器人侧需先启动 `capture_recorder`，两端 ROS domain、网络与消息定义需一致。

本机需要与 Python 3.10 / ROS Humble 兼容的 `capture_recorder` 消息及服务类型。
启动脚本会加载 `CAPTURE_SETUP` 指向的接口环境；本工作区也会自动发现相邻
`roboparty_capture/install/teleop_interfaces/setup.bash`。独立部署时可显式指定：

```bash
CAPTURE_SETUP=/path/to/local/interfaces/setup.bash ./scripts/run_pnlink.sh --dj06 --recording
```

接口未安装或机器人服务未连接时，终端和可视化显示原因，人体采集和预览继续运行。
正常流程为：B/右滑请求录制，等 `recording`；A 跟随；X 复原；S/左滑停止，等 `saved` 或 `incomplete`。
PICO 对应右 B、右 A、左 X、左 Y。终端显示请求和保存结果，可视化顶部显示录制状态，
Diagnostics 显示 session、机器人保存路径和缺失话题。数据保存在机器人返回的路径，不自动复制到本机。

重复开始/停止不会重复创建录制；启动未完成时的停止会等待启动确认后按同一 request ID 停止。
请求超时表示结果未知，不生成新 ID 重开录制；可对同一请求重试停止。
停止服务回复成功后仍需等待最终状态，不能直接宣称保存成功。
只停止本次客户端发起的录制；其他客户端的录制仅显示状态。
Esc/Ctrl+C 退出遥操不会自动停止机器人录制；先按 S/左滑/Y 并确认保存完成再退出。

本机隔离 ROS 联调（只使用测试服务，不连接机器人）：

```bash
ros_humble
source /path/to/local/interfaces/setup.bash
ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=166 RP_TELEOP_TEST_ROS=1 \
  PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 uv run --locked --no-sync python -m pytest -q tests/test_recording_ros.py
```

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
  每手由腕部 1 点、掌骨 4 点、指节 15 点和指尖 5 点组成，不额外绘制掌心点。
  SDK 未提供末端点时，指尖沿末节骨方向按 `pn.hands.tip_lengths` 估算，不是额外传感器。
  预览保持采集骨长，不应用面向机器人求解的手部 `basis` / `scale`；
  求解六点在 PN 原生轴 FK 后使用 `basis`，显示骨架单独转换到身体坐标。
  人体双手无需 A/E 即可显示，任一侧无效、过期或换代时单独隐藏，恢复后自动出现；身体过期时一并隐藏。
  开关配置为 `visualization.layers.human_hands`；目前完整手骨架来自 PN，PICO 的六点输入不会补造 25 点。
  缩放目标沿用人体的显示对齐规则，机器人 FK 在叠加对照/世界位置中保留自身世界坐标。
- `模型与视角`：透明度、全身、正面、侧面、俯视、双手及单手近景；`重新取景` 恢复完整视图。
  连接页面、首次出现人体、切换布局或对齐方式时自动取景，连续运动不会覆盖手动相机。
- `坐标` 默认只显示原点轴，可开启机器人根部、手腕轴和地面投影，
  数值始终显示真实目标世界 XYZ/Yaw，不受比较视图影响。
- `高度诊断` 显示人体骨盆、人体最低骨骼点和机器人目标根部 Z；使用布局变换前的运行时坐标。
- 顶部显示运行模式、发布许可、三个通道和录制状态；默认展开的 `实时链路` 替代原始诊断面板。
  显示三路输入 Hz、输入距今 ms、发布 Hz、本机发布延迟及输出状态，面板以 5 Hz 刷新。
  频率按一秒窗口的源帧序号增量和成功发布次数计算，换代或失效后重新统计；`--` 表示尚无有效测量。
  本机发布延迟为最近一次成功发布对应的输入接收时间到调用 publish 的时间，不包含设备无线传输、
  浏览器渲染或机器人接收执行。过渡、站姿和停发不显示延迟；主控快照超过一秒未更新时标为过期。
  发布许可及成功调用 publish 均不表示机器人已经收到指令。原始错误继续保留在终端或日志中。

启动 YAML 的 `visualization` 可配置 `display_mode: overlay|centered|world`、
`overlay_alignment: xy|xyz`、`robot_opacity: 0.45`、`comparison_spacing_m: 1.3`。
其中 `centered` 对应默认的前后对照，配置键不变。页面调整只影响观察视图，不写回 YAML，
也不改变求解、目标或 ROS 输出。本轮不包含离线回放与轨迹。

```text
rp_teleop/
├── pyproject.toml / uv.lock     独立依赖与安装入口
├── src/rp_teleop/               Python 运行时与可视化
├── configs/                    启动、机器人和手部配置
├── assets/                     自带身体与双手模型、来源记录
├── scripts/                    开发用姿态检查
├── tests/                      精简测试
└── docs/                       需求、架构与开发说明
```

外围配置和模型通过配置引用；独立部署请携带整个项目目录，或另行提供 configs/assets。
PN SDK wrapper 与原生库位于 Python 包内，源码包和 wheel 都包含其架构对应的 `.so`。
标定 JSON 只存于 `configs/processors/pn/`，随完整项目目录或源码包部署，无重复包内副本。
DexPilot 核心已带来源和许可证文件放在 `src/rp_teleop/processors/hands/`，运行时不导入旧
`dexhand` 项目；`dexpilot` extra 只安装 pin/nlopt/scipy 等求解器依赖。

开发期间由外层仓库统一管理 Git；本目录有自己的 `.gitignore`，不创建嵌套 `.git/`。
整体搬走后可直接初始化独立仓库。

## 文档与边界

### 性能排查日志

source 直接分发原始帧并通知身体 worker，不等待主循环投喂；PN 身体先于双手分发。
身体和双手 worker 各自完成预处理，先更新人体预览邮箱，再求解。
通知合并为一个待处理信号，慢求解器只读取最新帧，不积压历史。
PN 真机配置 `pnlink.yaml` 默认以 100 Hz 轮询 SDK；身体处理和 ROS 输出仍为 50 Hz。
PICO 身体按新帧唤醒；PN 按 `pn.yaml` 的 `solve_hz` 限制两轮预处理与求解的启动间隔，
默认 20 ms，扣除预处理和求解耗时后等待，之后才取最新帧。没有固定求解后再等 20 ms。
`worker_poll_ms` 仅用于双手 worker 的空闲轮询。
主循环以 `runtime.tick_hz` 执行 A/X/E、目标过渡和许可检查，并在同周期立即发布 ROS。
启用 ROS 时 `runtime.tick_hz` 必须等于 `ros.rate_hz`，默认均为 50；ROS 没有独立定时线程。
预览和诊断在发布后整理，渲染异步执行；周期计入所有工作耗时，超时跳过时隙而不突发补发。
PICO 高度 bootstrap 按身体 worker 消费的新有效帧累计，不受主循环采样频率限制；
慢求解时中间帧被覆盖，bootstrap 实际时间可能变长。PN 不做 bootstrap。
人体预览可领先于本帧求解结果，但身体 worker 阻塞时身体预览也会降频。

`pico.yaml` 默认启用 `logging.performance: true`，每个进程每秒将汇总写入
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

- [当前状态与交接](docs/HANDOFF.md)
- [PN 迁移与算法参数](docs/PN_MIGRATION.md)
- [PN 预处理迁移、接收时序及旧 demo 对照](docs/PN_WORKER_TIMING_20261027.md)
- [PICO 运行与限制](docs/STAGE2.md)
- [开发与姿态检查](docs/DEVELOPMENT.md)
- [当前架构](docs/ARCHITECTURE.md)
- [整体需求](docs/REQUIREMENTS.md)
- [实时前端优化方案（第一轮已实现）](docs/FRONTEND_PLAN.md)

`preview.yaml` 不连接设备、不发布机器人指令；`pico.yaml` 连接设备，ROS 已配置开启。
腕部安装变换已按照片对齐，尚未完成实机尺寸标定；
手部 counts 映射和模型限位也不代表经过标定的硬件控制范围。
