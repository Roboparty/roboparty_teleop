"""Single-writer runtime state and per-channel publication decisions."""

from dataclasses import dataclass

from ..contracts.frames import CHANNELS, PN_COMMANDS, PNFrame
from ..contracts.targets import PreviewLayers, TargetSnapshot
from ..processors.human import attach_hand
from .selection import BodyAnchor, TargetSelector, stand_at


@dataclass(frozen=True)
class Decision:
    snapshot: TargetSnapshot
    allowed: tuple[bool, ...]
    deadlines_ns: tuple[int, ...]
    lease_ns: int
    input_stamps: tuple[tuple[int, int] | None, ...] = (None, None, None)


class RuntimePolicy:
    def __init__(self, stand, hand_open, timeouts_ns, transitions_ns, *, initial_enabled=False,
                 lease_ns=100_000_000, stand_preserve_xy_yaw=True, follow_align_xy_yaw=True):
        self.mode = "stand"
        self.enabled = initial_enabled
        self.stopping = False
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
        self.human = None
        self.hands = {}
        self._follow_epoch = dict.fromkeys(CHANNELS, 0)

    def observe(self, inputs, candidates, failures, now_ns, *, human=None, hands=None):
        self.human = human
        self.hands = hands or {}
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
        if event.action in ("RECORD_START", "RECORD_STOP"):
            return "recording-command"
        if event.action == "HELP":
            return "show-controls"
        if event.action in PN_COMMANDS:
            if event.action == "C" and self.mode != "stand":
                return "rejected: calibration requires stand mode; press X (DJ06 Button B) first"
            return "source-command"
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
                                self._human_anchor = self._body_anchor
                                self._human_generation = self.candidates[channel].frame.generation
                    self.rearm[channel] = False
        return "applied"

    def _anchor_body(self, candidate):
        self._body_anchor = BodyAnchor.between(candidate.target, self.selectors["body"].output)
        self._body_anchor_generation = candidate.frame.generation

    def _aligned_candidates(self, now_ns):
        candidate = self.candidates.get("body") if self.fresh("body", now_ns) else None
        body = None
        if candidate is not None:
            if self._body_anchor_generation != candidate.frame.generation:
                self._anchor_body(candidate)
            body = self._body_anchor.body(candidate.target) if self.follow_align_xy_yaw else candidate.target
        hands = {c: self.candidates[c].target if self.fresh(c, now_ns) else None for c in ("left", "right")}
        return {"body": body, **hands}

    def preview(self, now_ns):
        human = scaled = robot_fk = None
        human_hands = {}
        frame = self.inputs.get("body")
        body_candidate = self.candidates.get("body") if self.fresh("body", now_ns) else None
        prepared = self.human
        frame_fresh = bool(frame and frame.valid and prepared
                           and prepared.frame.generation == frame.generation
                           and 0 <= now_ns-frame.received_ns <= self.timeouts["body"]
                           and 0 <= now_ns-prepared.frame.received_ns <= self.timeouts["body"])
        if body_candidate is not None and self._body_anchor_generation != body_candidate.frame.generation:
            self._anchor_body(body_candidate)
        candidate = body_candidate
        if frame_fresh:
            if candidate is not None:
                self._human_anchor = self._body_anchor
            elif self._human_generation != frame.generation:
                self._human_anchor = BodyAnchor.between(prepared, self.selectors["body"].output)
            self._human_generation = frame.generation
            # Live human input does not wait for a solver result or permission to follow.
            human = self._human_anchor.points(prepared.points)
            for side, hand in self.hands.items():
                current = self.inputs.get(side)
                if (hand and hand.skeleton and current and current.valid
                        and current.generation == hand.frame.generation
                        and isinstance(prepared.frame, PNFrame) and isinstance(hand.frame, PNFrame)
                        and prepared.frame.capture_epoch == hand.frame.capture_epoch
                        and 0 <= now_ns-current.received_ns <= self.timeouts[side]
                        and 0 <= now_ns-hand.frame.received_ns <= self.timeouts[side]):
                    human_hands[side] = self._human_anchor.points(attach_hand(prepared, hand))
        if candidate is not None:
            scaled = candidate.scaled
            if self.follow_align_xy_yaw:
                scaled = self._body_anchor.points(scaled)
                candidate_fk = self._body_anchor.points(candidate.robot_fk)
            else:
                candidate_fk = candidate.robot_fk
            # The mesh is the selected final target. Hide live FK while in
            # stand or waiting for A so it cannot be mistaken for that pose.
            if self.mode == "follow" and not self.rearm["body"]:
                robot_fk = candidate_fk
        return PreviewLayers(human, scaled, robot_fk, human_hands.get("left"), human_hands.get("right"))

    def decide(self, now_ns, *, include_preview=True):
        targets, allowed, deadlines, status, input_stamps = [], [], [], [], []
        aligned_candidates = self._aligned_candidates(now_ns)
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
            selector = self.selectors[channel]
            settled = now_ns - selector._started_ns >= selector.duration_ns
            input_stamps.append((candidate.frame.generation, candidate.frame.received_ns)
                                if self.mode == "follow" and valid and settled and target is not None else None)
            permitted = bool(valid and self.enabled and not self.stopping)
            allowed.append(permitted)
            deadlines.append(deadline)
            health = "live" if fresh else "waiting/stale"
            reason = self.failures.get(channel)
            if reason is None:
                frame = self.inputs.get(channel)
                if not fresh and frame is not None and not frame.valid and frame.reason:
                    reason = frame.reason
                elif self.stopping:
                    reason = "stopping"
                elif self.mode == "follow" and not fresh:
                    reason = "no fresh target"
                elif self.mode == "follow" and self.rearm[channel]:
                    reason = "waiting for A"
                elif not self.enabled:
                    reason = "E off"
                else:
                    reason = "publication permitted"
            status.append(f"{channel}: {health}; {reason}")
        self.sequence += 1
        snapshot = TargetSnapshot(*targets, self.sequence, now_ns,
                                  status=(f"{self.mode}; E {'on' if self.enabled else 'off'}", *status),
                                  preview=self.preview(now_ns) if include_preview else PreviewLayers())
        return Decision(snapshot, tuple(allowed), tuple(deadlines), now_ns + self.lease_ns, tuple(input_stamps))
