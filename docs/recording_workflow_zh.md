# 遥操与 B/Y 录制

使用独立录制启动入口，保留遥操网页与录制信息面板，不提供 MCAP/Rerun 离线可视化：

```bash
cd ~/roboparty_teleop
./scripts/rp1_deploy/run_local_recording.sh
```

## 启动前

RP1 端先按 `roboparty_capture` 的说明启动采集设备和录制管理服务，以及所需的机器人状态、参考和灵巧手命令发布节点。
teleop 只调用录制服务，数据保存在 RP1 端。

工作站需要本机架构编译的 `capture_recorder` 接口。在启动 teleop 的同一终端先加载：

```bash
source /opt/ros/humble/setup.bash
source /你的路径/roboparty_capture/install/hardware/setup.bash
```

本机模拟联调可加载 `install/mock/setup.bash`。不能直接使用 RP1 ARM64 的 install 作为 x86 工作站接口。
两端使用相同 ROS_DOMAIN_ID、兼容的服务接口和可互通的 DDS 配置。

## 配置与操作

新脚本默认加载 `configs/rp1_deploy/teleop_ros2_28dof_recording.yaml`，可在其中修改任务名称：

```yaml
visualization:
  enabled: true
  # robot_config、layers 等沿用文件内的遥操显示配置。
recording:
  enabled: true
  task: teleop
```

任务名称在启动前修改。默认服务为 `/recording/start`、`/recording/stop`，状态话题为 `/recording/status`。
其他配置未显式启用 recording 时仍默认关闭，不需要 capture 接口。

- A 开始遥操，X 停止遥操并过渡回站姿。
- 打开 `http://localhost:8080`，在“录制 / Recording”面板等待空闲状态。一段的顺序是：先按 A 开始遥操，过渡结束并站稳后再按 B 开始录制；执行任务后按 Y 停止并保存，随即按 X 回站姿，不必等保存结果。
- Y 停止并保存，网页突出显示状态、录制时长及固定提示“B 开始录制，Y 停止并保存”，保存成功显示“已保存”。
- 任务、Session、保存路径在默认折叠的“详情”中；错误和缺失话题仅在发生时显示。断连显示状态未知，不代表录制已停止。
- 面板只展示信息，开始/停止使用 B/Y；终端仍保留完整状态日志。

按键先松开再按下，长按不会重复创建录制。同时按 B/Y 时停止优先。
启动中按 Y 会取消启动，这段数据可能标记 incomplete；保存中不接受新开始。
`saved` 表示文件收尾完成，缺失话题仍需检查终端提示。

A/X 与录制独立。退出 teleop 不自动停止 RP1 录制，应先按 Y 并等待终端出现 idle、result=saved。
连接中断代表状态未知，不代表已经停止；开始超时不会自动新建请求，Y 可按已知请求 ID 停止。
本阶段提供遥操、B/Y 录制控制及网页录制信息，不包含 SCP 拷贝、MCAP/Rerun 离线查看。

原 `run_local.sh` 和 `teleop_ros2_28dof.yaml` 保持原行为；两个入口选择一个运行，不要同时启动。
