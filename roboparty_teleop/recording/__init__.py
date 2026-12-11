"""Optional ROS 2 remote recording client, configuration, and Viser status panel."""

from .client import RecordingController
from .config import RECORDING_DEFAULTS, validate_recording
from .panel import RecordingPanel

__all__ = [
    "RECORDING_DEFAULTS",
    "RecordingController",
    "RecordingPanel",
    "validate_recording",
]
