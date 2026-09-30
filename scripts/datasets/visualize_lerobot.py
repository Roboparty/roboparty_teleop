#!/usr/bin/env python3
"""View local LeRobot observations with synchronized cameras and named curves."""
from __future__ import annotations

import argparse
import fnmatch
from pathlib import Path
import time
from urllib.parse import urlencode

import numpy as np


def validity_key(key):
    return key.replace('observation.images.', 'observation.cameras.', 1) + '.valid'


def select_fields(features, patterns):
    numeric = [k for k, v in features.items()
               if k.startswith('observation.') and v['dtype'] not in ('video', 'image', 'string', 'language')]
    if patterns:
        for pattern in patterns:
            if not any(fnmatch.fnmatchcase(k, pattern) for k in numeric):
                raise ValueError(f'No numeric observation matches {pattern!r}')
        return [k for k in numeric if any(fnmatch.fnmatchcase(k, p) for p in patterns)]
    return [k for k in numeric if not k.endswith(('.valid', '.fresh', '.present', '_ns', '_covariance'))]


def first_camera_frame(dataset):
    """Skip only the leading frames with unavailable cameras in the preview.

    Read validity columns without decoding video. Original indices and timestamps
    remain unchanged; the dataset on disk is never trimmed.
    """
    keys = [validity_key(k) for k in dataset.meta.camera_keys]
    if not keys or any(k not in dataset.features for k in keys):
        return 0
    columns = dataset.hf_dataset.select_columns(keys).with_format(None)
    valid = np.ones(len(dataset), dtype=bool)
    for key in keys:
        valid &= np.asarray(columns[key], dtype=bool).reshape(-1)
    indices = np.flatnonzero(valid)
    return int(indices[0]) if indices.size else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path('recordings/lerobot/rp1_observations'))
    parser.add_argument('--repo-id', default='local/rp1_observations')
    parser.add_argument('--episode-index', type=int, default=0)
    parser.add_argument('--mode', choices=['local', 'web'], default='local')
    parser.add_argument('--web-port', type=int, default=9090)
    parser.add_argument('--grpc-port', type=int, default=9876)
    parser.add_argument('--save', type=Path, metavar='FILE.rrd', help='Export without opening a viewer')
    parser.add_argument('--fields', nargs='+', help='Numeric field names/globs; default excludes clocks, covariance and flags')
    parser.add_argument('--from-start', action='store_true', help='Include leading missing-camera frames in the preview')
    parser.add_argument('--max-frames', type=int, help='Load at most N frames from the preview start')
    args = parser.parse_args()
    if not (args.root / 'meta/info.json').is_file():
        parser.error(f'Not a local LeRobot dataset: {args.root}')
    if args.episode_index < 0 or (args.max_frames is not None and args.max_frames <= 0):
        parser.error('Episode index must be nonnegative and max-frames must be positive')
    if args.save and args.save.exists():
        parser.error(f'Refusing to overwrite {args.save}')

    from lerobot.datasets import LeRobotDataset
    from lerobot.scripts.lerobot_dataset_viz import get_feature_names, to_hwc_uint8_numpy
    import rerun as rr
    import rerun.blueprint as rrb

    ds = LeRobotDataset(args.repo_id, root=args.root.resolve(), episodes=[args.episode_index], video_backend='pyav')
    try:
        fields = select_fields(ds.features, args.fields)
    except ValueError as exc:
        parser.error(str(exc))
    camera_keys = ds.meta.camera_keys
    if ds.meta.depth_keys:
        parser.error('This RP1 viewer supports RGB cameras only; use the official viewer for depth data')
    validity = sorted({validity_key(k) for k in [*camera_keys, *fields]} & ds.features.keys())
    quality = sorted(set(validity) | {k for k in ds.features if k.endswith(('.present', '.fresh'))})
    # Stable ordering independent of feature insertion order / selected episode.
    preferred_fields = [
        'observation.imu.orientation', 'observation.imu.angular_velocity',
        'observation.imu.linear_acceleration', 'observation.tracking_reference.data',
        'observation.joint_states.position', 'observation.joint_states.velocity',
        'observation.joint_states.effort', 'observation.ros_action.position',
        'observation.ros_action.velocity', 'observation.ros_action.effort',
        'observation.ego_imu.orientation', 'observation.ego_imu.angular_velocity',
        'observation.ego_imu.linear_acceleration', 'observation.dexhand_left_cmd.data',
        'observation.dexhand_right_cmd.data',
    ]
    fields = [k for k in preferred_fields if k in fields] + sorted(set(fields) - set(preferred_fields))
    camera_order = ['observation.images.ego_right', 'observation.images.ego_left']
    camera_keys = [k for k in camera_order if k in camera_keys] + sorted(set(camera_keys) - set(camera_order))
    signals = [rrb.TimeSeriesView(origin=k, name=k.removeprefix('observation.'),
               overrides={k: rr.SeriesLines(names=get_feature_names(ds, k))}) for k in fields]
    if quality:
        signals.append(rrb.TimeSeriesView(origin='quality', name='validity / freshness',
                       overrides={'quality': rr.SeriesLines(names=quality)}))
    panels = []
    if camera_keys:
        panels.append(rrb.Horizontal(
            *[rrb.Spatial2DView(origin=k, name=k.rsplit('.', 1)[-1]) for k in camera_keys],
            column_shares=[1] * len(camera_keys),
        ))
    if signals:
        selected = 'joint_states.position' if 'observation.joint_states.position' in fields else 0
        panels.append(rrb.Tabs(*signals, active_tab=selected))
    blueprint = rrb.Blueprint(
        rrb.Vertical(*panels, row_shares=[1] * len(panels)),
        rrb.BlueprintPanel(state='Expanded'),
        rrb.SelectionPanel(state='Expanded'),
        rrb.TimePanel(state='Expanded', timeline='timestamp'),
        auto_layout=False, auto_views=False,
    )
    rr.init(f'{args.repo_id}/episode_{args.episode_index}', spawn=args.mode == 'local' and not args.save)
    if args.save:
        args.save.parent.mkdir(parents=True, exist_ok=True)
        rr.save(str(args.save))
    elif args.mode == 'web':
        uri = rr.serve_grpc(grpc_port=args.grpc_port)
        rr.serve_web_viewer(open_browser=False, web_port=args.web_port, connect_to=uri)
        print(f"Viewer: http://localhost:{args.web_port}/?{urlencode({'url': uri})}", flush=True)

    # Send after attaching the sink so local, web and saved recordings all
    # activate this layout, even if Rerun remembers a previous arrangement.
    rr.send_blueprint(blueprint, make_active=True, make_default=True)

    start = 0 if args.from_start else first_camera_frame(ds)
    count = min(len(ds) - start, args.max_frames) if args.max_frames else len(ds) - start
    if start:
        first = ds[start]
        print(f"Starting at frame {int(first['frame_index'].item())} ({float(first['timestamp'].item()):.3f}s): cameras become valid here. Use --from-start to include the leading placeholders.", flush=True)
    print(f'Episode {args.episode_index}: {count} frames, {len(camera_keys)} cameras, {len(fields)} signal fields', flush=True)
    for index in range(count):
        row = ds[start + index]
        rr.set_time('frame_index', sequence=int(row['frame_index'].item()))
        rr.set_time('timestamp', duration=float(row['timestamp'].item()))
        for key in camera_keys:
            rr.log(key, rr.Image(to_hwc_uint8_numpy(row[key])).compress(jpeg_quality=80))
        for key in fields:
            values = row[key].numpy().reshape(-1).astype(np.float64)
            valid = row.get(validity_key(key))
            if valid is not None and not bool(valid.item()):
                values[:] = np.nan  # Missing/stale placeholders must not look like real zero commands.
            rr.log(key, rr.Scalars(values))
        if quality:
            rr.log('quality', rr.Scalars([float(row[k].item()) for k in quality]))
        if (index + 1) % 100 == 0:
            print(f'Loaded {index + 1}/{count}', flush=True)
    rr.get_global_data_recording().flush()
    print(f'Saved {args.save}' if args.save else 'Loaded; use the timeline to play or scrub.', flush=True)
    if args.mode == 'web' and not args.save:
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
