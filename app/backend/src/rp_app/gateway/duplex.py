"""B1 duplex pump helper shared by the WS state stream and the preview WS proxy."""

from __future__ import annotations

from collections.abc import Coroutine
from typing import Any

import anyio


async def run_until_first_exits(*pumps: Coroutine[Any, Any, None]) -> None:
    """Run both directions of a socket bridge; once either side ends, cancel and reap the others.

    Pump errors (peer resets, sends on a closed socket) end the bridge and are deliberately absorbed.
    Uses an anyio task group so that an outer cancel scope (Starlette/ASGI server) cancelling the
    handler is delivered and absorbed exactly once instead of leaking a stray ``CancelledError``.
    """
    async with anyio.create_task_group() as group:

        async def run(pump: Coroutine[Any, Any, None]) -> None:
            try:
                await pump
            except Exception:
                pass
            finally:
                group.cancel_scope.cancel()

        for pump in pumps:
            group.start_soon(run, pump)
