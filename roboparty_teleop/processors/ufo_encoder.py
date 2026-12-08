"""UFO reference observations and backward encoder; no actor or motor control.

Observation math adapted from Roboparty/UFO (deploy branch),
scripts/realtime/realtime_z_server.py and humanoid observation helpers.
Source: https://github.com/Roboparty/UFO/tree/deploy
Licensed CC BY-NC 4.0: https://creativecommons.org/licenses/by-nc/4.0/
Changes: reuse repository FK, model metadata and source-timestamp derivatives.
"""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
from pathlib import Path
from typing import Tuple

import numpy as np

from .rp1_fk import MuJoCoFKReferenceBuilder

def _wxyz_to_xyzw(q: np.ndarray) -> np.ndarray:
    q = np.asarray(q)
    return q[..., [1, 2, 3, 0]]

def _quat_conj_xyzw(q: np.ndarray) -> np.ndarray:
    out = np.asarray(q).copy()
    out[..., 0:3] *= -1.0
    return out

def _quat_normalize_xyzw(q: np.ndarray, eps: float=1e-08) -> np.ndarray:
    q = np.asarray(q)
    n = np.linalg.norm(q, axis=-1, keepdims=True)
    return q / np.clip(n, eps, None)

def _quat_mul_xyzw(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Hamilton quaternion multiplication, batched, xyzw (w-last)."""
    ax, ay, az, aw = (a[..., 0], a[..., 1], a[..., 2], a[..., 3])
    bx, by, bz, bw = (b[..., 0], b[..., 1], b[..., 2], b[..., 3])
    x = aw * bx + ax * bw + ay * bz - az * by
    y = aw * by - ax * bz + ay * bw + az * bx
    z = aw * bz + ax * by - ay * bx + az * bw
    w = aw * bw - ax * bx - ay * by - az * bz
    return np.stack([x, y, z, w], axis=-1)

def _quat_rotate_xyzw(q: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Rotate vector v by quaternion q (xyzw). Assumes q is unit.

    Mirrors humanoidverse.utils.torch_utils.my_quat_rotate.
    """
    q_w = q[..., 3:4]
    q_vec = q[..., 0:3]
    a = v * (2.0 * q_w ** 2 - 1.0)
    b = np.cross(q_vec, v) * (q_w * 2.0)
    c = q_vec * np.sum(q_vec * v, axis=-1, keepdims=True) * 2.0
    return a + b + c

def _quat_rotate_inverse_xyzw(q: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Rotate vector v by inverse of quaternion q (xyzw). Assumes q is unit.

    Mirrors humanoidverse.utils.torch_utils.quat_rotate_inverse(w_last=True).
    """
    q_w = q[..., 3:4]
    q_vec = q[..., 0:3]
    a = v * (2.0 * q_w ** 2 - 1.0)
    b = np.cross(q_vec, v) * (q_w * 2.0)
    c = q_vec * np.sum(q_vec * v, axis=-1, keepdims=True) * 2.0
    return a - b + c

def _quat_from_angle_axis_xyzw(angle: np.ndarray, axis: np.ndarray) -> np.ndarray:
    """Build unit quaternion (xyzw) from angle (radians) and unit axis."""
    half = 0.5 * np.asarray(angle)
    s = np.sin(half)[..., None]
    c = np.cos(half)[..., None]
    return np.concatenate([axis * s, c], axis=-1)

def _calc_heading_xyzw(q: np.ndarray) -> np.ndarray:
    """Heading angle (rotation around +Z) of a body's orientation."""
    ref_dir = np.zeros_like(q[..., 0:3])
    ref_dir[..., 0] = 1.0
    rot_dir = _quat_rotate_xyzw(q, ref_dir)
    return np.arctan2(rot_dir[..., 1], rot_dir[..., 0])

def _calc_heading_quat_inv_xyzw(q: np.ndarray) -> np.ndarray:
    """Inverse heading rotation (around +Z) from quaternion."""
    heading = _calc_heading_xyzw(q)
    axis = np.zeros_like(q[..., 0:3])
    axis[..., 2] = 1.0
    return _quat_from_angle_axis_xyzw(-heading, axis)

def _quat_to_tan_norm_xyzw(q: np.ndarray) -> np.ndarray:
    """Encode rotation as concatenated (tangent, normal) 6D vector."""
    ref_tan = np.zeros_like(q[..., 0:3])
    ref_tan[..., 0] = 1.0
    ref_norm = np.zeros_like(q[..., 0:3])
    ref_norm[..., -1] = 1.0
    tan = _quat_rotate_xyzw(q, ref_tan)
    norm = _quat_rotate_xyzw(q, ref_norm)
    return np.concatenate([tan, norm], axis=-1)

def _quat_fix_continuity_xyzw(q_prev: np.ndarray, q_curr: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Flip q_curr to the same quaternion hemisphere as q_prev when needed."""
    q_prev = _quat_normalize_xyzw(q_prev)
    q_curr = _quat_normalize_xyzw(q_curr)
    dots = np.sum(q_prev * q_curr, axis=-1)
    flip_mask = dots < 0.0
    q_curr_fixed = np.where(flip_mask[..., None], -q_curr, q_curr)
    return (q_curr_fixed, flip_mask, dots)

def _quat_to_ang_vel_xyzw(q_prev: np.ndarray, q_curr: np.ndarray, dt: float, fix_quat_continuity: bool=False, delta_frame: str='local') -> np.ndarray:
    """Angular velocity from a pair of unit quaternions (xyzw), small-angle stable."""
    q_prev = _quat_normalize_xyzw(q_prev)
    q_curr = _quat_normalize_xyzw(q_curr)
    if fix_quat_continuity:
        q_curr, _, _ = _quat_fix_continuity_xyzw(q_prev, q_curr)
    if str(delta_frame) == 'world':
        dq = _quat_mul_xyzw(q_curr, _quat_conj_xyzw(q_prev))
    elif str(delta_frame) == 'local':
        dq = _quat_mul_xyzw(_quat_conj_xyzw(q_prev), q_curr)
    else:
        raise ValueError(f"delta_frame must be 'local' or 'world', got {delta_frame!r}")
    dq = _quat_normalize_xyzw(dq)
    v = dq[..., 0:3]
    w = np.clip(dq[..., 3], -1.0, 1.0)
    angle = 2.0 * np.arctan2(np.linalg.norm(v, axis=-1), w)
    v_norm = np.linalg.norm(v, axis=-1, keepdims=True)
    axis = v / np.clip(v_norm, 1e-08, None)
    omega = angle[..., None] / dt * axis
    tiny = angle < 1e-06
    if np.any(tiny):
        omega[tiny] = 2.0 / dt * v[tiny]
    return omega

def _compute_humanoid_observations_max_np(body_pos: np.ndarray, body_rot: np.ndarray, body_vel: np.ndarray, body_ang_vel: np.ndarray, local_root_obs: bool, root_height_obs: bool) -> 'OrderedDict[str, np.ndarray]':
    obs_dict: 'OrderedDict[str, np.ndarray]' = OrderedDict()
    T, Nb, _ = body_pos.shape
    root_pos = body_pos[:, 0, :]
    root_rot = body_rot[:, 0, :]
    root_h = root_pos[:, 2:3]
    heading_rot_inv = _calc_heading_quat_inv_xyzw(root_rot)
    if root_height_obs:
        obs_dict['root_height'] = root_h
    heading_rot_inv_expand = np.repeat(heading_rot_inv[:, None, :], Nb, axis=1)
    flat_heading_rot_inv = heading_rot_inv_expand.reshape(T * Nb, 4)
    local_body_pos = body_pos - root_pos[:, None, :]
    flat_local_body_pos = local_body_pos.reshape(T * Nb, 3)
    flat_local_body_pos = _quat_rotate_xyzw(flat_heading_rot_inv, flat_local_body_pos)
    local_body_pos = flat_local_body_pos.reshape(T, Nb * 3)[..., 3:]
    flat_body_rot = body_rot.reshape(T * Nb, 4)
    flat_local_body_rot = _quat_mul_xyzw(flat_heading_rot_inv, flat_body_rot)
    flat_local_body_rot_obs = _quat_to_tan_norm_xyzw(flat_local_body_rot)
    local_body_rot_obs = flat_local_body_rot_obs.reshape(T, Nb * 6)
    if not local_root_obs:
        root_rot_obs = _quat_to_tan_norm_xyzw(root_rot)
        local_body_rot_obs = local_body_rot_obs.copy()
        local_body_rot_obs[..., 0:6] = root_rot_obs
    flat_body_vel = body_vel.reshape(T * Nb, 3)
    flat_local_body_vel = _quat_rotate_xyzw(flat_heading_rot_inv, flat_body_vel)
    local_body_vel = flat_local_body_vel.reshape(T, Nb * 3)
    flat_body_ang_vel = body_ang_vel.reshape(T * Nb, 3)
    flat_local_body_ang_vel = _quat_rotate_xyzw(flat_heading_rot_inv, flat_body_ang_vel)
    local_body_ang_vel = flat_local_body_ang_vel.reshape(T, Nb * 3)
    obs_dict['local_body_pos'] = local_body_pos
    obs_dict['local_body_rot'] = local_body_rot_obs
    obs_dict['local_body_vel'] = local_body_vel
    obs_dict['local_body_ang_vel'] = local_body_ang_vel
    return obs_dict


def _robot_name(name):
    return name.replace('_wrist_joint', '_wrist_roll_joint').replace('_wrist_link', '_wrist_roll_link')


class UFOReferenceEncoder:
    """Encode each fresh reference once, preserving training body order and velocities."""

    def __init__(self, model, robot_xml, checkpoint_id):
        import onnxruntime as ort

        model = Path(model).expanduser().resolve()
        self.metadata = meta = json.loads(model.with_suffix('.meta.json').read_text())
        if meta.get('onnx_sha256') != hashlib.sha256(model.read_bytes()).hexdigest():
            raise ValueError('backward encoder ONNX does not match its metadata')
        if not checkpoint_id or meta.get('checkpoint_id') != checkpoint_id:
            raise ValueError('backward encoder checkpoint does not match the configured actor')
        if (meta.get('velocity_command_contract') or meta.get('heading_command_contract')
                or meta.get('reference_motion_extensions')
                or meta.get('reference_body_velocity', 'origin') not in (None, 'origin')):
            raise ValueError('this latent-only ROS interface requires the 05 RP1 reference contract')
        self.joint_names = tuple(_robot_name(n) for n in meta['deployment']['policy_joint_names'])
        self.body_names = tuple(_robot_name(n) for n in meta['reference_body_names'])
        if (len(self.joint_names) != 24 or len(set(self.joint_names)) != 24
                or len(self.body_names) != 25 or len(set(self.body_names)) != 25
                or self.body_names[0] != 'base_link'):
            raise ValueError('invalid RP1 reference metadata')
        self.default_pose = np.asarray([meta['deployment']['default_joint_pos'][n]
                                       for n in meta['deployment']['policy_joint_names']], dtype=np.float64)
        self.scales = meta['reference_observation_scales']
        if not np.isfinite(self.default_pose).all() or not all(np.isfinite(v) for v in self.scales.values()):
            raise ValueError('non-finite reference metadata')
        self.fk = MuJoCoFKReferenceBuilder(robot_xml, expected_joint_names=self.joint_names,
                                          expected_body_names=self.body_names)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(model), options, providers=['CPUExecutionProvider'])
        self.inputs = {v.name for v in self.session.get_inputs()}
        if not self.inputs or self.inputs - {'state', 'last_action', 'privileged_state'}:
            raise ValueError('unsupported backward encoder inputs')
        outputs = [v.name for v in self.session.get_outputs()]
        if outputs != ['z']:
            raise ValueError('backward encoder must return z')
        self.reset()

    def reset(self):
        self.previous = None
        self.last_stamp = None

    def build_observations(self, dof_pos, dof_vel, body_pos, body_rot, body_vel, body_ang_vel):
        dof_pos, dof_vel = dof_pos[None], dof_vel[None]
        body_pos, body_rot = body_pos[None].astype(np.float32), body_rot[None].astype(np.float32)
        body_vel, body_ang_vel = body_vel[None].astype(np.float32), body_ang_vel[None].astype(np.float32)
        privileged = _compute_humanoid_observations_max_np(
            body_pos, body_rot, body_vel, body_ang_vel, True, self.metadata['root_height_obs'])
        privileged = np.concatenate(list(privileged.values()), axis=-1).astype(np.float32)
        privileged *= float(self.scales['max_local_self'])
        gravity = np.array([[0., 0., -1.]], dtype=np.float32)
        base_quat = body_rot[:, 0]
        state = np.concatenate([
            (dof_pos-self.default_pose).astype(np.float32)*self.scales['dof_pos'],
            dof_vel.astype(np.float32)*self.scales['dof_vel'],
            _quat_rotate_inverse_xyzw(base_quat, gravity)*self.scales['projected_gravity'],
            _quat_rotate_inverse_xyzw(base_quat, body_ang_vel[:, 0])*self.scales['base_ang_vel'],
        ], axis=-1).astype(np.float32)
        return {'state': state, 'last_action': np.zeros_like(dof_pos, dtype=np.float32),
                'privileged_state': privileged}

    def encode(self, reference):
        metadata = reference['metadata']
        if tuple(metadata['joint_names']) != self.joint_names:
            raise ValueError('reference joint order does not match the encoder')
        stamp = metadata.get('body_timestamp_ns', reference['source_timestamp_ns'])
        if type(stamp) is not int or stamp <= 0:
            raise ValueError('reference timestamp must be a positive integer')
        # Skip reordered/bunched samples without replacing the last usable derivative baseline.
        if self.last_stamp is not None and stamp - self.last_stamp < 100_000:
            return None
        qpos = np.r_[reference['root_position'], reference['root_orientation'],
                     reference['joint_position']].astype(np.float32)
        if qpos.shape != (31,) or not np.isfinite(qpos).all() or abs(np.linalg.norm(qpos[3:7])-1) > 1e-3:
            raise ValueError('invalid reference qpos')
        if reference.get('body_position') is None and reference.get('body_orientation') is None:
            body = self.fk(qpos, dtype=np.float64)
            pos, rot = body['body_position'], body['body_orientation']
        else:
            names = tuple(metadata.get('body_names', ()))
            pos = np.asarray(reference.get('body_position'), dtype=np.float64)
            rot = np.asarray(reference.get('body_orientation'), dtype=np.float64)
            if (len(set(names)) != len(names) or not set(self.body_names).issubset(names)
                    or pos.shape != (len(names), 3) or rot.shape != (len(names), 4)
                    or not np.isfinite(pos).all() or not np.isfinite(rot).all()
                    or np.any(np.abs(np.linalg.norm(rot, axis=-1)-1) > 1e-3)
                    or not np.array_equal(metadata.get('qpos'), qpos)):
                raise ValueError('invalid or stale FK reference')
            indices = [names.index(name) for name in self.body_names]
            pos, rot = pos[indices], rot[indices]
        rot = _wxyz_to_xyzw(rot)
        sample = (qpos[7:].copy(), pos, rot)
        previous, previous_stamp = self.previous, self.last_stamp
        self.previous, self.last_stamp = sample, stamp
        if previous is None or stamp-previous_stamp > 200_000_000:
            return None
        dt = (stamp-previous_stamp)*1e-9
        dof_vel, body_vel = (sample[0]-previous[0])/dt, (pos-previous[1])/dt
        angular = _quat_to_ang_vel_xyzw(previous[2], rot, dt, True, 'world')
        observations = self.build_observations(sample[0], dof_vel, pos, rot, body_vel, angular)
        feed = {name: observations[name] for name in self.inputs}
        if not all(np.isfinite(v).all() for v in feed.values()):
            self.reset()
            raise ValueError('non-finite encoder observations')
        z = np.asarray(self.session.run(['z'], feed)[0], dtype=np.float32).reshape(-1)
        if z.shape != (256,) or not np.isfinite(z).all() or abs(np.linalg.norm(z)-16) > .01:
            self.reset()
            raise ValueError('invalid encoder latent')
        return z
