"""Shared pytest fixtures for DAZ Studio integration tests.

All integration test files (except test_phase5_integration.py, which manages
its own fixtures) import from here via pytest's automatic conftest discovery.

Usage
-----
Tests in any new test file that accept `live_client`, `figure_label`, or
`second_figure_label` as arguments will receive these fixtures automatically.
Tests that need a temporary camera or light should use `temp_camera` /
`temp_light`, which create the object and clean it up after the test.

Skip behaviour
--------------
- Live tests are opt-in: unless DAZ_LIVE_TESTS=1 is set, every test marked
  `integration` (or using a live fixture) is skipped, even when DAZ Studio is
  running. They change the open scene. With it set, they connect to
  DAZ_HOST:DAZ_PORT (default localhost:18811).
- If DAZ Studio is not reachable, every test that uses `live_client` is
  skipped.
- If no figure is loaded in the scene, `figure_label` skips the test.
- If fewer than 2 figures are loaded, `second_figure_label` skips the test.
"""

from __future__ import annotations

import os

import pytest
import pytest_asyncio
from dazpy.aio import AsyncDazClient

from daz_mcp_server._client import DAZ_API_TOKEN, DAZ_HOST, DAZ_PORT, set_async_daz_client
from daz_mcp_server._registry import _register_scripts
from daz_mcp_server.tools.camera_light import daz_create_camera, daz_create_light
from daz_mcp_server.tools.scene import daz_scene_info
from daz_mcp_server.tools.transform import daz_delete_node

from _live import NOT_ENABLED_REASON, live_enabled, require_live

# Module-level cache: avoids re-registering scripts and re-querying the scene
# on every test in the same process run.
_cache: dict = {}

# Fixture names that talk to a real DAZ Studio instance (directly or
# transitively) — matched by name so this also catches test_phase5_integration.py's
# own local live_client, which intentionally duplicates the one below.
_LIVE_FIXTURE_NAMES = {
    "live_client", "figure_label", "second_figure_label",
    "temp_camera", "temp_spot_light", "first_material",
}


@pytest.fixture(autouse=True)
def _no_live_dialog_probe(request, monkeypatch):
    """Unit tests never reach a real Studio: on a timeout or busy error,
    handle_dazpy_error asks GET /dialog, so point that probe at a closed port
    (it then reports no dialog). Live tests keep the real probe."""
    if request.node.get_closest_marker("integration"):
        return
    from daz_mcp_server import _errors
    monkeypatch.setattr(_errors, "daz_client_options",
                        lambda: {"host": "127.0.0.1", "port": 9, "token": "t", "timeout": 1})


def pytest_collection_modifyitems(items):
    """Auto-mark every test using a live-DAZ fixture as `integration`.

    Several test files use `live_client` (or a fixture that depends on it)
    without an explicit `@pytest.mark.integration`, so `-m "not integration"`
    silently failed to exclude them whenever DAZ Studio happened to be
    reachable — the runtime skip inside the fixture only fires when it
    isn't. This makes the marker filter actually reliable regardless of
    whether the file remembered to set it.

    Live tests are opt-in (DAZ_LIVE_TESTS=1): without it, every
    `integration` test is skipped here, before any fixture can reach Studio.
    """
    enabled = live_enabled()
    skip_live = pytest.mark.skip(reason=NOT_ENABLED_REASON)
    for item in items:
        if _LIVE_FIXTURE_NAMES & set(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.integration)
        if not enabled and item.get_closest_marker("integration") is not None:
            item.add_marker(skip_live)


# ---------------------------------------------------------------------------
# Core connectivity fixture
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture()
async def live_client():
    """Real AsyncDazClient wired into the server module.

    Skips unless DAZ_LIVE_TESTS=1 and DAZ Studio is reachable.
    Registers all scripts once per process (cached).
    """
    require_live()

    # Mirrors _mcp.py's lifespan: pass the configured token so live tests do
    # not receive 401 responses from an authenticated DazScriptServer.
    async with AsyncDazClient(
        host=DAZ_HOST, port=DAZ_PORT, token=DAZ_API_TOKEN or None, timeout=30.0
    ) as client:
        set_async_daz_client(client)
        if not _cache.get("scripts_registered"):
            await _register_scripts(client)
            _cache["scripts_registered"] = True
        yield client

    set_async_daz_client(None)


# ---------------------------------------------------------------------------
# Scene-aware fixtures
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture()
async def figure_label(live_client):
    """Label of the first root-level figure in the scene, or skip.

    Override with env var DAZ_FIGURE_1=<label> to pin a specific character.
    """
    if "figure_label" not in _cache:
        override = os.environ.get("DAZ_FIGURE_1")
        if override:
            _cache["figure_label"] = override
        else:
            scene = await daz_scene_info()
            figures = scene.get("figures", [])
            if not figures:
                pytest.skip(
                    "No figure found in scene — load a Genesis figure to run character tests"
                )
            _cache["figure_label"] = figures[0]["label"]
    return _cache["figure_label"]


@pytest_asyncio.fixture()
async def second_figure_label(live_client):
    """Label of the second root-level figure in the scene, or skip if fewer than 2.

    Override with env var DAZ_FIGURE_2=<label> to pin a specific character.
    """
    if "second_figure_label" not in _cache:
        override = os.environ.get("DAZ_FIGURE_2")
        if override:
            _cache["second_figure_label"] = override
        else:
            scene = await daz_scene_info()
            figures = scene.get("figures", [])
            if len(figures) < 2:
                pytest.skip(
                    "Need at least 2 figures in scene for multi-character tests"
                )
            _cache["second_figure_label"] = figures[1]["label"]
    return _cache["second_figure_label"]


# ---------------------------------------------------------------------------
# Ephemeral object fixtures — create before test, delete after
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture()
async def temp_camera(live_client):
    """Create a test camera before the test, delete it after."""
    result = await daz_create_camera(
        label="TestCamera_Temp", x=0.0, y=150.0, z=300.0
    )
    label = result["label"]
    yield label
    try:
        await daz_delete_node(label)
    except Exception:
        pass  # already deleted by test or cleanup failed


@pytest_asyncio.fixture()
async def temp_spot_light(live_client):
    """Create a test spot light before the test, delete it after."""
    result = await daz_create_light(
        light_type="spot", label="TestLight_Temp",
        x=0.0, y=300.0, z=200.0, flux=5000.0,
    )
    label = result["label"]
    yield label
    try:
        await daz_delete_node(label)
    except Exception:
        pass
