"""Preview reverse proxy: upstream compression is decoded and headers stay consistent."""

from __future__ import annotations

import gzip

import httpx
import pytest
from starlette.requests import Request

from rp_app.gateway import proxy


async def test_preview_proxy_returns_decoded_content_with_matching_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = b"window.previewReady = true;"
    compressed = gzip.compress(payload)
    async_client = httpx.AsyncClient

    def send(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/assets/preview.js"
        return httpx.Response(200, content=compressed, headers={
            "content-encoding": "gzip",
            "content-length": str(len(compressed)),
            "content-type": "application/javascript",
        })

    monkeypatch.setattr(proxy.httpx, "AsyncClient", lambda **kwargs: async_client(transport=httpx.MockTransport(send), **kwargs))

    async def receive():
        return {"type": "http.request", "body": b""}

    request = Request({"type": "http", "method": "GET", "path": "/assets/preview.js", "headers": []}, receive)
    response = await proxy.proxy_http_preview(request, "http://127.0.0.1:8083", "assets/preview.js")
    assert response.body == payload
    assert "content-encoding" not in response.headers
    assert response.headers["content-length"] == str(len(payload))
    assert response.headers["content-type"] == "application/javascript"
