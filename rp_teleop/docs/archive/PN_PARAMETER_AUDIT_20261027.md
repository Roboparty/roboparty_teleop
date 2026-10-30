# PN runtime parameter audit

> 历史档案，2026-10-30 归档。下文按原记录保留，包含当时的计划、参数、测试结果与路径，
> 不作为当前操作手册或完成承诺。现行行为见[运行手册](../OPERATIONS.md)、
> [重定向](../RETARGETING.md)和[状态](../STATUS.md)。文中源码路径以项目根目录为基准；
> /tmp 和外部项目路径仅用于追溯，不保证新环境可用。

Historical snapshot from 2026-10-27. Current contracts are in [ARCHITECTURE.md](../ARCHITECTURE.md).
2026-10-30: the unused PNBodyAdapter.source_tpose copy was removed. The fixture
generator reads the original demo's adapter, so its historical data is unaffected.

Date: 2026-10-27. Scope: the current working-tree `pnlink.yaml` ->
`pn.yaml` -> `pn_axis_to_rp1_28dof_current.json` live body path.
This is a cleanup inventory, not a deletion patch. Calibration provenance,
tests, offline tooling, and PICO consumers must be checked before removal.

## Fields not consumed by the PN runtime

| Location | Fields | Notes |
| --- | --- | --- |
| Session `source` | `control_hz` | Loaded and validated; PN source loop uses `source_hz`. PICO uses this field. |
| Session `source` | `buttons` | PICO button mapping; not used by the PN source worker. |
| Calibration top level | `robot_root_name`, `human_root_name`, `ground_height`, `human_height_assumption`, `human_scale_table` | Legacy GMR-style fields, not read by PNBodyAdapter/PNRetargeter. |
| Calibration top level | `use_ik_match_table1`, `use_ik_match_table2`, `ik_match_table2` | PN always constructs its tasks from table1, regardless of these flags. |
| `ik_match_table1` entries | indices 0, 3, 4 | Source name and position/orientation offsets are not read. Robot body keys and indices 1/2 (costs) ARE used. Actual mapping is in `source_calibration`. |
| `solver` | `reference_task_tracking` | Not read by the PN solver. |
| `source_calibration.position_rules`, segment rules only | `source_direction_tpose`, `source_length_m`, `reference_delta_m` | Runtime uses measured segment direction, `target_length_m`, and `cad_residual_m`. Offset rules DO use `reference_delta_m`. |
| `source_calibration.target_frames` entries | `robot_reference_position_m`, `robot_reference_rotation_wxyz` | Runtime uses `position_rule`, `source_joint`, and `orientation_offset_wxyz` instead. |

## Loaded but not used for computing targets

`source_calibration.source_tpose_world` is read into `PNBodyAdapter.source_tpose`,
but that attribute has no subsequent runtime consumer. Removing the JSON key
today would still fail construction; remove or change the loader first.
The offline fixture generator `tests/fixtures/generate_pn_reference.py` also
uses `solver.adapter.source_tpose`; preserve or migrate that consumer.

Other calibration records not read by the current body runtime include:
`source_name`, `source_pose_definition`, `source_axes`, `native_axes`,
`native_to_canonical_matrix`, `source_parents`,
`source_tpose_local_rotation_wxyz`, `actor_median_lengths_m`, `length_provenance`,
`source_ankle_height_m`, `robot_model_path`, `robot_tpose_definition`,
`robot_joint_names`, `robot_tpose_joint_angles_rad`, `robot_tpose_world`,
`robot_sole_offsets_local_m`, `mapping_profile`, `mapping_definition`,
`anthropometric_root_position_scale`, `root_position_scale_method`,
`root_transform`, `orientation_transform`, `target_adapter_required`,
`limitations`, and `standard_tpose_verification`.

These are largely provenance/documentation. Prefer separating metadata from
runtime settings over deleting useful calibration evidence. In particular,
the native-axis matrix used at runtime is a Python constant, not this JSON
record. The robot model path comes from `pn.yaml`, not this JSON record.

## Conditional settings: not dead parameters

- `pn.body.position_scale`: with `local=true, native_axes=true`, conversion
  uses the fixed native cm-to-m conversion. This field is validated but does
  not scale body positions. It works for local non-native input. With
  `local=false`, input is already treated as world metres/canonical axes.
- `contact.enabled=false`: contact thresholds, anchor release, contact costs,
  and `solver.stance_root_position_cost` do not affect support behavior.
  Raw foot heights/speeds are still computed for diagnostics, including
  `source_floor_height_m` and `source_sole_offsets_local_m`.
- `output_limits.joint_acceleration_enabled=false`: joint acceleration limits
  are still loaded/validated but do not constrain hinge acceleration or the
  hinge braking envelope. Root acceleration limits remain active.
- `collision_enabled=false`: collision avoidance is not constructed.
- `torso_compensation.enabled=false`: pitch compensation is zero, but
  `pitch_limit_deg` is still loaded/validated.
  The selected current calibration explicitly sets `enabled=false`; the
  Python fallback is `true`. The earlier conversational description of the
  selected profile as enabled was incorrect.

## Relevant implementation

- `src/rp_teleop/sources/pnlink.py`: SDK local poses and PN sampling loop.
- `src/rp_teleop/processors/pn_geometry.py`: native axes/units and local FK.
- `src/rp_teleop/processors/pn_body.py`: calibration mapping and torso pitch.
- `src/rp_teleop/processors/pn_solver.py`: IK task construction and constraints.

No runtime configuration or behavior was changed by this audit.
