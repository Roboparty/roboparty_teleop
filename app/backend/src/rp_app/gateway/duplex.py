"""B1 duplex pump helper shared by the WS state stream and the preview WS proxy."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any


async def run_until_first_exits(*pumps: Coroutine[Any, Any, None]) -> None:
    """Run both directions of a socket bridge; once either side ends, cancel and reap the others.

    Pump errors (peer resets, sends on a closed socket) end the bridge and are deliberately absorbed.
    """
    tasks = [asyncio.create_task(pump) for pump in pumps]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
