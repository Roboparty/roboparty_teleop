# 六点手部重定向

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
