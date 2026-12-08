"""Adapter boundary for Roboparty's bilateral arm IK."""

from __future__ import annotations

from typing import Any, Callable

from .base import RobotReference, require_components


class RobopartyArmIKProcessor:
    name = "roboparty_arm_ik"
    required_components = frozenset({"left_wrist", "right_wrist"})

    @property
    def update_components(self) -> frozenset[str]:
        source = getattr(self._target_mapper, "wrist_source", "auto")
        by_source = {
            "controller": {
                "controller:left:pose",
                "controller:right:pose",
            },
            "hand": {"hand:left", "hand:right"},
            "body": {"body"},
            "auto": {
                "body",
                "hand:left",
                "hand:right",
                "controller:left:pose",
                "controller:right:pose",
            },
        }
        components = set(by_source[source])
        if bool(getattr(self._target_mapper, "recenter_head_translation", False)):
            components.add("head")
        return frozenset(components)

    def inputs_available(self, frame: Any) -> bool:
        source = getattr(self._target_mapper, "wrist_source", "auto")
        if frame.wrist("left", source) is None or frame.wrist("right", source) is None:
            return False
        return not bool(
            getattr(self._target_mapper, "recenter_head_translation", False)
        ) or frame.headset is not None

    def __init__(self, solver: Any | None = None, *, factory: Callable[..., Any] | None = None, target_mapper: Callable[[Any], tuple[Any, Any]] | None = None, locked_joint_indices: tuple[int, ...] = (4, 9), **kwargs: Any) -> None:
        self._solver = solver
        self._factory = factory
        self._target_mapper = target_mapper
        self._locked_joint_indices = locked_joint_indices
        self._kwargs = kwargs

    def _get_solver(self) -> Any:
        if self._solver is None:
            if self._factory is None:
                raise RuntimeError(
                    "Roboparty arm IK solver is not configured. Pass an RPOArmIK "
                    "instance or a factory."
                )
            self._solver = self._factory(**self._kwargs)
        return self._solver

    def start(self) -> None:
        """Construct the solver before frame handling so setup errors stay fatal."""

        self._get_solver()

    def component_timestamps(self, frame: Any) -> dict[str, int]:
        source = getattr(self._target_mapper, "wrist_source", "auto")
        left, right = frame.wrist("left", source), frame.wrist("right", source)
        if left is None or right is None:
            return {}
        timestamps = {
            "left_wrist": left.timestamp_ns,
            "right_wrist": right.timestamp_ns,
        }
        if bool(getattr(self._target_mapper, "recenter_head_translation", False)):
            if frame.headset is not None:
                timestamps["head"] = frame.headset.timestamp_ns
        return timestamps

    def process(self, frame: Any) -> RobotReference:
        require_components(frame, self.required_components, self.name)
        if self._target_mapper is not None:
            left_pose, right_pose = self._target_mapper(frame)
        else:
            left, right = frame.left_wrist, frame.right_wrist
            invalid = [pose.frame_id for pose in (left, right) if pose.frame_id != "robot_waist"]
            if invalid:
                raise ValueError("arm IK requires robot_waist targets; configure an arm target mapper for " + repr(invalid))
            left_pose, right_pose = left.pose, right.pose
        result = self._get_solver().solve_ik(left_pose, right_pose)
        if isinstance(result, tuple):
            joint_position, effort = result[0], result[1] if len(result) > 1 else None
        else:
            joint_position, effort = result, None
        joint_position = list(joint_position)
        effort = list(effort) if effort is not None else None
        for index in self._locked_joint_indices:
            if index >= len(joint_position):
                raise ValueError(f"locked arm joint index {index} exceeds IK result length")
            joint_position[index] = 0.0
            if effort is not None:
                effort[index] = 0.0
        wrist_source = getattr(self._target_mapper, "wrist_source", "auto")
        left_wrist = frame.wrist("left", wrist_source)
        right_wrist = frame.wrist("right", wrist_source)
        return RobotReference(
            sequence_id=frame.sequence_id,
            source_timestamp_ns=frame.source_timestamp_ns,
            processor=self.name,
            joint_position=joint_position,
            velocity=[0.0] * len(joint_position),
            effort=effort,
            metadata={
                "wrist_source": wrist_source,
                "left_wrist_timestamp_ns": left_wrist.timestamp_ns,
                "right_wrist_timestamp_ns": right_wrist.timestamp_ns,
            },
        )
