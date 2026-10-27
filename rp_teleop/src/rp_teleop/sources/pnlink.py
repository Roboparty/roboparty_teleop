"""PN-Link source owner and PN-specific body/hand normalization.

The source process is the only owner of the PN SDK.  It serializes capture,
calibration and stop commands with SDK polling, then fans one immutable
snapshot into body, left-hand and right-hand ``SourceFrame`` channels.
"""

from __future__ import annotations

from collections.abc import Mapping
import importlib
import json
import math
from pathlib import Path
import queue
import socket
import time

import numpy as np

from ..contracts.frames import (CHANNELS, CapturedHand, HAND_POINTS_SIZE, PN_BODY_NAMES,
                                PN_BODY_PARENTS, SourceFrame)
from ..contracts.targets import BodyPoints


PN_HAND_FINGERS = ("Thumb", "Index", "Middle", "Ring", "Pinky")
NATIVE_TO_CANONICAL = np.asarray(((0., 0., 1.), (1., 0., 0.), (0., 1., 0.)))


def _quat(value):
    q = np.asarray(value, dtype=np.float64).reshape(-1)
    if q.shape != (4,) or not np.all(np.isfinite(q)):
        raise ValueError("PN quaternion must contain four finite values")
    norm = float(np.linalg.norm(q))
    if norm < 1e-8:
        raise ValueError("PN quaternion must have non-zero norm")
    return q / norm


def _mul(left, right):
    lw, lx, ly, lz = left
    rw, rx, ry, rz = right
    return np.asarray((lw*rw-lx*rx-ly*ry-lz*rz,
                       lw*rx+lx*rw+ly*rz-lz*ry,
                       lw*ry-lx*rz+ly*rw+lz*rx,
                       lw*rz+lx*ry-ly*rx+lz*rw))


def _rotate(q, vector):
    q = _quat(q)
    pure = np.asarray((0., *np.asarray(vector, dtype=np.float64)))
    return _mul(_mul(q, pure), (q[0], -q[1], -q[2], -q[3]))[1:]


def native_pose_to_canonical(position_cm, rotation_wxyz):
    """Convert PN native (+X left,+Y up,+Z forward, cm) to ROS axes."""
    position = np.asarray(position_cm, dtype=np.float64).reshape(-1)
    if position.shape != (3,) or not np.all(np.isfinite(position)):
        raise ValueError("PN native position must contain three finite cm values")
    q = _quat(rotation_wxyz)
    return NATIVE_TO_CANONICAL @ position / 100.0, _quat((q[0], q[3], q[1], q[2]))


def _pose_parts(value):
    if isinstance(value, Mapping):
        position = value.get("position", value.get("position_m", value.get("position_cm", value.get("xyz"))))
        rotation = value.get("rotation", value.get("quaternion_wxyz", value.get("wxyz")))
        parent = value.get("parent")
    elif hasattr(value, "position") and hasattr(value, "wxyz"):
        position, rotation, parent = value.position, value.wxyz, getattr(value, "parent", None)
    else:
        try:
            position, rotation = value
            parent = None
        except (TypeError, ValueError) as exc:
            raise ValueError("PN pose must contain position and quaternion") from exc
    if position is None or rotation is None:
        raise ValueError("PN pose is missing position or quaternion")
    position = np.asarray(position, dtype=np.float64).reshape(-1)
    if position.shape != (3,) or not np.all(np.isfinite(position)):
        raise ValueError("PN position must contain three finite values")
    return position, _quat(rotation), parent


def world_from_local(joints: Mapping[str, object], *, position_scale=0.01,
                     parents: Mapping[str, str | None] | None = None,
                     native_axes=False):
    """Resolve local PN poses into world metres and canonical wxyz poses."""
    if not math.isfinite(float(position_scale)) or position_scale <= 0:
        raise ValueError("position_scale must be finite and positive")
    # A hand snapshot carries its own parent links.  Only the body adapter
    # supplies the fixed PN body graph explicitly.
    parent_map = dict(parents or {})
    for name, value in joints.items():
        if isinstance(value, Mapping) and value.get("parent") is not None:
            parent_map.setdefault(str(name), value["parent"])
        elif hasattr(value, "parent"):
            parent_map.setdefault(str(name), value.parent)
    resolved, visiting = {}, set()

    def resolve(name):
        if name in resolved:
            return resolved[name]
        if name in visiting or name not in joints:
            raise ValueError(f"missing or cyclic PN joint {name!r}")
        visiting.add(name)
        position, rotation, _ = _pose_parts(joints[name])
        if native_axes:
            position, rotation = native_pose_to_canonical(position, rotation)
            scale = 1.0
        else:
            scale = float(position_scale)
        parent = parent_map.get(name)
        if parent is None:
            world_position, world_rotation = position * scale, rotation
        else:
            parent_position, parent_rotation = resolve(parent)
            world_position = parent_position + _rotate(parent_rotation, position * scale)
            world_rotation = _mul(parent_rotation, rotation)
        visiting.remove(name)
        resolved[name] = (world_position, _quat(world_rotation))
        return resolved[name]

    for name in joints:
        resolve(str(name))
    return resolved


def body_source_values(poses: Mapping[str, object], *, local=False, position_scale=0.01,
                       native_axes=False):
    """Serialize the explicit 21-joint PN body payload (21 x xyz+wxyz)."""
    world = world_from_local(poses, position_scale=position_scale,
                             parents=PN_BODY_PARENTS if local else {}, native_axes=native_axes) if local else {
        str(name): (_pose_parts(value)[0], _pose_parts(value)[1]) for name, value in poses.items()
    }
    missing = sorted(set(PN_BODY_NAMES) - set(world))
    if missing:
        raise ValueError(f"PN body is missing joints: {missing}")
    values = []
    for name in PN_BODY_NAMES:
        position, rotation = world[name]
        values.extend(float(v) for v in (*position, *rotation))
    return tuple(values)


def hand_points(joints: Mapping[str, object], side: str, options=None):
    """FK PN local finger bones and return wrist-local six points in metres."""
    return hand_geometry(joints, side, options)[0]


def hand_geometry(joints: Mapping[str, object], side: str, options=None):
    """Return solver six points and a physical, canonical wrist-local preview."""
    if side not in ("left", "right"):
        raise ValueError("hand side must be left or right")
    options = dict(options or {})
    root = side.capitalize() + "Hand"
    if root not in joints:
        raise ValueError(f"{root} missing")
    native_axes = bool(options.get("native_axes", False))
    # hand_demo's basis consumes PN-native wrist-local coordinates. Convert
    # only the display skeleton to canonical body axes after the shared FK.
    world = world_from_local(joints, position_scale=float(options.get("position_scale", 0.01)),
                             parents=None, native_axes=False)
    basis_value = options.get("basis", np.eye(3))
    # The live config may provide a distinct PN-native to RPHand basis for
    # each side.  Keep the functional adapter usable with one shared matrix
    # for tests and offline providers.
    if isinstance(basis_value, Mapping):
        basis_value = basis_value.get(side, np.eye(3))
    basis = np.asarray(basis_value, dtype=np.float64)
    if (basis.shape != (3, 3) or not np.allclose(basis @ basis.T, np.eye(3), atol=1e-6)
            or not np.isclose(np.linalg.det(basis), 1)):
        raise ValueError("PN hand basis must be a proper rotation")
    scale = float(options.get("scale", 1.0))
    lengths = np.asarray(options.get("tip_lengths", (0.025, 0.022, 0.025, 0.023, 0.020)), dtype=float)
    if (not math.isfinite(scale) or not 0 < scale < 10 or lengths.shape != (5,)
            or not np.all(np.isfinite(lengths)) or np.any(lengths <= 0)):
        raise ValueError("invalid PN hand scale or tip lengths")
    parents = {}
    for name, value in joints.items():
        _, _, parent = _pose_parts(value)
        parents[name] = parent
    # Keep the wrist as a world-space anchor before converting every point to
    # the wrist-local contract.  Using the world origin here only works for a
    # synthetic hand rooted at (0, 0, 0) and violates the six-point contract
    # for live PN frames.
    points = [world[root][0]]
    names, positions, skeleton_parents = [root], [world[root][0]], [None]
    for index, finger in enumerate(PN_HAND_FINGERS):
        chain = [] if finger == "Thumb" else [side.capitalize() + "InHand" + finger]
        chain += [root + finger + str(n) for n in (1, 2, 3)]
        if not all(name in world for name in chain):
            raise ValueError(f"PN hand is missing {finger} chain")
        previous = root
        for name in chain:
            names.append(name)
            positions.append(world[name][0])
            skeleton_parents.append(previous)
            previous = name
        distal = world[chain[-1]][0]
        children = [name for name, parent in parents.items() if parent == chain[-1]]
        if (len(children) == 1 and children[0] in world
                and children[0] not in parents.values()):
            tip = world[children[0]][0]
        else:
            _, rotation = world[chain[-1]]
            direction = 1.0 if side == "left" else -1.0
            tip = distal + _rotate(rotation, (direction * lengths[index], 0., 0.))
        points.append(tip)
        names.append(root + finger + "Tip")
        positions.append(tip)
        skeleton_parents.append(previous)
    wrist, wrist_rotation = world[root]
    inverse = (wrist_rotation[0], -wrist_rotation[1], -wrist_rotation[2], -wrist_rotation[3])
    local = np.asarray([_rotate(inverse, point - wrist) for point in points])
    values = local @ basis.T * scale
    flat = tuple(float(value) for value in values.reshape(-1))
    if len(flat) != HAND_POINTS_SIZE:
        raise ValueError("PN hand did not produce six points")
    display = np.asarray([_rotate(inverse, point - wrist) for point in positions])
    if native_axes:
        display = display @ NATIVE_TO_CANONICAL.T
    skeleton = BodyPoints(tuple(names), tuple(map(tuple, display)), tuple(skeleton_parents), root)
    return flat, skeleton


class PNAdapter:
    """Fan one PN snapshot into independent body and hand channels."""

    def __init__(self, mailboxes, config):
        self.boxes, self.config = mailboxes, config
        self.sequence = dict.fromkeys(CHANNELS, 0)
        self.generation = dict.fromkeys(CHANNELS, 0)
        self.valid = dict.fromkeys(CHANNELS, False)
        self.identity = {}
        self.source_clock = dict.fromkeys(CHANNELS, 0)
        self.external_generation = None
        self.frames = {}

    def invalidate_all(self, reason):
        for channel in CHANNELS:
            self._emit(channel, (), 0, time.monotonic_ns(), False, reason,
                       external_generation=self.external_generation)

    def _sync_external_generation(self, external_generation):
        if external_generation is None or external_generation == self.external_generation:
            return False
        self.external_generation = external_generation
        # A reconnect/recalibration is a new epoch for every lane, including a
        # lane that was already invalid.  This prevents a hand that recovers in
        # the same snapshot from retaining its old DexPilot history.
        self.generation = {key: value + 1 for key, value in self.generation.items()}
        self.valid = dict.fromkeys(CHANNELS, False)
        self.identity.clear()
        return True

    def _emit(self, channel, values, source_ns, received_ns, valid=True, reason="", *,
              external_generation=None, generation_changed=False, hands=()):
        source_ns = max(0, int(source_ns or 0))
        identity = (source_ns, tuple(values) if valid else ("invalid", reason))
        if identity == self.identity.get(channel):
            return False
        if valid and ((not self.valid[channel] and not generation_changed)
                      or (source_ns and source_ns < self.source_clock[channel])):
            self.generation[channel] += 1
        if not valid and self.valid[channel]:
            self.generation[channel] += 1
        self.valid[channel] = bool(valid)
        self.identity[channel] = identity
        self.source_clock[channel] = source_ns
        self.sequence[channel] += 1
        frame = SourceFrame(channel, self.sequence[channel], self.generation[channel],
                            int(received_ns), source_ns, values, valid, reason, hands)
        self.frames[channel] = frame
        self.boxes[channel].put(frame)
        return True

    def handle(self, snapshot: Mapping[str, object], *, now_ns=None):
        if not isinstance(snapshot, Mapping):
            raise ValueError("PN snapshot must be a mapping")
        now_ns = time.monotonic_ns() if now_ns is None else int(now_ns)
        external_generation = snapshot.get("generation")
        if external_generation is not None:
            external_generation = int(external_generation)
        generation_changed = self._sync_external_generation(external_generation)
        source_ns = int(snapshot.get("timestamp_ns", snapshot.get("source_timestamp_ns", 0)) or 0)
        hands = snapshot.get("hands", {})
        previews = []
        hand_options = dict(getattr(self.config, "pn", {}).get("hands", {}))
        for side in ("left", "right"):
            raw = hands.get(side) if isinstance(hands, Mapping) else None
            try:
                if not isinstance(raw, Mapping) or not raw:
                    raise ValueError("PN hand unavailable")
                stamp = int(raw.get("timestamp_ns", source_ns) or source_ns)
                joints = {name: value for name, value in raw.items() if name != "timestamp_ns"}
                values, skeleton = hand_geometry(joints, side, hand_options)
                self._emit(side, values, stamp, now_ns, external_generation=external_generation,
                           generation_changed=generation_changed)
                frame = self.frames[side]
                previews.append(CapturedHand(side, skeleton, frame.generation, frame.received_ns))
            except (ValueError, TypeError, KeyError) as exc:
                self._emit(side, (), source_ns, now_ns, False, str(exc),
                           external_generation=external_generation, generation_changed=generation_changed)
        # Bundle the body and both physical hands from this SDK snapshot. The
        # preprocessor can attach them before any independent solver runs.
        options = dict(getattr(self.config, "pn", {}).get("body", {}))
        body = snapshot.get("body", snapshot.get("poses"))
        try:
            if not isinstance(body, Mapping):
                raise ValueError("PN body unavailable")
            values = body_source_values(body, local=bool(options.get("local", False)),
                                        position_scale=float(options.get("position_scale", 0.01)),
                                        native_axes=bool(options.get("native_axes", False)))
            self._emit("body", values, source_ns, now_ns, external_generation=external_generation,
                       generation_changed=generation_changed, hands=tuple(previews))
        except (ValueError, TypeError, KeyError) as exc:
            self._emit("body", (), source_ns, now_ns, False, str(exc),
                       external_generation=external_generation, generation_changed=generation_changed)


class JsonlProvider:
    """Offline provider exercising the same PN adapter without networking."""

    def __init__(self, path):
        self.path = Path(path).expanduser().resolve()
        self.stream = self.path.open(encoding="utf-8")

    def poll(self):
        line = self.stream.readline()
        if not line:
            return None
        value = json.loads(line)
        if not isinstance(value, Mapping):
            raise ValueError("PN JSONL frame must be an object")
        return value

    def command(self, key):
        return False

    def close(self):
        self.stream.close()


class PNLinkProvider:
    """Bundled PN SDK owner. All SDK calls stay in the source process."""

    COMMANDS = {"n": "CommandStartCapture", "f": "CommandStopCapture",
                "c": "CommandCalibrateMotion", "r": "CommandResumeOriginalHandsPosture"}

    def __init__(self, options):
        self.auto_start_capture = options.get("auto_start_capture", True)
        if not isinstance(self.auto_start_capture, bool):
            raise ValueError("PN auto_start_capture must be boolean")
        self.calibration_delay_s = float(options.get("calibration_delay_s", 10))
        if not math.isfinite(self.calibration_delay_s) or not 0 <= self.calibration_delay_s <= 120:
            raise ValueError("PN calibration_delay_s must be between 0 and 120")
        network = dict(options.get("network", options.get("pn_network", {})))
        self.local_ip = str(network.get("local_ip", "10.42.0.101"))
        self.local_port = int(network.get("local_port", 8002))
        self.server_ip = str(network.get("server_ip", "10.42.0.202"))
        self.server_port = int(network.get("server_port", 8080))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind((self.local_ip, self.local_port))
        module = importlib.import_module("rp_teleop.vendor.pnlink.mocap_api")
        self.sdk = module
        self.app = module.MCPApplication()
        settings = module.MCPSettings()
        settings.set_bvh_data(module.MCPBvhData.Binary)
        settings.set_bvh_transformation(module.MCPBvhDisplacement.Enable)
        settings.set_bvh_rotation(module.MCPBvhRotation.YXZ)
        settings.SetSettingsUDPEx(self.local_ip, self.local_port)
        settings.SetSettingsUDPServer(self.server_ip, self.server_port)
        self.app.set_settings(settings)
        opened, error = self.app.open()
        if not opened:
            raise RuntimeError(f"PN-Link open failed: {error}")
        self.avatar_index = options.get("avatar_index")
        if self.avatar_index not in (None, "auto"):
            self.avatar_index = int(self.avatar_index)
        else:
            self.avatar_index = None
        self.pending = None
        self.capturing = False
        self.generation = 0
        self._seen = set()
        self._last_progress = ""
        self._command_started = 0.0
        self._calibration_at = None
        self._calibration_countdown = None
        self.reconnect_gap_s = float(options.get("reconnect_gap_s", 0.5))
        if not math.isfinite(self.reconnect_gap_s) or self.reconnect_gap_s <= 0:
            raise ValueError("PN reconnect_gap_s must be finite and positive")
        self._last_avatar_event_ns = None
        print(f"[pn] UDP {self.local_ip}:{self.local_port} <- {self.server_ip}:{self.server_port}; "
              f"avatar={self.avatar_index if self.avatar_index is not None else 'auto'}", flush=True)
        if self.auto_start_capture:
            print("[pn] auto-start capture", flush=True)
            try:
                self.command("n")
            except Exception:
                self.close()
                raise

    def command(self, key):
        key = str(key).lower()
        if key not in self.COMMANDS:
            raise ValueError(f"unknown PN command {key!r}")
        if self.pending is not None:
            print(f"[pn] command {self.pending} still pending", flush=True)
            return False
        if key in ("c", "r") and not self.capturing:
            print("[pn] press N and wait for capture before calibration/hand reset", flush=True)
            return False
        self.pending = key
        self._command_started = time.monotonic()
        self.generation += 1
        if key == "c":
            self._last_progress = ""
            if self.calibration_delay_s > 0:
                self._calibration_at = self._command_started + self.calibration_delay_s
                self._calibration_countdown = None
                self._advance_calibration()
                return True
        self.app.queue_command(getattr(self.sdk.EMCPCommand, self.COMMANDS[key]))
        print(f"[pn] command={key} queued generation={self.generation}", flush=True)
        return True

    def _advance_calibration(self):
        if self._calibration_at is None:
            return
        now = time.monotonic()
        remaining = math.ceil(max(0, self._calibration_at - now))
        if remaining > 0:
            if remaining != self._calibration_countdown:
                print(f"[pn] calibration starts in {remaining}s", flush=True)
                self._calibration_countdown = remaining
            return
        self.app.queue_command(self.sdk.EMCPCommand.CommandCalibrateMotion)
        self._calibration_at = None
        # The SDK command timeout begins on dispatch, after preparation time.
        self._command_started = now
        print(f"[pn] command=c queued generation={self.generation}", flush=True)

    def _reply(self, response):
        command = self.sdk.MCPCommand()
        handle = response._commandHandle
        if response._replay == self.sdk.MCPReplay.MCPReplay_Running:
            if self.pending == "c":
                try:
                    progress = self.sdk.MCPCalibrateMotionProgress(command.get_progress(handle))
                    step, name = progress.get_step_current_pose()
                    steps = self.sdk.MCPCalibrateMotionProgressStep
                    if step == steps.CalibrateMotionProgressStep_Prepare:
                        text = f"{name}: preparing"
                    elif step == steps.CalibrateMotionProgressStep_Countdown:
                        value, name = progress.get_countdown_current_pose()
                        text = f"{name}: countdown {value}"
                    elif step == steps.CalibrateMotionProgressStep_Progress:
                        value, name = progress.get_progress_current_pose()
                        text = f"{name}: {value}%"
                        if value == 100:
                            text += "; waiting for calibration completion"
                    else:
                        text = f"{name}: unknown calibration step {step}"
                except RuntimeError as exc:
                    # Progress metadata may be unavailable while the device changes stages.
                    text = f"calibration progress unavailable: {exc}"
                if text != self._last_progress:
                    print(f"[pn] {text}", flush=True)
                    self._last_progress = text
            return
        if response._replay != self.sdk.MCPReplay.MCPReplay_Result:
            return
        code = command.get_result_code(handle)
        key = self.pending
        detail = "done" if code == 0 else command.get_result_message(handle)
        if key == "c":
            if code == 0:
                print("[pn] calibration complete; press A to follow", flush=True)
            else:
                print(f"[pn] calibration failed: {detail} (code={code})", flush=True)
        else:
            print(f"[pn] command={key} result={detail} code={code}", flush=True)
        detail_lower = str(detail).lower()
        if key == "n" and (code == 0 or "capture is running" in detail_lower):
            self.capturing = True
        elif key == "f" and (code == 0 or "capture is stopped" in detail_lower):
            self.capturing = False
        command.destroy_command(handle)
        self.pending = None

    @staticmethod
    def _parent_map():
        parents = dict(PN_BODY_PARENTS)
        for side in ("Left", "Right"):
            root = side + "Hand"
            parents[root] = None
            for finger in PN_HAND_FINGERS:
                in_hand = side + "InHand" + finger
                parent = root
                if finger != "Thumb":
                    parents[in_hand] = parent
                    parent = in_hand
                for number in (1, 2, 3):
                    name = root + finger + str(number)
                    parents[name] = parent
                    parent = name
        return parents

    @classmethod
    def _flat_joints(cls, avatar):
        """Read the SDK's flat avatar joint list without recursive re-walks.

        ``MCPAvatar.get_joints()`` returns every joint, including descendants.
        Calling ``get_children`` for every item therefore duplicates the
        subtree and rejects otherwise valid frames.  Parent links are stable in
        the PN body/hand contract and are attached here explicitly.
        """
        parents = cls._parent_map()
        result = {}
        for joint in avatar.get_joints():
            name = joint.get_name()
            if name not in parents:
                continue
            position = joint.get_local_position()
            if position is None:
                position = joint.get_default_local_position()
            if name in result:
                raise ValueError(f"duplicate PN joint {name}")
            result[name] = {"parent": parents[name], "position_cm": list(position),
                            "wxyz": list(joint.get_local_rotation())}
        return result

    def poll(self):
        self._advance_calibration()
        latest = None
        for event in self.app.poll_next_event():
            if event.event_type == self.sdk.MCPEventType.CommandReply:
                self._reply(event.event_data.commandRespond)
                continue
            if event.event_type != self.sdk.MCPEventType.AvatarUpdated:
                continue
            avatar = self.sdk.MCPAvatar(event.event_data.avatar_handle)
            index = avatar.get_index()
            if index not in self._seen:
                self._seen.add(index)
                print(f"[pn] avatar discovered index={index}", flush=True)
            if self.avatar_index is None:
                self.avatar_index = index
            if index != self.avatar_index or self.pending is not None:
                continue
            now_ns = time.monotonic_ns()
            if (self._last_avatar_event_ns is not None
                    and now_ns - self._last_avatar_event_ns > self.reconnect_gap_s * 1e9):
                # A resumed AvatarUpdated stream is a new data generation. The
                # adapter will invalidate all three channels before accepting
                # the first fresh snapshot, forcing new A authorization.
                self.generation += 1
                gap_s = (now_ns - self._last_avatar_event_ns) / 1e9
                print(f"[pn] avatar stream resumed after {gap_s:.2f}s; "
                      f"generation={self.generation}", flush=True)
            self._last_avatar_event_ns = now_ns
            # AvatarUpdated is the SDK's authoritative indication that the
            # device is streaming.  This also handles a device that was left
            # capturing before this client connected, or a start command that
            # returns the SDK's non-zero ``Capture is Running`` status.
            if not self.capturing:
                self.capturing = True
                print("[pn] capture stream detected", flush=True)
            all_joints = self._flat_joints(avatar)
            body = {name: all_joints[name] for name in PN_BODY_NAMES if name in all_joints}
            hands = {}
            for side in ("left", "right"):
                prefix = side.capitalize()
                hands[side] = {name: value for name, value in all_joints.items()
                               if name.startswith(prefix + "Hand") or name.startswith(prefix + "InHand")}
            latest = {"timestamp_ns": time.monotonic_ns(), "generation": self.generation,
                      "body": body, "hands": hands}
        if (self.pending not in (None, "c") and self._calibration_at is None
                and time.monotonic() - self._command_started > 120):
            raise TimeoutError(f"PN command {self.pending} timed out")
        return latest

    def close(self):
        self._calibration_at = None
        try:
            self.app.close()
        except Exception:
            pass


def _provider(config):
    options = dict(getattr(config, "pn", {}) or {})
    provider = dict(options.get("provider", {}))
    kind = provider.get("kind", "sdk")
    if kind == "jsonl":
        return JsonlProvider(provider["path"])
    if kind == "sdk":
        return PNLinkProvider({**options, **provider})
    if kind == "factory":
        module_name, attribute = str(provider["factory"]).split(":", 1)
        return getattr(importlib.import_module(module_name), attribute)(options)
    raise ValueError(f"unsupported PN provider kind: {kind}")


def source_worker(config, inputs, events, stop, status, commands=None):
    provider = None
    try:
        provider = _provider(config)
        adapter = PNAdapter(inputs, config)
        status.put(("ready", "PN-Link source owner ready"))
        command_queue = commands
        period_ns = round(1e9 / config.source_hz)
        deadline_ns = time.monotonic_ns()
        while not stop.is_set():
            if command_queue is not None:
                for _ in range(16):
                    try:
                        command = command_queue.get_nowait()
                    except queue.Empty:
                        break
                    if hasattr(provider, "command") and provider.command(command):
                        adapter.invalidate_all(f"PN command {command} started; waiting for new generation")
            snapshot = provider.poll()
            if snapshot is not None:
                adapter.handle(snapshot)
            deadline_ns += period_ns
            now_ns = time.monotonic_ns()
            # Include acquisition/preprocessing work in the period; skip missed slots.
            if deadline_ns < now_ns:
                deadline_ns += ((now_ns-deadline_ns+period_ns-1) // period_ns) * period_ns
            stop.wait(max(0, deadline_ns-time.monotonic_ns()) / 1e9)
    except BaseException as exc:
        print(f"[pn] source error: {type(exc).__name__}: {exc}", flush=True)
        status.put(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        if provider is not None:
            provider.close()
