# 开发指南

所有命令均在项目目录 `rp_teleop/` 执行。设备操作见[运行手册](OPERATIONS.md)，
参数与坐标见[重定向与参数](RETARGETING.md)，当前验收范围见[状态](STATUS.md)。

## 环境与目录

使用项目 .venv、uv.lock 和 .python-version 指定的 Python 3.10。
默认终端激活的 Python 3.11 或 conda 环境不用于 ROS。
不要修改 sys.path 或通过符号链接依赖父仓库运行代码与资源。

```text
src/rp_teleop/   Python 包、运行时及包内 PN SDK
configs/        启动、算法、机器人、手部及控制配置
assets/         模型、网格、标定资源和来源记录
scripts/        启动、SDK 安装、模型预览及 ROS 检查
tests/          契约、数值、运行策略和集成回归
docs/           当前手册及 archive 历史记录
```

仅开发模型预览：

```bash
uv sync --locked
uv run --locked python scripts/preview.py --port 8081
```

正式只读预览入口：

```bash
uv run --locked rp-teleop --config configs/teleop/preview.yaml
```

安装后也可使用 `python -m rp_teleop`。
从其他目录启动时传入配置或脚本的绝对路径；脚本默认资源相对于自身定位。
默认端口是 8080，指定 --port 可更改；冲突时以终端打印的实际地址为准。
其他机器访问使用 --host 0.0.0.0 和开发机地址。Ctrl+C/SIGTERM 退出。

## 模型与姿态检查

开发预览可切换 open/grasp/pinch、逐路调整六个手部 counts、身体关节弧度和根位姿，
并提供循环动画、复原、腕部坐标轴及全身/双手/单手视角。
开发面板只产生显示快照，不启动设备、算法求解、ROS 或录制，不用于硬件控制。

资源由 [preview.yaml](../configs/teleop/preview.yaml)、
[rp1.yaml](../configs/robots/rp1.yaml) 和 [rphand.yaml](../configs/hands/rphand.yaml) 选择。
腕部安装预期为左手挂左腕、右手挂右腕；站立时拇指朝前、掌心向内、四指向下。
方向已按照片、平移已按模型安装面核对，尚未完成实机尺寸标定。
调整各侧 parent_link、xyz、rpy 后重启预览；算法模型细节见[共享 RPHand 模型](RETARGETING.md#共享-rphand-模型)。

模型 FK 使用 yourdfpy，渲染使用 Viser 自带的 Three.js 前端。
观察线程消费单槽不可变快照，慢渲染覆盖中间快照。
开发面板是快照生产者，实时模式则由运行时提供目标；observer 只负责显示和视角。

## 自动测试

完整回归先安装算法 extra；--inexact 保留单独安装的 XRobot SDK：

```bash
uv sync --locked --inexact --extra pn --extra gmr --extra dexpilot
uv run --locked --no-sync python -I -m pytest -q
```

-I 隔离终端的 PYTHONPATH 和用户 site-packages，避免系统 ROS 插件注入普通测试。
测试使用项目环境中安装的包，不应在业务代码中修改测试环境。
不安装 extra 的基础环境会跳过对应算法测试，不能作为完整算法回归通过的依据。
ROS 录制集成需要额外环境开关，见下一节。

测试围绕真实风险：坐标和单位、连续求解、查表/FK/梯度、目标及消息契约、
恢复后重新 A、发布期限、进程隔离和退出回收。
纯文案与样式调整只检查内容、链接及必要的显示效果；不为删除的内部状态保留兼容测试。

### 数值回归

[旧 demo 参考](../tests/fixtures/pn_legacy_reference.json) 保留输入、输出以及来源源码、
模型和标定 SHA256，日常测试不需要旧项目。
[生成脚本](../tests/fixtures/generate_pn_reference.py) 只在主动更新算法基线时使用，
需要明确传入 --body-demo、--hand-demo；不能用当前实现生成自身的“等价”基线。

- PN 身体 48 帧连续输出覆盖标准姿态、平移、转身、躯干 pitch、屈膝和恢复；
  比较补偿前 qpos、目标帧及按当前偏移构造的最终 FK。
- 高度测试覆盖 -0.04、-0.02、0、0.03 m，确认只改变输出及 FK、不改变 solver 历史。
- PN 手部旧参考仅验证输入到六点的几何转换；旧角度/counts 留作追溯，不运行旧线性模型。
- 当前共享模型按 PN/PICO 滤波配置分别运行左右手连续手势，
  检查响应、有限值、限位、counts/预览一致性、重置、查表雅可比和滤波后的从动关系。

针对算法的局部检查：

```bash
uv run --locked --no-sync python -I -m pytest -q \
  tests/test_pn_migration.py tests/test_pnlink.py tests/test_hand_model.py tests/test_hands.py
```

### 隔离 ROS 检查

在配置了 ros_humble 函数的交互 bash 中执行。ROS 入口保留 PYTHONPATH，不加 -I。
消息格式与租约停发脚本使用 localhost、隔离 domain 167 和随机话题：

```bash
ros_humble
uv run --locked --no-sync python scripts/check_ros.py
```

录制测试还需加载本仓库构建的 `capture_recorder` 接口：

```bash
bash ../scripts/build_capture_interfaces.sh
ros_humble
source ../install/capture_interfaces/setup.bash
ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=166 RP_TELEOP_TEST_ROS=1 \
  PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 uv run --locked --no-sync python -m pytest -q tests/test_recording_ros.py
```

这里使用本机测试服务，不连接机器人。接口定义和 Python ABI 必须匹配 ROS Humble。
这些检查不能代替机器人接收、真实录制服务和运动验收。

原始 MCAP 回放使用独立 `.venv-replay` 与 `replay` extra，不依赖 ROS。
统一入口 `./record` 使用系统 Python 标准库，`src/rp_teleop/recording/cli.py` 负责命令路由与菜单。
传输实现位于 `src/rp_teleop/recording/transfer.py`，使用 SSH/rsync；旧脚本继续保留兼容。
`tests/test_record_cli.py` 与 `tests/test_transfer.py` 不需要机器人。
启动和专项测试命令见[机器人录制拉取与回放](REPLAY.md)。

## 打包与独立部署

部署单位是完整项目目录。复制到父仓库外时排除 .venv、缓存、日志和构建产物，
在新位置重新安装项目环境，再运行完整测试和模型预览；另从其他工作目录运行脚本绝对路径，
核对资源定位。独立迁出后可初始化自己的 Git 仓库；当前由外层仓库管理版本。

```bash
uv build
```

源码发行包携带配置、资源、脚本、测试和文档；wheel 只安装 Python 包及包内 SDK，
不代替 configs/assets。PN SDK 位于 vendor/pnlink，标定 JSON 只保存在 configs/processors/pn。
设备 SDK、ROS 和录制接口的部署前提见[运行手册](OPERATIONS.md#环境与启动)。

## 文档维护

README 是入口；操作写入 OPERATIONS，参数与坐标写入 RETARGETING，
进程和契约写入 ARCHITECTURE，开发验证写入本页，当前限制及待办写入 STATUS。
每个主题维护一个主位置，其他页面使用相对链接。

实际参数由 YAML/JSON 管理，手册解释单位、作用、调节条件及重启要求。
描述当前行为时不用“本轮修复”“原计划”等过程性表述。
修改入口、字段、契约或状态规则时，同步其主文档；删除旧文件时更新引用。

有独立复查价值的测量和实验保留在 archive，注明日期、版本或方法、环境与测试边界，
不改写历史结果冒充新验证。普通修改经过由 Git 保存。
STATUS 区分自动测试、局部实机观察、完整穿戴待验收和未决定方案；
历史计划不自动成为当前承诺。
