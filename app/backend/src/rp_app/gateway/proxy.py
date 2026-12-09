"""B1 HTTP & WebSocket reverse proxy for internal 127.0.0.1 Viser preview."""

from __future__ import annotations

import asyncio
from urllib.parse import urlparse

from fastapi import Request, Response, WebSocket, WebSocketDisconnect
import httpx
import websockets


HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
    }
)


def _upstream_base(preview_url: str | None) -> tuple[str, int] | None:
    if not preview_url:
        return None
    parsed = urlparse(preview_url)
    host = parsed.hostname or "127.0.0.1"
    if host not in ("127.0.0.1", "localhost", "::1"):
        return None
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return "127.0.0.1", port


async def proxy_http_preview(request: Request, preview_url: str | None, subpath: str) -> Response:
    target = _upstream_base(preview_url)
    if target is None:
        return Response("实时预览未启动", status_code=503, media_type="text/plain; charset=utf-8")
    host, port = target
    query = f"?{request.url.query}" if request.url.query else ""
    url = f"http://{host}:{port}/{subpath.lstrip('/')}{query}"
    req_headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP}
    body = await request.body()
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            upstream = await client.request(
                method=request.method,
                url=url,
                headers=req_headers,
                content=body if body else None,
                follow_redirects=False,
            )
    except httpx.HTTPError as exc:
        return Response(f"无法连接内部预览服务: {exc}", status_code=502, media_type="text/plain; charset=utf-8")
    # httpx decodes content encodings while reading `.content`; forwarding the
    # old encoding/length headers would make browsers decompress plain bytes.
    resp_headers = {
        k: v
        for k, v in upstream.headers.items()
        if k.lower() not in HOP_BY_HOP | {"content-encoding", "content-length"}
    }
    return Response(content=upstream.content, status_code=upstream.status_code, headers=resp_headers)


async def proxy_ws_preview(websocket: WebSocket, preview_url: str | None, subpath: str) -> None:
    target = _upstream_base(preview_url)
    if target is None:
        await websocket.close(code=1013)
        return
    host, port = target
    query = f"?{websocket.url.query}" if websocket.url.query else ""
    ws_url = f"ws://{host}:{port}/{subpath.lstrip('/')}{query}"
    subprotocols = [
        p.strip()
        for p in (websocket.headers.get("sec-websocket-protocol") or "").split(",")
        if p.strip()
    ]
    await websocket.accept(subprotocol=subprotocols[0] if subprotocols else None)
    try:
        async with websockets.connect(
            ws_url,
            subprotocols=subprotocols or None,
            max_size=None,
        ) as upstream:

            async def _client_to_upstream() -> None:
                while True:
                    msg = await websocket.receive()
                    if msg["type"] == "websocket.disconnect":
                        break
                    if msg.get("bytes") is not None:
                        await upstream.send(msg["bytes"])
                    elif msg.get("text") is not None:
                        await upstream.send(msg["text"])

            async def _upstream_to_client() -> None:
                async for payload in upstream:
                    if isinstance(payload, bytes):
                        await websocket.send_bytes(payload)
                    else:
                        await websocket.send_text(payload)

            t1 = asyncio.create_task(_client_to_upstream())
            t2 = asyncio.create_task(_upstream_to_client())
            done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            for task in done:
                task.exception()
    except (OSError, WebSocketDisconnect, websockets.WebSocketException):
        pass
    finally:
        try:
            await websocket.close()
        except Exception:
            pass
