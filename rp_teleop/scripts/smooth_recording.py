#!/usr/bin/env python3
"""Create a separate RP1 session with smoothed upper-body reference commands."""

import argparse
from collections import Counter
import copy
import hashlib
import json
from pathlib import Path

import numpy as np
import yaml
from mcap.reader import make_reader
from mcap.writer import Writer
from mcap_ros2.decoder import DecoderFactory
from mcap_ros2._dynamic import serialize_dynamic

from rp_teleop.outputs.ros2 import RP1_JOINT_NAMES

TOPIC = "/tracking/current_reference"
UPPER = slice(19, 35)  # Root (7), legs (12), then waist (2) and arms (14).


def sha256(path):
    with path.open("rb") as stream:
        result = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def smooth(times_ns, values, sigma_ms=60.0, gap_ms=100.0):
    """Time-weighted symmetric Gaussian; never bridge gaps or overshoot extrema."""
    times_ns = np.asarray(times_ns, dtype=np.int64)
    values = np.asarray(values, dtype=np.float64)
    if (values.ndim != 2 or len(values) != len(times_ns) or not len(values)
            or not np.isfinite(values).all() or np.any(np.diff(times_ns) <= 0)):
        raise ValueError("Expected finite samples with strictly increasing timestamps")
    if isinstance(sigma_ms, (bool, np.bool_)) or isinstance(gap_ms, (bool, np.bool_)):
        raise ValueError("sigma_ms and gap_ms must be finite and positive")
    try:
        sigma_ms, gap_ms = float(sigma_ms), float(gap_ms)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("sigma_ms and gap_ms must be finite and positive") from exc
    sigma, gap_s = sigma_ms / 1000.0, gap_ms / 1000.0
    if (not np.isfinite([sigma_ms, gap_ms, sigma, gap_s]).all()
            or min(sigma_ms, gap_ms, sigma, gap_s) <= 0):
        raise ValueError("sigma_ms and gap_ms must be representable, finite and positive")
    t = (times_ns - times_ns[0]) / 1e9
    result = values.copy()
    boundaries = np.r_[0, np.flatnonzero(np.diff(t) > gap_s) + 1, len(t)]
    for start, end in zip(boundaries[:-1], boundaries[1:]):
        ts, xs = t[start:end], values[start:end]
        if len(ts) < 2:
            continue
        # Voronoi time weights prevent receive-time jitter from biasing the mean.
        edges = np.r_[ts[0] - (ts[1] - ts[0]) / 2,
                      (ts[:-1] + ts[1:]) / 2,
                      ts[-1] + (ts[-1] - ts[-2]) / 2]
        widths = np.diff(edges)
        for i, stamp in enumerate(ts):
            lo = np.searchsorted(ts, stamp - 4 * sigma, side="left")
            # Include the current sample even if a tiny window rounds back to stamp.
            hi = np.searchsorted(ts, stamp + 4 * sigma, side="right")
            weights = np.exp(-0.5 * ((ts[lo:hi] - stamp) / sigma) ** 2) * widths[lo:hi]
            result[start + i] = (weights / weights.sum()) @ xs[lo:hi]
    return result


def metrics(raw, filtered):
    result = []
    for i, name in enumerate(RP1_JOINT_NAMES[12:]):
        delta = filtered[:, i] - raw[:, i]
        result.append({
            "joint": name,
            "rms_change_rad": float(np.sqrt(np.mean(delta ** 2))),
            "max_change_rad": float(np.max(np.abs(delta))),
            "raw_max_step_rad": float(np.max(np.abs(np.diff(raw[:, i])))),
            "smooth_max_step_rad": float(np.max(np.abs(np.diff(filtered[:, i])))),
            "raw_rms_step_rad": float(np.sqrt(np.mean(np.diff(raw[:, i]) ** 2))),
            "smooth_rms_step_rad": float(np.sqrt(np.mean(np.diff(filtered[:, i]) ** 2))),
        })
    return result


def process(source, output, sigma_ms=60.0, gap_ms=100.0):
    source, output = Path(source).resolve(), Path(output).resolve()
    if output.exists() or source in output.parents:
        raise ValueError("Output must be a new directory outside the source session")
    session = json.loads((source / "session.json").read_text())
    if session.get("schema_version") != 6 or session.get("status") != "saved":
        raise ValueError("Expected a saved schema-v6 session")
    bags = sorted((source / "bag").glob("*.mcap"))
    if len(bags) != 1:
        raise ValueError("This utility requires exactly one MCAP file")
    bag = bags[0]
    source_hash = sha256(bag)
    with bag.open("rb") as stream:
        rows = list(make_reader(stream, decoder_factories=[DecoderFactory()],
                                validate_crcs=True).iter_decoded_messages(topics=[TOPIC]))
    times = np.array([row.message.log_time for row in rows], dtype=np.int64)
    original = np.array([row.decoded_message.data for row in rows], dtype=np.float64)
    if original.shape != (len(rows), 35) or len(rows) < 2 or not np.isfinite(original).all():
        raise ValueError("Expected at least two RP1 35-value reference messages")
    filtered = original.copy()
    filtered[:, UPPER] = smooth(times, original[:, UPPER], sigma_ms, gap_ms).astype(np.float32)

    output.mkdir(parents=True)
    (output / "bag").mkdir()
    target_bag = output / "bag" / bag.name
    counts = Counter()
    reference_index = 0
    first = last = None
    with bag.open("rb") as src, target_bag.open("wb") as dst:
        reader = make_reader(src, validate_crcs=True)
        summary = reader.get_summary()
        writer = Writer(dst, enable_crcs=True, enable_data_crcs=True)
        writer.start(profile="ros2", library="rp_teleop.smooth_recording")
        schemas = {sid: writer.register_schema(s.name, s.encoding, s.data)
                   for sid, s in summary.schemas.items()}
        channels = {cid: writer.register_channel(c.topic, c.message_encoding,
                                                 schemas[c.schema_id], c.metadata)
                    for cid, c in summary.channels.items()}
        encoders = {}
        for schema, channel, message in reader.iter_messages():
            data = message.data
            if channel.topic == TOPIC:
                row = rows[reference_index]
                if message.log_time != row.message.log_time or data != row.message.data:
                    raise ValueError("Reference ordering changed")
                msg = row.decoded_message
                msg.data = filtered[reference_index].tolist()
                if schema.id not in encoders:
                    encoders[schema.id] = serialize_dynamic(schema.name, schema.data.decode())[schema.name]
                data = encoders[schema.id](msg)
                reference_index += 1
            writer.add_message(channels[channel.id], message.log_time, data,
                               message.publish_time, message.sequence)
            counts[channel.topic] += 1
            first = message.log_time if first is None else min(first, message.log_time)
            last = message.log_time if last is None else max(last, message.log_time)
        writer.finish()

    # Re-read every payload: only the selected reference elements may differ.
    checked = Counter()
    decoder = DecoderFactory()
    with bag.open("rb") as src, target_bag.open("rb") as dst:
        before = make_reader(src, validate_crcs=True).iter_messages()
        after = make_reader(dst, validate_crcs=True).iter_messages()
        from itertools import zip_longest
        for a, b in zip_longest(before, after):
            if a is None or b is None:
                raise ValueError("Message count changed")
            sa, ca, ma = a
            sb, cb, mb = b
            if ((ca.topic, ca.metadata, sa.name, sa.data, ma.log_time, ma.publish_time, ma.sequence)
                    != (cb.topic, cb.metadata, sb.name, sb.data, mb.log_time, mb.publish_time, mb.sequence)):
                raise ValueError("Message metadata changed")
            if ca.topic == TOPIC:
                decode = decoder.decoder_for(ca.message_encoding, sa)
                va, vb = decode(ma.data), decode(mb.data)
                index = checked[TOPIC]
                if (va.data[:19] != vb.data[:19]
                        or not np.array_equal(vb.data, filtered[index])
                        or va.layout.data_offset != vb.layout.data_offset
                        or [(d.label, d.size, d.stride) for d in va.layout.dim]
                        != [(d.label, d.size, d.stride) for d in vb.layout.dim]):
                    raise ValueError("Reference verification failed")
            elif ma.data != mb.data:
                raise ValueError(f"Unexpected change to {ca.topic}")
            checked[ca.topic] += 1
    if checked != counts or source_hash != sha256(bag):
        raise ValueError("Source hash or output counts changed")

    metadata = yaml.safe_load((source / "bag/metadata.yaml").read_text())
    info = metadata["rosbag2_bagfile_information"]
    info["message_count"] = sum(counts.values())
    info["starting_time"] = {"nanoseconds_since_epoch": first}
    info["duration"] = {"nanoseconds": last - first}
    info["relative_file_paths"] = [bag.name]
    info["files"] = [{"path": bag.name, "starting_time": info["starting_time"],
                      "duration": info["duration"], "message_count": sum(counts.values())}]
    for item in info["topics_with_message_count"]:
        item["message_count"] = counts[item["topic_metadata"]["name"]]
    (output / "bag/metadata.yaml").write_text(yaml.safe_dump(metadata, sort_keys=False))
    report = {
        "status": "complete", "source": str(source), "source_mcap_sha256": source_hash,
        "output_mcap_sha256": sha256(target_bag),
        "method": "symmetric Gaussian, timestamp-weighted, truncated at 4 sigma",
        "sigma_ms": sigma_ms, "gap_ms": gap_ms,
        "approx_minus3db_hz": float(np.sqrt(np.log(2)) / (2 * np.pi * sigma_ms / 1000)),
        "topic": TOPIC, "reference_frames": len(rows), "message_counts": dict(counts),
        "duration_s": (last - first) / 1e9,
        "verification": "All timestamps, sequences, layouts and other payloads preserved; source hash unchanged",
        "notes": ["Offline noncausal filter; boundary windows are truncated and normalized.",
                  "Recorded action and joint_states remain the original experiment, not a smoothed execution result.",
                  "Positive averaging weights prevent overshoot beyond each local input range.",
                  "No resampling, angle unwrapping or interpolation across gaps."],
        "joints": metrics(original[:, UPPER], filtered[:, UPPER]),
    }
    derived = copy.deepcopy(session)
    derived.update(session_id=output.name, path=str(output), message_counts=dict(counts),
                   processing={k: report[k] for k in ("source", "source_mcap_sha256", "method", "sigma_ms", "gap_ms", "topic")})
    (output / "session.json").write_text(json.dumps(derived, indent=2) + "\n")
    (output / "smoothing_report.json").write_text(json.dumps(report, indent=2) + "\n")
    np.savez_compressed(output / "comparison.npz", time_ns=times,
                        joint_names=np.array(RP1_JOINT_NAMES),
                        reference_raw=original, reference_smoothed=filtered)
    return report


def plot_comparison(output):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    data = np.load(output / "comparison.npz")
    t = (data["time_ns"] - data["time_ns"][0]) / 1e9
    fig, axes = plt.subplots(8, 2, figsize=(16, 22), sharex=True, constrained_layout=True)
    for i, ax in enumerate(axes.flat):
        ax.plot(t, data["reference_raw"][:, 19 + i], color="#708090", lw=1, label="Original")
        ax.plot(t, data["reference_smoothed"][:, 19 + i], color="#d1495b", lw=1, label="Smoothed")
        ax.set_title(RP1_JOINT_NAMES[12 + i], fontsize=10)
        ax.set_ylabel("rad")
        ax.grid(alpha=0.2)
    axes[0, 0].legend()
    for ax in axes[-1]:
        ax.set_xlabel("Time from first reference [s]")
    report = json.loads((output / "smoothing_report.json").read_text())
    fig.suptitle(f"Upper-body reference: original vs. Gaussian smoothing (sigma {report['sigma_ms']:g} ms)")
    fig.savefig(output / "comparison.png", dpi=130)
    plt.close(fig)
    delta = data["reference_smoothed"][:, UPPER] - data["reference_raw"][:, UPPER]
    selected = np.argsort(np.max(np.abs(delta), axis=0))[-4:][::-1]
    fig, axes = plt.subplots(2, 2, figsize=(12, 8), constrained_layout=True)
    for ax, index in zip(axes.flat, selected):
        peak = np.argmax(np.abs(delta[:, index]))
        window = np.abs(t - t[peak]) <= 0.6
        ax.plot(t[window], data["reference_raw"][window, 19 + index], ".-",
                color="#708090", lw=1, markersize=4, label="Original")
        ax.plot(t[window], data["reference_smoothed"][window, 19 + index], ".-",
                color="#d1495b", lw=1.5, markersize=3, label="Smoothed")
        ax.set(title=RP1_JOINT_NAMES[12 + index], xlabel="Time [s]", ylabel="rad")
        ax.grid(alpha=0.2)
        ax.legend()
    fig.suptitle("Largest reference changes: 1.2-second detail windows")
    fig.savefig(output / "comparison_detail.png", dpi=140)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--sigma-ms", type=float, default=60)
    parser.add_argument("--gap-ms", type=float, default=100)
    parser.add_argument("--plot", action="store_true")
    args = parser.parse_args()
    result = process(args.source, args.output, args.sigma_ms, args.gap_ms)
    if args.plot:
        plot_comparison(args.output)
    print(json.dumps(result, indent=2))
