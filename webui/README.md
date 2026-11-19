# RP1 遥操网页控制台

在采集电脑的浏览器中使用 `rp_teleop`：检查设备连接、标定、遥操、录制，以及下载和回放数据。控制台默认仅监听 `127.0.0.1:8090`。

**软件按钮不是急停。首次在新设备上使用时，须由工程师在场核对配置；真机动作测试必须有吊架或可靠支撑，并有专人守急停。**

## 接手仓库

1. 阅读[使用说明中的工程师说明](docs/使用说明.md#附工程师说明)，完成依赖安装，并核对采集电脑和机器人的配置。
2. 先用模拟模式熟悉页面。模拟不连接机器人，不证明真实设备可用。
3. 完成 SSH 信任、网络和 ROS/DDS 配置，再通过网页检查连接。现场准备分别按 [PN-Link SOP](../rp_teleop/docs/PNLINK_SOP_ZH.md) 或 [PICO SOP](../rp_teleop/docs/PICO_SOP_ZH.md) 执行。

当前已验证真实运行环境：Ubuntu 24.04、Python 3.12、ROS 2 Jazzy / Fast DDS。Windows 只用于模拟。别的 ROS 发行版／操作系统尚未验收。

## 模拟启动

先安装 `uv`，进入仓库的 `webui` 目录：

```bash
cd <仓库目录>/webui
```

```bash
uv sync --locked
```

```bash
./start.sh --mock
```

真实运行使用 `./start.sh`，但必须先完成工程师说明中的依赖、网络与现场准备。

## 配置和边界

- 机器人地址、账号、端口、录制目录：共用 `../rp_teleop/configs/recording_transfer.json`。
- 机器人部署路径、ROS setup、会话名及 DDS：`config/devices.json`。
- PN-Link 网络：`../rp_teleop/configs/teleop/pnlink.yaml`。
- 使用 PICO 手柄，须先安装匹配的 XRobot SDK 与 PC Service；头显校准、`FullBody`、`Send` 和连接状态见 [PICO SOP](../rp_teleop/docs/PICO_SOP_ZH.md)。
- PICO 手柄的 PC Service：通过设备准备页启停；程序路径和共享库目录在 `config/devices.json` 的 `pc_service` 中配置，本机覆盖可放入不提交的 `config/pc_service.local.json`。首次安装与生命周期边界见[使用说明](docs/使用说明.md#pico-pc-service)。服务就绪不等于头显数据正常。
- 动捕标定与遥操运行时，控制台内嵌 Viser 3D 预览，可对照采集动作与机器人目标姿态；设备准备与录制数据页不加载实时预览。
- 自定义核心目录：`RP_TELEOP_DIR`。录制接口按下列顺序查找：终端 `CAPTURE_SETUP` → `config/devices.json` 的 `runtime.capture_setup` → 自动识别的稳定软链接 `runtime/capture-interface/setup.bash`（装在本机 `webui/runtime/` 下）→ 默认安装位置；建链命令见[使用说明](docs/使用说明.md)的“首次安装”。
- 目标机器人必须提供兼容 RP1 部署脚本和服务；这不是任意机器人通用控制器。新增电机／推理服务调用使用机器人现有 Python 3、`rclpy`、`std_srvs`，不要求在 WebUI 虚拟环境安装 ROS Python 包。
- 不分发 SSH 私钥、密码、`.venv`、`runtime` 或日志。新电脑应按说明独立安装和建立 SSH 信任，不依赖开发机临时构建产物。
- 网页只报告服务返回和历史操作结果，不把它们当成机器人当前实时状态；灵巧手回零“已受理”不等于完成。

## 开发测试

在未 source ROS 环境的新终端中，进入 `webui` 后执行：

```bash
uv run --locked python -m pytest
```

默认测试使用模拟或测试替身，不需要机器人。[使用说明的工程师部分](docs/使用说明.md#附工程师说明)列出了浏览器和离线专项测试入口。不要为运行测试去连接现场设备或操作现场录制。
