"""ZMQ output compatible with sim2real-rp1's RealtimeMotionBuffer."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from collections import deque
import json
import math
import threading
import time
from typing import Any, Mapping

from .zmq import ZmqSink
from ..sources.xrobot import _button_error


DEFAULT_SIM2REAL_MOTION_ENDPOINT = "tcp://*:28701"


def _as_mapping(reference: Any) -> Mapping[str, Any]:
    if isinstance(reference, Mapping):
        return reference
    if is_dataclass(reference) and not isinstance(reference, type):
        return asdict(reference)
    raise TypeError("sim2real motion output requires a RobotReference or mapping")


def _metadata(data: Mapping[str, Any]) -> Mapping[str, Any]:
    value = data.get("metadata", {})
    if not isinstance(value, Mapping):
        raise ValueError("metadata must be a mapping")
    return value


def _lookup(data: Mapping[str, Any], metadata: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        value = data.get(name)
        if value is not None:
            return value
        value = metadata.get(name)
        if value is not None:
            return value
    return None


def _names(value: Any, field: str) -> list[str]:
    if value is None or isinstance(value, (str, bytes)):
        raise ValueError(f"{field} must be a non-empty sequence of names")
    result = [str(name) for name in value]
    if not result or any(not name for name in result):
        raise ValueError(f"{field} must be a non-empty sequence of names")
    if len(set(result)) != len(result):
        raise ValueError(f"{field} contains duplicate names")
    return result


def _finite_float(value: Any, field: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field} contains a non-finite value")
    return result


def _vector(value: Any, size: int, field: str) -> list[float]:
    if value is None or isinstance(value, (str, bytes)):
        raise ValueError(f"{field} must contain exactly {size} values")
    result = [_finite_float(item, field) for item in value]
    if len(result) != size:
        raise ValueError(f"{field} must contain exactly {size} values; got {len(result)}")
    return result


def _matrix(value: Any, rows: int, columns: int, field: str) -> list[list[float]]:
    if value is None or isinstance(value, (str, bytes)):
        raise ValueError(f"{field} must have shape [{rows}, {columns}]")
    result = [_vector(row, columns, field) for row in value]
    if len(result) != rows:
        raise ValueError(f"{field} must have shape [{rows}, {columns}]; got {len(result)} rows")
    return result


def _nonnegative_int(value: Any, field: str) -> int:
    if value is None:
        raise ValueError(f"{field} is required")
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a non-negative integer")
    result = int(value)
    if result < 0 or result != value:
        raise ValueError(f"{field} must be a non-negative integer")
    return result


def build_sim2real_motion_payload(reference: Any) -> dict[str, Any]:
    """Validate and translate one reference to the sim2real motion wire schema."""

    data = _as_mapping(reference)
    metadata = _metadata(data)
    joint_names = _names(_lookup(data, metadata, "joint_names"), "joint_names")
    body_names = _names(_lookup(data, metadata, "body_names"), "body_names")

    joint_position = _vector(
        _lookup(data, metadata, "joint_position", "joint_pos"),
        len(joint_names),
        "joint_position",
    )
    body_position_raw = _lookup(data, metadata, "body_position", "body_pos_w")
    body_orientation_raw = _lookup(data, metadata, "body_orientation", "body_quat_w")
    if body_position_raw is None or body_orientation_raw is None:
        raise ValueError(
            "sim2real motion output requires body_position and body_orientation; "
            "MuJoCo FK is not implemented by this sink"
        )
    body_position = _matrix(body_position_raw, len(body_names), 3, "body_position")
    body_orientation = _matrix(body_orientation_raw, len(body_names), 4, "body_orientation")

    sequence = _nonnegative_int(
        _lookup(data, metadata, "seq", "sequence_id"),
        "sequence_id",
    )
    source_timestamp_ns = _nonnegative_int(
        _lookup(data, metadata, "smplx_t_ns", "source_timestamp_ns"),
        "source_timestamp_ns",
    )
    pico_recv_time_ns = _nonnegative_int(
        _lookup(
            data,
            metadata,
            "pico_recv_time_ns",
            "received_timestamp_ns",
            "source_timestamp_ns",
        ),
        "pico_recv_time_ns",
    )
    publish_t_ns_value = _lookup(data, metadata, "publish_t_ns")
    publish_t_ns = _nonnegative_int(
        time.time_ns() if publish_t_ns_value is None else publish_t_ns_value,
        "publish_t_ns",
    )

    return {
        "seq": sequence,
        "publish_t_ns": publish_t_ns,
        "smplx_t_ns": source_timestamp_ns,
        "pico_recv_time_ns": pico_recv_time_ns,
        "motion_first_frame": bool(
            _lookup(data, metadata, "motion_first_frame", "first_frame")
            or sequence == 1
        ),
        "joint_names": joint_names,
        "body_names": body_names,
        "joint_pos": joint_position,
        "body_pos_w": body_position,
        "body_quat_w": body_orientation,
    }


class Sim2RealMotionZmqSink(ZmqSink[Any]):
    """Publish validated references on sim2real-rp1's port 28701 contract."""

    def __init__(
        self,
        endpoint: str = DEFAULT_SIM2REAL_MOTION_ENDPOINT,
        *,
        context: Any = None,
        socket_type: int | None = None,
        bind: bool = True,
        latest_only: bool = True,
        control_endpoint: str | None = None,
    ) -> None:
        if control_endpoint == endpoint:
            raise ValueError("motion and control endpoints must differ")
        self.controls = (ZmqSink(control_endpoint, context=context, socket_type=socket_type,
                                 bind=bind, latest_only=False) if control_endpoint else None)
        self._buttons = deque(maxlen=64)
        self._button_lock = threading.Lock()
        self._last_buttons = None
        super().__init__(
            endpoint,
            topic="",
            context=context,
            socket_type=socket_type,
            encoder=self._encode_reference,
            bind=bind,
            latest_only=latest_only,
        )

    def _encode_reference(self, reference: Any) -> str:
        payload = build_sim2real_motion_payload(reference)
        if self.controls is not None:
            stamp = _nonnegative_int(_metadata(_as_mapping(reference)).get(
                "input_observed_monotonic_ns"), "input_observed_monotonic_ns")
            now = time.monotonic_ns()
            if not 0 < stamp <= now:
                raise ValueError("invalid input observation timestamp")
            payload["source_age_ms"] = (now - stamp) / 1e6
            payload["publish_t_ns"] = time.time_ns()
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)

    def _open(self):
        with self._button_lock:
            self._buttons.clear()
            self._last_buttons = None
        super()._open()
        try:
            if self.controls is not None:
                self.controls.open()
        except BaseException:
            super()._close()
            raise

    def on_source_sample(self, frame):
        if self.controls is None:
            return
        stamp = frame.received_monotonic_ns
        if not 0 <= time.monotonic_ns() - stamp < 200_000_000 or stamp <= 0:
            return
        buttons = {}
        for side in ("right", "left"):
            controller = frame.controllers.get(side)
            for field, key in (("primary", "key_one"), ("secondary", "key_two")):
                value = (controller.get(f"{field}_button", controller.get(field))
                         if isinstance(controller, Mapping) else getattr(controller, field, None))
                if _button_error(value) is not None:
                    return
                buttons[f"{side}_{key}"] = bool(value)
        identity = (frame.component_timestamps.get("controllers", frame.timestamp_ns),
                    tuple(buttons.values()))
        with self._button_lock:
            if identity != self._last_buttons:
                self._last_buttons = identity
                self._buttons.append((stamp, buttons))

    def tick(self):
        if self.controls is None:
            return
        with self._button_lock:
            buttons = list(self._buttons)
            self._buttons.clear()
        for stamp, levels in buttons:
            age = (time.monotonic_ns() - stamp) / 1e6
            if 0 <= age < 200:
                self.controls.publish({"t_ms": time.time() * 1000,
                                       "controller_age_ms": age, "controller_buttons": levels})

    def _close(self):
        try:
            if self.controls is not None:
                self.controls.close()
        finally:
            super()._close()
