# 六点手部重定向

## RPHand 运动学配置

2026-10-28：用户确认实验模型与实机姿态对齐后，正式 PN-Link / PICO skeleton
DexPilot、counts 换算及预览现共用 `configs/hands/rphand.yaml`。
配置和代码统一使用 `rphand` 命名；厂家来源文件名保留以便追溯。

两个 DexPilot YAML 顶层均设置 `hand_model_profile: rphand.yaml`，路径相对该 YAML。
该文件的 `kinematics.active_limits_degrees` 定义六路主动范围，`coupling_table`
指向 `assets/hands/rphand/kinematics/rphand_coupling.json`。参数启动时读取，修改后需重启。
未配置 profile 的独立求解器可运行旧 URDF 线性基线；正式 skeleton 配置检查求解器
和预览引用同一份 profile，避免混用。

当前主动上限为 `[87.5, 65, 72, 72, 72, 72]` 度，下限均为 0。优化器边界、重置初值、
输出裁剪和 0~10000 换算统一读取 profile。10000 仍为硬件满行程。
五个从动关节按原始数据相邻点插值，拇指侧摆保持独立。每次优化先查表补全从动角，
再做 FK；雅可比通过当前区间斜率执行链式法则。表格及斜率只在初始化时加载/计算。
插值节点取右侧斜率，最后节点取左侧斜率；数据域外保持端点、斜率为 0。
配置校验保证主动范围包含在表格数据域内。

滤波只作用于六个主动角，然后重新查表，避免分别滤波破坏非线性关系。
原始 URDF 文件不改：运行时覆盖主动限位，从动范围按有效主动范围对应的曲线值推导，
不会被旧 URDF 冲突的限位截断。预览在内存中接管从动角，与优化器使用同一份数据。
2026-10-29：用户确认本轮实机测试已满足当前需求，额外拇指侧摆/弯曲后处理及配置已删除，
暂不增加指腹优化。正常滤波和限位裁剪保留；捏合阈值、权重、滤波系数及 15 ms 求解预算未改。
controller 模式的六路手势指令不变，其预览使用同一份模型解释 counts。
实机观察、模拟输入结果、时延参考和代码边界见 [RPHand 验证记录](RPHAND_VALIDATION.md)。

## 原始模型问题

2026-10-28 初次检查发现，旧生产链路中 DexPilot 的主动关节限位、`RPHandRetargeter`
输出裁剪，以及 `HandCountMapping` 的 0~10000 归一化均读取 URDF，未读取 DH116S 手册范围。
该问题同时影响 PN-Link 与 PICO skeleton，不仅是可视化问题；controller 模式不走该求解映射。

| 主动关节 | 原厂家 URDF 上限 | 手册 / 当前 profile 上限 |
|---|---:|---:|
| finger11，拇指侧摆 | 1.75 rad / 100.27° | 87.5° |
| finger12，拇指弯曲 | 1.40 rad / 80.21° | 65° |
| finger21/31/41/51，四指弯曲 | 1.40 rad / 80.21° | 72° |

换算公式为 `counts = round((q - lower) / (upper - lower) * 10000)`，然后执行配置的
反向与 counts 裁剪。10000 是设备满行程当量，不保证对应 URDF 上限角度。例如
旧模型 finger12 求解为 0.70 rad（40.11°）时发送 5000；若实机满行程为手册 65°且关系线性，
实际仅约 32.5°。这是条件推算，不是实测值。模型捏合而实物仍有缝是该失配的可能后果。

仓库模型与厂家 DH116S 附件的关节定义及 34 个 STL 一致，参数冲突存在于厂家模型和手册之间。
另外，finger13 线性 mimic 在 finger12 满量程时越过自身上限，显示层和 retargeting
adaptor 均不会自动裁剪该从动角。不能只改最后 counts 分母，或继续增强捏合后处理，
就宣称完成标定；应一起核对优化运动学、主动范围、被动联动和硬件映射。

四指被动联动也已确认存在明显近似误差：厂家 URDF 只保留一次系数，而厂家 MJCF 与
原始 XLSX 关系表包含非线性项。主动 72° 时，原 URDF 四指从动角约为
65.89/63.15/62.38/54.93°，关系表插值约为 99.52/101.54/101.53/92.30°。
实际显示 FK 已验证符合 URDF；该差异不是显示层重复换算造成的，不能只调整 limit。
原始 URDF 文件仍保留；正式 DexPilot、mapping 和预览已按上述 profile 修正。
本轮局部实机测试已满足用户需求；零位锚点、行程线性假设及真实动捕连续动作仍不是
自动保证的精度指标。模型显示不是实机反馈，正式穿戴链路应单独验收。
生产数据来源见 [联动表说明](../assets/hands/rphand/kinematics/README.md)。

## 数据与模块边界

```text
PICO 26 poses -> sources/pico.py + pico_hand.py -> six points
PN local joints -> sources/pnlink.py raw dispatch -> hand worker / processors/pn_geometry.py -> six points
six points -> RPHandRetargeter.solve -> six radians -> HandCountMapping -> HandTarget
```

统一输入是 `(6, 3)` 有限数值，按 wrist、thumb、index、middle、ring、pinky 排列，
单位为米，手腕位置为零。PICO 的进程间 `SourceFrame.values` 按行展平为 18 个数；
PN 使用 `PNFrame.joints` 传原始关节，手部 worker 转成 `PreparedHand.values` 的 18 个数。
controller 模式仍为 trigger/grip 两个数。原始设备骨骼不进入 DexPilot 求解器。

坐标采用左右 RPHand 各自的手腕局部系：伸指沿 +Z，拇指侧沿 +X，掌侧屈曲左手
为 +Y、右手为 -Y。PICO 原始 OpenXR 顺序是 palm、wrist，其余点保持 SDK 顺序；
先调整为 wrist、palm，并将 xyz/xyzw 转入规范坐标，再去除手腕平移与旋转。
五指尖原始索引为 5、10、15、20、25。左右局部基变换分别为
`diag(1,-1,-1)`、`diag(-1,1,-1)`，不包含 RP1 手腕安装变换。

PN-Link 适配参考 `nyt/hand_demo/nyt_hand/geometry.py`：局部关节树 FK，
厘米转米，优先使用 SDK 真实末端点，缺失时用标定指长补齐，再转换到上述坐标。
FK 和指尖补全必须在 PN 原生手腕局部系中完成，随后应用 pn.hands.basis；
不能先转到身体规范轴，再应用针对原生轴配置的 basis。25 点显示骨架才单独转到身体规范轴。
不要把 PN 填成 PICO 26 点。PN 的 20 个局部手关节由同一 SDK owner 分流，
每侧 worker 调用 `processors/pn_geometry.py` 做 FK 和指尖补全，先提交六点及局部预览骨架，
再运行 DexPilot；身体分发不等待这些计算。校准、重连或数据代次变化会清除历史。
全身动捕的身体重定向另走 body 链路。

`processors/hands/dexpilot.py` 只依赖六点和机器人配置，输出顺序为
`finger11, finger12, finger21, finger31, finger41, finger51` 的弧度角。
`mapping.py` 负责关节限位到 0~10000 的映射、逐电机反向与裁剪。
求解器核心保留一份，附带原许可证，不依赖另一个项目的运行时目录。
URDF 指尖固定坐标与 `hand_demo` 对齐，来源记录见模型目录的 `ORIGIN.md`。

每只手有独立 solver。generation 变化、输入无效、断流过期、求解失败时清除
上一帧解、捏合投影和滤波历史。求解前后均检查帧年龄；恢复后的跟随许可仍由
RuntimePolicy 控制，需要重新按 A。

## 配置

PICO 使用 `configs/hands/rp_hand_dexpilot.yaml`，PN 使用 `configs/hands/pn_hand_dexpilot.yaml`。
两份配置中左右手分别配置：

- `scaling_factor: 1.0`：求解参考向量的缩放，不能代替坐标轴与单位修正。
- `low_pass_alpha`：PICO 为 0.10，PN 为 hand_demo 的 0.35；较大值响应更快，1 表示不平滑。
- `max_solve_time_s: 0.015`：NLopt 时间预算，不是实时系统的硬截止保证。
- `hardware.reverse`：六个布尔值，反向在限位归一化后执行。
- `hardware.counts_min/max`：逐电机裁剪范围，不重新缩放整个行程。

## PICO 预览测试

在 `rp_teleop` 目录运行，XRobot SDK 需已安装，详见 `STAGE2.md`：

```bash
uv sync --locked --extra gmr --extra dexpilot
uv run --locked --extra gmr --extra dexpilot python -I -m rp_teleop \
  --config configs/teleop/pico_skeleton.yaml
```

浏览器访问 `http://127.0.0.1:8082`。ROS 配置开启时创建目标 publisher；不带 --publish 时 E 默认关闭。终端按 A 开始跟随，
X 复原、Esc 退出，E 保持关闭。裸手追踪时可用终端按键，不要求同时持有手柄。
目前仍启动完整身体与双手链路，需要 GMR 依赖。

1. 左右手分别做张开、握拳和拇指与四指依次捏合，检查手指对应关系、方向和行程。
2. 保持手势并移动、旋转手腕，检查指关节目标不随整体手腕位姿改变。
3. 遮挡一只手超过 250 ms，确认该侧保持、另一侧继续；恢复追踪后重新按 A。
4. 若响应过慢，在坐标和方向确认后调整该侧滤波参数，重启比较。

这些步骤用于设备验收。自动测试覆盖坐标转换、契约、求解和运行时恢复，不能证明
真实 PICO SDK 数据或硬件方向已标定；没有设备输入时不要以预览启动成功代替验收。

## PN-Link 验收

先运行 `scripts/run_pnlink.sh`，确认 Viser、PN source、GMR 和左右 hand worker 全部
ready。PN 默认自动开始采集，无需先按 N；不要加 --publish 即可只观察预览。
终端应出现三路 live，按 A 跟随。做张开、握拳、
拇指捏合和腕部移动时，检查左右方向与六路 counts；遮挡一侧应只使该侧失效，恢复后需
重新按 `A`。未穿戴时不要按 `C`；穿戴并完成标定后，确认三路历史被清除且必须新的 `A`。
