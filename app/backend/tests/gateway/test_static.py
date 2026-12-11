"""Pose illustration assets, unknown API paths, and SPA hosting."""

from __future__ import annotations

from fastapi.testclient import TestClient

from rp_app.config import AppConfig


def test_pose_assets_and_spa_static_hosting(client: TestClient, mock_cfg: AppConfig) -> None:
    pose = client.get("/api/v1/pose-assets/v_pose.webp")
    assert pose.status_code == 200
    assert pose.headers["content-type"] == "image/webp"

    assert client.get("/api/v1/pose-assets/../evil.webp").status_code == 404
    assert client.get("/api/v1/unknown-endpoint").status_code == 404

    if mock_cfg.web_dist_dir.is_dir():
        spa = client.get("/capture")
        assert spa.status_code == 200
        assert "no-cache" in spa.headers.get("cache-control", "")
        assert '<div id="root"></div>' in spa.text
