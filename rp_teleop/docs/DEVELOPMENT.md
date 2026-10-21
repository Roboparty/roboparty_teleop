# 第一阶段：RP1 全身与 rphand 双手预览

新项目的开发脚本位于 `scripts/`，精简测试位于 `tests/`，Python 包位于
`src/rp_teleop/`。所有相对路径和以下命令均以新项目 `rp_teleop/` 为根目录。
外层旧仓库的 `unified_teleop/` 和 `dexhand/` 运行代码不变。

## 启动

在新项目根目录安装依赖（不需要 ROS、PN SDK 或 DexPilot）：

```bash
uv sync --locked
```

本项目使用自己的 `.venv` 和 `uv.lock`，默认同时安装精简测试依赖。
不再使用旧项目的 `core-viewer` extra，也不修改旧环境。

只读预览入口：

```bash
uv run --locked rp-teleop --config configs/teleop/preview.yaml
```

带姿态检查面板的开发入口：

```bash
uv run --locked python scripts/preview.py
```

默认地址为 http://127.0.0.1:8080。端口被占用时 Viser 会选择后续空闲端口，
以终端打印的实际地址为准，也可以传入 `--port 8081`。Ctrl+C 或 SIGTERM 关闭服务。
脚本可从任意工作目录通过绝对路径启动；正式入口需传入有效配置路径。
从其他机器访问时，加上 `--host 0.0.0.0`，浏览器使用开发机 IP 和实际端口。

## 姿态检查

- `open / grasp / pinch`：设置两只手的六路显示命令。
- `Left hand / Right hand`：分别调整六个通道，范围 0 到 10000。
- `Body joints (rad)`：逐关节检查身体及腕部运动。
- `Root pose`：调整整体高度和朝向。
- `Animate`：循环运动检查，身体和双手同时变化；只生成开发测试姿态。
- `Reset pose`：恢复站立与张手。
- `View`：切换身体/双手可见性、腕部坐标轴，以及全身/手部观察视角。

开发面板是独立快照生产者，位于脚本中；observer 仅显示快照和调整视角。
本阶段没有设备采集、算法求解、机器人发布或录制功能，也没有产品 mock source。
不可将这些检查姿态直接用于硬件控制。

## 配置与已知限制

- `configs/teleop/preview.yaml`：资源选择、服务地址和刷新频率。
- `configs/robots/rp1.yaml`：28 自由度身体、站立姿态、左右腕部安装变换。
- `configs/hands/rphand.yaml`：手模型、六路顺序、显示范围和检查预设。
- YAML 中的路径相对于声明该路径的 YAML 文件解析。
- 手部模型资源及来源记录位于 `assets/hands/rphand/`。

腕部安装方向已按 2026-10-20 提供的两张实机照片修正：机器人自身左手挂左腕、
右手挂右腕；站立时拇指朝前，掌心向内，四指向下。此前两侧均绕手的纵轴反转了
180 度，导致掌心朝外、拇指朝后，问题在安装旋转而非左右手模型互换。
配置旋转采用 `Ry(pi/2) @ Rz(pi)`，对应固定轴 RPY `[pi, -pi/2, 0]`。
平移按腕部 mesh 的末端安装面中心修正：左侧 `[0.073, -0.02786, 0]` 米，
右侧 `[0.073, 0.02786, 0]` 米。原有横向偏移存在约 4.86 mm 的中心偏差。

以上是照片方向与模型几何对齐，尚未进行实机装配尺寸标定。可修改各侧的
`parent_link`、`xyz` 和 `rpy` 后重启预览。手部显示沿用原有 counts 到模型限位的
线性映射和 URDF mimic；手册限位及 MJCF 二次联动差异保留待后续验证。
当前显示命令目标，不代表真实机器人的反馈姿态。

模型 FK 使用 yourdfpy，渲染使用 Viser 自带的 Three.js 前端，不自行实现运动学引擎。
完整不可变目标快照通过单槽 latest buffer 送到独立观察线程；慢渲染覆盖中间快照。
此 buffer 只用于显示。第二阶段已另行实现三路跨进程输入/候选邮箱，不与观察线程争用。
实时模式的显示、控制和地面定义见 [STAGE2.md](STAGE2.md)：唯一机器人显示最终目标，
人体为独立实时参照，E 仅门控外部发布。pico 默认原地并排，preview.yaml 默认世界坐标，
两者均可用 Coordinates 切换；该设置只改变画面，不改变目标与 ROS。

## 验证

```bash
uv run --locked python -I -m pytest -q
```

预览自动检查包括目标校验、资源路径与 mesh、六路映射、腕部跟随与单手独立更新、
拇指朝前/握指向内及安装面居中、最新快照、显示坐标隔离和启动/退出。
第二阶段另检查运行状态、五进程与恢复语义，完整 GMR 检查需安装 gmr extra，详见 STAGE2.md。
外观、安装方向及真实手势仍需在浏览器中检查。
测试使用 Python `-I` 隔离模式，避免终端通过 `PYTHONPATH` 或用户 site-packages
注入系统 ROS 插件。不需要在业务代码中修改环境或禁用 pytest 插件加载。

2026-10-20 开发验证：3 项测试通过；Playwright 检查了 1440x1000 桌面和
390x844 手机视口，确认模型非空、预设切换和动画产生画布像素变化、手指调节及
手部近景可用。手机视角给下方控制区预留空间，面板可手动收起；未出现横向溢出
或页面 JavaScript 错误。已通过真实浏览器检查全身与双手显示，尚未做实机标定。

## 独立迁出检查

将项目复制到旧仓库以外的位置，排除 `.venv`、缓存和构建产物，然后在新位置执行
`uv sync --locked`、`uv run --locked python -I -m pytest -q` 和预览入口。
也可用新环境中的解释器在其他工作目录执行脚本绝对路径，确认默认资源定位正常。
代码不能修改 `sys.path` 引用父仓库，也不能通过符号链接读取父仓库资源。

2026-10-20 已实际复制到仓库外的临时目录验收：Python 3.10.16 下
`uv sync --locked` 成功，3 项测试通过；从其他工作目录启动开发脚本和
`rp-teleop` 命令行入口，均确认 HTTP 可访问且 SIGTERM 正常退出。
项目通过自己的 `[tool.uv]` 配置隔离外层仓库的依赖设置，迁出前后使用同一锁文件。

手部项目名称统一为 `rphand`，对应 `configs/hands/rphand.yaml` 和
`assets/hands/rphand/`；左右 URDF 名称为 `rphand_left` / `rphand_right`。
厂家型号和原始路径仅保留在来源资料及 CSV 零件编号中，供追溯使用。

`uv build` 生成源码发行包和 Python wheel；源码发行包携带配置、资源、脚本、测试和文档，
wheel 只安装 Python 包。预览的完整部署单位仍是包含资源的项目目录。
