# WBC v6 录制接口快照

来源为本机 `/opt/repo/work/rp1_deploy_wbc` 的 `origin/dexhand` 分支。
固定提交为 `cd97f9fdb58db0c24c79023cfccd50b36d677d1e`。
只保留消息和服务定义，用于验证 App 探针与遥操录制客户端的字段契约。
这些文件没有包含录制器实现，也不代表已通过真实机器人采集测试。

2026-12-18 真机核验时，这五个定义的 SHA256 与连接板端 `rp1_deploy_wbc` 中对应定义一致。`interfaces/capture_recorder/` 是供采集电脑构建的正式接口包，测试会逐项核对字段契约。
