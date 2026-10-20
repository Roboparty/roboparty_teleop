# rp_teleop

RoboParty 全身与灵巧手遥操项目。当前完成第一阶段：28 自由度 RP1 身体与
rphand 双手的目标可视化、姿态检查和最小运行时。

本目录是完整项目边界，可以整体搬出旧仓库独立开发，不需要旧项目的 Python 包、
虚拟环境或资源目录。Python 包名为 `rp_teleop`，安装分发名为 `rp-teleop`。

## 开始使用

开发环境使用 Python 3.10（当前验证版本 3.10.16），由 `.python-version` 指定。
在本目录执行：

```bash
uv sync --locked
uv run --locked python scripts/preview.py --port 8081
```

浏览器打开 http://127.0.0.1:8081。提供双手预设、逐关节调节、循环动画和视角切换。
Ctrl+C 停止服务；其他机器访问时传入 `--host 0.0.0.0`，使用开发机 IP 和实际端口。

只读预览与测试：

```bash
uv run --locked rp-teleop --config configs/teleop/preview.yaml
uv run --locked python -I -m pytest -q
```

同一入口也可以通过 `python -m rp_teleop --config ...` 调用。安装后可从任意目录
执行 `rp-teleop --config /绝对路径/configs/teleop/preview.yaml`；脚本的默认配置
相对于脚本本身定位，不依赖当前工作目录。
测试使用 Python `-I` 隔离模式，避免当前终端的 `PYTHONPATH` 或用户 site-packages
注入 ROS 等额外插件；测试导入的是独立环境中安装的本项目。

## 目录

```text
rp_teleop/
├── pyproject.toml / uv.lock     独立依赖与安装入口
├── src/rp_teleop/               Python 运行时与可视化
├── configs/                    启动、机器人和手部配置
├── assets/                     自带身体与双手模型、来源记录
├── scripts/                    开发用姿态检查
├── tests/                      精简测试
└── docs/                       需求、架构与开发说明
```

外围资源通过配置引用，不打进 Python wheel；独立部署请携带整个项目目录，或另行
提供 configs/assets。源码发行包包含这些外围文件。
未来第三方求解器接入时再增加 `third_party/`，当前不依赖 DexPilot 或旧 `dexhand`。

开发期间由外层仓库统一管理 Git；本目录有自己的 `.gitignore`，不创建嵌套 `.git/`。
整体搬走后可直接初始化独立仓库。

## 文档与边界

- [阶段交接与下一阶段入口](docs/HANDOFF.md)
- [开发与姿态检查](docs/DEVELOPMENT.md)
- [架构及五阶段路线](docs/ARCHITECTURE.md)
- [整体需求](docs/REQUIREMENTS.md)

当前预览不连接设备、不发布机器人指令。腕部安装变换是可调初值，尚未完成实机标定；
手部 counts 映射和模型限位也不代表经过标定的硬件控制范围。
