"""Offline schema-v6 MCAP inspection, at original receive timestamps."""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass, field
from fractions import Fraction
import hashlib
import heapq
import json
import os
from pathlib import Path
import shutil
import socket
import sys

import numpy as np

from ..outputs.ros2 import RP1_JOINT_NAMES

CACHE_VERSION = 4
TOPICS = {
    "/joint_states": "sensor_msgs/msg/JointState",
    "/action": "sensor_msgs/msg/JointState",
    "/tracking/current_reference": "std_msgs/msg/Float32MultiArray",
    "/dexhand_left/cmd": "std_msgs/msg/Int32MultiArray",
    "/dexhand_right/cmd": "std_msgs/msg/Int32MultiArray",
    "/imu": "sensor_msgs/msg/Imu",
    "/ego/left/video": "capture_recorder/msg/VideoPacket",
    "/ego/right/video": "capture_recorder/msg/VideoPacket",
    "/ego/accel": "capture_recorder/msg/VectorSample",
    "/ego/gyro": "capture_recorder/msg/VectorSample",
}
JOINTS = tuple(n.removesuffix("_joint") for n in RP1_JOINT_NAMES)
GROUPS = {"Left arm": JOINTS[14:21], "Right arm": JOINTS[21:28],
          "Left leg": JOINTS[:6], "Right leg": JOINTS[6:12], "Waist": JOINTS[12:14]}
HAND_NAMES = ("thumb_side", "thumb_flex", "index", "middle", "ring", "little")
COLORS = {"reference": [38, 166, 154], "wbc": [237, 158, 43], "actual": [64, 139, 235]}


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def cache_signatures_match(previous, expected):
    """Compare cache inputs without tying a replay to its source directory.

    Older reports included ``source`` in the signature. It remains accepted
    for compatibility, but source paths are metadata rather than cache input:
    the content hashes and replay options determine whether a cache is valid.
    """
    if not isinstance(previous, dict) or not isinstance(expected, dict):
        return False
    previous = dict(previous)
    expected = dict(expected)
    previous.pop("source", None)
    expected.pop("source", None)
    return previous == expected


def joint_order(names, source):
    """Generic WBC joint_N/action_N use RP1 URDF order, not CAN motor order."""
    names = list(names)
    prefix = "joint" if source == "actual" else "action"
    if names == [f"{prefix}_{i + 1}" for i in range(28)]:
        return list(range(28))
    if len(names) == 28 and len(set(names)) == 28 and set(names) == set(RP1_JOINT_NAMES):
        return [names.index(name) for name in RP1_JOINT_NAMES]
    raise ValueError(f"Unsupported {source} joint names; explicit RP1 28-DoF mapping required: {names}")


def numeric_fields(topic, msg):
    if topic in ("/joint_states", "/action"):
        source = "actual" if topic == "/joint_states" else "wbc"
        order = joint_order(msg.name, source)
        fields = {}
        for key in ("position", "velocity", "effort"):
            values = list(getattr(msg, key))
            if not values and key != "position":
                continue
            if len(values) != 28:
                raise ValueError(f"{topic}.{key}: expected 28 values, got {len(values)}")
            for name, index in zip(JOINTS, order):
                path = f"body/{name}/{source}" if key == "position" else f"{key}/{name}/{source}"
                fields[path] = values[index]
        return fields
    if topic == "/tracking/current_reference":
        if len(msg.data) != 35:
            raise ValueError("RP1 reference requires 35 values: root xyz, quaternion wxyz and 28 joints")
        return {**{f"reference_root/{axis}": value for axis, value in zip(
            ("x", "y", "z", "qw", "qx", "qy", "qz"), msg.data[:7])},
            **{f"body/{name}/reference": value for name, value in zip(JOINTS, msg.data[7:])}}
    if topic.startswith("/dexhand_"):
        if len(msg.data) != 6:
            raise ValueError(f"{topic}: expected six motor counts")
        side = "left" if topic == "/dexhand_left/cmd" else "right"
        return {f"hands/{side}/{name}": value for name, value in zip(HAND_NAMES, msg.data)}
    if topic == "/imu":
        fields = {}
        for key, axes in (("orientation", "xyzw"), ("angular_velocity", "xyz"),
                          ("linear_acceleration", "xyz")):
            valid = getattr(msg, key + "_covariance")[0] != -1
            fields.update({f"robot_imu/{key}/{axis}": getattr(getattr(msg, key), axis) if valid else np.nan
                           for axis in axes})
        return fields
    if topic in ("/ego/accel", "/ego/gyro"):
        return {f"ego_imu/{topic.rsplit('/', 1)[1]}/{axis}": getattr(msg, axis) for axis in "xyz"}
    return {}


def gap_series(times, values, threshold_ns, end_ns):
    """Break plots at expired samples without resampling valid measurements."""
    out_t, out_v = [], []
    for i, (stamp, value) in enumerate(zip(times, values)):
        out_t.append(stamp)
        out_v.append(value)
        following = times[i + 1] if i + 1 < len(times) else end_ns
        if following - stamp > threshold_ns:
            out_t.append(stamp + threshold_ns)
            out_v.append(float("nan"))
    return out_t, out_v


def availability(times, threshold_ns, start_ns, end_ns):
    stamps, values = [start_ns], [0]
    active = False
    for i, stamp in enumerate(times):
        if not active:
            stamps.append(stamp)
            values.append(1)
            active = True
        following = times[i + 1] if i + 1 < len(times) else end_ns
        if following - stamp > threshold_ns:
            stamps.append(stamp + threshold_ns)
            values.append(0)
            active = False
    stamps.append(end_ns)
    values.append(int(active))
    # Include the endpoint so constant availability is visible across the whole recording.
    unique = dict(zip(stamps, values))
    return list(unique), list(unique.values())


@dataclass
class TopicData:
    times: list = field(default_factory=list)
    publish: list = field(default_factory=list)
    header: list = field(default_factory=list)
    device: list = field(default_factory=list)
    receipt: list = field(default_factory=list)
    sequence: list = field(default_factory=list)
    fields: dict = field(default_factory=dict)

    def append(self, raw, msg, fields):
        if self.times and set(fields) != set(self.fields):
            raise ValueError("Numeric layout changed within a topic")
        self.times.append(raw.log_time)
        self.publish.append(raw.publish_time)
        if hasattr(msg, "header"):
            self.header.append(msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec)
        if hasattr(msg, "device_time_us"):
            self.device.append(msg.device_time_us)
            self.receipt.append(msg.receipt_time_ns)
            self.sequence.append(msg.sequence)
        for key, value in fields.items():
            self.fields.setdefault(key, []).append(value)


class VideoDecoder:
    def __init__(self, emit):
        import av
        self.codec = av.CodecContext.create("h264", "r")
        self.emit = emit
        self.packet_times = Counter()
        self.frame_times = []
        self.sizes = set()

    def push(self, message, stamp):
        import av
        if not self.packet_times and not message.keyframe:
            raise ValueError("Video must begin with an independently decodable keyframe")
        self.packet_times[stamp] += 1
        packet = av.Packet(bytes(message.data))
        packet.pts = stamp
        packet.time_base = Fraction(1, 10**9)
        self._frames(self.codec.decode(packet))

    def _frames(self, frames):
        for frame in frames:
            if frame.pts is None or frame.time_base is None:
                raise ValueError("Decoded video frame has no source timestamp")
            stamp = int(frame.pts * frame.time_base * 10**9)
            if not self.packet_times[stamp]:
                raise ValueError("Decoded frame cannot be associated with a recorded packet")
            if self.frame_times and stamp <= self.frame_times[-1]:
                raise ValueError("Video receive timestamps are not strictly increasing")
            self.frame_times.append(stamp)
            self.sizes.add((frame.width, frame.height))
            self.emit(frame, stamp)

    def finish(self):
        self._frames(self.codec.decode(None))
        if Counter(self.frame_times) != self.packet_times:
            raise ValueError("Decoded frames and video packets do not match one-to-one")


def blueprint(duration_s):
    import rerun.blueprint as b
    def plot(**kwargs):
        return b.TimeSeriesView(axis_x=b.TimeAxis(link="Independent", view_range=b.TimeRange(
            b.TimeRangeBoundary.absolute(seconds=0), b.TimeRangeBoundary.absolute(seconds=duration_s))), **kwargs)

    groups = [b.Grid(*(plot(origin=f"body/{name}",
                        name=name.removeprefix("left_").removeprefix("right_") + " [rad]")
                        for name in names), grid_columns=3, name=group)
              for group, names in GROUPS.items()]
    return b.Blueprint(
        b.Vertical(
            b.Horizontal(b.Spatial2DView(origin="cameras/left", name="EGO left"),
                         b.Spatial2DView(origin="cameras/right", name="EGO right")),
            b.Tabs(*groups,
                b.Horizontal(*(plot(origin=f"hands/{side}", name=side + " [counts]")
                               for side in ("left", "right")), name="Hands"),
                b.Grid(plot(origin="reference_root", contents=["+ $origin/x", "+ $origin/y", "+ $origin/z"], name="Reference position [m]"),
                       plot(origin="reference_root", contents=[f"+ $origin/{q}" for q in ("qw", "qx", "qy", "qz")], name="Reference quaternion [wxyz]"),
                       plot(origin="robot_imu/orientation", name="Robot orientation [xyzw]"),
                       plot(origin="robot_imu/angular_velocity", name="Robot gyro [rad/s]"),
                       plot(origin="robot_imu/linear_acceleration", name="Robot accel [m/s2]"),
                       plot(origin="ego_imu/accel", name="EGO accel [m/s2]"),
                       plot(origin="ego_imu/gyro", name="EGO gyro [rad/s]"), grid_columns=3, name="Root + IMU"),
                b.Grid(plot(origin="quality/available", name="Available (1) / absent or expired (0)"),
                       plot(origin="quality/interval_ms", name="Receive interval [ms]"),
                       plot(origin="quality/sequence_gap", name="Device sequence gaps"),
                       plot(origin="quality/header_offset_ms", name="Receive - header [ms]"),
                       grid_columns=2, name="Quality"),
                b.TextDocumentView(origin="session", name="Session"), active_tab=0),
            row_shares=[0.45, 0.55]),
        b.TimePanel(state="Expanded", timeline="recording"),
        b.SelectionPanel(state="Collapsed"), b.BlueprintPanel(state="Collapsed"),
        auto_layout=False, auto_views=False)


def log_series(recording, path, times, values, origin_ns, *, color=None, step=False):
    import rerun as rr
    if not times:
        return
    options = {"names": path.rsplit("/", 1)[-1]}
    if color is not None:
        options["colors"] = color
    if step:
        options["interpolation_mode"] = "StepAfter"
    recording.log(path, rr.SeriesLines(**options), static=True)
    recording.send_columns(path,
        indexes=[rr.TimeColumn("recording", duration=(np.asarray(times, dtype=np.int64) - origin_ns).astype("timedelta64[ns]"))],
        columns=rr.Scalars.columns(scalars=values))


def topic_report(data, threshold_ns):
    times = np.asarray(data.times, dtype=np.int64)
    intervals = np.diff(times)
    seq = np.diff(np.asarray(data.sequence, dtype=np.int64))
    duration = int(times[-1] - times[0]) if len(times) > 1 else 0
    return dict(count=len(times), first_time_ns=int(times[0]) if len(times) else None,
                last_time_ns=int(times[-1]) if len(times) else None,
                rate_hz=(len(times) - 1) * 1e9 / duration if duration else None,
                max_interval_ms=float(intervals.max() / 1e6) if len(intervals) else None,
                gaps_over_threshold=int(np.sum(intervals > threshold_ns)),
                duplicate_receive_times=int(np.sum(intervals == 0)),
                sequence_missing=int(np.maximum(seq - 1, 0).sum()),
                sequence_nonincreasing=int(np.sum(seq <= 0)),
                device_time_nonincreasing=int(np.sum(np.diff(data.device) <= 0)) if data.device else 0,
                nonfinite_values={k: int(np.sum(~np.isfinite(v))) for k, v in data.fields.items()
                                  if not np.isfinite(v).all()})


def manifest_warnings(manifest, count):
    import yaml
    if not manifest.is_file():
        return ["metadata.yaml is missing; counts were verified against MCAP summaries"]
    try:
        document = yaml.safe_load(manifest.read_text())
    except yaml.YAMLError:
        return ["metadata.yaml is invalid YAML; counts were verified against MCAP summaries"]
    info = document.get("rosbag2_bagfile_information") if isinstance(document, dict) else None
    if not isinstance(info, dict):
        return ["metadata.yaml is empty or has an invalid structure; counts were verified against MCAP summaries"]
    files = info.get("files", [])
    total = info.get("message_count")
    if (not isinstance(total, int) or not isinstance(files, list)
            or any(not isinstance(item, dict) or not isinstance(item.get("message_count"), int) for item in files)):
        return ["metadata.yaml has invalid message counts; counts were verified against MCAP summaries"]
    files_count = sum(item["message_count"] for item in files)
    if total != count or (files and files_count != count):
        return [f"metadata.yaml counts differ from MCAP: total={total}, files={files_count}, actual={count}"]
    return []


def build_replay(session, output, *, preview_width=960, stale_ms=100, hand_stale_ms=250):
    import rerun as rr
    from mcap.reader import make_reader
    from mcap_ros2.decoder import DecoderFactory

    session, output = Path(session).resolve(), Path(output).resolve()
    metadata = json.loads((session / "session.json").read_text())
    if metadata.get("schema_version") != 6:
        raise ValueError("Expected WBC capture schema_version=6 (H264 VideoPacket), not the legacy image format")
    bags = sorted((session / "bag").glob("*.mcap"))
    if not bags:
        raise ValueError(f"No MCAP found in {session / 'bag'}")
    manifest = session / "bag/metadata.yaml"
    sources = [session / "session.json", *bags, *([manifest] if manifest.is_file() else [])]
    signature = dict(cache_version=CACHE_VERSION,
                     hashes={str(p.relative_to(session)): digest(p) for p in sources},
                     preview_width=preview_width, stale_ms=stale_ms, hand_stale_ms=hand_stale_ms)
    report_path, rrd_path = output / "report.json", output / "replay.rrd"
    if output.exists():
        if report_path.is_file() and rrd_path.is_file():
            previous = json.loads(report_path.read_text())
            if (previous.get("status") == "complete"
                    and cache_signatures_match(previous.get("signature"), signature)):
                if previous.get("rrd_bytes") == rrd_path.stat().st_size and previous.get("rrd_sha256") == digest(rrd_path):
                    print(f"Using cache: {rrd_path}", flush=True)
                    return rrd_path, previous
        raise ValueError(f"Output exists but is incomplete or has different inputs/options: {output}; choose --output NEW_DIR")
    output.mkdir(parents=True)
    report = dict(status="building", signature=signature, source=str(session), session=metadata,
                  warnings=[], topics={}, videos={},
                  joint_order=list(RP1_JOINT_NAMES), timeline="MCAP receive time; no physical clock synchronization")
    record = None
    try:
        data = {topic: TopicData() for topic in TOPICS}
        with ExitStack() as stack:
            readers = [make_reader(stack.enter_context(p.open("rb")), decoder_factories=[DecoderFactory()],
                                   validate_crcs=True) for p in bags]
            summaries = [r.get_summary() for r in readers]
            if any(s is None or s.statistics is None for s in summaries):
                raise ValueError("MCAP has no finalized summary; repair or inspect the original recording first")
            for summary in summaries:
                for channel in summary.channels.values():
                    if channel.topic not in TOPICS or summary.schemas[channel.schema_id].name != TOPICS[channel.topic]:
                        raise ValueError(f"Unsupported topic/type: {channel.topic}; refusing silent omission")
            start_ns = min(s.statistics.message_start_time for s in summaries)
            end_ns = max(s.statistics.message_end_time for s in summaries)
            report.update(start_time_ns=start_ns, end_time_ns=end_ns, duration_s=(end_ns-start_ns)/1e9)
            record = rr.RecordingStream("rp_teleop/raw_capture", recording_id=metadata.get("session_id"))
            record.save(str(rrd_path))
            record.send_blueprint(blueprint(report["duration_s"]))
            decoders = {}

            def image_sink(side):
                path = f"cameras/{side}"
                last_ns = None

                def emit(frame, stamp):
                    nonlocal last_ns
                    if last_ns is not None and stamp - last_ns > stale_ms * 1e6:
                        record.set_time("recording", duration=np.timedelta64(last_ns + int(stale_ms * 1e6) - start_ns, "ns"))
                        record.log(path, rr.Clear(recursive=True))
                    width = min(frame.width, preview_width)
                    height = max(1, round(frame.height * width / frame.width))
                    rgb = frame.reformat(width=width, height=height, format="rgb24").to_ndarray()
                    record.set_time("recording", duration=np.timedelta64(stamp-start_ns, "ns"))
                    record.log(path, rr.Image(rgb).compress(jpeg_quality=80))
                    last_ns = stamp
                return emit

            count = 0
            streams = [r.iter_decoded_messages() for r in readers]
            for schema, channel, raw, msg in heapq.merge(*streams, key=lambda item: item[2].log_time):
                topic = channel.topic
                if topic not in TOPICS or schema.name != TOPICS[topic]:
                    raise ValueError(f"Unsupported topic/type: {topic}")
                data[topic].append(raw, msg, numeric_fields(topic, msg))
                if topic.endswith("/video"):
                    if topic not in decoders:
                        decoders[topic] = VideoDecoder(image_sink(topic.split("/")[2]))
                    decoders[topic].push(msg, raw.log_time)
                count += 1
                if count % 10000 == 0:
                    print(f"Read {count} messages ({(raw.log_time-start_ns)/1e9:.1f}s)", flush=True)
            for topic, decoder in decoders.items():
                decoder.finish()
                report["videos"][topic] = dict(packets=len(data[topic].times), frames=len(decoder.frame_times),
                                               source_sizes=sorted(decoder.sizes))
                if end_ns - decoder.frame_times[-1] > stale_ms * 1e6:
                    record.set_time("recording", duration=np.timedelta64(decoder.frame_times[-1] + int(stale_ms*1e6)-start_ns, "ns"))
                    record.log(f"cameras/{topic.split('/')[2]}", rr.Clear(recursive=True))
            expected = sum(s.statistics.message_count for s in summaries)
            if count != expected:
                raise ValueError(f"MCAP summary count {expected} differs from decoded count {count}")
            expected_topics = Counter()
            for summary in summaries:
                for channel_id, channel in summary.channels.items():
                    expected_topics[channel.topic] += summary.statistics.channel_message_counts.get(channel_id, 0)
            if any(len(data[t].times) != n for t, n in expected_topics.items()):
                raise ValueError("Decoded topic counts differ from MCAP summary")

        for topic, values in data.items():
            threshold = int((hand_stale_ms if topic.startswith("/dexhand") else stale_ms) * 1e6)
            info = topic_report(values, threshold)
            report["topics"][topic] = info
            alias = topic.strip("/").replace("/", "_")
            for path, samples in values.fields.items():
                stamps, samples = gap_series(values.times, samples, threshold, end_ns)
                source = path.rsplit("/", 1)[-1]
                log_series(record, path, stamps, samples, start_ns, color=COLORS.get(source),
                           step=path.startswith("hands/"))
            stamps, available = availability(values.times, threshold, start_ns, end_ns)
            log_series(record, f"quality/available/{alias}", stamps, available, start_ns, step=True)
            log_series(record, f"quality/interval_ms/{alias}", values.times[1:],
                       np.diff(values.times)/1e6, start_ns)
            if values.sequence:
                log_series(record, f"quality/sequence_gap/{alias}", values.times[1:],
                           np.maximum(np.diff(values.sequence)-1, 0), start_ns)
                log_series(record, f"clocks/device_elapsed_s/{alias}", values.times,
                           (np.asarray(values.device)-values.device[0])/1e6, start_ns)
                log_series(record, f"clocks/receive_minus_receipt_ms/{alias}", values.times,
                           (np.asarray(values.times)-np.asarray(values.receipt))/1e6, start_ns)
            if values.header:
                offsets = (np.asarray(values.times)-np.asarray(values.header))/1e6
                offsets[np.asarray(values.header) == 0] = np.nan
                log_series(record, f"quality/header_offset_ms/{alias}", values.times, offsets, start_ns)
            log_series(record, f"clocks/receive_minus_publish_ms/{alias}", values.times,
                       (np.asarray(values.times)-np.asarray(values.publish))/1e6, start_ns)
            if topic in metadata.get("topics", []) and not values.times:
                report["warnings"].append(f"Missing recorded topic: {topic}")
            if (info["gaps_over_threshold"] or info["sequence_missing"] or info["sequence_nonincreasing"]
                    or info["device_time_nonincreasing"] or info["duplicate_receive_times"]):
                report["warnings"].append(f"Timing/sequence gaps: {topic}")
            if info["nonfinite_values"]:
                report["warnings"].append(f"Invalid numeric fields: {topic}")
            declared = metadata.get("message_counts", {}).get(topic)
            if declared is not None and declared != len(values.times):
                report["warnings"].append(f"session.json count differs: {topic}: {declared} vs {len(values.times)}")
        report["message_count"] = count
        report["warnings"].extend(manifest_warnings(manifest, count))
        if metadata.get("status") != "saved" or metadata.get("error") or metadata.get("queue_dropped", 0):
            report["warnings"].append("Recorder reports incomplete data, an error or queue drops; inspect session metadata")
        document = (f"# {metadata.get('session_id', session.name)}\n\n"
                    f"Task: {metadata.get('task', '')}\n\nDuration: {report['duration_s']:.3f} s\n\n"
                    f"Messages: {count}\n\nSource: {session}\n\n"
                    f"Warnings: {json.dumps(report['warnings'], ensure_ascii=False)}")
        record.log("session", rr.TextDocument(document, media_type="text/markdown"), static=True)
        record.flush()
        record.disconnect()
        record = None
        report.update(status="complete", rrd_bytes=rrd_path.stat().st_size, rrd_sha256=digest(rrd_path))
    except Exception as exc:
        report.update(status="failed", error=str(exc))
        raise
    finally:
        if record is not None:
            record.disconnect()
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"Saved {rrd_path}\nReport: {report_path}", flush=True)
    return rrd_path, report


def free_port(preferred, excluded=()):
    for port in range(preferred, min(preferred + 100, 65536)):
        if port in excluded:
            continue
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"No free local port near {preferred}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path, help="Directory containing session.json and bag/*.mcap")
    parser.add_argument("--output", type=Path, help="Cache directory; default: SESSION/replay")
    parser.add_argument("--save-only", action="store_true", help="Build/validate cache without opening a viewer")
    parser.add_argument("--mode", choices=("web", "local"), default="web")
    parser.add_argument("--web-port", type=int, default=9090)
    parser.add_argument("--grpc-port", type=int, default=9876)
    parser.add_argument("--preview-width", type=int, default=960)
    parser.add_argument("--stale-ms", type=float, default=100)
    parser.add_argument("--hand-stale-ms", type=float, default=250)
    args = parser.parse_args(argv)
    if args.preview_width < 32 or not np.isfinite([args.stale_ms, args.hand_stale_ms]).all() or min(args.stale_ms, args.hand_stale_ms) <= 0:
        parser.error("preview-width must be >=32; freshness thresholds must be finite and positive")
    if not all(1 <= p <= 65535 for p in (args.web_port, args.grpc_port)):
        parser.error("Ports must be between 1 and 65535")
    try:
        rrd, report = build_replay(args.session.expanduser(), (args.output or args.session / "replay").expanduser(),
                                   preview_width=args.preview_width, stale_ms=args.stale_ms, hand_stale_ms=args.hand_stale_ms)
        if args.save_only:
            return 0
        executable = shutil.which("rerun") or str(Path(sys.executable).with_name("rerun"))
        command = [executable, str(rrd), "--bind", "127.0.0.1", "--port", "auto"]
        if args.mode == "web":
            web = free_port(args.web_port)
            grpc = free_port(args.grpc_port, excluded=(web,))
            command = [executable, str(rrd), "--serve-web", "--bind", "127.0.0.1",
                       "--port", str(grpc), "--web-viewer-port", str(web),
                       "--server-memory-limit", str(max(1024**3, report["rrd_bytes"] * 3)) + "B"]
            print(f"Viewer: http://127.0.0.1:{web}/?url=rerun%2Bhttp%3A%2F%2F127.0.0.1%3A{grpc}%2Fproxy", flush=True)
            print("Ctrl+C stops the viewer server. The original recording and replay cache are retained.", flush=True)
        os.execv(executable, command)
    except (ValueError, OSError, RuntimeError) as exc:
        parser.exit(1, f"Replay failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
