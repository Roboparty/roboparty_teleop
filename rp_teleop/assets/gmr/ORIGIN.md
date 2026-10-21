# GMR 参数来源

`xrobot_to_rp1_28dof.json` 原样迁入自旧仓库同名 `assets/gmr/` 文件。
选择依据为 `scripts/rp1_deploy/run_local.sh` 默认部署配置，迁入日期 2026-10-20。
参数与 RP1 28 自由度 MJCF 配套；未重新标定。

求解器使用独立声明的 YanjieZe/GMR 依赖，固定提交
`bb1bbe40774794fceb2a7c579a3464a28e68c844`，上游许可证 MIT，由依赖发行包携带。
新项目不运行时导入旧仓库代码。身体对齐算法迁自旧项目
`unified_teleop/processors/body_alignment.py`；算法逻辑保留，进程与候选包装独立实现。

参数和机器人资源归原提供方所有；原参数目录未提供独立许可证，本记录不新增授权。
