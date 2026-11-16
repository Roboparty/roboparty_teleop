# PC Service 隔离构建与生命周期验证

状态：2026-11-16 在 Ubuntu 24.04 非真机环境完成构建与验证。源码固定、Qt 依赖隔离获取，服务只在仅 `lo` 的用户+网络命名空间中启动。最新一次运行 `run_id=20261116T053942Z-613078`，生命周期检查 **7/7 passed**，停止后端口、进程和临时目录均已清理。

本文只记录可复现步骤、关键摘要和安全边界；完整过程日志保留在 `webui/runtime/pc-service-check-H71bKMmg/`，不在文档中堆砌。

## 1. 范围与安全边界

- 对象是 XRoboToolkit-PC-Service 的 `RoboticsServiceProcess`，**不修改上游源码**。
- 不使用 `sudo`、不做系统级安装；源码、Qt、构建、运行目录和日志全部位于 `webui/runtime/pc-service-check-H71bKMmg/`（`runtime/` 已被 git 忽略）。
- 无 PICO 真机，不连接设备，不验证设备发现或数据链路。
- 服务只在 `unshare --user --map-root-user --net` 内启动，网络接口仅 `lo`；HOME 与 `XDG_*` 指向本次 run 的隔离目录。
- `TMPDIR` 使用独立的短路径 `/tmp/rp-pc-*`（0700），仅用于满足 Unix socket 路径长度限制；结束时只删除本脚本创建的那一个目录。
- 所有验证服务均由 `preview_start` 管理，不手工常驻；WebUI 自动管理 PC Service 仍保持关闭。

## 2. 固定源码

来源为此前已下载到 runtime 的 SDK 仓库 `webui/runtime/sdk-check-hX0wto0M/native`，固定 commit：

```text
85bac4dbc1fd5cef42c74a160d9c30aa3491f122
```

使用 `git archive` 只导出构建所需路径，避免工作树中已修改的 SDK 静态库混入：

```bash
RUN="$PWD/webui/runtime/pc-service-check-H71bKMmg"
SRC_REPO=webui/runtime/sdk-check-hX0wto0M/native
COMMIT=85bac4dbc1fd5cef42c74a160d9c30aa3491f122

git -C "$SRC_REPO" archive --format=tar --prefix=src/ "$COMMIT" -- \
  RoboticsService/CMakeLists.txt \
  RoboticsService/CommonUtils \
  RoboticsService/DeviceConnectionManager \
  RoboticsService/Business \
  RoboticsService/PXREAGRPCServer \
  RoboticsService/PXREAService \
  RoboticsService/RoboticsServiceProcess \
  RoboticsService/Redistributable/linux/grpc \
  RoboticsService/Redistributable/linux/openssl \
  RoboticsService/Redistributable/linux/setting.ini \
  > "$RUN/src.tar"

tar -xf "$RUN/src.tar" -C "$RUN"
```

`src.tar` 摘要：

```text
8a90959b9e2118c2e2c3d60e2ef5144898b9c07e2ab9c1ea372b23c131d3419e  src.tar
```

源码快照约 122M；`Redistributable/linux/grpc/lib` 下 109 个静态库全部存在，无需外部 gRPC 下载。`Redistributable/linux/openssl` 已随源码提供。

## 3. Qt 6.6.3 最小依赖

使用 `aqtinstall==3.3.0` + Python 3.12.3 虚拟环境，只取官方 Qt 6.6.3 `gcc_64` 的最小归档：

- `qtbase`（19M）
- `icu`（7.5M）
- `qt5compat`（409K）

归档合计约 27 MiB（26.6 MiB）。Qt 解压后约 146M。`qt5compat` 仅用于 `QTextCodec`；项目实际使用 Qt6 Core、Network、Core5Compat。

工具准备：

```bash
RUN="$PWD/webui/runtime/pc-service-check-H71bKMmg"
export UV_CACHE_DIR="$RUN/uv-cache"
uv venv --python /usr/bin/python3.12 "$RUN/tools/venv"
uv pip install --python "$RUN/tools/venv/bin/python" \
  --only-binary :all: 'aqtinstall==3.3.0'
```

获取 Qt（架构名是 `gcc_64`，不是 `linux_gcc_64`；`-k` 保留下载归档，`-d` 指定归档目录）：

```bash
AQT="$RUN/tools/venv/bin/aqt"
mkdir -p "$RUN/Qt" "$RUN/Qt-archives"

"$AQT" install-qt linux desktop 6.6.3 gcc_64 -O "$RUN/Qt" \
  --archives qtbase icu -k -d "$RUN/Qt-archives"

"$AQT" install-qt linux desktop 6.6.3 gcc_64 -O "$RUN/Qt" \
  --modules qt5compat --noarchives -k -d "$RUN/Qt-archives"
```

验证：

```bash
"$RUN/Qt/6.6.3/gcc_64/bin/qmake" -query QT_VERSION   # 6.6.3
```

注意 `moc`、`rcc` 位于 `Qt/6.6.3/gcc_64/libexec`，不在 `bin/`；CMake 会自行找到。

## 4. 构建

实际环境：CMake 3.28.3、GCC 13.3.0、Qt 6.6.3，Release 构建：

```bash
RUN="$PWD/webui/runtime/pc-service-check-H71bKMmg"
QT="$RUN/Qt/6.6.3/gcc_64"

cmake -S "$RUN/src/RoboticsService" -B "$RUN/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_PREFIX_PATH="$QT" \
  -DQt6_DIR="$QT/lib/cmake/Qt6" \
  -DBUILD_LIB_PATH:STRING="$QT"

cmake --build "$RUN/build" --parallel 2
```

产物在 `src/RoboticsService/bin/`：`RoboticsServiceProcess`、`libPXREAGRPCServer.so`、`libBusiness.so`、`libCommonUtils.so`、`libDeviceConnectionManager.so`、OpenSSL 库和 `setting.ini`。主要摘要：

```text
a36ad65bde47b1ed2299f8a81ce0b52e57c87167bb9437b778700d2ec56d4067  RoboticsServiceProcess
```

`ldd` 无缺失项；构建目录约 31M，bin 约 36M。完整摘要、动态依赖和构建日志见 `logs/` 根目录。

## 5. 隔离生命周期验证

入口脚本：`webui/dev/pc_service_check.py`。由 `.claude/launch.json` 中的 `webui-pc-service-check` 配置交给 `preview_start` 管理，外层只在 `127.0.0.1:18095` 提供只读状态页。

内层隔离：

- `unshare --user --map-root-user --net`，仅启用 `lo`；
- HOME、`XDG_DATA_HOME`、`XDG_CONFIG_HOME`、`XDG_CACHE_HOME`、`XDG_RUNTIME_DIR` 位于 `isolated/<run_id>/`；
- `TMPDIR` 为 `/tmp/rp-pc-*`，权限 0700，运行结束后只删除本脚本创建的目录。

### 关于 `QLocalServer::listen: Unknown error 22`

旧夹具把 `TMPDIR` 放在 runtime 的深层目录中，绝对路径为 122 字节，超过 Linux `sockaddr_un` 的 108 字节路径上限；Qt 的本地单实例 socket 因此监听失败，日志出现 `local server listen error: "QLocalServer::listen: Unknown error 22"`。这不是上游源码缺陷，也不是设备或 gRPC 问题。

改用 26 字节的 `/tmp/rp-pc-*` 后，同一构建再次运行：

- `local server listen error` 不再出现；
- 重复实例能连接首个实例（日志出现 `connnect to RoboticsServiceProcess_Single_Name ok.`）；
- 单实例拦截仍由 `QLockFile` 保证，重复实例退出码 0；
- `TMPDIR` 在运行结束时删除，`/tmp/rp-pc-*` 无残留。

### 检查项与结果

最新运行 7/7 通过：

1. `preflight`：Qt 6.6.3，服务二进制 sha256 正确；
2. `network_namespace`：内外 netns 不同，接口仅 `["lo"]`；
3. `first_readiness`：gRPC `127.0.0.1:60061` 就绪约 0.05s，设备 TCP `63901` 监听；
4. `duplicate_instance`：第二实例退出码 0、约 0.016s，首实例 PID 不变，单实例日志标记出现；
5. `sigterm_port_release`：SIGTERM 返回码 -15，端口立即释放，无残留服务进程，lockfile 保留；
6. `restart_after_stale_lock`：残留 lockfile 下重启成功，就绪约 0.05s；
7. `final_stop`：SIGTERM 返回码 -15，端口关闭，无残留进程。

服务没有 SIGTERM 处理器，因此 **SIGTERM 是 abrupt exit，不宣称优雅关闭或 deinit**。`preview_stop` 后已核验 18095/60061/63901 无监听、无 `RoboticsServiceProcess`/`unshare` 残留进程、无 `/tmp/rp-pc-*` 残留。

## 6. 日志与复现

每次运行使用唯一 `run_id`（UTC 时间戳 + 外层 PID），日志按 run 保留、不覆盖历史：

```text
webui/runtime/pc-service-check-H71bKMmg/logs/runs/<run_id>/
  lifecycle-result.json
  outer-status.json
  lifecycle-inner.log
  service-first.log
  service-duplicate.log
  service-restart.log
```

服务自身日志在：

```text
webui/runtime/pc-service-check-H71bKMmg/isolated/<run_id>/xdg-data/PICOBusinessSuitData/log/<date>.txt
```

本次验证的 run 目录：

```text
webui/runtime/pc-service-check-H71bKMmg/logs/runs/20261116T053942Z-613078/
```

构建证据（源码 commit、归档摘要、Qt 安装、CMake 配置、构建、二进制摘要、`ldd`）仍在 `webui/runtime/pc-service-check-H71bKMmg/logs/` 根目录。

复现方式：启动 `preview_start` 配置 `webui-pc-service-check`（端口 18095），完成后调用 `preview_stop`。不要直接手工启动服务；该配置已在 `.claude/launch.json` 中存在。

## 7. 未验证项

- 无真机，设备发现、UDP/TCP 数据链路、SDK 设备功能均未验证。
- 不验证优雅退出；SIGTERM 仅证明进程退出和端口释放。
- `QLocalServer` 已可在短 TMPDIR 下工作，但单实例保护的最终依据仍是 `QLockFile`。
- WebUI 自动管理 PC Service 未启用；本轮没有修改 `rp_webui` 或 `rp_teleop` 核心代码。
