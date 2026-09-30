# PICO 按键（rp1_deploy）

使用 `./scripts/rp1_deploy/run_local_recording.sh` 启动：

- **右 A**：开始遥操，接受 VR / PICO 数据。
- **左 X**：停止遥操，100 帧过渡回默认站姿。
- **右 B**：开始录制。
- **左 Y**：停止录制并保存；启动中也可取消。

B/Y 由 `recording.enabled: true` 启用，录制入口默认已开启。按键先松开再按下，长按不重复触发，同时按 B/Y 时停止优先。
A/X 与 B/Y 独立，停止遥操不会自动停止录制。退出前先按 Y 并等待终端确认保存完成。
网页 `http://localhost:8080` 的“录制 / Recording”面板显示录制状态与保存信息。
详见 [录制流程](recording_workflow_zh.md)。
