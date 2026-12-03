# ROS MCAP → LeRobot observation 数据集

先归档为 observation，等算法侧确定输入和输出后再派生训练数据。转换器使用官方 `lerobot[dataset]==0.6.1` 写入 LeRobot v3 数据集，不创建训练 `action`，不合并 `observation.state`，不上传 Hub。

## 环境与运行

使用独立 Python 3.12 环境，无需安装或启动 ROS。MCAP 通过内嵌 ROS 消息定义解码；当前支持 RP1 九路录制话题。未知话题、类型或不一致的字段布局会报错，避免静默遗漏。

在仓库根目录执行：

```bash
./scripts/datasets/uv.sh sync

./scripts/datasets/uv.sh run python scripts/datasets/ros_to_lerobot.py \
  recordings/raw/teleop_20260922_164518_7e \
  recordings/raw/teleop_20260922_164553_8f \
  --output recordings/lerobot/rp1_observations \
  --fps 30
```

依赖统一声明在根目录 `pyproject.toml` 的 `dataset` 组，组的 Python 要求为 ≥3.12，版本由同一份 `uv.lock` 锁定，不再维护独立 requirements.txt。Linux x86_64 的 PyTorch 组件使用显式 CPU 索引。

入口 `scripts/datasets/uv.sh` 固定使用 Python 3.12 和 `.venv-lerobot`，同步 `dataset` 组及 `test` extra；执行前清理 `PYTHONPATH`、`PYTHONHOME`、`VIRTUAL_ENV`，避免已激活的遥操/ROS 环境混入。命令工作目录固定为仓库根目录，相对路径以此为准。`run` 会按锁文件自动同步环境，依赖声明改动后应先在仓库根目录执行 `uv lock`，再同步。

主 `.venv` 和 `.python-version` 仍使用 Python 3.10，遥操依旧执行 README 中的 `uv sync --locked --extra test --extra zmq --extra viewer --extra gmr`。不要在主环境直接执行 `uv sync --group dataset`；转换入口会显式选择另一套解释器及环境。转换仅使用 CPU。输出目录必须不存在；失败输出的 `conversion_report.json` 会标为 `failed`，排查后换一个目录重跑，不能把失败目录当成完整数据集。

## 字段对应

所有业务数据字段均在 `observation.*` 下；`task`、episode/frame 索引、相对 `timestamp` 等使用 LeRobot 自带元数据。

| ROS 话题 | observation 前缀 | 数据 |
| --- | --- | --- |
| `/ego/left/image/compressed` | `observation.images.ego_left` | RGB 视频，保持原始分辨率 |
| `/ego/right/image/compressed` | `observation.images.ego_right` | RGB 视频，保持原始分辨率 |
| `/joint_states` | `observation.joint_states` | position / velocity / effort |
| `/action` | `observation.ros_action` | position / velocity / effort，仍作为观测归档 |
| `/tracking/current_reference` | `observation.tracking_reference` | data 原始向量 |
| `/imu` | `observation.imu` | orientation (xyzw)、angular_velocity、linear_acceleration 和各自 covariance |
| `/ego/imu` | `observation.ego_imu` | 同上 |
| `/dexhand_left/cmd` | `observation.dexhand_left_cmd` | int32 data |
| `/dexhand_right/cmd` | `observation.dexhand_right_cmd` | int32 data |

不转换单位、关节语义或坐标系。JointState 的关节名写入 feature 的 names，同一 session 内按名称重排，跨 session 的名称/布局必须一致；数组布局、图像格式、frame_id 写入转换报告。JointState/IMU 保留 float64，参考保留 float32，手命令保留 int32。

手部宽度由 `--hand-width` 显式声明，默认 6，实际消息必须匹配；右手全缺失时也有六维字段和无效标记。其他完全缺失的话题只有能从其他输入 session 推断 shape 时才可输出，否则报错。

## 时间对齐与有效性

- 每个 session 对应一个 episode，保留录制期间的全部内容（按当前采集顺序，一段在遥操跟随之后开录、复原之前停录，通常不含站姿静止和回站姿过渡；违序操作时仍会含有），不裁剪、不推断任务边界或成功标签。任务沿用 session.json 的 task。
- 默认 30 FPS，以 MCAP **接收时间 log_time** 建立统一网格。每个话题只选择该时刻之前最近的一条消息，不插值、不取未来帧、不补偿时钟。
- 网格从最早消息开始，最后一个点覆盖最后消息，可能比原始末尾多出不足一个帧周期。
- `observation.source_time_ns` 保存网格绝对时间（int64 纳秒）。LeRobot 自带 `timestamp` 是 episode 内的相对时间。
- 每路附带 `log_time_ns`、`publish_time_ns`、`header_time_ns`、`age_ns`、`present`、`fresh`。没有 header 或没有历史样本时，对应时间为 -1。
- `present` 表示已经收到过该路样本；`fresh` 表示接收时间距网格点未超过阈值。普通话题默认 100 ms，手命令默认 250 ms，可分别使用 `--max-age-ms` 和 `--hand-max-age-ms` 修改。阈值只描述观测新鲜度，不判断手控制器是否仍保持目标。
- 每个实际数据字段有同名 `.valid` 掩码；相机除外，相机的掩码与时间戳统一放在 `observation.cameras.ego_left.*` / `observation.cameras.ego_right.*`，以避开 LeRobot 对含 image 名称的统计限制。没有样本时数值补零、图像补黑，`.valid=false`。过期样本保留上次原值，但 `fresh=false`、`.valid=false`。
- JointState 的空 velocity/effort 补同关节数的零并标为无效。IMU covariance 首元素为 -1 时，相应 orientation/velocity/acceleration 标为无效，原数值和 covariance 原样保留。

**这些是接收时间对齐的观测，不是已经验证物理同步的训练输入。** 当前样本存在部分消息发布/接收时间差超过一秒的情况。报告保留各路时间差中位数供后续检查；接收新鲜并不等于传感器数据在物理时间上新鲜。

高频 IMU 等只在输出网格上采样，不保留每条原始消息。RGB 经 JPEG 解码后使用 H.264 CRF 18 编码，会发生额外有损压缩。原始 MCAP 不修改、不删除；报告记录其位置及 SHA256，可在算法需求明确后重新导出。

LeRobot 自动统计包含占位值、过期值和 IMU 无效值；训练前必须按 `.valid` 筛选并重新统计。当前数据没有 action，不能直接当成现成的模仿学习训练集。

## 验证与回读

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ./scripts/datasets/uv.sh run python -m pytest tests/test_ros_to_lerobot.py -q

./scripts/datasets/uv.sh run python - <<'PY'
from lerobot.datasets import LeRobotDataset

ds = LeRobotDataset(
    'local/rp1_observations',
    root='recordings/lerobot/rp1_observations',
    video_backend='pyav',
)
print('episodes:', ds.num_episodes, 'frames:', len(ds))
print(ds[0].keys())
PY
```

`conversion_report.json` 保存转换参数、输入哈希、session 原始元数据、各话题消息数、各数据字段有效帧数；先确认其 `status` 为 `complete`。两段现有样本右手消息数均为 0，因此右手字段应全部无效；左手只有少量消息，绝不能将填充值解释成真实零命令。

官方参考：[LeRobot v3 格式](https://huggingface.co/docs/lerobot/lerobot-dataset-v3)、[MCAP ROS2 解码器](https://mcap.dev/docs/python/mcap-ros2-apidoc/mcap_ros2.decoder)。

## 已转换的本地样本

`recordings/lerobot/rp1_observations/` 已包含两段实机样本，30 FPS，分别 298 和 423 帧，共 721 帧。双目保留 1600 × 1300 分辨率；关节位置 28 维，参考向量 35 维。右手全部无效，左手每段 2 帧有效。

已使用官方 LeRobot 回读两段数据，对全部 71,379 个数值/掩码字段逐帧核对，并抽查两段开头、中间、结尾的双目视频（12 次图像比较）。结果见输出目录的 `verification.json`；视频在 0–255 像素范围的抽查平均绝对误差最大约 1.76。专项测试共 5 项通过，含官方 writer 的双 episode 视频/掩码回归测试。

## 本地可视化

```bash
# 默认数据集、第 0 段；自动同步转换环境并打开 Rerun 桌面窗口
./scripts/datasets/visualize.sh

# 切换到第 1 段
./scripts/datasets/visualize.sh --episode-index 1

# 浏览器模式，终端显示地址；Ctrl+C 停止服务
./scripts/datasets/visualize.sh --mode web

# 自定义数据集和需要查看的曲线，通配符要加引号
./scripts/datasets/visualize.sh --root recordings/lerobot/rp1_observations \
  --fields 'observation.joint_states.*' 'observation.ros_action.position'

# 不打开窗口，保存 Rerun 回放；可用 --max-frames 10 快速检查
./scripts/datasets/visualize.sh --save recordings/lerobot/rp1_episode_0.rrd
./scripts/datasets/uv.sh run rerun recordings/lerobot/rp1_episode_0.rrd
```

上方显示同步双目图像，下方标签页按字段显示带维度名称的曲线，时间轴支持播放和拖动。默认展示关节位置/速度/力矩、ROS action、全身参考、双手命令和 IMU 数值；时间戳、协方差默认隐藏，可用 `--fields` 指定。`validity / freshness` 标签页显示有效性、新鲜度及是否收到过样本（1/0）。无效数值显示为曲线空缺，不把占位零当作真实观测；图像保持数据集中的内容，缺失黑帧的状态见有效性曲线。图像为降低回放体积再次 JPEG 压缩，仅影响可视化，不修改数据集。

可视化使用 LeRobot 官方读取接口、图像转换函数和 Rerun SDK。官方 `lerobot-dataset-viz` 主要绘制标准 state/action，本脚本适配本项目按话题拆分的 observation。依赖已纳入 `dataset` 组及统一锁文件。相对路径均以仓库根目录为准，导出不会覆盖现有 RRD 文件。

只使用官方原始入口也可以（当前数据集会显示图像，但不会显示自定义 observation 曲线）：

```bash
./scripts/datasets/uv.sh run lerobot-dataset-viz \
  --repo-id local/rp1_observations --root recordings/lerobot/rp1_observations \
  --episode-index 0 --batch-size 1 --num-workers 0 --display-compressed-images
```

官方参考：[LeRobot 可视化工具](https://huggingface.co/docs/lerobot/using_dataset_tools)。

可视化默认跳过开头双目尚未有效的占位帧，保留原始帧编号和时间戳；仅影响本次查看/导出，不裁剪数据集。加 `--from-start` 可查看完整区间。旧数据集 episode 1 的首个有效双目帧为第 1 帧（约 0.033 秒），新录制 `teleop_20260922_191104_fe` 为第 72 帧（约 2.4 秒）。查看已有 RRD 时，其内容不受脚本更新影响，需要重新导出，或直接拖动时间轴越过开头黑帧。

布局固定为截图中的形式：上方左 `ego_right`、右 `ego_left` 等宽显示，下方为曲线标签页，上下等高；默认选中 `joint_states.position`。左右 Blueprint/Selection 侧栏及底部 `timestamp` 时间轴展开。每次启动主动应用此布局，不再恢复不同 episode 的旧排布；本次手动调整仍可使用，下次启动会恢复统一布局。已有 RRD 若需相同布局，应重新导出。
