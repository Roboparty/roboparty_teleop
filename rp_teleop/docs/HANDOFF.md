# 第一阶段交接与第二阶段入口

更新日期：2026-10-20。用户已确认第一阶段基本完成，下一阶段在新任务中开发。
本文路径除明确说明外，均相对于新项目 `rp_teleop/`。

## 先读这些文件

1. 本文：当前落地状态、限制及下一步。
2. [DEVELOPMENT.md](DEVELOPMENT.md)：安装、预览、模型装配与检查。
3. [ARCHITECTURE.md](ARCHITECTURE.md)：架构边界、五阶段路线；大量目录仍是规划。
4. [REQUIREMENTS.md](REQUIREMENTS.md)：完整控制、发布、失效和录制语义。

## 项目边界与约定

- 完整新项目在旧仓库的 `rp_teleop/` 内，可整体迁出。运行时代码采用 `src/rp_teleop/`。
- Python 当前使用 **3.10.16**，`.python-version` 选择 `3.10`；不是 3.12 环境。
- 独立 `pyproject.toml`、`uv.lock`、`.venv`；`[tool.uv]` 阻止继承外层旧项目的依赖配置。
- 外层和新项目各保留一份 `.gitignore`，开发期间由外层 Git 管理，无嵌套 `.git/`。
- 新项目中的代码、配置、资源、脚本、测试和文档均留在此目录内。
- 不导入父仓库 `unified_teleop` 或 `dexhand`，不使用 `sys.path` 补丁或资源符号链接。
- 旧 `unified_teleop/`、`dexhand/` 暂时冻结；可阅读其协议、算法及配置实现作为参考。
- 手部项目名称统一为 `rphand`。DH116S 仅在厂家资料路径、来源记录及 CSV 零件编号中保留。
- 用户希望测试精简且关注关键行为，不要求为每个小函数单独增加测试文件。

## 第一阶段已完成

```text
src/rp_teleop/
  __main__.py                 正式只读预览 CLI
  config.py                   YAML 校验、相对资源路径解析
  contracts/targets.py        不可变身体、左右手及完整目标快照
  runtime/session.py          TeleopSession 创建、运行、停止和资源回收
  visualization/model.py      yourdfpy FK、六路显示映射、腕部挂接
  visualization/observer.py   单槽最新快照、独立观察线程、错误传播
  visualization/viser.py      Viser 场景和相机、模型/坐标轴可见性
scripts/preview.py            开发姿态生成与检查面板
tests/test_preview.py         3 项关键行为测试
configs/teleop/preview.yaml   预览配置
configs/robots/rp1.yaml       28 自由度身体、站立姿态、双手挂接
configs/hands/rphand.yaml     六路顺序、显示范围、open/grasp/pinch
assets/robots/                自带 RP1 URDF 和 mesh、来源记录
assets/hands/rphand/          自带左右手 URDF 和 mesh、来源记录
```

当前能显示 RP1 身体与双手，支持逐关节调节、双手六路调节、预设、动画、根位姿和近景。
开发脚本产生完整目标快照，observer 只消费目标；开发面板不作为产品控制或 mock source。
正式 API 为 `TeleopSession.from_config(...).run()`，不在 session 中实现算法。

尚未实现：设备采集、SourceFrame/ControlEvent/TargetCandidate 完整契约、RuntimePolicy、
三路输入缓冲、计算 worker、GMR/DexPilot、ROS 发布、PN SDK、RP1 录制。
现有 latest buffer 仅用于可视化，不能视作采集与三路处理框架已经完成。

## 已确认的双手装配修正

用户提供两张实机照片，确认原显示的手部装配方向存在问题。已核对：

- 模型左右身份及 wrist parent 对应正确，无需互换左右 URDF。
- 原先两只手绕纵轴反转了 180 度，出现拇指朝后、掌心朝外。
- 修正后站立时拇指朝前、掌心向内、四指向下，与照片一致。
- 两侧 RPY 均为 `[pi, -pi/2, 0]`，等价于 `Ry(pi/2) @ Rz(pi)`。
- 左侧 xyz 为 `[0.073, -0.02786, 0]` 米，右侧为 `[0.073, 0.02786, 0]` 米。
  平移对齐腕部 mesh 的末端安装面中心，纠正此前约 4.86 mm 横向中心偏差。
- 测试已覆盖手指方向、向内弯曲、安装面居中、腕部跟随及单手更新隔离。

这些是照片方向和模型几何对齐结果，尚不是实机尺寸标定。不要将旧初值覆盖回来。
显示 counts 到 URDF 限位采用线性映射和 URDF mimic；并未标定真实硬件角度范围。
厂家 MJCF 的二次联动与 URDF 线性 mimic 差异留待后续核对。
第二阶段 controller 映射应读取已有控制实现，不能把当前可视化预设直接当成标定参数。

## 启动与验证

在新项目根目录执行：

```bash
uv sync --locked
uv run --locked python -I -m pytest -q
uv run --locked python scripts/preview.py --host 0.0.0.0 --port 8081
# 正式只读入口：
uv run --locked rp-teleop --config configs/teleop/preview.yaml
```

测试使用 `python -I`，因为本机终端的 `PYTHONPATH` 会注入 ROS pytest 插件，导致普通
pytest 在独立环境报缺少 lark 等错误。不要为此引入无关依赖或修改业务代码中的路径。
第二阶段接入 ROS 后应单独明确 ROS 环境准备，不可机械地对 ROS 入口使用 `-I`。

已验证：

- 当前 3 项测试通过，含修正后的手部装配回归检查。
- 桌面 1440x1000、手机 390x844 预览非空；手部近景、握拳和动画正常，无页面 JS 错误。
- 真实浏览器已对照实机照片检查左右手装配方向与连接处。
- 项目复制到旧仓库外后，`uv sync --locked` 和 3 项测试通过；脚本与 CLI
  从其他工作目录启动、HTTP 响应及 SIGTERM 退出均通过。
- 已验证源码包和 wheel 构建。wheel 只包含 Python 包；源码包包含配置、资源及脚本。
  全部运行资源应随项目一起部署，不依赖本机厂家资源目录。

当前原工作目录的预览地址为 http://127.0.0.1:8081/，日志位于
`/tmp/rp-teleop-preview.log`。这是当前机器上的临时运行状态，不是项目配置约定。
新任务请用其他空闲端口，避免关闭已有预览；如果要重启，先核实进程命令行和工作目录。
临时浏览器检查脚本及截图位于 `/tmp`，不是项目运行或测试依赖。

## 第二阶段目标

接入 **PICO 身体 + 手柄控制灵巧手**，形成实时全身预览闭环：

```text
PICO 身体 -> GMR -> 身体候选目标
PICO trigger/grip -> controller 映射 -> 左/右手候选目标
                                  -> runtime 选择 -> Viser 目标快照
键盘/PICO 按键 -> ControlEvent -> RuntimePolicy
```

PICO 手部骨骼与 DexPilot 属于第三阶段；PN 身体、PN 手部属于第四、第五阶段。
ROS 消息兼容性在第二阶段核对，实机指令联调可后置。RP1 录制和 DJ-06 后续接入。

建议实施顺序：

1. 阅读旧 PICO 接收、GMR、手柄映射、ROS 消息布局及其配置，记录实际消息类型、
   关节顺序、坐标系、单位、时间戳和断连行为。查证依赖可用性，避免凭文档猜协议。
2. 定义最小 SourceFrame、ControlEvent、TargetCandidate 和 RuntimePolicy；
   将有效性、单调时间戳、新鲜度、序号/代次与三路独立状态明确下来。
3. 接入 PICO source 与独立控制事件通道，再接入身体 GMR、左右手 controller processor。
   不在算法类中写死进程模型；慢算法不能阻塞设备采集或控制事件消费。
4. runtime 实现 A/X/E/Esc、目标选择和退出，Viser 继续观察最终目标；
   保持第一阶段独立预览可以启动，不因设备或 ROS 缺失失去模型检查能力。
5. 检查现有 ROS 消息兼容性，并以必要的测试及设备验证收口；准确说明未实测环节。

阅读线索（位于外层旧仓库，只供参考）：

- `unified_teleop/runtime/pico_publisher.py`
- `unified_teleop/processors/pico_motion.py`
- `unified_teleop/processors/gmr.py`
- `unified_teleop/pico_topics_names.py`
- `unified_teleop/sinks/ros2.py`
- 旧 `dexhand/` 中的 controller 模式与六路映射。

第三方算法接入需在新项目内声明独立依赖，或显式整理带来源/许可证的依赖源码；
不能直接运行时导入旧项目。GMR 的模型与标定文件也必须位于新项目资源中。

## 第二阶段运行约束与验收

- 默认 X/stand、E 关闭；A/X 选择跟随/复原，E 只影响外部发布许可，不停止采集与预览。
- source 只组装统一输入；processor 只算候选目标；RuntimePolicy 唯一修改运行状态。
- 三路数据使用各自有界 latest-frame buffer，允许覆盖中间帧；控制使用独立事件队列，
  不得因数据拥堵丢失 A/X/E/Esc 等命令，连续 trigger/grip 数据不能混入离散事件队列。
- 身体、左右手分别判断有效性与过期，禁止继续发布过期跟随目标。
- 单路掉线、变慢或失败不阻塞其他有效通道；退出先禁止发布，再停止采集与计算。
- 未接入 ROS 输出时，E 只是发布许可状态。不能把 UI 上 E 开启称作已经发出机器人指令。
- 不增加 ZMQ、产品 mock、本地录制、replay；测试 fake 可以用于验证运行语义。
- 必须覆盖启动无输入、模式切换、单路过期、控制事件不丢及异常退出等关键行为。
- stand 是否依赖跟踪在线、过期恢复和切换过渡尚需细化；先结合现有协议明确语义，
  在文档记录合理默认值，对确需用户决定的问题及时说明。

交接提交应只包含 `rp_teleop/`，旧项目运行代码保持冻结。后续提交以实际验证结果为准。
