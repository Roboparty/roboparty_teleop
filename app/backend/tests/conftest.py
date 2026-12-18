"""Shared fixtures: mock-mode config, runtime lifecycle, HTTP client and operator API."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from rp_app.config import AppConfig, load_config
from rp_app.gateway import AppRuntime, create_app
from rp_app.store.database import AppStore
from support.api import Api


@pytest.fixture
def mock_cfg(tmp_path: Path) -> AppConfig:
    return replace(load_config(mock_mode=True, data_dir=tmp_path / "data"), task_source="mock")


@pytest.fixture
async def runtime(mock_cfg: AppConfig) -> AsyncIterator[AppRuntime]:
    """A fast mock runtime, not yet started (tests may swap adapters first); always stopped afterwards."""
    rt = AppRuntime(mock_cfg, fast_mock=True)
    try:
        yield rt
    finally:
        await rt.stop()


@pytest.fixture
async def started_runtime(runtime: AppRuntime) -> AppRuntime:
    await runtime.start()
    return runtime


@pytest.fixture
def anon_client(mock_cfg: AppConfig) -> Iterator[TestClient]:
    """A browser that has not logged in."""
    with TestClient(create_app(mock_cfg, fast_mock=True)) as test_client:
        yield test_client


@pytest.fixture
def client(anon_client: TestClient) -> TestClient:
    """A browser logged in as ``admin`` (holding the account seat); its cookie rides on every request."""
    assert Api(anon_client).login().status_code == 200
    return anon_client


@pytest.fixture
def api(client: TestClient) -> Api:
    """Operator API for ``cli-a`` with the operator lease already claimed."""
    operator = Api(client)
    assert operator.claim().status_code == 200
    return operator


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    app_store = AppStore(tmp_path / "app.db", seed_demo_tasks=False)
    try:
        yield app_store
    finally:
        app_store.close()
