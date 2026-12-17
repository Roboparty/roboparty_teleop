"""B4 robot recording listing cache: reads never wait for an expired listing (stale-while-revalidate)."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

from rp_app.robotlink.recordings_ssh import RemoteRecordings


class SlowRobot:
    """A channel whose `list` blocks until released, like SSH to a robot that never finishes the handshake."""

    host = "robot"
    root = "/recordings"

    def __init__(self) -> None:
        self.calls = 0
        self.release = threading.Event()
        self.rows: list[dict[str, Any]] = [{"name": "20261216_101500_a"}]
        self.fail = False

    def query(self, operation: str, name: str | None = None) -> Any:
        self.calls += 1
        self.release.wait(timeout=5)
        if self.fail:
            raise TimeoutError("Connection timed out during banner exchange")
        return list(self.rows)

    def copy(self, name: str, destination: Any) -> None:  # pragma: no cover - not used here
        raise NotImplementedError


async def first_listing(robot: SlowRobot, remote: RemoteRecordings) -> None:
    robot.release.set()
    assert set((await remote.current()).rows) == {"20261216_101500_a"}
    robot.release.clear()


async def test_expired_listing_is_served_at_once_and_refreshed_in_the_background() -> None:
    robot = SlowRobot()
    woke = asyncio.Event()
    remote = RemoteRecordings(lambda: robot, ttl_s=0.05, on_refreshed=woke.set)
    await first_listing(robot, remote)
    robot.rows.append({"name": "20261216_102000_b"})
    await asyncio.sleep(0.06)  # the listing is now expired; the robot is slow to answer

    started = time.monotonic()
    listing = await remote.current()
    assert time.monotonic() - started < 0.05
    assert set(listing.rows) == {"20261216_101500_a"}  # the last listing, served without waiting

    # Concurrent reads share one background refresh instead of queueing SSH calls.
    await asyncio.gather(*(remote.current() for _ in range(5)))
    await asyncio.sleep(0.01)
    assert robot.calls == 2

    robot.release.set()
    await asyncio.wait_for(woke.wait(), timeout=2)
    assert set(remote.last.rows) == {"20261216_101500_a", "20261216_102000_b"}


async def test_failed_background_refresh_keeps_the_rows_and_marks_offline() -> None:
    robot = SlowRobot()
    remote = RemoteRecordings(lambda: robot, ttl_s=0.05)
    await first_listing(robot, remote)
    await asyncio.sleep(0.06)
    robot.fail = True
    robot.release.set()
    await remote.current()
    for _ in range(100):
        if not remote.last.online:
            break
        await asyncio.sleep(0.01)
    assert not remote.last.online and set(remote.last.rows) == {"20261216_101500_a"}


async def test_invalidated_listing_waits_for_fresh_data() -> None:
    robot = SlowRobot()
    remote = RemoteRecordings(lambda: robot, ttl_s=60)
    await first_listing(robot, remote)
    robot.rows = [{"name": "20261216_103000_c"}]
    remote.invalidate()  # e.g. a transfer or cleanup just changed the robot's copies
    threading.Timer(0.05, robot.release.set).start()
    assert set((await remote.current()).rows) == {"20261216_103000_c"}
