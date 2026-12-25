"""Output sinks for RoboParty Teleop payloads.

Adapters are intentionally imported lazily so users can use the core sink
interface without installing ZMQ or ROS 2.
"""

from .base import Sink, SinkError, SinkState
from .ros2 import (
    DEFAULT_DEXHAND_TOPICS,
    Ros2DexHandSink,
    Ros2FloatArraySink,
    Ros2HumanPoseSink,
)
from .sim2real import (
    DEFAULT_SIM2REAL_MOTION_ENDPOINT,
    Sim2RealMotionZmqSink,
    build_sim2real_motion_payload,
)
from .zmq import ZmqSink

__all__ = [
    "Sink",
    "SinkError",
    "SinkState",
    "ZmqSink",
    "Sim2RealMotionZmqSink",
    "build_sim2real_motion_payload",
    "DEFAULT_SIM2REAL_MOTION_ENDPOINT",
    "DEFAULT_DEXHAND_TOPICS",
    "Ros2DexHandSink",
    "Ros2FloatArraySink",
    "Ros2HumanPoseSink",
]
