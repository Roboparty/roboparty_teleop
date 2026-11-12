# rp_teleop

RoboParty RP1 的全身与双手遥操项目，支持 PICO 和 PN-Link 输入、28 自由度身体、
RPHand 双手、只读可视化与 ROS 2 输出，以及机器人远端录制控制。
PICO 身体使用 GMR；PN 身体直接使用 MuJoCo/mink；两种骨骼手共用 DexPilot 和 RPHand 查表模型。

## 快速开始

以下命令在本项目目录 `rp_teleop/` 执行。使用项目自己的 uv / Python 3.10 环境：

```bash
uv sync --locked
uv run --locked python scripts/preview.py --port 8081
```

打开[模型预览](http://127.0.0.1:8081)。这个入口可检查身体和双手姿态，
不连接设备、不发布指令、不启用录制；Ctrl+C 停止。端口冲突时以终端实际地址为准。

设备与 ROS 环境准备好后，选择一个实时入口：

| 输入 | 启动命令 | 默认预览 |
| --- | --- | --- |
| PN-Link 身体与骨骼手 | `./scripts/run_pnlink.sh` | http://127.0.0.1:8083 |
| PICO 身体与手柄手势 | `./scripts/run_pico_controller.sh` | http://127.0.0.1:8082 |
| PICO 身体与骨骼手 | `./scripts/run_pico_skeleton.sh` | http://127.0.0.1:8082 |

先按[运行手册](docs/OPERATIONS.md)准备设备。实时入口默认关闭发布许可、DJ06、游戏手柄和机器人录制；
PN 动捕采集默认自动开始。`--publish` 会在启动时打开发布许可并发送站姿。
A 跟随、X 复原、E 切换发布许可；跟踪失效恢复后需重新按 A。
电脑端 Xbox 手柄可用 `--gamepad` 启用：A 跟随、X 复原、B 开录、Y 停录、方向键下标定；
录制还需 `--recording`。映射和独立按键检查见[游戏手柄说明](docs/OPERATIONS.md#蓝牙游戏手柄xbox)。

## ROS 输出配置

在所用的 `configs/teleop/*.yaml` 中逐路配置开关和话题，例如只发布身体：

```yaml
ros:
  body:
    enabled: true
    topic: /tracking/current_reference
  left:
    enabled: false
    topic: /dexhand_left/cmd
  right:
    enabled: false
    topic: /dexhand_right/cmd
```

关闭的通道不创建 publisher、不发送消息，数据处理和可视化继续运行。
三路全部关闭时不启动 ROS 输出。省略的通道或 `enabled` 默认开启，省略 `topic` 使用默认话题。
配置在启动时读取，修改后需要重启；旧的 `ros.enabled` / `ros.topics` 写法需迁移为上面的结构。
`--publish` 打开启动时的发布许可，E 可切换许可；两者都不会启用 YAML 中关闭的通道。
修改话题名后，机器人订阅端及录制、回放的话题映射也需要相应调整。

## 录制下载与回放

确认机器人录制状态为 saved 后，在本目录执行：

```bash
./record
```

`./record` 菜单先选机器人或本机入口，展示列表后先选功能、再选录制，支持批量下载与删除。
本机可单独清理回放缓存；删除前展示路径和空间，输入 `y` 确认，直接回车取消。两端数据分别管理。

所有录制管理操作均通过菜单完成。配置、批量下载、续传和回放说明见[机器人录制拉取与回放](docs/REPLAY.md)。

## 文档导航

| 要解决的问题 | 主文档 |
| --- | --- |
| PICO 连接、头显校准、两端启动、手柄操作与录制保存 | [PICO 遥操与录制 SOP](docs/PICO_SOP_ZH.md) |
| PN-Link 穿戴与标定、两端启动、DJ06 操作、整段录制与保存验收 | [PN-Link 遥操与录制 SOP](docs/PNLINK_SOP_ZH.md) |
| 从机器人拉取录制、续传校验、双目视频与身体/双手曲线回放 | [机器人录制拉取与回放](docs/REPLAY.md) |
| 安装设备 SDK、启动、按键、标定、录制、查看画面和日志 | [运行手册](docs/OPERATIONS.md) |
| 身体与手部坐标、模型、参数作用及调节 | [重定向与参数](docs/RETARGETING.md) |
| 进程、数据契约、状态机和 ROS 输出 | [架构](docs/ARCHITECTURE.md) |
| 开发预览、自动测试、隔离 ROS 检查、打包与独立部署 | [开发指南](docs/DEVELOPMENT.md) |
| 已验证范围、限制、待验收和待决定事项 | [当前状态](docs/STATUS.md) |
| 历史需求、迁移、性能测量和实验依据 | [历史档案](docs/archive/README.md) |

## 项目边界

完整目录包含 Python 包、配置、模型、PN SDK 和开发工具，可以整体迁出独立运行；
运行时不导入旧项目目录。开发期间由外层仓库管理 Git，不创建嵌套仓库。
wheel 只安装 Python 包及包内 SDK；部署仍需携带配置和模型，见[开发指南](docs/DEVELOPMENT.md#打包与独立部署)。

画面中的机器人是目标姿态，发布成功表示本机调用完成，二者都不是机器人反馈。
当前没有机器人驱动、反馈闭环或硬件急停；穿戴与整机验收范围见[当前状态](docs/STATUS.md)。
