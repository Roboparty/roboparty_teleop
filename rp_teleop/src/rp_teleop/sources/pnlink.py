"""PN-Link SDK owner and raw per-channel dispatch.

The source process is the only owner of the PN SDK.  It serializes capture,
calibration and stop commands with SDK polling, then fans one immutable
snapshot into body, left-hand and right-hand ``PNFrame`` channels.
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

from ..contracts.frames import (CHANNELS, PN_BODY_NAMES, PN_BODY_PARENTS,
                                PN_HAND_FINGERS, PNFrame, PNJoints)


def capture_joints(poses, channel):
    """Copy SDK records without doing coordinate conversion or FK."""
    if not isinstance(poses, Mapping) or not poses:
        raise ValueError(f"PN {channel} unavailable")
    required = PN_BODY_NAMES if channel == "body" else (
        channel.capitalize() + "Hand",
        *(channel.capitalize() + "InHand" + finger for finger in PN_HAND_FINGERS[1:]),
        *(channel.capitalize() + "Hand" + finger + str(n)
          for finger in PN_HAND_FINGERS for n in (1, 2, 3)),
    )
    missing = set(required) - poses.keys()
    if missing:
        raise ValueError(f"PN {channel} is missing joints: {sorted(missing)}")
    names, positions, rotations, parents = [], [], [], []
    for name, value in poses.items():
        if name == "timestamp_ns":
            continue
        if isinstance(value, Mapping):
            position = value.get("position", value.get("position_m", value.get("position_cm", value.get("xyz"))))
            rotation = value.get("rotation", value.get("quaternion_wxyz", value.get("wxyz")))
            parent = value.get("parent")
        elif hasattr(value, "position") and hasattr(value, "wxyz"):
            position, rotation, parent = value.position, value.wxyz, getattr(value, "parent", None)
        else:
            position, rotation = value
            parent = None
        names.append(str(name))
        positions.append(position)
        rotations.append(rotation)
        parents.append(parent)
    return PNJoints(tuple(names), tuple(positions), tuple(rotations), tuple(parents))


class PNAdapter:
    """Fan one PN snapshot into independent body and hand channels."""

    def __init__(self, mailboxes):
        self.boxes = mailboxes
        self.sequence = dict.fromkeys(CHANNELS, 0)
        self.generation = dict.fromkeys(CHANNELS, 0)
        self.valid = dict.fromkeys(CHANNELS, False)
        self.identity = {}
        self.source_clock = dict.fromkeys(CHANNELS, 0)
        self.external_generation = None
        self.capture_epoch = 0

    def invalidate_all(self, reason):
        self.capture_epoch += 1
        for channel in CHANNELS:
            self._emit(channel, None, 0, time.monotonic_ns(), False, reason)

    def _sync_external_generation(self, external_generation):
        if external_generation is None or external_generation == self.external_generation:
            return False
        self.external_generation = external_generation
        self.capture_epoch += 1
        # A reconnect/recalibration is a new epoch for every lane, including a
        # lane that was already invalid.  This prevents a hand that recovers in
        # the same snapshot from retaining its old DexPilot history.
        self.generation = {key: value + 1 for key, value in self.generation.items()}
        self.valid = dict.fromkeys(CHANNELS, False)
        self.identity.clear()
        return True

    def _emit(self, channel, joints, source_ns, received_ns, valid=True, reason="", *,
              generation_changed=False):
        source_ns = max(0, int(source_ns or 0))
        identity = (source_ns, joints if valid else ("invalid", reason))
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
        frame = PNFrame(channel, self.sequence[channel], self.generation[channel],
                        int(received_ns), source_ns, joints, valid, reason, self.capture_epoch)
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
        # Dispatch the body before even copying either hand's records.
        for channel in CHANNELS:
            if channel == "body":
                raw = snapshot.get("body", snapshot.get("poses"))
            else:
                hands = snapshot.get("hands", {})
                raw = hands.get(channel) if isinstance(hands, Mapping) else None
            try:
                joints = capture_joints(raw, channel)
                stamp = int(raw.get("timestamp_ns", source_ns) or source_ns)
                self._emit(channel, joints, stamp, now_ns,
                           generation_changed=generation_changed)
            except (ValueError, TypeError, KeyError) as exc:
                self._emit(channel, None, source_ns, now_ns, False, str(exc),
                           generation_changed=generation_changed)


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
        network = dict(options.get("network", {}))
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
    options = dict(config.pn)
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
        adapter = PNAdapter(inputs)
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
            # Include acquisition/dispatch work in the period; skip missed slots.
            if deadline_ns < now_ns:
                deadline_ns += ((now_ns-deadline_ns+period_ns-1) // period_ns) * period_ns
            stop.wait(max(0, deadline_ns-time.monotonic_ns()) / 1e9)
    except BaseException as exc:
        print(f"[pn] source error: {type(exc).__name__}: {exc}", flush=True)
        status.put(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        if provider is not None:
            provider.close()
