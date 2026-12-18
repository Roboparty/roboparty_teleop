#!/usr/bin/env python3
"""Validate complete recorder interfaces without starting a ROS node."""

from __future__ import annotations

import sys


def main() -> int:
    try:
        from ament_index_python.packages import get_package_prefix
        from rclpy.type_support import check_for_type_support
        from capture_recorder.msg import RecordingStatus, VideoPacket, VectorSample
        from capture_recorder.srv import StartRecording, StopRecording

        interfaces = (RecordingStatus, VideoPacket, VectorSample, StartRecording, StopRecording)
        for interface in interfaces:
            check_for_type_support(interface)
        package_prefix = get_package_prefix("capture_recorder")
        print("Capture interfaces ready (RecordingStatus, VideoPacket, VectorSample, "
              f"StartRecording, StopRecording) from {package_prefix}")
    except Exception as exc:
        print(f"Capture interfaces unavailable: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
