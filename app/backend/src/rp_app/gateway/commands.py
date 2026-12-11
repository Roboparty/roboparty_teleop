"""B1 idempotent command entry: receipt replay, in-flight de-duplication, and receipt publishing."""

from __future__ import annotations

import asyncio
from collections import OrderedDict

from fastapi.responses import JSONResponse

from ..contracts import CommandReceipt, CommandRequest, ConfirmRequiredResponse
from ..hub.state_hub import StateHub
from ..workflow import CaptureWorkflowEngine, ConfirmRequiredError, WorkflowError, classify_outcome

CommandKey = tuple[str, str]
CommandResponse = CommandReceipt | JSONResponse

MAX_CACHED_RECEIPTS = 512


class CommandExecutor:
    """Runs B6 commands at most once per `(client_id, command_id)` and replays the stored response."""

    def __init__(self, workflow: CaptureWorkflowEngine, hub: StateHub) -> None:
        self._workflow = workflow
        self._hub = hub
        self._receipts: OrderedDict[CommandKey, CommandResponse] = OrderedDict()
        self._inflight: dict[CommandKey, asyncio.Task[CommandResponse]] = {}

    async def run(self, client_id: str, command_id: str, command: str, payload: CommandRequest) -> CommandResponse:
        key = (client_id, command_id)
        if cached := self._receipts.get(key):
            return cached
        task = self._inflight.get(key)
        if task is None:
            task = asyncio.create_task(self._execute(key, command, payload))
            self._inflight[key] = task
        # Disconnecting one caller must not cancel a command already sent to hardware.
        return await asyncio.shield(task)

    async def drain(self) -> None:
        """Wait for commands already dispatched to hardware before the runtime tears down."""
        if self._inflight:
            await asyncio.gather(*self._inflight.values(), return_exceptions=True)

    async def _execute(self, key: CommandKey, command: str, payload: CommandRequest) -> CommandResponse:
        try:
            response = await self._dispatch(key[1], command, payload)
        except ConfirmRequiredError as exc:
            # Not cached: the client resubmits the same command_id together with the confirm token.
            body = ConfirmRequiredResponse(confirm=exc.prompt)
            return JSONResponse(status_code=409, content=body.model_dump())
        finally:
            self._inflight.pop(key, None)
        self._receipts[key] = response
        while len(self._receipts) > MAX_CACHED_RECEIPTS:
            self._receipts.popitem(last=False)
        return response

    async def _dispatch(self, command_id: str, command: str, payload: CommandRequest) -> CommandResponse:
        try:
            data = await self._workflow.execute_command(
                command, payload.args, confirm_token=payload.confirm_token, who=payload.who,
            )
        except WorkflowError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.detail.model_dump())

        status, error = classify_outcome(command, data)
        snap = self._hub.publish_state_change("capture")
        receipt = CommandReceipt(
            command_id=command_id, command=command, status=status, rev=snap.rev, data=data, error=error,
        )
        self._hub.publish_event("command_receipt", receipt.model_dump())
        return receipt
