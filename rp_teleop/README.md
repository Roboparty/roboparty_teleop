# rp_teleop

RoboParty 全身与灵巧手遥操项目。支持 28 自由度 RP1 身体与
rphand 双手的目标可视化。当前已实现 PICO 与 PN-Link 采集、PN 身体标定适配、GMR、
controller 手势映射、PICO/PN 骨骼手的 DexPilot 重定向、A/X/E/Esc 运行策略与可选
ROS 输出；真实穿戴动作、手势方向和机器人联调仍需现场验收。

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

第二阶段启动：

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
SDK 与 PC Service 仍需按第二阶段文档预先准备。支持追加 `--host`、`--port` 参数。
手柄模式不启用 DJ06，直接使用 PICO 手柄按键控制。
骨骼模式启用 DJ06，默认地址为 `68:89:75:D6:69:CA`；启动前需连接蓝牙，
并确保当前用户可读取对应 `/dev/input/event*` 设备。更换 DJ06 时修改所用 YAML
中的 `dj06.address`。方向映射为上滑 A 跟随、下滑 X 复原、右滑 STOP、左滑 E
切换发布许可；两种模式的 `ros.enabled` 均已开启。
启动脚本自动加载 `/opt/ros/humble/setup.bash`，使用项目的 Python 3.10 环境，
保留 ROS 的 `PYTHONPATH`；ROS 启动不可使用会忽略该路径的 `python -I`。

采集层统一输出手腕与五指尖六点，DexPilot 与硬件映射不依赖 PICO；后续 Noitom
可复用同一接口。坐标约定、可调参数和 PICO 验收步骤见 [手部接口](docs/HANDS.md)。

默认预览地址为 http://127.0.0.1:8082，ROS 输出已配置开启，发送仍需 E 发布许可。
终端 A 跟随、X 复原、E 发布许可、Esc 退出；PICO 右 A/左 X 映射同名操作。
跟踪恢复后人体骨架先恢复，内部候选继续计算，唯一机器人对应目标保持，重新按 A 后才平滑继续；
外部发布还需要 E 开启。X 默认原地恢复站姿并保持 XY/yaw；进入 A 时对齐当前目标，
之后跟随相对移动和转身。正常跟随中再次 A 不打断动作。
画面仅一个机器人、人体骨架和同 qpos 的 robot FK 点，A + E 关闭即可观察最终重定向目标。
`Live layers` 默认人体和 FK 点开启、缩放点关闭；`Coordinates` 可切换 centered/world。
centered 各自消除 XY 位移并排展示，保留高度与转身；`Spacing (m)` 只影响显示间距，
不改变目标或 ROS。默认启动校准后固定地面，保留跳起高度；重连会重新校准。
当前采用主进程、PICO、GMR、左手、右手共五个应用进程，终端默认打印按键接收、
处理结果及通道状态变化。启动时已按住的键需松开再按；`logging.control_debug: true`
可打印详细按键变化。A/X 软件修正已完成，仍需真实 PICO 按键确认效果。

运行参数在 `configs/teleop/pico.yaml`，身体/GMR/双手参数由该文件引用；
`configs/hands/controller.yaml` 支持公共参数与 `left` / `right` 独立覆盖。
配置修改后需重启。安装与按键排查详见 [第二阶段文档](docs/STAGE2.md)。

## PN-Link 身体与骨骼手

PN-Link 的身体、左右局部手骨骼由同一个新项目采集 owner 分流。启动前确认只有一个
PN 客户端占用 UDP `10.42.0.101:8002`，并确认设备为 `10.42.0.202:8080`：

```bash
uv sync --locked --extra gmr --extra dexpilot
./scripts/run_pnlink.sh
```

`configs/teleop/pnlink.yaml` 默认 `ros.enabled: false`，只显示人体、最终身体目标和
双手目标，不会自动向机器人发布。启动后在终端按 `N` 开始采集，按 `F` 停止采集，
`R` 恢复 PN 原始手姿态；`C` 是 PN 身体标定命令，只能在穿戴并准备好标准姿态后由用户
明确执行。`A/X/E/Esc` 仍由公共运行策略处理。身体使用
`configs/processors/pn/pn_axis_to_rp1_28dof_current.json` 的 PN 21 节点标定、比例、
绑定旋转和 RP1 目标映射；双手通过局部 FK/指尖提取生成腕部局部六点，再复用 DexPilot
和六路 counts 映射。

无设备时可用同一条链路做离线检查：

```bash
uv run --locked --extra gmr --extra dexpilot python -I -m rp_teleop \
  --config configs/teleop/pn_demo.yaml
```

PN SDK Python wrapper、x86/arm64 原生库和 PN 标定副本均在本项目目录内；整体搬出时不依赖
旧 `roboparty_pnlink`、`unified_teleop` 或 `nyt/hand_demo`。真实设备的服装尺寸、手指方向、
传感器灯状态和穿戴后的 `C` 标定效果仍需用户验收。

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
PN SDK wrapper 与原生库位于 Python 包内，源码包和 wheel 都包含其架构对应的 `.so` 与
标定 JSON，搬出项目后不需要父仓库资源。
DexPilot 核心已带来源和许可证文件放在 `src/rp_teleop/processors/hands/`，运行时不导入旧
`dexhand` 项目；`dexpilot` extra 只安装 pin/nlopt/scipy 等求解器依赖。

开发期间由外层仓库统一管理 Git；本目录有自己的 `.gitignore`，不创建嵌套 `.git/`。
整体搬走后可直接初始化独立仓库。

## 文档与边界

### 性能排查日志

身体预处理随采集到的新帧执行，直接更新 GMR 最新输入邮箱并通知求解进程，
不再等待主循环投喂。通知合并为一个待处理信号，慢求解器只读取最新帧，不积压历史。
GMR 没有固定 20 ms 求解后等待；`worker_poll_ms` 仅用于双手 worker 的空闲轮询。
主循环仍以 `runtime.tick_hz` 执行 A/X/E、目标过渡和发布许可检查；结果采用仍受此节拍影响。
ROS 按 `ros.rate_hz` 的固定截止时间调度，扣除发布耗时，超时跳过错过的时隙而不突发补发。
高度 bootstrap 的帧数现在按采集侧新有效帧累计，不再受主循环采样频率限制。

`pico.yaml` 默认启用 `logging.performance: true`，每个进程每秒将汇总写入
`logs/performance/{source,body,left,right,runtime}.log`，不增加终端输出。
`logging.performance_dir` 相对于启动 YAML 解析；设 `performance: false` 可关闭。
每个文件最多 5 MiB，保留两份轮转备份，日志目录不进入 Git。

- source 的 `sdk_snapshot` 是 SDK 回调/轮询快照频率；body/left/right 是接纳的有效更新频率。
  手柄缺少独立时间戳时按内容变化判新，保持静止可能显示低频，不能直接判为网络丢包。
- body/left/right 的 `solve.mean_ms/max_ms` 是处理耗时（包含适配、映射或 FK），
  `result.mean_ms/max_ms` 是本机收到输入到结果完成的时间，包含等待。
- `hz` 为本统计窗口频率，`max_gap_ms` 为窗口内新更新与上次更新的最大间隔，
  `age_ms` 为最后更新距当前的时间；无新帧时主要观察 age。
- runtime 的 `tick` 是主循环频率，不是浏览器实际帧率。日志不能直接测量设备到电脑的网络延迟。

重启遥操后生效，排查时可运行 `tail -f logs/performance/*.log`。

- [阶段交接与下一阶段入口](docs/HANDOFF.md)
- [第二阶段实现、启动与限制](docs/STAGE2.md)
- [开发与姿态检查](docs/DEVELOPMENT.md)
- [架构及五阶段路线](docs/ARCHITECTURE.md)
- [整体需求](docs/REQUIREMENTS.md)

`preview.yaml` 不连接设备、不发布机器人指令；`pico.yaml` 连接设备，ROS 已配置开启。
腕部安装变换已按照片对齐，尚未完成实机尺寸标定；
手部 counts 映射和模型限位也不代表经过标定的硬件控制范围。
