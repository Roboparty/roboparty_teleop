"""B2 State Hub: monotonic rev snapshots, coalesced delta push, replay, and operator lease."""

from __future__ import annotations

import asyncio
from collections import deque
import time
from typing import Any, Callable

from ..contracts import (
    AppSnapshot,
    CaptureDeltaMessage,
    DataDeltaMessage,
    OperatorDeltaMessage,
    OperatorView,
    StateTopic,
    StreamEventMessage,
    StreamSnapshotMessage,
    TasksDeltaMessage,
)


RELEASE_GRACE_S = 3.0
# Queue sentinel asking the stream handler to close its socket with the given code/reason (never sent to clients).
CLOSE_KEY = "__close__"


class StateHub:
    """In-process asyncio state hub (single-instance deployment, no external broker)."""

    def __init__(
        self,
        build_snapshot: Callable[[int, OperatorView], AppSnapshot],
        *,
        is_eligible: Callable[[str], bool] | None = None,
        describe_client: Callable[[str], tuple[str, str] | None] | None = None,
    ) -> None:
        """``is_eligible(client_id)``: may this tab hold the operator lease (its session holds the account seat).
        ``describe_client(client_id)``: ``(account, session_id)`` behind a tab, shown in `OperatorView`."""
        self._build_snapshot = build_snapshot
        self._is_eligible = is_eligible or (lambda _client_id: True)
        self._describe_client = describe_client or (lambda _client_id: None)
        self._rev = 1
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}
        self._history: deque[dict[str, Any]] = deque(maxlen=256)
        self._operator_id: str | None = None
        self._release_handles: dict[str, asyncio.TimerHandle] = {}
        self._dirty = False
        self._flusher_task: asyncio.Task[None] | None = None
        self._last_snapshot: AppSnapshot | None = None
        self._tasks_rev_sent: int | None = None

    @property
    def rev(self) -> int:
        return self._rev

    @property
    def operator_id(self) -> str | None:
        return self._operator_id

    def operator_view(self) -> OperatorView:
        owner = self._describe_client(self._operator_id) if self._operator_id else None
        return OperatorView(
            holder_id=self._operator_id,
            connected_clients=len(self._subscribers),
            holder_account=owner[0] if owner else None,
            holder_session_id=owner[1] if owner else None,
        )

    def snapshot(self) -> AppSnapshot:
        snap = self._build_snapshot(self._rev, self.operator_view())
        self._last_snapshot = snap
        return snap

    def _send(self, msg: dict[str, Any]) -> None:
        self._history.append(msg)
        self._broadcast(msg)

    def mark_dirty(self) -> None:
        self._dirty = True

    def publish_state_change(self, topic: StateTopic = "capture") -> AppSnapshot:
        """Advance rev immediately and broadcast a delta to all live WS subscribers.

        The task summary rides along: whenever its own `rev` moved, a `tasks` delta follows with
        the next stream rev, so replay after a reconnect never skips it.
        """
        self._rev += 1
        self._dirty = False
        snap = self.snapshot()
        if topic == "tasks":
            delta: Any = TasksDeltaMessage(topic="tasks", rev=self._rev, data=snap.tasks)
            self._tasks_rev_sent = snap.tasks.rev
        elif topic == "capture":
            delta = CaptureDeltaMessage(topic="capture", rev=self._rev, data=snap.capture)
        elif topic == "data" and snap.data is not None:
            delta = DataDeltaMessage(topic="data", rev=self._rev, data=snap.data)
        else:
            delta = OperatorDeltaMessage(topic="operator", rev=self._rev, data=snap.operator)
        self._send(delta.model_dump(by_alias=True))
        if topic != "tasks" and snap.tasks.rev != self._tasks_rev_sent:
            self._tasks_rev_sent = snap.tasks.rev
            self._rev += 1
            snap = snap.model_copy(update={"rev": self._rev})
            self._last_snapshot = snap
            self._send(TasksDeltaMessage(topic="tasks", rev=self._rev, data=snap.tasks).model_dump(by_alias=True))
        return snap

    def publish_event(self, event: str, data: dict[str, Any]) -> None:
        self._rev += 1
        self._send(StreamEventMessage(event=event, rev=self._rev, data=data).model_dump(by_alias=True))

    def start(self) -> None:
        if self._flusher_task is None or self._flusher_task.done():
            self._flusher_task = asyncio.create_task(self._flusher_loop(), name="rp-state-hub-flusher")

    async def stop(self) -> None:
        for handle in self._release_handles.values():
            handle.cancel()
        self._release_handles.clear()
        if self._flusher_task is not None and not self._flusher_task.done():
            self._flusher_task.cancel()
            try:
                await self._flusher_task
            except asyncio.CancelledError:
                pass
        self._flusher_task = None

    async def _flusher_loop(self) -> None:
        while True:
            await asyncio.sleep(0.1)
            if self._dirty:
                self.publish_state_change("capture")

    # -- WebSocket subscriptions ------------------------------------------------

    def subscribe(self, client_id: str, *, since: int | None = None) -> tuple[asyncio.Queue[dict[str, Any]], list[dict[str, Any]]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers.setdefault(client_id, set()).add(queue)

        pending_release = self._release_handles.pop(client_id, None)
        if pending_release is not None:
            pending_release.cancel()

        operator_changed = False
        if self._operator_id is None and self._is_eligible(client_id):
            self._operator_id = client_id
            operator_changed = True

        initial_messages: list[dict[str, Any]] = []
        if since is not None and since < self._rev and self._history and self._history[0]["rev"] <= since + 1:
            initial_messages = [m for m in self._history if m["rev"] > since]
        else:
            snap = self.snapshot()
            initial_messages = [
                StreamSnapshotMessage(rev=snap.rev, data=snap).model_dump(by_alias=True)
            ]

        if operator_changed:
            self.mark_dirty()
        return queue, initial_messages

    def unsubscribe(self, client_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        queues = self._subscribers.get(client_id)
        if queues is not None:
            queues.discard(queue)
            if not queues:
                self._subscribers.pop(client_id, None)
                if self._operator_id == client_id:
                    self._schedule_operator_release(client_id)
        self.mark_dirty()

    def _schedule_operator_release(self, client_id: str) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            if self._operator_id == client_id:
                self._operator_id = self._next_eligible()
            return

        def _release() -> None:
            self._release_handles.pop(client_id, None)
            if client_id not in self._subscribers and self._operator_id == client_id:
                self._operator_id = self._next_eligible()
                self.publish_state_change("operator")

        existing = self._release_handles.pop(client_id, None)
        if existing is not None:
            existing.cancel()
        self._release_handles[client_id] = loop.call_later(RELEASE_GRACE_S, _release)

    # -- Operator token management ---------------------------------------------

    def claim_operator(self, client_id: str) -> OperatorView:
        pending = self._release_handles.pop(client_id, None)
        if pending is not None:
            pending.cancel()
        if self._operator_id != client_id:
            self._operator_id = client_id
            self.publish_state_change("operator")
        return self.operator_view()

    def release_operator(self, client_id: str) -> OperatorView:
        if self._operator_id == client_id:
            self._operator_id = self._next_eligible(exclude=client_id)
            self.publish_state_change("operator")
        return self.operator_view()

    def is_operator_view(self, client_id: str | None) -> bool:
        """Read-only check for view models: never auto-assigns the lease like `is_operator` does.

        Mirrors `is_operator`: a tab only counts as operator while its session holds the account seat.
        """
        if not client_id or not self._is_eligible(client_id):
            return False
        holder = self._operator_id
        if holder is not None and not self._is_eligible(holder):
            holder = None
        return holder is None or holder == client_id

    def is_operator(self, client_id: str | None) -> bool:
        if not client_id:
            return False
        if self._operator_id is not None and not self._is_eligible(self._operator_id):
            self.reevaluate_operator(preferred=client_id)
        if self._operator_id is None:
            if not self._is_eligible(client_id):
                return False
            # First eligible writer automatically becomes operator if no holder exists.
            self._operator_id = client_id
            self.mark_dirty()
            return True
        return self._operator_id == client_id

    def reevaluate_operator(self, preferred: str | None = None) -> None:
        """Drop a lease holder that lost eligibility and fill a free lease from eligible clients.

        A free lease goes to ``preferred`` when eligible, else to the first eligible live subscriber.
        An eligible holder is never displaced here (taking over stays an explicit `claim`).
        """
        holder = self._operator_id
        if holder is not None and self._is_eligible(holder):
            return
        if preferred and self._is_eligible(preferred):
            successor: str | None = preferred
        else:
            successor = self._next_eligible(exclude=holder)
        if successor != holder:
            if holder is not None:
                pending = self._release_handles.pop(holder, None)
                if pending is not None:
                    pending.cancel()
            self._operator_id = successor
            self.publish_state_change("operator")

    def _next_eligible(self, exclude: str | None = None) -> str | None:
        return next((cid for cid in self._subscribers if cid != exclude and self._is_eligible(cid)), None)

    # -- Targeted delivery (per-session messages, forced close) -------------------

    def send_to(self, client_ids: list[str], message: dict[str, Any]) -> None:
        """Deliver ``message`` only to these clients; it is not part of the rev sequence or replay history."""
        for client_id in client_ids:
            for queue in list(self._subscribers.get(client_id, ())):
                _put_dropping_oldest(queue, message)

    def close_clients(self, client_ids: list[str], code: int, reason: str) -> None:
        """Close every stream socket of these clients with ``code``/``reason`` and stop feeding them."""
        sentinel = {CLOSE_KEY: {"code": code, "reason": reason}}
        for client_id in client_ids:
            queues = self._subscribers.pop(client_id, set())
            pending = self._release_handles.pop(client_id, None)
            if pending is not None:
                pending.cancel()
            for queue in queues:
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(sentinel)
            if self._operator_id == client_id:
                self._operator_id = self._next_eligible(exclude=client_id)
                self.publish_state_change("operator")
        self.mark_dirty()

    def _broadcast(self, msg: dict[str, Any]) -> None:
        for queues in list(self._subscribers.values()):
            for queue in list(queues):
                _put_dropping_oldest(queue, msg)


def _put_dropping_oldest(queue: asyncio.Queue[dict[str, Any]], msg: dict[str, Any]) -> None:
    try:
        queue.put_nowait(msg)
    except asyncio.QueueFull:
        # Drop oldest to keep live UI fresh; stalled clients recover via snapshot.
        try:
            queue.get_nowait()
            queue.put_nowait(msg)
        except (asyncio.QueueEmpty, asyncio.QueueFull):
            pass


def now_ms() -> int:
    return int(time.time() * 1000)


def close_message(msg: dict[str, Any]) -> tuple[int, str] | None:
    """Decode a `close_clients` sentinel into ``(code, reason)``; None for ordinary stream messages."""
    close = msg.get(CLOSE_KEY)
    return (int(close["code"]), str(close["reason"])) if isinstance(close, dict) else None
