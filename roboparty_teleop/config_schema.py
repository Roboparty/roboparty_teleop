"""Canonical JSON Schema (Draft-07) generator and CLI descriptor for teleop YAML configs.

Zero third-party runtime dependencies: uses only Python stdlib plus package constants
so the generated schema never drifts from code validation rules.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Mapping


SCHEMA_PATH = (
    Path(__file__).resolve().parent.parent
    / "configs"
    / "schema"
    / "teleop_config.schema.json"
)

_COMPONENT_DESCRIPTIONS: Mapping[str, str] = {
    "body": "人体全身 24 关节动捕骨架数据（PICO Body / PN-Link Body）。",
    "controllers": "VR 左右手柄位姿与按键输入（用于门控、急停恢复或手柄控灵巧手）。",
    "hands": "左右手 26 关节（PICO）或 20 关节（PN-Link）手部追踪数据。",
    "head": "头显 6-DoF 位姿数据（双臂 IK 头部中心重定位等场景使用）。",
    "motion_trackers": "外接人体/物体运动追踪器（Motion Trackers）数据。",
}

_CAPTURE_FIELD_DESCRIPTIONS: Mapping[str, Mapping[str, str]] = {
    "body": {
        "pose": "是否采集人体 24 关节位姿（位置 + 四元数 wxyz）；启用 body 组件时必须为 true。",
        "velocity": "是否采集人体关节线速度与角速度（依赖 pose: true）。",
        "acceleration": "是否采集人体关节线加速度与角加速度（依赖 pose: true）。",
    },
    "controllers": {
        "pose": "是否采集左右手柄 6-DoF 位姿（用于可视化或双臂 IK 腕部源）。",
        "trigger": "是否采集手柄扳机模拟量 [0, 1]（手柄控灵巧手需要）。",
        "grip": "是否采集手柄握持键模拟量 [0, 1]（手柄控灵巧手需要）。",
        "axis": "是否采集手柄摇杆二维坐标 [x, y]。",
        "axis_click": "是否采集手柄摇杆按压状态。",
        "primary": "是否采集手柄主按键（右 A / 左 X，用于安全恢复与急停）。",
        "secondary": "是否采集手柄副按键（右 B / 左 Y，用于门控解除或启用 recording 时的开始/停止录制）。",
    },
    "hands": {
        "pose": "是否采集左右手关节位姿（DexPilot 手部重定向与手部可视化需要）。",
        "active": "是否采集左右手追踪激活标志（active 布尔状态）。",
    },
    "head": {
        "pose": "是否采集头显 6-DoF 位姿。",
    },
    "motion_trackers": {
        "pose": "是否采集运动追踪器位姿；启用 motion_trackers 组件时必须为 true。",
        "velocity": "是否采集运动追踪器速度（依赖 pose: true）。",
        "acceleration": "是否采集运动追踪器加速度（依赖 pose: true）。",
    },
}

_CAPTURE_SAFE_DEFAULTS: Mapping[str, frozenset[str]] = {
    "body": frozenset({"pose"}),
    "controllers": frozenset({"pose"}),
    "hands": frozenset({"pose", "active"}),
    "head": frozenset({"pose"}),
    "motion_trackers": frozenset({"pose"}),
}

_PICO_TOPIC_DESCRIPTIONS: Mapping[str, str] = {
    "body_poses": "PICO 全身 24 关节位姿 ROS 2 话题名（geometry_msgs/PoseArray）。",
    "hand_left_poses": "PICO 左手 26 关节位姿 ROS 2 话题名（geometry_msgs/PoseArray）。",
    "hand_right_poses": "PICO 右手 26 关节位姿 ROS 2 话题名（geometry_msgs/PoseArray）。",
    "hand_left_active": "PICO 左手追踪激活状态 ROS 2 话题名（std_msgs/Bool）。",
    "hand_right_active": "PICO 右手追踪激活状态 ROS 2 话题名（std_msgs/Bool）。",
    "controller_left_pose": "PICO 左手柄位姿 ROS 2 话题名（geometry_msgs/PoseStamped）。",
    "controller_right_pose": "PICO 右手柄位姿 ROS 2 话题名（geometry_msgs/PoseStamped）。",
    "controller_left_joy": "PICO 左手柄按键与摇杆状态 ROS 2 话题名（sensor_msgs/Joy）。",
    "controller_right_joy": "PICO 右手柄按键与摇杆状态 ROS 2 话题名（sensor_msgs/Joy）。",
    "left_hand_poses": "左手关节位姿 ROS 2 话题名别名（对应 /pico/hand/left/poses）。",
    "right_hand_poses": "右手关节位姿 ROS 2 话题名别名（对应 /pico/hand/right/poses）。",
    "left_hand_active": "左手追踪激活状态 ROS 2 话题名别名（对应 /pico/hand/left/active）。",
    "right_hand_active": "右手追踪激活状态 ROS 2 话题名别名（对应 /pico/hand/right/active）。",
    "left_controller": "左手柄状态 ROS 2 话题名别名。",
    "right_controller": "右手柄状态 ROS 2 话题名别名。",
}


def _env_var_or_number(
    description: str,
    *,
    default: float | None = None,
    minimum: float | None = None,
    exclusive_minimum: float | None = None,
    maximum: float | None = None,
    nullable: bool = False,
) -> dict[str, Any]:
    num_branch: dict[str, Any] = {"type": "number"}
    if minimum is not None:
        num_branch["minimum"] = minimum
    if exclusive_minimum is not None:
        num_branch["exclusiveMinimum"] = exclusive_minimum
    if maximum is not None:
        num_branch["maximum"] = maximum
    branches: list[dict[str, Any]] = [
        num_branch,
        {"$ref": "#/definitions/envVarString"},
    ]
    if nullable:
        branches.append({"type": "null"})
    node: dict[str, Any] = {
        "description": description,
        "oneOf": branches,
    }
    if default is not None:
        node["default"] = default
    return node


def _matrix3x3_schema(description: str) -> dict[str, Any]:
    return {
        "type": "array",
        "description": description,
        "minItems": 3,
        "maxItems": 3,
        "items": {
            "type": "array",
            "minItems": 3,
            "maxItems": 3,
            "items": {"type": "number"},
        },
    }


def _vec3_schema(
    description: str, *, default: list[float] | None = None
) -> dict[str, Any]:
    node: dict[str, Any] = {
        "type": "array",
        "description": description,
        "minItems": 3,
        "maxItems": 3,
        "items": {"type": "number"},
    }
    if default is not None:
        node["default"] = default
    return node


def _build_component_fields_object(
    component: str, fields: tuple[str, ...]
) -> dict[str, Any]:
    safe = _CAPTURE_SAFE_DEFAULTS.get(component, frozenset())
    field_descs = _CAPTURE_FIELD_DESCRIPTIONS.get(component, {})
    return {
        "type": "object",
        "description": f"{_COMPONENT_DESCRIPTIONS.get(component, component)} 按字段精细开关对象。",
        "additionalProperties": False,
        "properties": {
            field: {
                "type": "boolean",
                "default": field in safe,
                "description": field_descs.get(
                    field, f"是否采集 {component}.{field} 字段。"
                ),
            }
            for field in fields
        },
    }


def _build_capture_component_schema(
    component: str, fields: tuple[str, ...]
) -> dict[str, Any]:
    field_list = list(fields)
    comp_desc = _COMPONENT_DESCRIPTIONS.get(component, f"{component} 采集组件。")
    return {
        "description": (
            f"{comp_desc} 支持对象开关（{', '.join(field_list)}）、"
            "字段名数组简写、布尔开关（true 启用安全默认 / false 禁用）或 null（启用安全默认）。"
        ),
        "oneOf": [
            _build_component_fields_object(component, fields),
            {
                "type": "array",
                "description": f"以列表形式指定需要采集的 {component} 字段。",
                "uniqueItems": True,
                "items": {
                    "type": "string",
                    "enum": field_list,
                },
            },
            {
                "type": "boolean",
                "description": f"true 启用 {component} 安全默认字段，false 关闭 {component} 采集。",
            },
            {
                "type": "null",
                "description": f"null 等价于启用 {component} 的安全默认字段。",
            },
        ],
    }


def build_config_json_schema() -> dict[str, Any]:
    """Build the canonical Draft-07 JSON Schema dynamically from codebase constants."""

    from .acquisition import COMPONENT_FIELDS
    from .config import (
        RETARGET_OUTPUT_TYPES,
        VALID_CHANNEL_EXECUTIONS,
        VALID_HAND_RETARGETERS,
        VALID_PUBLISH_MODES,
        VALID_RETARGETERS,
        VALID_SOURCES,
    )
    from .deploy.config import DEPLOY_IDLE_PRESETS
    from .pico_topics_names import TOPICS as PICO_DEFAULT_TOPICS
    from .recording.config import RECORDING_DEFAULTS

    source_enum = sorted(set(VALID_SOURCES) | {"pico", "xrobot"})
    body_retargeters = sorted(VALID_RETARGETERS)
    hand_retargeters = sorted(VALID_HAND_RETARGETERS)
    dual_arm_retargeters = ["arm_ik", "none", "roboparty_arm_ik"]
    channel_executions = sorted(VALID_CHANNEL_EXECUTIONS)
    publish_modes = sorted(VALID_PUBLISH_MODES)
    output_types = sorted(
        set(RETARGET_OUTPUT_TYPES) | {"ros2_joint_state", "ros2", "zmq"}
    )
    deploy_idle_presets = sorted(DEPLOY_IDLE_PRESETS)
    component_names = list(COMPONENT_FIELDS.keys())

    # Reusable definitions
    env_var_string_def: dict[str, Any] = {
        "type": "string",
        "pattern": r"^\$\{[A-Za-z_][A-Za-z0-9_]*(:-[^}]*)?\}$",
        "description": "环境变量占位符，支持 ${VAR} 或 ${VAR:-default} 语法。",
    }

    pnlink_network_def: dict[str, Any] = {
        "type": "object",
        "description": "PN-Link 动捕 UDP 网络参数子映射。",
        "additionalProperties": False,
        "properties": {
            "local_ip": {
                "type": "string",
                "description": "本机接收 PN-Link 数据的绑定 IP 地址（如 10.42.0.101）。",
            },
            "local_port": {
                "type": "integer",
                "minimum": 1,
                "maximum": 65535,
                "default": 8002,
                "description": "本机接收 PN-Link 数据的 UDP 端口。",
            },
            "server_ip": {
                "type": "string",
                "description": "PN-Link 动捕服务端 IP 地址（如 10.42.0.202）。",
            },
            "server_port": {
                "type": "integer",
                "minimum": 1,
                "maximum": 65535,
                "default": 8080,
                "description": "PN-Link 动捕服务端 UDP 端口。",
            },
        },
    }

    pnlink_input_def: dict[str, Any] = {
        "type": "object",
        "description": "PN-Link（Noitom Perception Neuron Link）动捕输入源详细配置。",
        "additionalProperties": False,
        "properties": {
            "local_ip": {
                "type": "string",
                "description": "本机接收 PN-Link UDP 流的绑定 IP 地址（如 10.42.0.101）。",
            },
            "local_port": {
                "type": "integer",
                "minimum": 1,
                "maximum": 65535,
                "default": 8002,
                "description": "本机接收 PN-Link UDP 流的端口号。",
            },
            "server_ip": {
                "type": "string",
                "description": "PN-Link 服务端 IP 地址（如 10.42.0.202）。",
            },
            "server_port": {
                "type": "integer",
                "minimum": 1,
                "maximum": 65535,
                "default": 8080,
                "description": "PN-Link 服务端端口号。",
            },
            "network": {
                "oneOf": [
                    {"$ref": "#/definitions/pnlinkNetwork"},
                    {"type": "null"},
                ],
                "description": "嵌套网络参数映射（可选，等价于平铺的 local_ip/local_port/server_ip/server_port）。",
            },
            "sdk_dir": {
                "type": "string",
                "description": "PN-Link SDK 目录路径，支持环境变量（如 ${PN_RP1_SDK_DIR}）；未设置时使用随仓 SDK（roboparty_teleop/vendor/pnlink）。",
            },
            "provider": {
                "type": "string",
                "enum": ["sdk", "jsonl"],
                "default": "sdk",
                "description": "PN-Link 数据提供方：sdk（实时动捕 SDK）或 jsonl（离线 JSONL 录制回放）。",
            },
            "replay_path": {
                "type": "string",
                "description": "离线 JSONL 回放文件路径；当 provider 为 jsonl 时必填。",
            },
            "loop_replay": {
                "type": "boolean",
                "default": False,
                "description": "JSONL 回放到达文件末尾后是否自动循环播放。",
            },
            "position_scale": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 1.0,
                "description": "PN-Link 骨骼位置缩放系数（用于单位换算或比例校正，默认 1.0）。",
            },
            "native_axes": {
                "type": "boolean",
                "default": False,
                "description": "是否保留 PN-Link 原生坐标轴而不做标准右手系变换。",
            },
            "auto_start_capture": {
                "type": "boolean",
                "default": True,
                "description": "启动后是否自动开始 PN-Link 采集（仅 provider: sdk）；关闭后按 N 开始。",
            },
            "calibration_delay_s": {
                "type": "number",
                "minimum": 0,
                "maximum": 120,
                "default": 10,
                "description": "按 C 并回到站姿后，开始标定前的准备倒计时（秒）。",
            },
        },
    }

    channel_execution_def: dict[str, Any] = {
        "description": (
            "通道执行隔离模式：简写字符串（inproc / spawn / external_python）"
            "或结构化对象（含 mode、python、timeout_ms、startup_timeout_ms）。"
        ),
        "oneOf": [
            {
                "type": "string",
                "enum": channel_executions,
                "default": "inproc",
                "description": (
                    "执行模式简写：inproc（同进程直调）、spawn（独立 Python 子进程）、"
                    "external_python（指定外部 Python 解释器隔离进程）。"
                ),
            },
            {
                "type": "object",
                "description": "结构化执行通道配置对象，可同时指定外部 Python 路径与超时参数。",
                "additionalProperties": False,
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": channel_executions,
                        "default": "inproc",
                        "description": "通道运行方式：inproc / spawn / external_python。",
                    },
                    "python": {
                        "type": "string",
                        "description": "外部 Python 解释器路径；mode 为 external_python 时必填，支持环境变量。",
                    },
                    "timeout_ms": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "default": 500.0,
                        "description": "单帧 IPC/求解调用超时阈值（毫秒）。",
                    },
                    "startup_timeout_ms": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "default": 30000.0,
                        "description": "工作子进程冷启动及模型加载超时阈值（毫秒）。",
                    },
                },
            },
        ],
    }

    pn_mink_options_def: dict[str, Any] = {
        "type": "object",
        "description": "PN-Mink（MuJoCo Mink 微分 IK）全身重定向后端参数。",
        "additionalProperties": False,
        "properties": {
            "calibration": {
                "type": "string",
                "description": "PN-Link 操作员骨骼标定文件路径（如 ${PN_CALIBRATION}）。",
            },
            "robot_xml": {
                "type": "string",
                "description": "PN-Mink 使用的机器人 MJCF XML 路径（未填时继承通道 robot_xml）。",
            },
            "execution": {
                "type": "string",
                "enum": channel_executions,
                "default": "inproc",
                "description": "PN-Mink 求解器执行隔离模式（inproc / spawn / external_python）。",
            },
            "python": {
                "type": "string",
                "description": "当 execution 为 external_python 时指定的 Python 解释器路径。",
            },
            "dt": {
                "type": "number",
                "minimum": 0.001,
                "maximum": 0.1,
                "default": 0.02,
                "description": "Mink 微分 IK 积分步长 dt（秒），允许范围 [0.001, 0.1]。",
            },
            "solver_backend": {
                "type": ["string", "null"],
                "description": "QP 求解器后端名称（如 daqp、quadprog、proxqp、osqp；null 表示自动选择）。",
            },
            "verify_sha256": {
                "type": "boolean",
                "default": True,
                "description": "启动时是否校验标定与资产文件的 SHA-256 完整性。",
            },
            "timeout_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 500.0,
                "description": "PN-Mink 单帧求解超时阈值（毫秒）。",
            },
            "startup_timeout_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 30000.0,
                "description": "PN-Mink 子进程启动超时阈值（毫秒）。",
            },
        },
    }

    frax_options_def: dict[str, Any] = {
        "type": "object",
        "description": "FRAX（基于 JAX 的带自碰撞与地面约束微分 IK）全身重定向后端参数。",
        "additionalProperties": True,
        "properties": {
            "python": {
                "type": "string",
                "description": "运行 FRAX/JAX (>=0.9.1, Python >=3.11) 的外部 Python 解释器路径（如 ${FRAX_PYTHON}）。",
            },
            "urdf": {
                "type": "string",
                "description": "机器人 URDF 模型文件路径（如 ${RP1_28DOF_URDF}）。",
            },
            "spheres": {
                "type": "string",
                "description": "自碰撞与地面接触碰撞球定义文件路径（如 ${RP1_28DOF_FRAX_SPHERES}）。",
            },
            "ik_config": {
                "type": "string",
                "description": "与 GMR 复用的 IK 映射 JSON 路径（未填时继承通道 ik_config）。",
            },
            "ik_table": {
                "type": "string",
                "default": "ik_match_table2",
                "description": "IK 配置中选用的匹配表名称（默认 ik_match_table2）。",
            },
            "iterations": {
                "type": "integer",
                "minimum": 1,
                "default": 1,
                "description": "每帧执行的 QP 迭代步数（默认 1）。",
            },
            "regularization": {
                "type": "number",
                "minimum": 0,
                "default": 5.0,
                "description": "全身关节速度正则化权重（默认 5.0）。",
            },
            "shoulder_regularization": {
                "type": "number",
                "minimum": 0,
                "default": 50.0,
                "description": "肩关节额外正则化阻尼权重（默认 50.0）。",
            },
            "wrist_regularization": {
                "type": "number",
                "minimum": 0,
                "default": 10.0,
                "description": "腕关节额外正则化阻尼权重（默认 10.0）。",
            },
            "joint_limit_gain": {
                "type": "number",
                "minimum": 0,
                "default": 25.0,
                "description": "关节限位速度屏障增益系数（默认 25.0）。",
            },
            "floor": {
                "description": "地面约束高度：'auto' 表示在首帧收敛后自动取最低碰撞球高度，或直接指定米制数值。",
                "oneOf": [
                    {"type": "string", "enum": ["auto"]},
                    {"type": "number"},
                    {"type": "null"},
                ],
                "default": "auto",
            },
            "self_collision": {
                "type": "boolean",
                "default": True,
                "description": "是否启用基于碰撞球的全身自碰撞避障不等式约束。",
            },
            "self_collision_rows": {
                "type": "integer",
                "minimum": 1,
                "default": 32,
                "description": "每帧参与 QP 求解的最近自碰撞对约束行数上限（默认 32）。",
            },
            "human_height": _env_var_or_number(
                "覆盖人体身高（米），未填时继承 actual_human_height。",
                default=1.75,
                exclusive_minimum=0,
            ),
            "framerate": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "FRAX 求解器使用的名义帧率（Hz，默认继承 input.rate_hz）。",
            },
            "timeout_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 200.0,
                "description": "FRAX worker 单帧请求超时阈值（毫秒）。",
            },
            "startup_timeout_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 120000.0,
                "description": "FRAX worker 启动及 JAX JIT 编译超时阈值（毫秒）。",
            },
        },
    }

    soma_options_def: dict[str, Any] = {
        "type": "object",
        "description": "SOMA / HHTools 全身重定向后端参数（运行于外部 HHTools Python 解释器）。",
        "additionalProperties": True,
        "properties": {
            "robot": {
                "type": "string",
                "default": "rp1",
                "description": "HHTools 目标机器人名称标识（如 rp1）。",
            },
            "calibration": {
                "type": "string",
                "description": "SOMA 操作员骨骼标定文件路径（如 ${RP1_SOMA_CALIBRATION}）。",
            },
            "calibration_reference": {
                "type": "string",
                "enum": ["pico", "smpl"],
                "default": "pico",
                "description": "标定参考骨骼约定：pico 或 smpl。",
            },
            "rest_pose": {
                "type": "string",
                "default": "bind",
                "description": "重定向静止参考姿态名（默认 bind）。",
            },
            "python": {
                "type": "string",
                "description": "运行 HHTools/SOMA 的外部 Python 解释器路径（如 ${HHTOOLS_PYTHON}）。",
            },
            "apply_feet_stabilizer": {
                "type": "boolean",
                "default": False,
                "description": "是否启用 HHTools 足部稳定器。",
            },
            "clip_floor_snap": {
                "type": "boolean",
                "default": False,
                "description": "是否启用片段级贴地吸附（实时低延迟窗下通常保持 false 避免抬脚被拉回地面）。",
            },
            "foot_clamp_anti_float": {
                "type": "boolean",
                "default": False,
                "description": "是否启用防悬空足部钳位。",
            },
            "foot_clamp_anti_penetration": {
                "type": "boolean",
                "default": False,
                "description": "是否启用防穿地足部钳位。",
            },
            "persist_ik_solver": {
                "type": "boolean",
                "default": True,
                "description": "是否在连续帧之间复用 live IK 求解器状态以保持平滑（丢帧仍会重建）。",
            },
            "ik_iterations": {
                "type": "integer",
                "minimum": 1,
                "default": 24,
                "description": "SOMA IK 每帧最大迭代次数（默认 24）。",
            },
            "warmup_frames": {
                "type": "integer",
                "minimum": 0,
                "default": 8,
                "description": "SOMA 求解器热身帧数（默认 8）。",
            },
            "human_height": _env_var_or_number(
                "覆盖操作员身高（米），未填时继承 actual_human_height。",
                default=1.75,
                exclusive_minimum=0,
            ),
            "framerate": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "SOMA 求解器名义帧率（Hz，默认继承 input.rate_hz）。",
            },
            "timeout_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 200.0,
                "description": "HHTools worker 单帧请求超时阈值（毫秒）。",
            },
            "startup_timeout_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 120000.0,
                "description": "HHTools worker 启动超时阈值（毫秒）。",
            },
        },
    }

    body_retarget_options_def: dict[str, Any] = {
        "type": "object",
        "description": (
            "全身重定向（Body Retarget）参数集合，涵盖共享对齐参数与 "
            "GMR / PN-Mink / FRAX / SOMA 后端参数。"
        ),
        "additionalProperties": True,
        "properties": {
            "target_robot": {
                "type": "string",
                "description": "目标机器人自由度与布局标识（如 rp1_3_28dof、rp1_3_24dof）。",
            },
            "joint_count": {
                "type": "integer",
                "enum": [24, 28],
                "description": "RP1 机器人全身主动关节数量（24 或 28）。",
            },
            "actual_human_height": _env_var_or_number(
                "操作员真实身高（米），用于人体到机器人的骨骼比例缩放（如 1.75 或 ${RP1_HUMAN_HEIGHT}）。",
                default=1.75,
                exclusive_minimum=0,
            ),
            "human_height": _env_var_or_number(
                "操作员身高别名（米），供 FRAX / SOMA 后端使用。",
                default=1.75,
                exclusive_minimum=0,
            ),
            "build_fk_reference": {
                "type": "boolean",
                "default": True,
                "description": "是否利用 MuJoCo 正运动学（FK）构建所有刚体位姿参考（ROS 2 / ZMQ / 可视化需要）。",
            },
            "align_pelvis_xy_yaw": {
                "type": "boolean",
                "default": True,
                "description": "是否在首帧或恢复帧自动将骨盆水平位移 XY 与航向角 Yaw 对齐到原点。",
            },
            "min_link_height_m": {
                "type": "number",
                "default": -0.15,
                "description": "人体对齐阶段的最低连杆高度保护阈值（米，如 -0.15 或 -0.015）。",
            },
            "height_strategy": {
                "type": "string",
                "enum": ["none", "bootstrap", "fixed"],
                "default": "bootstrap",
                "description": "地面高度基线对齐策略：bootstrap（首 N 帧自适应）、fixed、none（关闭）。",
            },
            "height_bootstrap_frames": {
                "type": "integer",
                "minimum": 1,
                "default": 30,
                "description": "height_strategy 为 bootstrap 时的采样帧数（默认 30）。",
            },
            "robot_xml": {
                "type": "string",
                "description": "机器人 MuJoCo MJCF XML 路径（如 ${RP1_28DOF_ROBOT_XML}）；GMR 与 FK 必需。",
            },
            "ik_config": {
                "type": "string",
                "description": "GMR 与 FRAX 共用的 IK 骨骼映射 JSON 路径（如 ${RP1_28DOF_GMR_IK_CONFIG}）。",
            },
            "max_iter": {
                "type": "integer",
                "minimum": 1,
                "description": "GMR 求解器每帧最大 IK 迭代次数（如 UFO 模式常用 5）。",
            },
            "velocity_limit": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "GMR 求解器关节速度限制（rad/s）。",
            },
            "robot_height_target": {
                "type": ["number", "null"],
                "default": None,
                "description": (
                    "GMR 机器人脚部目标地面高度（米，如 UFO 模式 0.04）；"
                    "设置后须配合 align_pelvis_xy_yaw: false 与 height_strategy: none。"
                ),
            },
            "robot_height_bootstrap_frames": {
                "type": "integer",
                "minimum": 1,
                "default": 10,
                "description": "使用 robot_height_target 时的脚部基线高度采样帧数（默认 10）。",
            },
            "verbose": {
                "type": "boolean",
                "default": False,
                "description": "是否启用 GMR 求解器详细调试输出。",
            },
            "joint_names": {
                "type": "array",
                "items": {"type": "string"},
                "description": "显式覆盖机器人关节名列表（一般由 target_robot / joint_count 自动解析）。",
            },
            "pn_mink": {
                "$ref": "#/definitions/pnMinkOptions",
                "description": "PN-Mink 后端嵌套参数块（retargeter: pn_mink 时使用）。",
            },
            "frax": {
                "$ref": "#/definitions/fraxOptions",
                "description": "FRAX 后端嵌套参数块（retargeter: frax 时使用）。",
            },
            "soma": {
                "$ref": "#/definitions/somaOptions",
                "description": "SOMA / HHTools 后端嵌套参数块（retargeter: soma 时使用）。",
            },
            # Flat backend parameter aliases for Option B channels.body.retarget
            "calibration": {
                "type": "string",
                "description": "操作员标定文件路径（PN-Mink / SOMA 平铺写法）。",
            },
            "dt": {
                "type": "number",
                "minimum": 0.001,
                "maximum": 0.1,
                "default": 0.02,
                "description": "PN-Mink 微分 IK 积分步长 dt（秒，平铺写法）。",
            },
            "solver_backend": {
                "type": ["string", "null"],
                "description": "PN-Mink QP 求解器后端名称（平铺写法，如 daqp）。",
            },
            "verify_sha256": {
                "type": "boolean",
                "default": True,
                "description": "PN-Mink 资产 SHA-256 校验开关（平铺写法）。",
            },
            "urdf": {
                "type": "string",
                "description": "FRAX 机器人 URDF 路径（平铺写法）。",
            },
            "spheres": {
                "type": "string",
                "description": "FRAX 自碰撞球配置路径（平铺写法）。",
            },
            "python": {
                "type": "string",
                "description": "外部求解器 Python 解释器路径（FRAX / SOMA / PN-Mink 平铺写法）。",
            },
        },
    }

    hand_retarget_options_def: dict[str, Any] = {
        "type": "object",
        "description": "灵巧手重定向（RP-Hand）参数集合，支持 Controller 扳机映射与 DexPilot 手势优化。",
        "additionalProperties": True,
        "properties": {
            "controller_config": {
                "description": "Controller 模式映射配置文件路径（支持 ${RPHAND_CONTROLLER_CONFIG}）或内联映射对象。",
                "oneOf": [
                    {"type": "string"},
                    {"type": "object"},
                    {"type": "null"},
                ],
            },
            "config_path": {
                "type": "string",
                "description": "DexPilot 手部重定向配置文件路径（如 ${PN_HAND_DEXPILOT_CONFIG}）。",
            },
            "python": {
                "type": "string",
                "description": "DexPilot 在 execution: external_python 模式下使用的 Python 解释器路径。",
            },
            "timeout_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 500.0,
                "description": "DexPilot 单帧求解超时阈值（毫秒，默认 500）。",
            },
            "startup_timeout_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 30000.0,
                "description": "DexPilot 子进程启动超时阈值（毫秒，默认 30000）。",
            },
            "pn_hand_options": {
                "type": "object",
                "description": "PN-Link 20 关节手部骨架到 DexPilot 6 关键点转换的可选参数。",
            },
            "solver_factory": {
                "type": ["string", "null"],
                "description": "自定义手部求解器工厂路径（格式 module:callable，主要用于测试或扩展）。",
            },
        },
    }

    dual_arm_retarget_options_def: dict[str, Any] = {
        "type": "object",
        "description": "双臂 IK（Roboparty Arm-IK）重定向参数与手眼/腰部标定配置。",
        "additionalProperties": True,
        "properties": {
            "repository": {
                "type": "string",
                "description": "Roboparty XR 臂部 IK 代码仓库路径（如 ${ROBOPARTY_XR_REPO}）。",
            },
            "visualization": {
                "type": "boolean",
                "default": False,
                "description": "是否启用双臂 IK 求解器自带可视化窗口。",
            },
            "wrist_source": {
                "type": "string",
                "enum": ["controller", "hand", "body", "auto"],
                "default": "controller",
                "description": "双臂腕部目标位姿来源：controller（手柄）、hand（手部追踪）、body（全身腕关节）或 auto。",
            },
            "robot_R_source": _matrix3x3_schema(
                "必填标定：源坐标系到机器人腰部坐标系的 3x3 旋转矩阵。"
            ),
            "waist_offset_m": _vec3_schema(
                "必填标定：机器人腰部坐标原点相对源坐标系的平移偏置 [x, y, z]（米）。",
                default=[0.0, 0.0, 0.0],
            ),
            "recenter_head_translation": {
                "type": "boolean",
                "default": True,
                "description": "是否以头显当前位置为原点重定位腕部平移量（需采集 head.pose）。",
            },
            "left_local_rotation": _matrix3x3_schema(
                "可选标定：左腕末端局部坐标系 3x3 旋转修正矩阵。"
            ),
            "right_local_rotation": _matrix3x3_schema(
                "可选标定：右腕末端局部坐标系 3x3 旋转修正矩阵。"
            ),
            "locked_joint_indices": {
                "type": "array",
                "items": {"type": "integer", "minimum": 0},
                "default": [4, 9],
                "description": "求解后强制锁定置零的臂部关节索引列表（默认 [4, 9]）。",
            },
        },
    }

    output_config_def: dict[str, Any] = {
        "type": "object",
        "description": "单个输出 Sink 配置对象（支持 ROS 2 话题与 ZMQ 传输）。",
        "additionalProperties": True,
        "required": ["type"],
        "properties": {
            "type": {
                "type": "string",
                "enum": output_types,
                "description": (
                    "输出 Sink 类型：ros2_float_array（全身参考数组）、ros2_dexhand（灵巧手 6 轴控制）、"
                    "ros2_ufo_latent（UFO 隐向量编码）、ros2_joint_state（双臂 JointState）、"
                    "sim2real_zmq / sim2real_motion_zmq（sim2real-rp1 ZMQ 协议）、zmq / ros2（兼容别名）。"
                ),
            },
            "processor": {
                "type": "string",
                "description": "路由来源处理器名称（如 rp1_gmr / rp1_body / rp_hand_left / roboparty_arm_ik；在 channels 内可自动推断）。",
            },
            "topic": {
                "type": "string",
                "description": "ROS 2 发布话题名（如 /tracking/current_reference、/dexhand_left/cmd、/ufo/live_z、/joint_ref_states）。",
            },
            "qos": {
                "description": (
                    "ROS 2 QoS 配置：预定义档位（best_effort_latest / reliable_history_21 / reliable_latest）"
                    "或正整数历史队列深度（KEEP_LAST depth）。deploy.enabled: true 要求 reliable_history_21。"
                ),
                "oneOf": [
                    {
                        "type": "string",
                        "enum": [
                            "best_effort_latest",
                            "reliable_history_21",
                            "reliable_latest",
                        ],
                    },
                    {
                        "type": "integer",
                        "minimum": 1,
                    },
                ],
            },
            "endpoint": {
                "type": "string",
                "description": "ZMQ 通信地址（如 tcp://*:28701 或 ${RP1_ZMQ_ENDPOINT}）。",
            },
            "bind": {
                "type": "boolean",
                "default": True,
                "description": "ZMQ 套接字是否以 bind（服务端绑定）模式打开；false 表示 connect。",
            },
            "joint_names": {
                "type": "array",
                "items": {"type": "string"},
                "description": "ros2_joint_state 输出的关节名称顺序列表。",
            },
            "sparse5_topic": {
                "type": ["string", "null"],
                "description": "28-DoF RP1 稀疏 5 点参考话题名（如 /tracking/sparse5_reference）。",
            },
            "sparse5_view": {
                "type": "boolean",
                "default": False,
                "description": "是否在浏览器中启动 sparse5 五点参考预览。",
            },
            "side": {
                "type": "string",
                "enum": ["left", "right"],
                "description": "ros2_dexhand 对应的手侧（left 或 right；在 left_hand / right_hand 通道中可自动推断）。",
            },
            "model": {
                "type": "string",
                "description": "ros2_ufo_latent 使用的 ONNX 编码器模型文件路径（如 ${UFO_BACKWARD_ONNX}）。",
            },
            "model_path": {
                "type": "string",
                "description": "ONNX 模型文件路径别名（用于编码器或推理输出 Sink）。",
            },
            "robot_xml": {
                "type": "string",
                "description": "ros2_ufo_latent 使用的机器人 MJCF XML 路径（如 ${RP1_ROBOT_XML}）。",
            },
            "checkpoint_id": {
                "type": "string",
                "description": "ros2_ufo_latent 编码器校验标识（SHA-256 checkpoint ID）。",
            },
            "command_topic": {
                "type": "string",
                "description": "控制指令输出 ROS 2 话题名。",
            },
            "control_topic": {
                "type": "string",
                "description": "ros2_ufo_latent 独立手柄按键控制话题名（如 /ufo/pico_control）。",
            },
            "reference_topic": {
                "type": "string",
                "description": "参考轨迹输出 ROS 2 话题名。",
            },
            "device": {
                "type": "string",
                "description": "推理设备标识（如 cpu、cuda、cuda:0）。",
            },
            "providers": {
                "type": "array",
                "items": {"type": "string"},
                "description": "ONNX Runtime 执行提供程序优先级列表（如 [CUDAExecutionProvider, CPUExecutionProvider]）。",
            },
        },
    }

    def _make_channel_def(
        *,
        description: str,
        retargeter_enum: list[str],
        default_retargeter: str,
        retarget_ref: str,
    ) -> dict[str, Any]:
        return {
            "type": "object",
            "description": description,
            "additionalProperties": False,
            "properties": {
                "enabled": {
                    "type": "boolean",
                    "default": True,
                    "description": "是否启用该遥操作通道。",
                },
                "retargeter": {
                    "type": "string",
                    "enum": retargeter_enum,
                    "default": default_retargeter,
                    "description": f"该通道使用的重定向算法后端（可选：{', '.join(retargeter_enum)}）。",
                },
                "processor": {
                    "type": "string",
                    "description": "可选显式内部处理器名（用于兼容旧版输出路由或自定义命名）。",
                },
                "robot": {
                    "type": "string",
                    "description": "目标机器人型号/布局预设（如 rp1_3_28dof、rp1_3_24dof）。",
                },
                "execution": {
                    "$ref": "#/definitions/channelExecution",
                    "description": "该通道的进程隔离与执行方式（inproc / spawn / external_python 或配置对象）。",
                },
                "timeout_ms": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "description": "该通道单帧处理超时阈值（毫秒，未填时继承 runtime.freshness_timeout_ms）。",
                },
                "retarget": {
                    "$ref": retarget_ref,
                    "description": "该通道重定向后端的详细算法与资产参数。",
                },
                "options": {
                    "$ref": retarget_ref,
                    "description": "(兼容旧格式) channels.<name>.retarget 的旧别名。",
                },
                "output": {
                    "$ref": "#/definitions/outputConfig",
                    "description": "该通道绑定的单个输出 Sink 配置对象。",
                },
                "outputs": {
                    "type": "array",
                    "description": "该通道绑定的多个输出 Sink 配置数组。",
                    "items": {"$ref": "#/definitions/outputConfig"},
                },
            },
        }

    # Pico topics properties: dynamically include canonical TOPICS + Option B aliases
    pico_topics_map_props: dict[str, Any] = {}
    for key, default_topic in PICO_DEFAULT_TOPICS.items():
        pico_topics_map_props[key] = {
            "type": "string",
            "pattern": "^/",
            "default": default_topic,
            "description": _PICO_TOPIC_DESCRIPTIONS.get(
                key, f"PICO {key} ROS 2 绝对话题名。"
            ),
        }
    for alias_key in (
        "left_hand_poses",
        "right_hand_poses",
        "left_hand_active",
        "right_hand_active",
        "left_controller",
        "right_controller",
    ):
        if alias_key not in pico_topics_map_props:
            pico_topics_map_props[alias_key] = {
                "type": "string",
                "pattern": "^/",
                "description": _PICO_TOPIC_DESCRIPTIONS[alias_key],
            }

    # Build top-level Option B blocks in canonical logical order
    input_properties: dict[str, Any] = {
        "source": {
            "type": "string",
            "enum": source_enum,
            "default": "pico" if "pico" in source_enum else source_enum[0],
            "description": (
                "遥操作输入源类型：pico（PICO VR / XRobot SDK）、pnlink（PN-Link 惯性动捕）；"
                "xrobot 为 pico 的兼容旧别名。"
            ),
        },
        "mode": {
            "description": (
                "输入采样模式：polling（主循环定时轮询）、callback（SDK 原生回调快照）、"
                "polling_callback（内部轮询转回调），也支持 ${ENV_VAR:-default} 环境变量占位。"
            ),
            "default": "polling",
            "oneOf": [
                {
                    "type": "string",
                    "enum": ["polling", "callback", "polling_callback"],
                },
                {"$ref": "#/definitions/envVarString"},
            ],
        },
        "rate_hz": {
            "type": "number",
            "exclusiveMinimum": 0,
            "default": 50.0,
            "description": "输入源目标采样频率（Hz，如 PICO 常用 50、PN-Link 常用 100）。",
        },
        "capture": {
            "type": "object",
            "description": (
                "统一采集计划（Option B 推荐）：声明启用哪些传感器组件（body / controllers / hands / head / motion_trackers）"
                "及其精确字段。"
            ),
            "additionalProperties": False,
            "properties": {
                component: _build_capture_component_schema(component, fields)
                for component, fields in COMPONENT_FIELDS.items()
            },
        },
        "pnlink": {
            "$ref": "#/definitions/pnlinkInput",
            "description": "PN-Link 动捕源参数块（input.source: pnlink 时使用）。",
        },
        "pn": {
            "$ref": "#/definitions/pnlinkInput",
            "description": "(兼容旧格式) input.pnlink 的旧别名。",
        },
        "components": {
            "type": "array",
            "uniqueItems": True,
            "items": {"type": "string", "enum": component_names},
            "description": "(兼容旧格式) 启用的输入组件列表，Option B 推荐改用 input.capture。",
        },
    }
    for component, fields in COMPONENT_FIELDS.items():
        input_properties[component] = {
            "description": (
                f"(兼容旧格式) {component} 字段采集开关，Option B 推荐改用 input.capture.{component}。"
            ),
            "oneOf": [
                _build_component_fields_object(component, fields),
                {"type": "null"},
            ],
        }

    channels_schema: dict[str, Any] = {
        "type": "object",
        "description": "多通道处理与输出路由配置（Option B 核心块）：按 body / left_hand / right_hand / dual_arm 组织。",
        "additionalProperties": False,
        "properties": {
            "body": {
                "$ref": "#/definitions/bodyChannel",
                "description": "全身重定向通道（GMR / PN-Mink / FRAX / SOMA / none）。",
            },
            "left_hand": {
                "$ref": "#/definitions/handChannel",
                "description": "左手灵巧手重定向通道（controller / dexpilot / none）。",
            },
            "right_hand": {
                "$ref": "#/definitions/handChannel",
                "description": "右手灵巧手重定向通道（controller / dexpilot / none）。",
            },
            "dual_arm": {
                "$ref": "#/definitions/dualArmChannel",
                "description": "双臂 IK 重定向通道（roboparty_arm_ik / arm_ik / none）。",
            },
        },
    }

    runtime_schema: dict[str, Any] = {
        "type": "object",
        "description": "运行时调度、安全超时与监控状态机配置（Option B 合并原 safety 与 supervision）。",
        "additionalProperties": False,
        "properties": {
            "supervision": {
                "type": "boolean",
                "default": True,
                "description": "是否启用同进程参考帧监控（supervision）与丢帧恢复状态机。",
            },
            "publish_mode": {
                "type": "string",
                "enum": publish_modes,
                "default": "fixed_rate",
                "description": (
                    "发布调度模式：fixed_rate（按 output_rate_hz 定时发布）或 "
                    "event_driven（新解算帧到达即发；不可与 deploy.enabled: true 同用）。"
                ),
            },
            "output_rate_hz": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 50.0,
                "description": "监控输出工作线程的目标发布频率（Hz）。",
            },
            "startup_timeout_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 5000.0,
                "description": "启动阶段等待首帧有效数据的超时阈值（毫秒）。",
            },
            "freshness_timeout_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 200.0,
                "description": "输入帧新鲜度上限超时（毫秒）；stale_after_ms 不得超过此值。",
            },
            "delayed_after_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 100.0,
                "description": "参考帧延迟告警阈值（毫秒，超过后可视化呈黄色警告）。",
            },
            "stale_after_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 200.0,
                "description": "参考帧陈旧判定阈值（毫秒，须大于 delayed_after_ms 且不超过 freshness_timeout_ms）。",
            },
            "stale_action": {
                "type": "string",
                "enum": ["stop", "hold_last"],
                "default": "stop",
                "description": "参考帧陈旧时的安全响应：stop（停止发布并等待恢复）或 hold_last（保持最后有效姿态）。",
            },
            "rate_window_s": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 1.0,
                "description": "实时频率统计滑动窗口长度（秒，默认 1.0）。",
            },
            "command_gate": {
                "type": "string",
                "enum": ["always", "controller"],
                "default": "always",
                "description": "命令门控方式：always（持续放行，supervision 开启时必需）或 controller（手柄按键解锁）。",
            },
            "controller_stop": {
                "type": "boolean",
                "default": True,
                "description": "是否启用手柄左 X 键手动急停 / 右 A 键恢复（PN-Link 或外部节点管理按键时设为 false）。",
            },
        },
    }

    visualization_schema: dict[str, Any] = {
        "type": "object",
        "description": "Viser / MuJoCo 实时 3D 可视化配置。",
        "additionalProperties": False,
        "properties": {
            "enabled": {
                "type": "boolean",
                "default": False,
                "description": "是否启用实时 3D Web 可视化服务器。",
            },
            "required": {
                "type": "boolean",
                "default": False,
                "description": "为 true 时可视化启动失败将中止程序；为 false 时仅告警并继续遥操作。",
            },
            "port": {
                "type": ["integer", "null"],
                "minimum": 0,
                "maximum": 65535,
                "default": None,
                "description": "Viser HTTP 监听端口（0-65535；null 表示使用 robot_config 或默认端口）。",
            },
            "render_hz": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 30.0,
                "description": "可视化场景渲染更新频率（Hz，默认 30.0）。",
            },
            "robot_config": {
                "type": "string",
                "description": "机器人可视化 YAML 配置文件路径（如 ${RP1_28DOF_VISUALIZATION_CONFIG}）；启用 robot_reference 图层时必需。",
            },
            "layers": {
                "type": "object",
                "description": "可视化显示图层开关集合。",
                "additionalProperties": False,
                "properties": {
                    "pico_body": {
                        "type": "boolean",
                        "default": True,
                        "description": "是否渲染原始 PICO 24 关节人体骨架（需采集 body.pose）。",
                    },
                    "pico_hands": {
                        "type": "boolean",
                        "default": True,
                        "description": "是否渲染原始 PICO 双手 26 关节骨架（需采集 hands.pose 与 hands.active）。",
                    },
                    "pico_controllers": {
                        "type": "boolean",
                        "default": True,
                        "description": "是否渲染 PICO 左右手柄位姿坐标轴（需采集 controllers.pose）。",
                    },
                    "scaled_body": {
                        "type": "boolean",
                        "default": False,
                        "description": "是否渲染按身高缩放对齐后的目标人体骨架（需启用 retarget）。",
                    },
                    "robot_reference": {
                        "type": "boolean",
                        "default": False,
                        "description": "是否渲染重定向后的机器人参考姿态模型（需启用 retarget 与 robot_config）。",
                    },
                },
            },
        },
    }

    pico_topics_schema: dict[str, Any] = {
        "type": "object",
        "description": "PICO 原始追踪数据 ROS 2 话题桥接及独立预览工具配置。",
        "additionalProperties": False,
        "properties": {
            "enabled": {
                "type": "boolean",
                "default": False,
                "description": "是否在主遥操作进程内同步发布原始 /pico/* ROS 2 话题。",
            },
            "required": {
                "type": "boolean",
                "default": False,
                "description": "为 true 时 ROS 2 桥接初始化失败将中止主程序；为 false 时降级跳过。",
            },
            "topics": {
                "type": "object",
                "description": "覆盖默认的 /pico/* ROS 2 话题名称映射（须以 / 开头的绝对话题名）。",
                "additionalProperties": {"type": "string", "pattern": "^/"},
                "properties": pico_topics_map_props,
            },
            "publish": {
                "type": "boolean",
                "default": True,
                "description": "（独立工具选项）是否向 ROS 2 发布 /pico/* 话题。",
            },
            "view": {
                "type": "boolean",
                "default": False,
                "description": "（独立工具选项）是否开启本地 Viser 浏览器预览。",
            },
            "view_port": {
                "type": "integer",
                "minimum": 0,
                "maximum": 65535,
                "default": 8081,
                "description": "（独立工具选项）本地 Viser 预览服务端口（默认 8081）。",
            },
            "show_body": {
                "type": "boolean",
                "default": True,
                "description": "（独立工具选项）预览界面中是否显示人体骨架。",
            },
            "show_controllers": {
                "type": "boolean",
                "default": True,
                "description": "（独立工具选项）预览界面中是否显示手柄位姿与状态。",
            },
            "duration": {
                "type": ["number", "null"],
                "exclusiveMinimum": 0,
                "default": None,
                "description": "（独立工具选项）运行时长上限（秒）；null 表示持续运行直至手动中断。",
            },
        },
    }

    deploy_schema: dict[str, Any] = {
        "type": "object",
        "description": (
            "真机部署平滑过渡与空闲站姿状态机配置（需启用 retarget、supervision 及 "
            "qos: reliable_history_21 的 ros2_float_array 输出）。"
        ),
        "additionalProperties": False,
        "properties": {
            "enabled": {
                "type": "boolean",
                "default": False,
                "description": "是否启用真机部署状态机（空闲站姿保持、平滑插值切入/切出与服务控制）。",
            },
            "idle_preset": {
                "type": "string",
                "enum": deploy_idle_presets,
                "description": (
                    f"空闲站姿预设名称（可选：{', '.join(deploy_idle_presets)}），"
                    "自动填充默认 idle_root_position / idle_root_orientation / idle_joint_position。"
                ),
            },
            "idle_root_position": _vec3_schema(
                "空闲站姿下机器人根部世界坐标位置 [x, y, z]（米，默认 [0.0, 0.0, 0.78]）。",
                default=[0.0, 0.0, 0.78],
            ),
            "idle_root_orientation": {
                "type": "array",
                "minItems": 4,
                "maxItems": 4,
                "items": {"type": "number"},
                "default": [1.0, 0.0, 0.0, 0.0],
                "description": "空闲站姿下机器人根部四元数 [w, x, y, z]（默认 [1.0, 0.0, 0.0, 0.0]）。",
            },
            "idle_joint_position": {
                "type": "array",
                "items": {"type": "number"},
                "minItems": 24,
                "maxItems": 28,
                "description": "空闲站姿下机器人 24 或 28 维默认关节角数组（rad），须与当前处理器自由度一致。",
            },
            "transition_steps": {
                "type": "integer",
                "minimum": 0,
                "default": 100,
                "description": "空闲站姿与实时重定向参考之间平滑插值的步数（默认 100 步）。",
            },
            "source_timeout_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 1000.0,
                "description": "部署模式下参考源中断后触发安全回退的超时时间（毫秒，默认 1000）。",
            },
            "services": {
                "type": "boolean",
                "default": True,
                "description": "是否注册 ROS 2 Trigger 服务用于远程启停遥操作过渡。",
            },
            "start_service": {
                "type": "string",
                "minLength": 1,
                "default": "start_teleop",
                "description": "启动遥操作切入过渡的 ROS 2 服务名（默认 start_teleop）。",
            },
            "stop_service": {
                "type": "string",
                "minLength": 1,
                "default": "stop_teleop",
                "description": "停止遥操作并平滑退回空闲站姿的 ROS 2 服务名（默认 stop_teleop）。",
            },
            "publish_root_height_offset": {
                "type": ["number", "null"],
                "default": 0.0,
                "description": "仅作用于实时参考帧的根部高度微调偏置（米，不影响空闲站姿）。",
            },
            "publish_root_pitch_offset": {
                "type": ["number", "null"],
                "default": 0.0,
                "description": "仅作用于实时参考帧的根部俯仰角微调偏置（弧度，绕局部 Y 轴旋转）。",
            },
            "publish_joint_offsets": {
                "type": ["object", "null"],
                "additionalProperties": {"type": "number"},
                "description": "按关节名配置的实时参考帧角度微调映射（弧度，如 left_hip_pitch_joint: -0.1）。",
            },
        },
    }

    recording_schema: dict[str, Any] = {
        "type": "object",
        "description": (
            "可选远端 ROS 2 数据采集录制控制与 Viser 状态面板配置"
            "（独立后台 ROS 2 线程通信，不阻塞主控循环；右手 B 开始录制、左手 Y 停止并保存）。"
        ),
        "additionalProperties": False,
        "properties": {
            "enabled": {
                "type": "boolean",
                "default": RECORDING_DEFAULTS["enabled"],
                "description": (
                    "是否启用远端 ROS 2 录制客户端（启用且 input.source 为 pico 时要求采集 controllers.secondary）。"
                ),
            },
            "task": {
                "type": "string",
                "default": RECORDING_DEFAULTS["task"],
                "description": "随 StartRecording 发送的默认任务名称标签（支持 ${VAR:-default} 环境变量）。",
            },
            "start_service": {
                "description": "远端 StartRecording ROS 2 服务绝对路径名（须以 / 开头，支持环境变量占位）。",
                "default": RECORDING_DEFAULTS["start_service"],
                "oneOf": [
                    {"type": "string", "pattern": "^/.+"},
                    {"$ref": "#/definitions/envVarString"},
                ],
            },
            "stop_service": {
                "description": "远端 StopRecording ROS 2 服务绝对路径名（须以 / 开头，支持环境变量占位）。",
                "default": RECORDING_DEFAULTS["stop_service"],
                "oneOf": [
                    {"type": "string", "pattern": "^/.+"},
                    {"$ref": "#/definitions/envVarString"},
                ],
            },
            "status_topic": {
                "description": "远端 RecordingStatus 心跳话题绝对路径名（须以 / 开头，RELIABLE + TRANSIENT_LOCAL）。",
                "default": RECORDING_DEFAULTS["status_topic"],
                "oneOf": [
                    {"type": "string", "pattern": "^/.+"},
                    {"$ref": "#/definitions/envVarString"},
                ],
            },
            "status_timeout_s": _env_var_or_number(
                "状态心跳超时判定阈值（秒，有限正数；超时后视为连接中断但不假设远端已停止）。",
                default=RECORDING_DEFAULTS["status_timeout_s"],
                exclusive_minimum=0,
            ),
            "request_timeout_s": _env_var_or_number(
                "StartRecording / StopRecording 服务响应超时阈值（秒，有限正数）。",
                default=RECORDING_DEFAULTS["request_timeout_s"],
                exclusive_minimum=0,
            ),
        },
    }

    schema: dict[str, Any] = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$id": "https://roboparty.local/schemas/teleop_config.schema.json",
        "title": "RoboParty Teleop Configuration",
        "description": (
            "RoboParty 遥操作统一配置 Schema（Option B 标准顶层结构："
            "input / channels / runtime / visualization / pico_topics / deploy / 可选 recording，"
            "并完全兼容旧版 processing / outputs / safety / supervision 及扁平字段）。"
        ),
        "type": "object",
        "additionalProperties": False,
        "properties": {
            # === Option B Canonical Top-Level Blocks (+ optional recording) ===
            "input": {
                "type": "object",
                "description": "输入源与传感器采集计划配置（PICO / PN-Link、采样模式、频率与采集字段）。",
                "additionalProperties": False,
                "properties": input_properties,
            },
            "channels": channels_schema,
            "runtime": runtime_schema,
            "visualization": visualization_schema,
            "pico_topics": pico_topics_schema,
            "deploy": deploy_schema,
            "recording": recording_schema,
            # === Legacy Top-Level Compatibility Blocks & Fields ===
            "processing": {
                "type": "object",
                "description": "(兼容旧格式) 处理器列表与选项块，Option B 推荐迁移至 channels。",
                "additionalProperties": False,
                "properties": {
                    "retarget": {
                        "type": ["boolean", "null"],
                        "description": "(兼容旧格式) 是否启用全身重定向；省略时由是否配置 RP1 身体处理器自动推断。",
                    },
                    "processors": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "(兼容旧格式) 启用的处理器名称列表（如 [rp1_gmr, rp_hand_left, rp_hand_right]）。",
                    },
                    "options": {
                        "type": "object",
                        "additionalProperties": {"type": "object"},
                        "description": "(兼容旧格式) 按处理器名称索引的参数映射表。",
                    },
                },
            },
            "outputs": {
                "type": "array",
                "description": "(兼容旧格式) 顶层输出 Sink 列表，Option B 推荐配置到各 channels.<name>.output(s)。",
                "items": {"$ref": "#/definitions/outputConfig"},
            },
            "safety": {
                "type": "object",
                "description": "(兼容旧格式) 安全超时与门控块，Option B 已合并至 runtime。",
                "additionalProperties": False,
                "properties": {
                    "startup_timeout_ms": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "default": 5000.0,
                        "description": "(兼容旧格式) 启动首帧等待超时（毫秒），对应 runtime.startup_timeout_ms。",
                    },
                    "freshness_timeout_ms": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "default": 200.0,
                        "description": "(兼容旧格式) 数据新鲜度超时（毫秒），对应 runtime.freshness_timeout_ms。",
                    },
                    "command_gate": {
                        "type": "string",
                        "enum": ["always", "controller"],
                        "description": "(兼容旧格式) 命令门控策略，对应 runtime.command_gate。",
                    },
                },
            },
            "supervision": {
                "type": "object",
                "description": "(兼容旧格式) 监控状态机与发布调度块，Option B 已合并至 runtime。",
                "additionalProperties": False,
                "properties": {
                    "enabled": {
                        "type": "boolean",
                        "default": False,
                        "description": "(兼容旧格式) 是否启用同进程监控，对应 runtime.supervision。",
                    },
                    "publish_mode": {
                        "type": "string",
                        "enum": publish_modes,
                        "default": "fixed_rate",
                        "description": "(兼容旧格式) 发布调度模式，对应 runtime.publish_mode。",
                    },
                    "output_rate_hz": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "default": 50.0,
                        "description": "(兼容旧格式) 输出发布频率（Hz），对应 runtime.output_rate_hz。",
                    },
                    "delayed_after_ms": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "default": 100.0,
                        "description": "(兼容旧格式) 延迟告警阈值（毫秒），对应 runtime.delayed_after_ms。",
                    },
                    "stale_after_ms": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "default": 200.0,
                        "description": "(兼容旧格式) 陈旧判定阈值（毫秒），对应 runtime.stale_after_ms。",
                    },
                    "stale_action": {
                        "type": "string",
                        "enum": ["stop", "hold_last"],
                        "default": "stop",
                        "description": "(兼容旧格式) 陈旧安全动作，对应 runtime.stale_action。",
                    },
                    "rate_window_s": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "default": 1.0,
                        "description": "(兼容旧格式) 速率统计窗口（秒），对应 runtime.rate_window_s。",
                    },
                    "controller_stop": {
                        "type": "boolean",
                        "default": True,
                        "description": "(兼容旧格式) 手柄急停开关，对应 runtime.controller_stop。",
                    },
                },
            },
            "body_joint_names": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 24,
                "maxItems": 24,
                "description": "(兼容旧格式) 标准 24 关节人体骨架名称顺序（通常无需手动填写，默认内置标准序列）。",
            },
            "position_units": {
                "type": "string",
                "enum": ["m"],
                "default": "m",
                "description": "(兼容旧格式) 位置单位声明，固定为米 'm'。",
            },
            "quaternion_order": {
                "type": "string",
                "enum": ["wxyz"],
                "default": "wxyz",
                "description": "(兼容旧格式) 四元数分量顺序声明，固定为 'wxyz'。",
            },
            "source": {
                "type": "string",
                "enum": source_enum,
                "description": "(兼容旧格式) 顶层输入源字段，请改用 input.source。",
            },
            "source_mode": {
                "description": "(兼容旧格式) 顶层输入采集模式字段，请改用 input.mode。",
                "oneOf": [
                    {
                        "type": "string",
                        "enum": ["polling", "callback", "polling_callback"],
                    },
                    {"$ref": "#/definitions/envVarString"},
                ],
            },
            "rate_hz": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "(兼容旧格式) 顶层采样频率（Hz），请改用 input.rate_hz。",
            },
            "freshness_timeout_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "(兼容旧格式) 顶层新鲜度超时（毫秒），请改用 runtime.freshness_timeout_ms。",
            },
            "startup_timeout_ms": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "(兼容旧格式) 顶层启动超时（毫秒），请改用 runtime.startup_timeout_ms。",
            },
            "command_gate": {
                "type": "string",
                "enum": ["always", "controller"],
                "description": "(兼容旧格式) 顶层命令门控模式，请改用 runtime.command_gate。",
            },
            "components": {
                "type": "array",
                "uniqueItems": True,
                "items": {"type": "string", "enum": component_names},
                "description": "(兼容旧格式) 顶层启用组件列表，请改用 input.capture。",
            },
            "input_fields": {
                "type": "object",
                "description": "(兼容旧格式) 顶层组件字段采集映射，请改用 input.capture。",
                "additionalProperties": False,
                "properties": {
                    component: _build_component_fields_object(component, fields)
                    for component, fields in COMPONENT_FIELDS.items()
                },
            },
            "body_input": {
                "description": "(兼容旧格式) 顶层 body 采集字段开关别名，请改用 input.capture.body。",
                "oneOf": [
                    _build_component_fields_object("body", COMPONENT_FIELDS["body"]),
                    {"type": "null"},
                ],
            },
            "pn": {
                "$ref": "#/definitions/pnlinkInput",
                "description": "(兼容旧格式) 顶层 PN-Link 输入配置别名，请改用 input.pnlink。",
            },
        },
        "definitions": {
            "envVarString": env_var_string_def,
            "pnlinkNetwork": pnlink_network_def,
            "pnlinkInput": pnlink_input_def,
            "channelExecution": channel_execution_def,
            "pnMinkOptions": pn_mink_options_def,
            "fraxOptions": frax_options_def,
            "somaOptions": soma_options_def,
            "bodyRetargetOptions": body_retarget_options_def,
            "handRetargetOptions": hand_retarget_options_def,
            "dualArmRetargetOptions": dual_arm_retarget_options_def,
            "outputConfig": output_config_def,
            "bodyChannel": _make_channel_def(
                description="全身（Body）重定向通道配置。",
                retargeter_enum=body_retargeters,
                default_retargeter="gmr",
                retarget_ref="#/definitions/bodyRetargetOptions",
            ),
            "handChannel": _make_channel_def(
                description="灵巧手（RP-Hand）重定向通道配置。",
                retargeter_enum=hand_retargeters,
                default_retargeter="controller",
                retarget_ref="#/definitions/handRetargetOptions",
            ),
            "dualArmChannel": _make_channel_def(
                description="双臂 IK（Dual-Arm）重定向通道配置。",
                retargeter_enum=dual_arm_retargeters,
                default_retargeter="arm_ik",
                retarget_ref="#/definitions/dualArmRetargetOptions",
            ),
        },
    }
    return schema


def _resolve_ref(root: Mapping[str, Any], node: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve local JSON Pointer ``$ref`` (e.g. ``#/definitions/...``), preserving sibling overrides."""

    seen: set[str] = set()
    current: dict[str, Any] = dict(node)
    while "$ref" in current:
        ref = str(current["$ref"])
        if ref in seen or not ref.startswith("#/"):
            break
        seen.add(ref)
        target: Any = root
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if not isinstance(target, Mapping) or part not in target:
                raise ValueError(f"Unresolvable schema $ref: {ref}")
            target = target[part]
        if not isinstance(target, Mapping):
            break
        merged = dict(target)
        for key, value in current.items():
            if key != "$ref":
                merged[key] = value
        current = merged
    return current


def _collect_child_properties(
    root: Mapping[str, Any], node: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    """Collect navigable child properties across object properties, ``oneOf``/``anyOf``, and array items."""

    resolved = _resolve_ref(root, node)
    children: dict[str, dict[str, Any]] = {}

    props = resolved.get("properties")
    if isinstance(props, Mapping):
        for key, child in props.items():
            if isinstance(child, Mapping):
                children[str(key)] = dict(child)

    for combinator in ("oneOf", "anyOf"):
        branches = resolved.get(combinator)
        if isinstance(branches, list):
            for branch in branches:
                if not isinstance(branch, Mapping):
                    continue
                resolved_branch = _resolve_ref(root, branch)
                branch_props = resolved_branch.get("properties")
                if isinstance(branch_props, Mapping):
                    for key, child in branch_props.items():
                        if str(key) not in children and isinstance(child, Mapping):
                            children[str(key)] = dict(child)

    if not children and resolved.get("type") == "array":
        items = resolved.get("items")
        if isinstance(items, Mapping):
            resolved_items = _resolve_ref(root, items)
            item_props = resolved_items.get("properties")
            if isinstance(item_props, Mapping):
                for key, child in item_props.items():
                    if isinstance(child, Mapping):
                        children[str(key)] = dict(child)

    return children


def _format_type(root: Mapping[str, Any], node: Mapping[str, Any]) -> str:
    resolved = _resolve_ref(root, node)
    if "type" in resolved:
        raw_type = resolved["type"]
        if isinstance(raw_type, list):
            return " | ".join(str(item) for item in raw_type)
        if raw_type == "array":
            items = resolved.get("items")
            if isinstance(items, Mapping):
                item_type = _format_type(root, items)
                if item_type and item_type != "any":
                    return f"array<{item_type}>"
        return str(raw_type)
    for combinator in ("oneOf", "anyOf"):
        branches = resolved.get(combinator)
        if isinstance(branches, list):
            seen: list[str] = []
            for branch in branches:
                if not isinstance(branch, Mapping):
                    continue
                branch_type = _format_type(root, branch)
                if branch_type and branch_type not in seen:
                    seen.append(branch_type)
            if seen:
                return " | ".join(seen)
    return "any"


def _collect_enums(root: Mapping[str, Any], node: Mapping[str, Any]) -> list[Any]:
    resolved = _resolve_ref(root, node)
    values: list[Any] = []
    if isinstance(resolved.get("enum"), list):
        values.extend(resolved["enum"])
    if resolved.get("type") == "array" and isinstance(resolved.get("items"), Mapping):
        item_resolved = _resolve_ref(root, resolved["items"])
        if isinstance(item_resolved.get("enum"), list):
            for val in item_resolved["enum"]:
                if val not in values:
                    values.append(val)
    for combinator in ("oneOf", "anyOf"):
        branches = resolved.get(combinator)
        if isinstance(branches, list):
            for branch in branches:
                if not isinstance(branch, Mapping):
                    continue
                for val in _collect_enums(root, branch):
                    if val not in values:
                        values.append(val)
    return values


def _extract_default(root: Mapping[str, Any], node: Mapping[str, Any]) -> tuple[bool, Any]:
    resolved = _resolve_ref(root, node)
    if "default" in resolved:
        return True, resolved["default"]
    for combinator in ("oneOf", "anyOf"):
        branches = resolved.get(combinator)
        if isinstance(branches, list):
            for branch in branches:
                if not isinstance(branch, Mapping):
                    continue
                branch_resolved = _resolve_ref(root, branch)
                if "default" in branch_resolved:
                    return True, branch_resolved["default"]
    return False, None


def _short_summary(text: str, max_len: int = 96) -> str:
    cleaned = " ".join(str(text).split())
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + "…"


def describe_schema_path(path: str | None = None) -> str:
    """Return a formatted human-readable description of a dot-separated schema path."""

    root = build_config_json_schema()
    raw_path = "" if path is None else str(path).strip()
    segments = [seg for seg in raw_path.split(".")] if raw_path else []
    if any(not seg for seg in segments):
        raise ValueError(f"Invalid config path {path!r}: empty segment")

    current: dict[str, Any] = _resolve_ref(root, root)
    traversed: list[str] = []

    for seg in segments:
        children = _collect_child_properties(root, current)
        if not children:
            parent_label = ".".join(traversed) if traversed else "(root)"
            raise ValueError(
                f"Config path {parent_label!r} is a leaf node and has no child keys "
                f"(cannot access {seg!r})."
            )
        if seg not in children:
            parent_label = ".".join(traversed) if traversed else "(root)"
            available = ", ".join(children.keys())
            raise ValueError(
                f"Unknown config key {seg!r} under {parent_label!r}. "
                f"Available keys: {available}"
            )
        traversed.append(seg)
        current = _resolve_ref(root, children[seg])

    display_path = ".".join(traversed) if traversed else "(root)"
    lines: list[str] = [f"Path: {display_path}"]

    description = current.get("description")
    if description:
        lines.append(f"Description: {description}")

    lines.append(f"Type: {_format_type(root, current)}")

    enums = _collect_enums(root, current)
    if enums:
        formatted_enums = ", ".join(
            json.dumps(val, ensure_ascii=False) if isinstance(val, str) else str(val)
            for val in enums
        )
        lines.append(f"Allowed values: {formatted_enums}")

    has_default, default_val = _extract_default(root, current)
    if has_default:
        lines.append(f"Default: {json.dumps(default_val, ensure_ascii=False)}")

    children = _collect_child_properties(root, current)
    if children:
        lines.append("Child keys:")
        key_width = max(len(k) for k in children)
        for key, child_raw in children.items():
            child_resolved = _resolve_ref(root, child_raw)
            child_type = _format_type(root, child_resolved)
            child_enums = _collect_enums(root, child_resolved)
            child_desc = _short_summary(child_resolved.get("description") or "")
            meta = f"[{child_type}]"
            if child_enums and len(child_enums) <= 8:
                enum_preview = "|".join(str(v) for v in child_enums)
                meta = f"[{child_type}: {enum_preview}]"
            lines.append(f"  {key.ljust(key_width)}  {meta} {child_desc}".rstrip())

    return "\n".join(lines)


def write_schema_file(path: Path | None = None) -> Path:
    """Generate and write the JSON Schema file to ``path`` (defaults to ``SCHEMA_PATH``)."""

    target = Path(path) if path is not None else SCHEMA_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(build_config_json_schema(), ensure_ascii=False, indent=2) + "\n"
    target.write_text(content, encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate or inspect the RoboParty Teleop YAML JSON Schema."
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help=f"Write JSON Schema to {SCHEMA_PATH} (or --output PATH).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional custom output path when used with --write.",
    )
    parser.add_argument(
        "--describe",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="Describe configuration schema options (e.g. --describe input.capture).",
    )
    args = parser.parse_args(argv)

    if args.write:
        written = write_schema_file(args.output)
        print(f"Wrote schema to {written}")
        if args.describe is None:
            return 0

    if args.describe is not None:
        try:
            print(describe_schema_path(args.describe or None))
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
