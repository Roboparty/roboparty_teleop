"""Single-writer runtime state and per-channel publication decisions."""

from dataclasses import dataclass

from ..contracts.frames import BODY_NAMES, CHANNELS
from ..contracts.targets import BodyPoints, BodyTarget, PreviewLayers, TargetSnapshot
from ..processors.body_alignment import LiveBodyAligner
from .selection import BodyAnchor, TargetSelector, stand_at


@dataclass(frozen=True)
class Decision:
    snapshot: TargetSnapshot
    allowed: tuple[bool, ...]
    deadlines_ns: tuple[int, ...]
    lease_ns: int


class RuntimePolicy:
    def __init__(self, stand, hand_open, timeouts_ns, transitions_ns, *, output_enabled=False,
                 lease_ns=100_000_000, stand_preserve_xy_yaw=True, follow_align_xy_yaw=True,
                 human_height_config=None):
        self.mode = "stand"
        self.enabled = False
        self.stopping = False
        self.output_enabled = output_enabled
        self.timeouts = timeouts_ns
        self.lease_ns = lease_ns
        self.defaults = {"body": stand, **hand_open}
        self.selectors = {c: TargetSelector(self.defaults[c], transitions_ns[c]) for c in CHANNELS}
        self.rearm = dict.fromkeys(CHANNELS, True)
        self.candidates = {}
        self.inputs = {}
        self.failures = {}
        self._generation = {}
        self._fresh_since = {}
        self._events = {}
        self.sequence = 0
        self.stand_preserve_xy_yaw = stand_preserve_xy_yaw
        self.follow_align_xy_yaw = follow_align_xy_yaw
        self._stand_body = stand
        self._body_anchor = None
        self._body_anchor_generation = None
        self._human_anchor = None
        self._human_generation = None
        self._human_height_config = human_height_config or {}
        self._human_height = None
        self._human_frame_key = None
        self._human_points = None
        self._follow_epoch = dict.fromkeys(CHANNELS, 0)

    def observe(self, inputs, candidates, failures, now_ns):
        self.failures = dict(failures)
        for channel in CHANNELS:
            frame = inputs.get(channel)
            if frame is not None:
                old = self.inputs.get(channel)
                if old is None or frame.sequence >= old.sequence:
                    self.inputs[channel] = frame
            candidate = candidates.get(channel)
            if candidate is not None:
                old = self.candidates.get(channel)
                if old is None or candidate.frame.sequence >= old.frame.sequence:
                    self.candidates[channel] = candidate
            current = self.inputs.get(channel)
            if current is not None:
                if self._generation.get(channel) != current.generation:
                    self.rearm[channel] = True
                    self._fresh_since.pop(channel, None)
                self._generation[channel] = current.generation
            if not self.fresh(channel, now_ns):
                self.rearm[channel] = True
                self._fresh_since.pop(channel, None)
            else:
                candidate = self.candidates[channel]
                self._fresh_since.setdefault(channel, max(candidate.frame.received_ns, candidate.completed_ns))

    def fresh(self, channel, now_ns):
        candidate, frame = self.candidates.get(channel), self.inputs.get(channel)
        return bool(
            channel not in self.failures and frame and frame.valid and candidate
            and candidate.target is not None and not candidate.error and candidate.frame.valid
            and candidate.frame.generation == frame.generation
            and 0 <= now_ns - frame.received_ns <= self.timeouts[channel]
            and 0 <= now_ns - candidate.frame.received_ns <= self.timeouts[channel]
        )

    def event(self, event, now_ns):
        if event.sequence <= self._events.get(event.source, -1):
            return "ignored: duplicate/out-of-order"
        self._events[event.source] = event.sequence
        if self.stopping:
            return "ignored: stopping"
        if event.action == "STOP":
            self.stopping, self.enabled = True, False
        elif event.action == "E":
            self.enabled = not self.enabled
        elif event.action == "X":
            if self.mode != "stand":
                current = self.selectors["body"].output
                self._stand_body = (stand_at(self.defaults["body"], current)
                                    if self.stand_preserve_xy_yaw else self.defaults["body"])
            self.mode = "stand"
        elif event.action == "A":
            entering = self.mode != "follow"
            self.mode = "follow"
            for channel in CHANNELS:
                # A pressed during an outage must not arm a future recovery.
                if self.fresh(channel, now_ns) and self._fresh_since[channel] <= event.created_ns:
                    if entering or self.rearm[channel]:
                        self._follow_epoch[channel] += 1
                        if channel == "body":
                            self._anchor_body(self.candidates[channel])
                            if self.follow_align_xy_yaw:
                                # Use the same source instant as the accepted GMR target.
                                self._anchor_human(self.candidates[channel].frame, self._body_anchor)
                    self.rearm[channel] = False
        return "applied"

    def _anchor_body(self, candidate):
        self._body_anchor = BodyAnchor.between(candidate.target, self.selectors["body"].output)
        self._body_anchor_generation = candidate.frame.generation

    def _anchor_human(self, frame, anchor=None):
        pelvis = BodyTarget(("pelvis",), (0,), frame.values[:3], frame.values[3:7])
        # Prefer the exact GMR-to-selected-target anchor when a body candidate
        # exists. The raw pelvis quaternion and GMR root can have different
        # neutral-frame conventions during startup.
        self._human_anchor = anchor or BodyAnchor.between(pelvis, self.selectors["body"].output)
        self._human_generation = frame.generation

    def _preview_and_candidates(self, now_ns):
        human = scaled = robot_fk = body = None
        frame = self.inputs.get("body")
        body_candidate = self.candidates.get("body") if self.fresh("body", now_ns) else None
        frame_fresh = bool(frame and frame.valid and
                           0 <= now_ns-frame.received_ns <= self.timeouts["body"])
        if body_candidate is not None and self._body_anchor_generation != body_candidate.frame.generation:
            self._anchor_body(body_candidate)
        candidate = body_candidate
        if candidate is not None and frame_fresh and self._human_generation != frame.generation:
            self._anchor_human(frame, self._body_anchor)
        if candidate is not None and candidate.human is not None:
            # This is the exact aligned input used by GMR for this candidate.
            human = self._body_anchor.points(candidate.human)
        elif frame_fresh:
            # Fallback keeps the diagnostic skeleton available while GMR is
            # starting, stale, or reporting a frame-level failure.
            if self._human_generation != frame.generation:
                self._anchor_human(frame, None)
            key = (frame.generation, frame.sequence)
            if self._human_frame_key != key:
                if self._human_frame_key is None or self._human_frame_key[0] != frame.generation:
                    cfg = self._human_height_config
                    self._human_height = LiveBodyAligner(
                        align_pelvis_xy_yaw=False,
                        height_strategy=cfg.get("height_strategy", "bootstrap"),
                        bootstrap_frames=cfg.get("height_bootstrap_frames", 30),
                        min_link_height_m=cfg.get("min_link_height_m", 0))
                poses = {n: (frame.values[i:i+3], frame.values[i+3:i+7])
                         for n, i in zip(BODY_NAMES, range(0, 168, 7))}
                aligned = self._human_height.process(poses)
                self._human_points = BodyPoints(BODY_NAMES, tuple(aligned.poses[n][0] for n in BODY_NAMES))
                self._human_frame_key = key
            human = self._human_anchor.points(self._human_points)
        if candidate is not None:
            if self._human_generation == candidate.frame.generation:
                self._human_anchor = self._body_anchor
            body, scaled = candidate.target, candidate.scaled
            if self.follow_align_xy_yaw:
                body, scaled = self._body_anchor.body(body), self._body_anchor.points(scaled)
                candidate_fk = self._body_anchor.points(candidate.robot_fk)
            else:
                candidate_fk = candidate.robot_fk
            # The mesh is the selected final target. Hide live FK while in
            # stand or waiting for A so it cannot be mistaken for that pose.
            if self.mode == "follow" and not self.rearm["body"]:
                robot_fk = candidate_fk
        hands = {c: self.candidates[c].target if self.fresh(c, now_ns) else None for c in ("left", "right")}
        return PreviewLayers(human, scaled, robot_fk), {"body": body, **hands}

    def decide(self, now_ns):
        targets, allowed, deadlines, status = [], [], [], []
        preview, aligned_candidates = self._preview_and_candidates(now_ns)
        for channel in CHANNELS:
            fresh = self.fresh(channel, now_ns)
            if not fresh:
                self.rearm[channel] = True
                self._fresh_since.pop(channel, None)
            candidate = self.candidates.get(channel)
            if self.mode == "stand":
                target = self._stand_body if channel == "body" else self.defaults[channel]
                key, deadline = "stand", now_ns + self.lease_ns
                valid = channel not in self.failures
            else:
                valid = fresh and not self.rearm[channel]
                target = aligned_candidates[channel] if valid else None
                key = ("follow", self._follow_epoch[channel]) if valid else None
                deadline = candidate.frame.received_ns + self.timeouts[channel] if fresh else 0
            if self.stopping or channel in self.failures:
                target = None
            targets.append(self.selectors[channel].select(target, key, now_ns))
            permitted = bool(valid and self.enabled and self.output_enabled and not self.stopping)
            allowed.append(permitted)
            deadlines.append(deadline)
            health = "live" if fresh else "waiting/stale"
            reason = self.failures.get(channel)
            if reason is None:
                if self.stopping:
                    reason = "stopping"
                elif self.mode == "follow" and not fresh:
                    reason = "no fresh target"
                elif self.mode == "follow" and self.rearm[channel]:
                    reason = "waiting for A"
                elif not self.enabled:
                    reason = "E off"
                elif not self.output_enabled:
                    reason = "output disabled"
                else:
                    reason = "publication permitted"
            status.append(f"{channel}: {health}; {reason}")
        self.sequence += 1
        snapshot = TargetSnapshot(*targets, self.sequence, now_ns,
                                  status=(f"{self.mode}; E {'on' if self.enabled else 'off'}", *status),
                                  preview=preview)
        return Decision(snapshot, tuple(allowed), tuple(deadlines), now_ns + self.lease_ns)
