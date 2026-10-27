"""Generate reference data using the original demos, never the ported solver."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import yaml
from scipy.spatial.transform import Rotation

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--body-demo', type=Path, required=True)
parser.add_argument('--hand-demo', type=Path, required=True)
args = parser.parse_args()
ROOT = Path(__file__).resolve().parents[2]
BODY, HAND = args.body_demo.resolve(), args.hand_demo.resolve()
sys.path[:0] = [str(BODY / 'mocapapi_python'), str(HAND)]
from rp_teleop.processors.pico_body import load_solver
load_solver()
from pn_rp1_retarget import PNToRP1Retargeter
from nyt_hand.geometry import synthetic_joints, hand_points
from nyt_hand.retarget import HandRetargeter, to_counts


def plain(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(type(value).__name__)


config_path = BODY / 'mocapapi_python/rp1/pn_axis_to_rp1_28dof_current.json'
model_path = BODY / 'assets/robots/rp1_description/mjcf/robot_28dof.teleop.xml'
solver = PNToRP1Retargeter(config_path, model_path=model_path)
tpose = solver.adapter.source_tpose
cases = []
source_time = 0.
for name, translate, yaw, pitch, knee in [
    ('standard_t', (0, 0, 0), 0, 0, 0),
    ('translation', (.03, -.02, .02), 0, 0, 0),
    ('turn', (.03, -.02, .02), .12, 0, 0),
    ('torso_pitch', (.03, -.02, .02), .12, .2, 0),
    ('knee_flexion', (.03, -.02, .02), .12, .2, .04),
    ('recover', (0, 0, 0), 0, 0, 0),
]:
    root = tpose['Hips'][0]
    rotation = Rotation.from_euler('z', yaw)
    poses = {n: [rotation.apply(p-root)+root+translate,
                 (rotation * Rotation.from_quat(q[[1,2,3,0]])).as_quat()[[3,0,1,2]]]
             for n, (p, q) in tpose.items()}
    torso_rotation = rotation * Rotation.from_euler('y', pitch)
    poses['Spine2'][1] = torso_rotation.as_quat()[[3,0,1,2]]
    for side in ('Left', 'Right'):
        poses[side+'Leg'][0] += rotation.apply([knee, 0, 0])
    expected = []
    for dt in (.02, .02, .025, .018, .04, .02, .02, .02):
        source_time += dt
        qpos = solver.retarget(poses, dt=dt, source_time_s=source_time)
        expected.append({'dt': dt, 'source_time_s': source_time, 'qpos': qpos,
                         'sole_min_height_m': solver.sole_min_height()})
    cases.append({'name': name, 'poses': poses, 'targets': solver.last_targets, 'steps': expected})

hand_config = yaml.safe_load((HAND / 'config/config.yaml').read_text())
hands = {}
for side in ('left', 'right'):
    solver = HandRetargeter(side, hand_config['solver'])
    sequence = []
    for name, t in [('open', 6.), ('count_1', 0.), ('count_2', 1.5), ('open_again', 6.),
                    ('pinch_index', 7.5), ('release_index', 9.), ('pinch_middle', 10.5),
                    ('pinch_ring', 13.5), ('pinch_pinky', 16.5), ('release', 18.)]:
        joints = synthetic_joints(t)
        points = hand_points(joints, side, hand_config['hand'], visualization=False)[0]
        results = []
        for _ in range(12):
            angles = solver.solve(points)
            results.append({'angles': angles, 'counts': to_counts(angles, solver.limits, hand_config['hardware'])})
        sequence.append({'name': name, 'joints': {n: {'parent': j.parent, 'position': j.position, 'wxyz': j.wxyz}
                                                 for n, j in joints.items() if n.startswith(side.title())},
                         'points': points, 'steps': results})
    hands[side] = sequence

files = [config_path, model_path, BODY/'mocapapi_python/pn_rp1_calibration.py',
         BODY/'mocapapi_python/pn_rp1_retarget.py', HAND/'nyt_hand/geometry.py',
         HAND/'nyt_hand/retarget.py', HAND/'config/config.yaml']
data = {'provenance': {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
        'body': cases, 'hands': hands}
output = ROOT / 'tests/fixtures/pn_legacy_reference.json'
output.parent.mkdir(exist_ok=True)
output.write_text(json.dumps(data, default=plain, separators=(',', ':')) + '\n')
print(f'Generated {output.stat().st_size} bytes: {len(cases)*8} body steps, 240 hand steps')
