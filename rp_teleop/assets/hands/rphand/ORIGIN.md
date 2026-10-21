# rphand 可视化资源

来源：本机 `/home/wsy/data/cwl/code/DH116S灵巧手/DH116S手册整理/` 中的厂家模型包
`附件/DH116S_URDF_MJCF_Files_2026_4_9/DH116S_URDF_MJCF_Files_2026_4_9/`。

- `left/`：来自厂家 `DH116S-L000-A1`，项目模型名为 `rphand_left`。
- `right/`：来自厂家 `DH116S-R000-A1`，项目模型名为 `rphand_right`。
- 导入日期：2026-10-20。统一重命名 URDF/CSV 文件、robot 名称及 mesh 包引用；
  不更改关节、限位、mimic 或 mesh。CSV 中的厂家零件编号保留，便于来源核对。
- 下载页：https://zcnrg1e5hv0a.feishu.cn/wiki/P8j6wreHCiWFgZk4YIAcvPpxnBf

这些资源归原提供方所有；本文件记录来源，不新增或推定资源许可证。
选取的模型目录未附带独立 LICENSE 文件。

当前预览采用 URDF 的线性 mimic；不使用 MJCF 的二次联动公式。
2026-10-21 从 `nyt/hand_demo/assets/{left,right}/hand.urdf` 补入五个固定指尖坐标系，
用于 DexPilot 的 `finger1_tip` 至 `finger5_tip` 目标。添加前已核对现有关节的 origin、
axis、limit、mimic 和父子链接一致；未修改这些已有参数或 mesh。
模型限位用于可视化和求解输出映射，不能视为已确认的硬件控制范围。
RP1 腕部安装初值位于 `configs/robots/rp1.yaml`，尚未实机标定。
