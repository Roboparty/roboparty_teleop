"""B1 data-module routes (backend/docs/data.md §2.2): recordings, QC, jobs, cleanup, export, replay proxy.

Reads are open to read-only windows; every write requires the operator lease (403 NOT_OPERATOR).
Errors use the flat `ErrorDetail` body, with `fields` for form validation.
"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse

from ..contracts.data import (
    ArchiveRequest,
    CleanupExecuteRequest,
    CleanupPlanRequest,
    CleanupPlanView,
    CleanupScopesRequest,
    CleanupScopeView,
    DataCommandResult,
    DataErrorDetail,
    JobCreateRequest,
    JobView,
    QcAckRequest,
    QcL3Request,
    QcSaveRequest,
    QcWorkspaceView,
    RecordingDetailView,
    RecordingListView,
    ReplayView,
    SupplementRequest,
)
from ..hub.state_hub import StateHub
from ..library.errors import DataError
from ..library.export import sheet_csv
from ..library.module import DataModule
from ..library import views
from .access import ClientId
from .proxy import proxy_http_preview

ERRORS: dict[int | str, dict[str, Any]] = {
    code: {"model": DataErrorDetail} for code in (400, 403, 404, 409, 503)
}


async def data_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DataError)
    return JSONResponse(status_code=exc.status, content=exc.body)


def _origin(request: Request) -> str:
    """The browser-facing origin (works behind the Vite dev proxy and on the LAN)."""
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or "127.0.0.1"
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
    return f"{scheme}://{host}"


def build_data_router(data: DataModule, hub: StateHub, require_operator: Any) -> APIRouter:
    router = APIRouter(prefix="/api/v1", responses=ERRORS)
    lib = data.library

    def is_operator(client_id: str) -> bool:
        return bool(client_id) and hub.operator_id == client_id

    # -- recordings -------------------------------------------------------------------

    @router.get("/recordings", response_model=RecordingListView)
    async def list_recordings(
        tab: str = Query("pending", pattern="^(pending|all|abnormal)$"),
        subfilter: str | None = Query(None, pattern="^(transfer|qc|deferred|cleanup)$"),
        location: str = Query("all", pattern="^(all|local|remote)$"),
        batch: str | None = None,
        q: str | None = None,
        refresh: int = 0,
    ) -> RecordingListView:
        params = {"tab": tab, "subfilter": subfilter, "location": location, "batch": batch, "q": q}
        return await lib.list_view(params, refresh=bool(refresh))

    @router.get("/recordings/{session_id}", response_model=RecordingDetailView)
    async def recording_detail(session_id: str) -> RecordingDetailView:
        return await lib.detail_view(session_id)

    @router.post("/recordings/{session_id}/acceptance", response_model=DataCommandResult)
    async def supplement(session_id: str, body: SupplementRequest, _op: str = require_operator) -> DataCommandResult:
        return await lib.supplement(session_id, outcome=body.outcome, wearer=body.wearer, note=body.note)

    @router.post("/recordings/{session_id}/archive", response_model=DataCommandResult)
    async def archive(session_id: str, body: ArchiveRequest, _op: str = require_operator) -> DataCommandResult:
        return await lib.archive(session_id, confirmed=body.confirmed, operator=body.operator, location=body.location)

    @router.post("/recordings/{session_id}/redo", response_model=DataCommandResult)
    async def redo(session_id: str, _op: str = require_operator) -> DataCommandResult:
        result = await data.qc.redo(session_id)
        hub.publish_state_change("capture")
        return result

    # -- QC workspace -------------------------------------------------------------------

    @router.get("/recordings/{session_id}/qc", response_model=QcWorkspaceView)
    async def qc_workspace(request: Request, session_id: str, client_id: ClientId) -> QcWorkspaceView:
        return await data.qc.workspace(session_id, read_only=not is_operator(client_id), origin=_origin(request))

    @router.post("/recordings/{session_id}/qc/warnings/{key}", response_model=DataCommandResult)
    async def qc_ack(session_id: str, key: str, body: QcAckRequest, _op: str = require_operator) -> DataCommandResult:
        return await data.qc.ack(session_id, key, body.acked)

    @router.post("/recordings/{session_id}/qc/checks", response_model=DataCommandResult)
    async def qc_l3(session_id: str, body: QcL3Request, _op: str = require_operator) -> DataCommandResult:
        return await data.qc.l3(session_id, body.key, body.checked, body.all)

    @router.put("/recordings/{session_id}/qc", response_model=DataCommandResult)
    async def qc_save(session_id: str, body: QcSaveRequest, _op: str = require_operator) -> DataCommandResult:
        return await data.qc.save(session_id, conclusion=body.conclusion, reason=body.reason, ranges=body.ranges, operator=body.operator)

    @router.post("/recordings/{session_id}/replay/open", response_model=ReplayView)
    async def replay_open(session_id: str, request: Request, client_id: ClientId) -> ReplayView:
        return await data.qc.open_replay(session_id, is_operator=is_operator(client_id), origin=_origin(request))

    @router.post("/recordings/{session_id}/replay/heartbeat", response_model=DataCommandResult)
    async def replay_heartbeat(session_id: str) -> DataCommandResult:
        return DataCommandResult(ok=data.viewers.heartbeat(session_id))

    @router.delete("/recordings/{session_id}/replay", response_model=DataCommandResult)
    async def replay_close(session_id: str) -> DataCommandResult:
        await data.qc.close_replay(session_id)
        return DataCommandResult()

    # -- jobs -------------------------------------------------------------------------------

    @router.post("/jobs", response_model=DataCommandResult)
    async def create_job(body: JobCreateRequest, _op: str = require_operator) -> DataCommandResult:
        return await data.submit(body.kind, body.targets, body.options)

    @router.get("/jobs", response_model=list[JobView])
    async def list_jobs() -> list[JobView]:
        return [data.jobs.view(j) for j in reversed(data.jobs.jobs)]

    @router.get("/jobs/{job_id}", response_model=JobView)
    async def get_job(job_id: str) -> JobView:
        job = data.jobs.get(job_id)
        if job is None:
            raise DataError(404, "NOT_FOUND", job_id, "任务不存在", "刷新列表")
        return data.jobs.view(job)

    @router.post("/jobs/{job_id}/cancel", response_model=DataCommandResult)
    async def cancel_job(job_id: str, _op: str = require_operator) -> DataCommandResult:
        data.jobs.cancel_job(job_id)
        return DataCommandResult()

    @router.post("/jobs/{job_id}/resume", response_model=DataCommandResult)
    async def resume_job(job_id: str, _op: str = require_operator) -> DataCommandResult:
        job = data.jobs.resume(job_id)
        return DataCommandResult(job_id=job.id)

    @router.post("/recordings/{session_id}/job/cancel", response_model=DataCommandResult)
    async def cancel_recording_job(session_id: str, _op: str = require_operator) -> DataCommandResult:
        return await data.cancel_session(session_id)

    @router.post("/notices/{notice_id}/retry", response_model=DataCommandResult)
    async def retry_notice(notice_id: str, _op: str = require_operator) -> DataCommandResult:
        return await data.retry_notice(notice_id)

    @router.delete("/notices/{notice_id}", response_model=DataCommandResult)
    async def dismiss_notice(notice_id: str) -> DataCommandResult:
        data.jobs.dismiss_notice(notice_id)
        return DataCommandResult()

    # -- cleanup ----------------------------------------------------------------------------

    @router.post("/cleanup/scopes", response_model=list[CleanupScopeView])
    async def cleanup_scopes(body: CleanupScopesRequest) -> list[CleanupScopeView]:
        return await data.cleanup.scopes(body.targets, body.derived)

    @router.post("/cleanup/plans", response_model=CleanupPlanView)
    async def cleanup_plan(body: CleanupPlanRequest, _op: str = require_operator) -> CleanupPlanView:
        return await data.cleanup.create_plan(body.scope, body.targets)

    @router.get("/cleanup/plans/{plan_id}", response_model=CleanupPlanView)
    async def get_plan(plan_id: str) -> CleanupPlanView:
        return data.cleanup.get_plan(plan_id)

    @router.post("/cleanup/plans/{plan_id}/execute", response_model=DataCommandResult)
    async def cleanup_execute(plan_id: str, body: CleanupExecuteRequest, _op: str = require_operator) -> DataCommandResult:
        return await data.cleanup.execute(plan_id, body.ack_risks, body.confirm_text)

    # -- export -----------------------------------------------------------------------------

    @router.get("/exports/sheet.csv", response_class=Response)
    async def export_sheet(
        tab: str = Query("all", pattern="^(pending|all|abnormal)$"),
        subfilter: str | None = Query(None, pattern="^(transfer|qc|deferred|cleanup)$"),
        location: str = Query("all", pattern="^(all|local|remote)$"),
        batch: str | None = None,
        q: str | None = None,
    ) -> Response:
        params = {"tab": tab, "subfilter": subfilter, "location": location, "batch": batch, "q": q}
        c = await lib.collect()
        ids = [x.id for x, r in c.rows() if views.matches(x, r, params)]
        body = sheet_csv(c, ids)
        name = f"recordings_{batch or tab}.csv"
        return Response(
            content=body.encode("utf-8"), media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename=\"recordings.csv\"; filename*=UTF-8''{quote(name)}"},
        )

    return router


def build_replay_router(data: DataModule) -> APIRouter:
    """Same-origin Rerun viewer assets and the validated `.rrd` stream (data.md §6.3)."""
    router = APIRouter(include_in_schema=False)

    @router.get("/replay/{viewer_id}/recording.rrd")
    async def replay_rrd(viewer_id: str) -> Response:
        viewer = data.viewers.by_id(viewer_id)
        if viewer is None:
            return Response("回放已关闭", status_code=404, media_type="text/plain; charset=utf-8")
        root = data.config.local_recordings_dir
        check = await asyncio.to_thread(data.library.verifier.verify, root, viewer.session_id, data.library.options)
        if not check.valid:
            return Response(f"回放缓存已失效: {check.reason}", status_code=409, media_type="text/plain; charset=utf-8")
        data.viewers.heartbeat(viewer.session_id)
        # FileResponse serves Range requests.
        return FileResponse(root / "replay" / viewer.session_id / "replay.rrd", media_type="application/octet-stream")

    @router.api_route("/replay/{viewer_id}/viewer", methods=["GET", "HEAD"])
    @router.api_route("/replay/{viewer_id}/viewer/{subpath:path}", methods=["GET", "HEAD"])
    async def replay_viewer(request: Request, viewer_id: str, subpath: str = "") -> Response:
        viewer = data.viewers.by_id(viewer_id)
        if viewer is None or viewer.port is None or viewer.exited:
            return Response("回放查看器未运行", status_code=404, media_type="text/plain; charset=utf-8")
        data.viewers.heartbeat(viewer.session_id)
        response = await proxy_http_preview(request, f"http://127.0.0.1:{viewer.port}", subpath)
        if response.status_code == 200 and "text/html" in response.headers.get("content-type", ""):
            script = """<script>
(() => {
  const originalFetch = window.fetch.bind(window);
  const rrdPath = location.pathname.split('/viewer')[0] + '/recording.rrd';
  window.fetch = (input, init) => {
    const url = new URL(input instanceof Request ? input.url : input, location.href);
    if (url.origin === location.origin && url.pathname === rrdPath) {
      return originalFetch(input, {...init, credentials: 'same-origin'});
    }
    return originalFetch(input, init);
  };
})();
</script>"""
            body = response.body.replace(b"<head>", b"<head>" + script.encode(), 1)
            headers = {k: v for k, v in response.headers.items() if k.lower() not in {"content-length", "etag"}}
            return Response(body, status_code=200, headers=headers)
        return response

    return router

