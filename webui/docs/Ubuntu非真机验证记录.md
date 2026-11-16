# Ubuntu 非真机补充验证（2026-11-13 至 2026-11-16）

**历史过程记录。最新状态以 [非真机收尾验证](非真机收尾验证.md) 为准。** 2026-11-16 后续已从相邻已有 WBC 仓库提取 schema 6 录制器，完成两次干净构建与真实离线录制→回放；回放专项现为 10 passed，默认 WebUI 为 130 passed / 19 skipped。下文保留先前阻塞与排查过程，不代表当前仍缺源码、Qt 或构建许可。

## 前一阶段结论（历史，非最终状态）

**当前本机具备依赖的非真机测试已完成，发现的 WebUI 适配问题已修复；阶段二仍有外部依赖阻塞，不宣称全部通过。**

- 真实回环 SSH：8 项通过，含浏览器下载、失败提示、删除取消/确认。
- 回放缓存：修复后 9 项通过；页面分别显示缓存冲突/SDK 解码失败及日志路径，清缓存确认后由原 CLI 重建，真实 Viewer 启动/停止已验证。
- 终端契约新增 27 项、浏览器设置新增 8 项，加上数据清理竞态 1 项；WebUI 默认全量 **130 passed、18 skipped**，跳过项均有独立补测（8 SSH + 9 缓存 + 1 配置）。
- Jazzy 录制 ROS：补齐真实 `capture_recorder` 接口后 **1 passed**，历史缺模块失败已解除；只证明真实 ROS 通信和核心状态流转，不证明真实录制器落盘。
- PICO cp312 SDK：已构建并在独立网络命名空间导入，24 个必需函数检查通过；PC Service 配置仍因缺 Qt6 失败，未启动服务或调用 SDK 设备功能。
- 修改仅限 WebUI 展示、校验、进程管理和测试；本轮未修改 `rp_teleop` 源码、原配置、锁文件。未连接真机、未操作现场录制。已分三批本地提交适配修复与测试，未推送；依赖验证脚本与本文档仍在整理。

## 安全与测试边界

- SSH 服务使用 AsyncSSH 2.23.0，客户端为本机真实 OpenSSH，传输为真实 rsync；不是 OpenSSH sshd 的部署验收。
- 仅监听 `127.0.0.1:18092/18222/18223`，使用临时生成的主机密钥和客户端密钥，`ssh -F /dev/null`，禁用用户 SSH agent 和全局 known_hosts，**不改 `~/.ssh`**。
- `cli.py` / `transfer.py` 原样复制到临时 project，只为了满足生产 worker 对配置位置的约束。真实 DataService → JobManager → worker → OpenSSH → 远端 Python/rsync 链路未替换为模拟返回值。
- 临时 `/tmp/rp-webui-ssh-*` 下包含测试远端、本地下载及缓存。2 MiB `.mcap` 为传输字节样例，**不是可回放的录制**。
- 测试控制台保留模拟遥操/设备服务，只有数据服务接到真实回环链路，因此截图仍显示“模拟模式”。不代表连接机器人，也不代表数据操作仍为 mock。
- ROS 检查使用清洁环境、localhost、domain 166、Fast DDS、空静态 peers，未连接设备。

## 受控 SSH：8 passed

文件：[测试服务](../dev/ssh_integration_server.py)、[集成测试](../tests/test_ssh_integration.py)。

| 用例 | 实测结果 |
| --- | --- |
| 远端列表、残留部分文件续传、完整 SHA256 校验、重复下载 | 通过；下载完成后由 `.incoming` 提升到 `raw` |
| 本地已有不同内容 | 拒绝覆盖，原文件保留 |
| 未知主机密钥 | 严格拒绝，日志含 `Host key verification failed` |
| 主机密钥变化 | 严格拒绝，日志含 `REMOTE HOST IDENTIFICATION HAS CHANGED` |
| 不被接受的客户端密钥 | 认证失败，不弹交互密码提示 |
| 远端拒绝执行（受控注入退出码 13） | 返回失败，保留旧列表；不是远端 Unix ACL 配置验收 |
| SSH 握手无响应 | ConnectTimeout 生效，恢复后可重新刷新 |
| 整体任务超时 | 状态 `unknown`、提示“结果待确认”、本机进程/请求清理，后续刷新成功 |
| 远端删除 | 文件指纹变化拒绝、页面凭证绑定；重新预览后仅删除目标远端目录，本地 raw/cache 及旁边 sentinel 保留 |

表格包含同一测试内的多个断言，pytest 共 8 项。续传使用预置部分文件，不宣称覆盖每一种中途断网时序。整体超时只证明本机清理，不能保证已送达的远端操作撤回。

第一次集成执行为 7 passed、1 failed，原因是测试 SSH 包装器只识别 `user@host`，未识别 rsync 传入的 `-l user host`；修正测试设施后 **8 passed in 6.89s**，没有修改生产传输代码。

### 浏览器实测

通过应用预览工具启动测试服务，在真实页面执行：

1. 远端刷新，显示 `ssh_linux_fixture`，2.0 MiB、已保存。
2. 下载完成，切换本机列表确认存在。
3. 注入未知主机密钥后刷新失败，页面显示“数据 worker 执行失败；日志：…（当前为上次结果）”，旧列表保留。
4. 恢复密钥后刷新成功。
5. 删除预览 → 取消，文件仍在；再次预览 → 确认，远端目标消失。
6. 本机下载副本及远端旁边 sentinel 保留；页面 JavaScript error 为 0。

日志保存在 `webui/logs/ssh-integration-20261113/`（忽略文件）。截图保存在同目录。

### 复现

以 `.claude/launch.json` 的 `webui-ssh-integration` 启动预览；其命令等价于：

```bash
env -u PYTHONPATH uv run --project webui --locked --with asyncssh==2.23.0 python webui/dev/ssh_integration_server.py
```

待服务就绪运行（测试不自行启动服务）：

```bash
env -u PYTHONPATH RP_WEBUI_TEST_SSH=1 uv run --project webui --locked python -m pytest -c webui/pyproject.toml webui/tests/test_ssh_integration.py -v --tb=short
```

不要在浏览器已删除主样例之后复跑测试：应重启测试服务生成新临时样例。正常退出由脚本清理临时根目录；应用预览工具强制停止时可能跳过 finally。本轮停止后已确认 3 个监听端口关闭、服务 PID 消失，并核对 fixture 配置后清理两次运行的临时目录、临时密钥与状态文件；日志已提前复制保留，不触碰真实录制目录。

## 回放缓存：修复后 9 passed

文件：[回放缓存集成测试](../tests/test_replay_cache_integration.py)。使用现有生成器创建临时有效 MCAP（H264、6 条消息/3 帧），真实执行生产 `replay_recording.sh --save-only` 和 Rerun 解码校验。

| 场景 | 当前实际行为 |
| --- | --- |
| 有效缓存 | `Using cache`，内容及 mtime 不变 |
| 老 signature 仅多出不同 source 路径 | 兼容复用，不重建 |
| cache_version、preview_width 不匹配或 RRD 摘要损坏 | 拒绝旧缓存，提示 `Output exists but is incomplete or has different inputs/options` / `choose --output NEW_DIR`；不自动重建 |
| 换新 output 目录 | 成功重建，旧缓存及原始录制不变 |
| RRD 版本头故障注入为 0.1.0，更新缓存摘要保持内部一致 | save-only 接受缓存，但真实 `rerun rrd verify` 拒绝：incompatible |
| RRD 版本头故障注入为 99.0.0 | save-only 接受；decoder 成功但给出 newer-version warning |
| 通过真实 WebUI service/worker 触发旧缓存失败，两次重复 | 原始录制、缓存不变，busy 清除，进程/请求文件清理，后续 worker 可重新取得 flock |

**已修复 WebUI 适配：** worker 先调用原 `replay_recording.sh --save-only`，再调用当前环境的 `rerun rrd verify`，最后仍通过原回放命令启动 Viewer。不重写录制解析、缓存签名或转换逻辑，不自动删除缓存。原 CLI 单独运行的行为保持不变。

- 缓存冲突与 decoder 拒绝以固定错误码回传，页面显示对应中文说明、明确操作建议及结构化日志路径，原始输出仅在日志。
- 自然退出同样清理 worker/request/result；清理先捕获所属 generation 的路径，避免异步停止误删新任务文件。
- 页面使用真实 MCAP/worker 验证：旧签名错误、0.1.0 header 解码错误、确认仅清缓存、重新回放成功、Viewer HTTP 可达、停止后 9090/9876 端口释放。测试服务器 `webui/dev/replay_integration_server.py`，端口 18093；日志 `webui/logs/replay-browser/`。
- 无法解码的缓存被阻止启动 Viewer，测试确认不误报 ready。header 注入仍不等于完整历史 SDK/Arrow 跨版本矩阵。

本轮发现 `.venv-replay` 仍为 Python 3.10，已按现有锁文件同步为 Python 3.12.3、rerun-sdk 0.33.1，只改变被忽略的虚拟环境。

```bash
env -u PYTHONPATH RP_WEBUI_REPLAY_INTEGRATION=1 rp_teleop/.venv-replay/bin/python -I -m pytest -c webui/pyproject.toml webui/tests/test_replay_cache_integration.py -q -ra
```

修复后缓存集成 **9 passed**；与原回放两个测试文件合跑 **26 passed in 10.67s**（9 + 17）。

## 终端契约与展示修复

新增 `test_terminal_contract.py`：**27 passed**。真实核心环境执行 CLI argparse、四种配置 LiveConfig 加载/逐项对照、keyboard_worker stdin 按键 A/X/E/B/S/C/N/F/R/Esc；真实本地进程组测试退出升级；启动脚本参数及演示隔离验证。

修复仅在 WebUI：
- 非零退出不再因“用户点了停止”而显示正常成功。
- 停止请求同步进入 stopping，旧清理未完成不允许重启；组长先退出时仍清理持有管道的后代进程组。
- 核心 `publication-revoked` 日志显示发布关闭，不虚构机器人录制已保存。
- 四项启动开关拒绝字符串/数字/null，避免 `bool("false")` 意外打开选项。
- 新浏览器默认发布/录制关闭，与核心 CLI 一致；保留已存的有效布尔选择。损坏 JSON/不可用 localStorage 不再导致页面无法初始化；8 项 Node 执行测试通过。

本轮真实浏览器演示：默认发布/录制关闭，pn_demo 禁用录制，4 worker 全就绪；点击 X 后核心日志记录 `source=keyboard action=X result=applied ... E=False`；Esc 后 publication-revoked、页面“遥操已结束”，8083 释放。日志 `webui/logs/teleop_20261113_185843_pn_demo.log`。

Mock 浏览器设备检查/启动/停止、PN 标定成功/退出通过。一次将模拟“停止机器人”和“启动遥操”在同一驱动步骤提交，触发预期 409 冲突保护；按顺序重做后成功，不把该 HTTP 拒绝称作页面脚本异常。真实演示及回放页面无控制台错误。

## Jazzy 录制接口：1 passed（2026-11-16）

文件：[接口构建脚本](../dev/capture_interface_check.sh)、[隔离验证脚本](../dev/jazzy_recording_check.sh)。

- 历史失败：未提供 overlay 时显式测试 **1 failed in 0.13s**，原因是 `ModuleNotFoundError: capture_recorder`。历史日志保留在 `webui/runtime/jazzy-recording-check.MRPYHozd/`，不是当前结论。
- 用户许可后获取真实 `Roboparty/roboparty_capture@f528775d15a81769df45d73913fbc3d20738e029`，仅构建 `src/capture_recorder`；没有生成假接口或修改核心。
- 中文绝对路径导致 rosidl/CMake 截断 IDL 路径；ASCII 符号链接仍被 realpath 还原，第二次同样失败。最终通过私有 user/mount namespace 将 runtime bind mount 到 ASCII 路径，构建与测试在同一命名空间执行，成功。
- 清洁环境：Python 3.12.3、ROS Jazzy、Fast DDS、localhost、domain 166、空静态 peers。保留 ROS/colcon 所需环境路径，不使用 Python `-I`。
- 原测试 `test_robot_recording_ros_roundtrip_without_target_publication` **1 passed in 0.52s**，JUnit 为 tests=1、failures=0、errors=0、skipped=0，pytest exit=0。
- 验证真实 ROS 服务/消息传输、重复开始/停止请求合并、recording → saving → saved、无机器人控制目标发布及退出。服务端是测试内的录制替身，**不代表真实 recorder 写 MCAP 或文件可回放**。
- `ROS_LOCALHOST_ONLY` 弃用警告仍存在；日志明确其生效、覆盖新 discovery 参数，未把警告隐藏。

本机已有源码时的构建与测试入口（会重新构建，不是只读检查）：

```bash
bash webui/dev/capture_interface_check.sh "$PWD/webui/runtime/capture-source.7W5Yx17c"
```

证据：`webui/runtime/jazzy-recording-check.wznO2wGM/check.log` 与 `junit.xml`。构建产物位于 `webui/runtime/jazzy-interfaces/`；这些均为忽略文件，不随提交分发。挂载外复用检查此前被用户中止；2026-11-16 继续任务后已在正常宿主环境加载该 setup 重跑原 ROS 测试，**1 passed in 0.52s**，日志/JUnit 位于 `webui/runtime/jazzy-recording-check.6WQjT5fD/`。这证明当前产物无需重新挂载即可使用，不等于任意机器上可复制安装产物。

### 录制文件格式边界

固定 capture 提交的 `src/capture_recorder/scripts/recorder.py:182` 写入 `schema_version=5`；当前 `rp_teleop/src/rp_teleop/recording/replay.py:311` 明确要求 `schema_version=6`（H264 VideoPacket）。这是源码核对结论，尚未补跑该录制器实际输出到 WebUI 回放拒绝的端到端测试。不能用接口通信通过推断录制/回放兼容，也不能由前端改写格式或绕过核心校验。

## 本轮回归汇总

| 项目 | 当前实跑 |
| --- | --- |
| WebUI 默认全量 | **130 passed、18 skipped、1 warning** |
| 独立真实配置加载 | **7 passed** |
| SSH opt-in | **8 passed** |
| 回放缓存 opt-in | **9 passed**（含修复后的中文提示、日志、decoder 拒绝） |
| 原项目完整回归 | **229 passed、3 skipped** |
| 独立回放 `test_replay.py` + `test_smooth_recording.py` | **17 passed** |
| Jazzy 录制 ROS opt-in | **1 passed**（真实接口、测试内录制服务） |
| PICO SDK 构建/链接/隔离导入 | **通过**，24 个必需函数存在；未调用设备功能 |
| PC Service CMake 配置 | **失败**：缺 Qt6Config.cmake，未构建/启动 |

WebUI 默认 18 个 skip = 1 个缺 NumPy 的配置项（独立 7 passed 中已补测）+ 8 个需启动受控服务的 SSH opt-in + 9 个需回放环境的 opt-in；后 17 项均已分别显式运行。warning 为原有 Starlette/httpx 弃用提醒。

原项目 3 个 skip = 2 个主环境缺回放依赖（独立环境已补跑）+ 1 个需显式隔离 ROS 的录制项（2026-11-16 补齐真实接口后独立 1 passed）。不同环境的专项覆盖存在交叉，不将这些计数简单相加为总测试数。

## PICO SDK 与 PC Service（2026-11-16 证据复核）

外部构建最初被 `Code from External` 策略拒绝，未绕过。用户随后明确许可“允许补齐并测试”：审阅已核对来源，仅在独立目录构建，不改核心、不连接设备、不使用 sudo。当前不再以“等待构建许可/没有源码”作为阻塞。

固定来源：

- 录制接口：[Roboparty/roboparty_capture](https://github.com/Roboparty/roboparty_capture)，提交 `f528775d15a81769df45d73913fbc3d20738e029`。
- 原生 SDK：[XR-Robotics/XRoboToolkit-PC-Service](https://github.com/XR-Robotics/XRoboToolkit-PC-Service)，提交 `85bac4dbc1fd5cef42c74a160d9c30aa3491f122`。
- 绑定：[Axellwppr/XRoboToolkit-PC-Service-Pybind](https://github.com/Axellwppr/XRoboToolkit-PC-Service-Pybind)，提交 `a7ae949849ef335f0fa7bbef1e741c5b35e2124e`。

已核对本地 checkout 的 HEAD 与上述版本一致。SDK 脚本：[sdk_build_check.sh](../dev/sdk_build_check.sh)，产物及证据位于忽略目录 `webui/runtime/sdk-check-hX0wto0M/`。

### 已通过的 SDK 范围

- 日志确认 Python 3.12.3、GCC 13.3.0、CMake 3.28.3、独立 build-deps 中的 pybind11 3.0.1；原生库及 cp312 绑定构建成功，没有安装进项目 venv 或系统。
- 绑定的 RUNPATH 为 `$ORIGIN`；`ldd` 无缺失依赖。
- Python `-I` 在独立 user/network namespace 内导入真实模块；脚本断言网络命名空间不同，当前命名空间接口仅 `lo`。
- 24 个必需函数均存在且 callable；未调用 SDK init、getter、回调注册或设备功能。4 个可选手/控制器时间戳函数缺失，核心已有缺省处理；这不证明实际设备数据行为正确。
- 复核 `logs/sdk-build-check.log` 中 PASS 标记与 `logs/binary-sha256.txt`；本次 `sha256sum -c` 两项均通过：
  - cp312 扩展：`3c8df7f2aafb6d7cfcc87d8bcd54469e8be02623bac77c32dac03f2857cfc085`
  - 原生库：`0138cd0855eb22202700886d9c1d7f7eab3b24eecb7f6afac27ae599c9078703`

### 未通过的 PC Service 范围

`service-configure.log` 确认 CMake 在 `find_package(Qt6 REQUIRED COMPONENTS Core5Compat)` 失败：找不到 `Qt6Config.cmake`。上游 README 指定 Qt 6.6.3。未下载 Qt、未构建或启动 PC Service，检测、重复启动和退出语义仍未验证；SDK 构建通过不等于服务可用。

### 脚本复核边界

三个依赖验证脚本已读审并通过 `bash -n`，本次未重跑外部构建。它们依赖事先审阅的本机源码目录，不是自动下载/安装器，也不代表已完成干净环境可复现性验收。SDK 脚本可能通过 uv 获取固定 pybind11 wheel；网络隔离仅用于模块导入阶段，不覆盖整个构建。SDK 校验 HEAD 不等于校验工作树未改动；重复运行会覆盖主日志、向 ldd 日志追加结果。再次构建前应保留已有证据并核对源文件，不盲目把脚本当成通用安装入口。

## 阶段二剩余事项

1. 明确 capture 录制格式与当前回放 schema 6 的版本匹配；补测真实录制器离线写文件及不兼容文件的端到端提示，不绕过核心格式检查。
2. 在确认依赖来源与隔离方案后补齐 PC Service Qt6 环境，验证检测、重复启动和退出；保持自动管理及真实遗留停录禁用。
3. 完成依赖脚本的干净重跑验收，再按用户要求单独提交脚本与文档。已有 schema 5 接口的挂载外 ROS overlay 复用已通过；WBC schema 6 依赖尚未构建。

已发现的回放提示/解码检查和终端适配问题已修复并验证；剩余阻塞不能通过前端自行发明接口或更改核心逻辑绕过。

真实机器人网络、启停脚本、标定、跟随、现场录制落盘及设备行为不属于本轮通过范围。

## 继续验收：兼容来源与权限阻塞（2026-11-16）

- 根据本项目 PN-Link SOP 的 WBC 部署来源，查询公开分支找到真正匹配的采集实现：[rp1_deploy_wbc 的 dexhand 分支](https://github.com/Roboparty/rp1_deploy_wbc/tree/758060a28850d8a358b5542e0c9e0420fb8d3cbf/src/capture_recorder)，固定提交 `758060a28850d8a358b5542e0c9e0420fb8d3cbf`。
- 其 `docs/capture_cn.md` 明确 schema 6、H264 VideoPacket、VectorSample；CMake 同时生成这些消息。与 schema 5 的 roboparty_capture 是不同实现，不应修改旧元信息冒充兼容。
- 文档支持 `ego_enabled=false` 的无设备录制，但构建仍要求 Orbbec SDK、ROS C++/rosbag2/MCAP 及 nlohmann-json。需要先审阅固定源码及依赖安装器，再单独构建采集包；不得运行机器人组合启动脚本或含 sudo 的系统安装入口。
- 尝试将固定 WBC 源码获取到新的 runtime 目录时，工具权限分类器拒绝，未改用其他工具/代理绕过。尚未下载成功、构建或完成真实 schema 6 录制到回放验证；等待允许该受控获取/构建操作。
- 随后的部分命令遇到权限分类模型临时超时，与产品或测试失败无关；未将其记录为测试通过。

## 提交与清理状态

已在 `dev/webui` 分三批本地提交，未推送：

- `a5f4bf1`：终端选项、停止状态与进程清理。
- `9eba2b7`：回放诊断与缓存解码预检。
- `479fa0b`：隔离 SSH 数据链路集成测试。

进度文档、三个依赖验证脚本及本机 `.claude/` 配置尚未提交；本次收尾没有新增提交。原 `rp_teleop` 相对 HEAD 无改动。

此前测试结束时四个控制台已停止，18090–18093、18222/18223、8083、9090/9876 已确认无监听；自建 SSH/回放临时数据及密钥已清理，诊断日志保留在 webui/logs。本次只读复核没有启动服务。最终截图工具曾两次渲染超时，未伪造截图；修复效果以实际 DOM 状态、HTTP Viewer 可达和生产进程日志取证，上一轮 SSH 截图仍保留。
