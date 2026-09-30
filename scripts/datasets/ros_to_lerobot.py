#!/usr/bin/env python3
"""Project ROS 2 MCAP sessions onto a receive-time grid, observation only.

No action labels, unit conversions, interpolation or clock corrections are inferred.
The original bags remain the source of truth for full-rate signals.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from dataclasses import dataclass
import hashlib
import io
import json
import math
from pathlib import Path

import numpy as np


@dataclass
class Sample:
    log_ns: int
    publish_ns: int
    header_ns: int
    values: dict


# Explicit RP1 profile, including the absent right hand (configured six channels).
TOPICS = {
    '/ego/left/image/compressed': ('images.ego_left', 'sensor_msgs/msg/CompressedImage'),
    '/ego/right/image/compressed': ('images.ego_right', 'sensor_msgs/msg/CompressedImage'),
    '/ego/imu': ('ego_imu', 'sensor_msgs/msg/Imu'),
    '/joint_states': ('joint_states', 'sensor_msgs/msg/JointState'),
    '/imu': ('imu', 'sensor_msgs/msg/Imu'),
    '/action': ('ros_action', 'sensor_msgs/msg/JointState'),
    '/tracking/current_reference': ('tracking_reference', 'std_msgs/msg/Float32MultiArray'),
    '/dexhand_left/cmd': ('dexhand_left_cmd', 'std_msgs/msg/Int32MultiArray'),
    '/dexhand_right/cmd': ('dexhand_right_cmd', 'std_msgs/msg/Int32MultiArray'),
}


def feature(dtype, size, names=None):
    return {'dtype': dtype, 'shape': (size,), 'names': names}


def select_sample(times, time_ns, max_age_ns):
    """Last received sample, never a future sample; stale samples stay identifiable."""
    i = bisect_right(times, time_ns) - 1
    if i < 0:
        return None, -1, False
    age = time_ns - times[i]
    return i, age, age <= max_age_ns


def joint_values(msg, names):
    if len(set(msg.name)) != len(msg.name) or set(msg.name) != set(names):
        raise ValueError('Joint names changed or contain duplicates')
    order = [msg.name.index(name) for name in names]
    result = {}
    for field in ('position', 'velocity', 'effort'):
        values = getattr(msg, field)
        if len(values) not in (0, len(names)):
            raise ValueError(f'Invalid JointState.{field} length: {len(values)}')
        result[field] = np.asarray([values[i] for i in order], dtype=np.float64) if values else None
    return result


def read_session(path):
    from mcap.reader import make_reader
    from mcap_ros2.decoder import DecoderFactory
    from PIL import Image

    session = json.loads((path / 'session.json').read_text())
    bags = sorted((path / 'bag').glob('*.mcap'))
    if not bags:
        raise ValueError(f'No MCAP files in {path}/bag')
    samples = {t: [] for t in TOPICS}
    specs, descriptors, hashes = {}, {}, {}
    for bag in bags:
        with bag.open('rb') as stream:
            hashes[str(bag.relative_to(path))] = hashlib.file_digest(stream, 'sha256').hexdigest()
        with bag.open('rb') as stream:
            reader = make_reader(stream, decoder_factories=[DecoderFactory()], validate_crcs=True)
            summary = reader.get_summary()
            if summary:
                unknown = {c.topic for c in summary.channels.values()} - TOPICS.keys()
                if unknown:
                    raise ValueError(f'Unmapped topics (refusing silent omission): {sorted(unknown)}')
            for schema, channel, raw, msg in reader.iter_decoded_messages():
                topic = channel.topic
                if topic not in TOPICS or schema.name != TOPICS[topic][1]:
                    raise ValueError(f'Unsupported topic/type: {topic}: {schema.name}')
                alias, kind = TOPICS[topic]
                prefix = 'observation.' + alias
                header = getattr(msg, 'header', None)
                header_ns = header.stamp.sec * 10**9 + header.stamp.nanosec if header else -1
                desc = {'ros_type': kind, 'frame_id': header.frame_id if header else None}
                local_specs = {}
                if kind.endswith('/CompressedImage'):
                    payload = bytes(msg.data)
                    with Image.open(io.BytesIO(payload)) as im:
                        shape = (im.height, im.width, 3)
                    desc['format'] = msg.format
                    local_specs[''] = {'dtype': 'video', 'shape': shape, 'names': ['height', 'width', 'channels']}
                    values = {'': payload}
                elif kind.endswith('/JointState'):
                    names = descriptors.get(topic, {}).get('joint_names', list(msg.name))
                    if not names:
                        raise ValueError(f'{topic}: unnamed joints require an explicit mapping')
                    desc['joint_names'] = names
                    values = joint_values(msg, names)
                    local_specs = {f: feature('float64', len(names), names) for f in values}
                elif kind.endswith('/Imu'):
                    values = {}
                    for field, axes in [('orientation', 'xyzw'), ('angular_velocity', 'xyz'), ('linear_acceleration', 'xyz')]:
                        values[field] = np.asarray([getattr(getattr(msg, field), a) for a in axes], dtype=np.float64)
                        values[field + '_covariance'] = np.asarray(getattr(msg, field + '_covariance'), dtype=np.float64)
                        local_specs[field] = feature('float64', len(axes), list(axes))
                        local_specs[field + '_covariance'] = feature('float64', 9)
                else:
                    desc['layout'] = {'data_offset': msg.layout.data_offset, 'dim': [
                        {'label': d.label, 'size': d.size, 'stride': d.stride} for d in msg.layout.dim]}
                    dtype = 'int32' if kind.endswith('/Int32MultiArray') else 'float32'
                    if not msg.data:
                        raise ValueError(f'{topic}: empty MultiArray requires a declared shape')
                    values = {'data': np.asarray(msg.data, dtype=dtype)}
                    local_specs['data'] = feature(dtype, len(msg.data))
                if topic in descriptors and descriptors[topic] != desc:
                    raise ValueError(f'{topic}: frame_id, image format, or array layout changed')
                descriptors[topic] = desc
                for field, spec in local_specs.items():
                    key = prefix + ('.' + field if field else '')
                    if key in specs and specs[key] != spec:
                        raise ValueError(f'{topic}: feature shape changed: {key}')
                    specs[key] = spec
                for v in values.values():
                    if isinstance(v, np.ndarray) and not np.isfinite(v).all():
                        raise ValueError(f'{topic}: non-finite numeric values')
                samples[topic].append(Sample(raw.log_time, raw.publish_time, header_ns, values))
    if not any(samples.values()):
        raise ValueError(f'No messages in {path}')
    for records in samples.values():
        records.sort(key=lambda s: s.log_ns)
    return session, samples, specs, descriptors, hashes


def complete_specs(specs, hand_width):
    specs = dict(specs)
    for side in ('left', 'right'):
        key = f'observation.dexhand_{side}_cmd.data'
        expected = feature('int32', hand_width)
        if key in specs and specs[key] != expected:
            raise ValueError(f'{key}: does not match --hand-width={hand_width}')
        specs[key] = expected
    for topic, (alias, _) in TOPICS.items():
        prefix = 'observation.' + alias
        if not any(k == prefix or k.startswith(prefix + '.') for k in specs):
            raise ValueError(f'Cannot infer shape for absent topic {topic} across all sessions')
    return specs


def auxiliary_key(key):
    # LeRobot 0.6.1 stats treat ANY feature containing "image" as pixels.
    # Keep scalar camera metadata outside observation.images.*.
    return key.replace('observation.images.', 'observation.cameras.', 1)


def all_features(specs):
    result = dict(specs)
    for key in specs:
        result[auxiliary_key(key) + '.valid'] = feature('bool', 1)
    result['observation.source_time_ns'] = feature('int64', 1)
    for alias, _ in TOPICS.values():
        prefix = auxiliary_key('observation.' + alias)
        for name in ('log_time_ns', 'publish_time_ns', 'header_time_ns', 'age_ns'):
            result[prefix + '.' + name] = feature('int64', 1)
        result[prefix + '.present'] = feature('bool', 1)
        result[prefix + '.fresh'] = feature('bool', 1)
    return result


def frames(samples, specs, fps, max_age_ms, hand_max_age_ms):
    from PIL import Image

    bounds = [s.log_ns for records in samples.values() for s in records]
    start, end = min(bounds), max(bounds)
    # Include a final grid point at/after the last message, so late hand commands
    # aren't lost just because they arrive between the last two grid points.
    count = math.ceil((end - start) * fps / 10**9) + 1
    times = {t: [s.log_ns for s in records] for t, records in samples.items()}
    topic_specs = {t: {k: v for k, v in specs.items() if k == 'observation.' + alias or k.startswith('observation.' + alias + '.')}
                   for t, (alias, _) in TOPICS.items()}
    image_cache = {}
    for frame_index in range(count):
        time_ns = start + round(frame_index * 10**9 / fps)
        frame = {'observation.source_time_ns': np.array([time_ns], dtype=np.int64)}
        for topic, (alias, _) in TOPICS.items():
            prefix = 'observation.' + alias
            max_age = hand_max_age_ms if '/dexhand_' in topic else max_age_ms
            i, age, fresh = select_sample(times[topic], time_ns, round(max_age * 10**6))
            sample = samples[topic][i] if i is not None else None
            for name, val in [('present', sample is not None), ('fresh', fresh), ('age_ns', age),
                              ('log_time_ns', sample.log_ns if sample else -1),
                              ('publish_time_ns', sample.publish_ns if sample else -1),
                              ('header_time_ns', sample.header_ns if sample else -1)]:
                frame[auxiliary_key(prefix) + '.' + name] = np.array([val], dtype=np.bool_ if isinstance(val, bool) else np.int64)
            for key, spec in topic_specs[topic].items():
                field = key[len(prefix):].lstrip('.')
                value = sample.values.get(field) if sample else None
                valid = fresh and value is not None
                if sample and field in ('orientation', 'angular_velocity', 'linear_acceleration'):
                    # ROS IMU covariance[0] == -1 explicitly means unavailable.
                    valid = valid and sample.values[field + '_covariance'][0] != -1
                if spec['dtype'] == 'video':
                    if value is None:
                        value = np.zeros(spec['shape'], dtype=np.uint8)
                    elif image_cache.get(topic, (None,))[0] == i:
                        value = image_cache[topic][1]
                    else:
                        with Image.open(io.BytesIO(value)) as im:
                            value = np.asarray(im.convert('RGB')).copy()
                        image_cache[topic] = (i, value)
                elif value is None:
                    value = np.zeros(spec['shape'], dtype=spec['dtype'])
                frame[key] = value
                frame[auxiliary_key(key) + '.valid'] = np.array([valid], dtype=np.bool_)
        yield frame


def convert(args):
    from lerobot.datasets import LeRobotDataset
    from lerobot.configs.video import RGBEncoderConfig

    output = args.output.resolve()
    if output.exists():
        raise ValueError(f'Refusing to overwrite existing output: {output}')
    paths = [p.resolve() for p in args.sessions]
    if len(set(paths)) != len(paths):
        raise ValueError('Duplicate input sessions')
    specs, descriptors, scanned = {}, {}, []
    for path in paths:
        print(f'Inspecting {path.name}', flush=True)
        session, samples, found, desc, hashes = read_session(path)
        for key, spec in found.items():
            if key in specs and specs[key] != spec:
                raise ValueError(f'Incompatible sessions: {key}')
            specs[key] = spec
        for topic, descriptor in desc.items():
            if topic in descriptors and descriptors[topic] != descriptor:
                raise ValueError(f'Incompatible topic descriptors: {topic}')
            descriptors[topic] = descriptor
        scanned.append((session, hashes))
        del samples
    specs = complete_specs(specs, args.hand_width)
    report = {
        'status': 'writing', 'lerobot_version': '0.6.1', 'observation_only': True,
        'fps': args.fps, 'alignment': 'last received sample at or before receive-time grid; no interpolation',
        'max_age_ms': args.max_age_ms, 'hand_max_age_ms': args.hand_max_age_ms,
        'hand_width': args.hand_width, 'missing_numeric_fill': 0, 'missing_image_fill': 'black',
        'missing_timestamp_fill': -1, 'stale_values': 'retained with fresh=false and valid=false',
        'statistics': 'LeRobot statistics include placeholders/stale values; recompute with validity masks before training',
        'raw_data': 'MCAP retained in input directories; resampling does not preserve every original message',
        'topics': {t: {'prefix': 'observation.' + a, 'metadata_prefix': auxiliary_key('observation.' + a), **descriptors.get(t, {'ros_type': k, 'unobserved': True})}
                   for t, (a, k) in TOPICS.items()},
        'episodes': [],
    }
    dataset = LeRobotDataset.create(
        repo_id=args.repo_id, root=output, fps=args.fps, robot_type='rp1',
        features=all_features(specs), use_videos=True, video_backend='pyav',
        rgb_encoder=RGBEncoderConfig(vcodec='h264', crf=18, preset='fast'), image_writer_threads=4,
        encoder_threads=4,
    )
    report_path = output / 'conversion_report.json'
    try:
        for episode_index, path in enumerate(paths):
            print(f'Converting episode {episode_index}: {path.name}', flush=True)
            session, samples, _, _, hashes = read_session(path)
            if hashes != scanned[episode_index][1] or session != scanned[episode_index][0]:
                raise ValueError(f'Input changed during conversion: {path}')
            task = str(session.get('task') or 'unlabeled')
            valid_counts = {k: 0 for k in specs}
            count = 0
            for frame in frames(samples, specs, args.fps, args.max_age_ms, args.hand_max_age_ms):
                for k in specs:
                    valid_counts[k] += int(frame[auxiliary_key(k) + '.valid'][0])
                dataset.add_frame({**frame, 'task': task})
                count += 1
            print(f'Encoding {count} frames per camera', flush=True)
            dataset.save_episode()
            episode_report = {'episode_index': episode_index, 'source': str(path), 'sha256': hashes,
                              'session': session, 'frames': count, 'valid_frames': valid_counts,
                              'grid_start_ns': min(r[0].log_ns for r in samples.values() if r),
                              'grid_end_ns': int(frame['observation.source_time_ns'][0]), 'topics': {}}
            for topic, records in samples.items():
                offsets = [(s.log_ns - s.publish_ns) / 10**6 for s in records if s.publish_ns > 0]
                episode_report['topics'][topic] = {
                    'messages': len(records), 'first_log_ns': records[0].log_ns if records else None,
                    'last_log_ns': records[-1].log_ns if records else None,
                    'receive_minus_publish_ms_median': float(np.median(offsets)) if offsets else None,
                }
            report['episodes'].append(episode_report)
            report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
            del samples
        dataset.finalize()
        report['status'] = 'complete'
    except BaseException as exc:
        report['status'] = 'failed'
        report['error'] = str(exc)
        raise
    finally:
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
        dataset.writer.stop_image_writer()
    print(f'Saved {len(paths)} episodes to {output}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sessions', nargs='+', type=Path, help='Directories containing session.json and bag/*.mcap')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--repo-id', default='local/rp1_observations')
    parser.add_argument('--fps', type=int, default=30)
    parser.add_argument('--max-age-ms', type=float, default=100)
    parser.add_argument('--hand-max-age-ms', type=float, default=250)
    parser.add_argument('--hand-width', type=int, default=6)
    args = parser.parse_args()
    if args.fps <= 0 or args.hand_width <= 0 or not all(math.isfinite(v) and v >= 0 for v in (args.max_age_ms, args.hand_max_age_ms)):
        parser.error('FPS and hand width must be positive; ages must be finite and nonnegative')
    convert(args)


if __name__ == '__main__':
    main()
