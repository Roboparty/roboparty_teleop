# RP1 身体模型来源

第一阶段模型来自旧 `roboparty_teleop` 仓库的
`assets/robots/rp1_description/urdf/rp1.urdf` 与同目录下的 `meshes/`。
复制日期：2026-10-20。URDF 和 mesh 原样复制，旧项目文件保留。

当前使用 28 自由度模型；站立姿态来自旧项目的
`configs/rp1_deploy/teleop_ros2_28dof.yaml`，已按关节名整理到新项目配置中。
新项目运行时只读取本目录中的资源，不引用旧仓库路径。

第二阶段（2026-10-20）另原样迁入旧仓库
`assets/robots/rp1_description/mjcf/robot_28dof.teleop.xml`。
其引用的 29 个 mesh 均使用本目录内已有资源；GMR 已实际加载并验证 35 维 qpos
及 28 关节名称集合。URDF 腕部安装配置未因此改变。

这些资源归原提供方所有。本文件记录来源，不新增或推定资源许可证；
所复制的源模型目录未附带独立 LICENSE 文件。
