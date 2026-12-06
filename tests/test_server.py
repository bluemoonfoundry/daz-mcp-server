"""Tests for daz-mcp-server server tools."""

from unittest.mock import MagicMock

import pytest
import pytest_asyncio
import respx
import httpx
import dazpy.exceptions as daz_exc
from dazpy.aio import AsyncDazClient
from fastmcp.exceptions import ToolError

from daz_mcp_server._client import set_async_daz_client, set_scene
from daz_mcp_server.tools.render import (
    daz_render,
    daz_preview,
    daz_render_with_camera,
    daz_render_async,
    daz_render_with_camera_async,
    daz_batch_render_cameras_async,
    daz_render_batch,
    daz_render_animation_async,
    daz_get_request_status,
    daz_get_request_result,
    daz_cancel_request,
    daz_list_requests,
    daz_set_render_quality,
    daz_wait_for_request,
    StillRunningError,
)
from daz_mcp_server.tools.scene import daz_load_file, daz_save_scene_copy
from daz_mcp_server.tools.utility import (
    daz_find_actions,
    daz_status,
    daz_execute,
    daz_execute_file,
    daz_execute_file_async,
    daz_wait_for_scene_event,
)


BASE_URL = "http://localhost:18811"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture(autouse=True)
async def daz_client():
    """Provide the protocol client (respx patches its internal transport)."""
    async with AsyncDazClient(host="localhost", port=18811, token="") as client:
        set_async_daz_client(client)
        yield client
    set_async_daz_client(None)


@pytest.fixture(autouse=True)
def mock_scene():
    """Replace the dazpy DazScene singleton with a MagicMock.

    Tools that go through get_scene()/run_dazpy() (e.g. daz_load_file with
    merge=True, daz_save_scene_copy) use a separate connection from the httpx
    client that respx mocks. Without this, those calls silently fall through
    to a real DazClient and can reach a live, shared DAZ Studio instance —
    do not remove this without giving every dazpy-routed tool an explicit
    mock in its own test.
    """
    scene = MagicMock()
    set_scene(scene)
    yield scene
    set_scene(None)


class FakeRenderSettings:
    """Stand-in for dazpy.DazRenderSettings so render tools never reach a live Studio."""

    instances: list["FakeRenderSettings"] = []

    def __init__(self, client=None):
        self.output_path = "C:/renders/stored.png"
        self.presets: list[str] = []
        self.max_samples, self.max_time_secs, self.quality = 5000, 7200, 1.0
        FakeRenderSettings.instances.append(self)

    def set_quality_preset(self, preset):
        self.presets.append(preset)
        self.max_samples = {"draft": 100, "preview": 500, "good": 1500, "final": 5000}[preset]


@pytest.fixture(autouse=True)
def fake_render_settings(monkeypatch):
    """Like mock_scene: DazRenderSettings(get_daz_client()) would otherwise talk to
    a real, possibly shared, DAZ Studio instance."""
    from daz_mcp_server.tools import render as render_tools
    FakeRenderSettings.instances = []
    monkeypatch.setattr(render_tools, "DazRenderSettings", FakeRenderSettings)
    monkeypatch.setattr(render_tools, "get_daz_client", lambda: None)
    return FakeRenderSettings


@pytest.fixture
def mock_daz():
    """Activate respx mock router for the DazScriptServer base URL."""
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as router:
        yield router


def _ok(result):
    """Return a 200 success response carrying `result` as the DAZ payload."""
    return httpx.Response(
        200,
        json={"success": True, "result": result, "output": [], "error": None},
    )


def _fail(error, output=None):
    """Return a 200 failure response."""
    return httpx.Response(
        200,
        json={"success": False, "result": None, "output": output or [], "error": error},
    )


# ---------------------------------------------------------------------------
# daz_status
# ---------------------------------------------------------------------------

async def test_daz_status_ok(mock_daz):
    # A server as new as the installed dazpy (an older one triggers its
    # ServerVersionWarning; dazpy's own tests cover that warning).
    import dazpy
    mock_daz.get("/status").mock(  # dazpy's version check
        return_value=httpx.Response(200, json={"running": True, "version": dazpy.__version__})
    )
    mock_daz.get("/health").mock(return_value=httpx.Response(200, json={
        "running": True, "version": dazpy.__version__, "main_thread_state": "ready"}))
    mock_daz.get("/capabilities").mock(  # an older plugin without the route
        return_value=httpx.Response(404, json={"success": False, "error": "Not found"}))
    result = await daz_status()
    assert result["running"] is True
    assert result["version"] == dazpy.__version__
    assert result["capabilities"] is None
    assert result["main_thread_state"] == "ready"


async def test_daz_status_connect_error(mock_daz):
    mock_daz.get("/status").mock(side_effect=httpx.ConnectError("refused"))
    mock_daz.get("/health").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(ToolError, match="DAZ Studio is running"):
        await daz_status()


async def test_daz_status_unauthorized(mock_daz):
    mock_daz.get("/status").mock(return_value=httpx.Response(401))
    mock_daz.get("/health").mock(return_value=httpx.Response(401))
    with pytest.raises(ToolError, match="Authentication failed"):
        await daz_status()


# ---------------------------------------------------------------------------
# daz_execute
# ---------------------------------------------------------------------------

async def test_daz_execute_success(mock_daz):
    mock_daz.post("/execute").mock(return_value=_ok(42))
    result = await daz_execute(script="return 42;")
    assert result["success"] is True
    assert result["result"] == 42


async def test_daz_execute_with_args(mock_daz):
    mock_daz.post("/execute").mock(return_value=_ok("ok"))
    result = await daz_execute(script="return args.x;", args={"x": 99})
    assert result["success"] is True


async def test_daz_execute_defines_args_on_the_first_line(mock_daz):
    # The plugin exposes arguments only through getArguments()[0]; daz_execute
    # documents an `args` variable, so it defines one without adding a line
    # (error line numbers stay the same).
    import json as _json
    route = mock_daz.post("/execute").mock(return_value=_ok(99))
    await daz_execute(script="(function(){ return args.x; })()", args={"x": 99})
    body = _json.loads(route.calls.last.request.content)
    assert body["script"] == "var args = getArguments()[0]; (function(){ return args.x; })()"
    assert body["args"] == {"x": 99}


async def test_daz_execute_script_failure(mock_daz):
    mock_daz.post("/execute").mock(
        return_value=_fail("ReferenceError: foo is not defined", ["line1"])
    )
    with pytest.raises(ToolError, match="ReferenceError"):
        await daz_execute(script="foo();")


async def test_daz_execute_output_appended_to_error(mock_daz):
    mock_daz.post("/execute").mock(return_value=_fail("SomeError", ["debug line"]))
    with pytest.raises(ToolError, match="debug line"):
        await daz_execute(script="bad();")


async def test_daz_execute_timeout(mock_daz):
    mock_daz.post("/execute").mock(side_effect=httpx.ReadTimeout("timed out"))
    with pytest.raises(ToolError, match="DAZ_TIMEOUT"):
        await daz_execute(script="while(true){}")


async def test_daz_execute_unauthorized(mock_daz):
    mock_daz.post("/execute").mock(return_value=httpx.Response(401))
    with pytest.raises(ToolError, match="Authentication failed"):
        await daz_execute(script="return 1;")


# ---------------------------------------------------------------------------
# daz_execute_file
# ---------------------------------------------------------------------------

async def test_daz_execute_file_success(mock_daz):
    mock_daz.post("/execute").mock(return_value=_ok("done"))
    result = await daz_execute_file(script_file="C:/scripts/test.dsa")
    assert result["result"] == "done"


async def test_daz_execute_file_failure(mock_daz):
    mock_daz.post("/execute").mock(return_value=_fail("File not found"))
    with pytest.raises(ToolError, match="File not found"):
        await daz_execute_file(script_file="C:/scripts/missing.dsa")


async def test_daz_execute_file_async_returns_job_and_preserves_payload(mock_daz):
    route = mock_daz.post("/execute/async").mock(
        return_value=httpx.Response(
            200,
            json={
                "request_id": "execute-file-123",
                "status": "queued",
                "submitted_at": "2026-08-18T12:00:00Z",
            },
        )
    )

    result = await daz_execute_file_async(
        script_file="C:/scripts/pose-probe.dsa",
        args={"mode": "probe"},
        report_file="C:/runs/probe/job.jsonl",
    )

    assert result["request_id"] == "execute-file-123"
    assert result["status"] == "queued"
    assert route.calls.last.request.content == (
        b'{"scriptFile":"C:/scripts/pose-probe.dsa","args":{"mode":"probe"},'
        b'"reportFile":"C:/runs/probe/job.jsonl"}'
    )


async def test_daz_execute_file_async_http_failure(mock_daz):
    mock_daz.post("/execute/async").mock(
        return_value=httpx.Response(400, json={"error": "File not found"})
    )
    with pytest.raises(ToolError, match="File not found"):
        await daz_execute_file_async(script_file="C:/scripts/missing.dsa")


async def test_execute_by_id_retries_on_404(mock_daz):
    """On 404, scripts are re-registered with DazScriptServer and the call retried."""
    call_count = 0

    def actions_side_effect(request):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(
                404,
                json={"success": False, "error": "Script not found: 'vangard-find-actions'"},
            )
        return _ok({"query": "x", "count": 0, "matches": []})

    mock_daz.post("/scripts/vangard-find-actions/execute").mock(side_effect=actions_side_effect)
    mock_daz.post("/scripts/register").mock(
        return_value=httpx.Response(200, json={"success": True, "id": "x", "updated": False})
    )

    result = await daz_find_actions("x")
    assert result["count"] == 0
    assert call_count == 2


async def test_execute_by_id_async_retries_on_404(mock_daz):
    """The async-submit path shares the re-register-on-404 retry (a4m.19)."""
    from daz_mcp_server._mcp import _execute_by_id_async
    calls = []

    def submit(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(404, json={"success": False, "error": "Script not found"})
        return httpx.Response(200, json={"success": True, "request_id": "job-7",
                                         "status": "queued"})

    mock_daz.post("/scripts/vangard-x/async").mock(side_effect=submit)
    register = mock_daz.post("/scripts/register").mock(
        return_value=httpx.Response(200, json={"success": True, "id": "x", "updated": False})
    )
    assert await _execute_by_id_async("vangard-x") == {"request_id": "job-7",
                                                      "status": "queued"}
    assert len(calls) == 2 and register.called


async def test_execute_by_id_non_404_is_not_retried(mock_daz):
    """Only a 404 triggers re-registration; other server errors map to ToolError."""
    from daz_mcp_server._mcp import _execute_by_id
    route = mock_daz.post("/scripts/vangard-x/execute").mock(
        return_value=httpx.Response(400, json={"success": False, "error_code": "BAD_REQUEST",
                                               "error": "nope", "retryable": False})
    )
    register = mock_daz.post("/scripts/register")
    with pytest.raises(ToolError, match="nope"):
        await _execute_by_id("vangard-x")
    assert route.call_count == 1 and not register.called


# ---------------------------------------------------------------------------
# daz_render — POST /render, then wait on the request
# ---------------------------------------------------------------------------

def _mock_render_done(mock_daz, request_id="rnd-1"):
    route = mock_daz.post("/render").mock(return_value=_async_submitted(request_id))
    mock_daz.get(f"/requests/{request_id}/status").mock(
        return_value=_status_response(request_id, "completed", progress=1.0))
    mock_daz.get(f"/requests/{request_id}/result").mock(
        return_value=_result_response(request_id, result={"success": True}))
    return route


async def test_daz_render_with_output_path(mock_daz):
    route = _mock_render_done(mock_daz)
    result = await daz_render(output_path="C:/renders/out.png")
    assert result["success"] is True and result["outputPath"] == "C:/renders/out.png"
    assert result["request_id"] == "rnd-1"
    assert b"C:/renders/out.png" in route.calls.last.request.content


async def test_daz_render_default_uses_stored_output_path(mock_daz):
    _mock_render_done(mock_daz)
    result = await daz_render()
    assert result["outputPath"] == "C:/renders/stored.png"


async def test_daz_render_without_any_output_path_refuses(mock_daz, monkeypatch):
    monkeypatch.setattr(FakeRenderSettings, "__init__",
                        lambda self, client=None: setattr(self, "output_path", ""))
    with pytest.raises(ToolError, match="output path is not set"):
        await daz_render()


# ---------------------------------------------------------------------------
# daz_load_file
# ---------------------------------------------------------------------------

async def test_daz_load_file_merge(mock_scene):
    """merge=True (default) routes through get_scene().load(), not the script registry."""
    result = await daz_load_file("C:/scenes/char.duf")
    mock_scene.load.assert_called_once_with("C:/scenes/char.duf")
    assert result["success"] is True
    assert result["file"] == "C:/scenes/char.duf"


async def test_daz_load_file_not_found(mock_scene):
    """merge=True: get_scene().load() raising a dazpy ScriptRuntimeError becomes a ToolError."""
    mock_scene.load.side_effect = daz_exc.ScriptRuntimeError("File not found: C:/missing.duf")
    with pytest.raises(ToolError, match="File not found"):
        await daz_load_file("C:/missing.duf")


async def test_daz_load_file_bvh_refuses_blocking_importer(mock_scene):
    with pytest.raises(ToolError, match="BVH cannot be loaded via daz_load_file"):
        await daz_load_file("C:/anims/walk.bvh")
    mock_scene.load.assert_not_called()


async def test_daz_load_file_obj_uses_silent_importer(mock_daz, mock_scene):
    mock_daz.post("/scripts/vangard-import-obj/execute").mock(
        return_value=_ok({"success": True, "file": "C:/assets/hat.obj", "scale": 1.0})
    )
    result = await daz_load_file("C:/assets/hat.obj")
    assert result["success"] is True
    mock_scene.load.assert_not_called()


# ---------------------------------------------------------------------------
# Phase 1.5: Async operations — helpers
# ---------------------------------------------------------------------------

def _async_submitted(request_id: str) -> httpx.Response:
    """Return a 202 Accepted response for an async submission."""
    return httpx.Response(
        202,
        json={
            "request_id": request_id,
            "status": "queued",
            "submitted_at": "2026-04-08T12:00:00.000",
        },
    )


def _status_response(request_id: str, status: str, progress: float = 0.0) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "request_id": request_id,
            "status": status,
            "progress": progress,
            "submitted_at": "2026-04-08T12:00:00.000",
            "started_at": "2026-04-08T12:00:01.000" if status != "queued" else None,
            "completed_at": (
                "2026-04-08T12:00:10.000" if status in ("completed", "failed", "cancelled")
                else None
            ),
        },
    )


def _result_response(
    request_id: str, status: str = "completed", result=None, error: str = ""
) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "request_id": request_id,
            "status": status,
            "result": result,
            "output": [],
            "error": error,
            "submitted_at": "2026-04-08T12:00:00.000",
            "completed_at": "2026-04-08T12:00:10.000",
            "duration_ms": 10000,
        },
    )


# ---------------------------------------------------------------------------
# daz_render_async — now uses POST /render directly
# ---------------------------------------------------------------------------

async def test_daz_render_async_ok(mock_daz):
    mock_daz.post("/render").mock(return_value=_async_submitted("rnd-abc123"))
    result = await daz_render_async("C:/renders/out.png")
    assert result["request_id"] == "rnd-abc123"
    assert result["status"] == "queued"


async def test_daz_render_async_with_all_params(mock_daz):
    captured = {}

    def capture(request):
        captured.update(request.content and __import__("json").loads(request.content))
        return _async_submitted("rnd-params")

    mock_daz.post("/render").mock(side_effect=capture)
    result = await daz_render_async(
        "C:/out.png", width=1920, height=1080, camera="Camera 1",
        engine="iray", iray_samples=500,
    )
    assert result["request_id"] == "rnd-params"
    assert captured["output_path"] == "C:/out.png"
    assert captured["width"] == 1920
    assert captured["height"] == 1080
    assert captured["camera"] == "Camera 1"
    assert captured["engine"] == "iray"
    assert captured["iray_samples"] == 500


async def test_daz_render_async_connect_error(mock_daz):
    mock_daz.post("/render").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(ToolError, match="DAZ Studio is running"):
        await daz_render_async("C:/out.png")


async def test_async_submissions_send_the_idempotency_key(mock_daz):
    seen = []

    def capture(request):
        seen.append((request.url.path, request.headers.get("Idempotency-Key")))
        return _async_submitted("rnd-1")

    mock_daz.post("/render").mock(side_effect=capture)
    mock_daz.post("/render/batch").mock(side_effect=lambda r: (
        capture(r), httpx.Response(200, json={"request_ids": ["rnd-1"], "total": 1}))[1])
    mock_daz.post("/execute/async").mock(side_effect=capture)
    await daz_render_async("C:/out.png", idempotency_key="retry-1")
    await daz_render_batch([{"output_path": "C:/a.png"}], idempotency_key="retry-2")
    await daz_execute_file_async("C:/s.dsa", idempotency_key="retry-3")
    assert seen == [("/render", "retry-1"), ("/render/batch", "retry-2"),
                    ("/execute/async", "retry-3")]


async def test_async_submission_without_key_sends_no_header(mock_daz):
    seen = []
    mock_daz.post("/render").mock(side_effect=lambda r: (
        seen.append(r.headers.get("Idempotency-Key")), _async_submitted("rnd-2"))[1])
    await daz_render_async("C:/out.png")
    assert seen == [None]


@pytest.mark.parametrize("key", ["", "has space", "x" * 256, "café"])
async def test_invalid_idempotency_key_is_rejected_before_submitting(mock_daz, key):
    route = mock_daz.post("/render").mock(return_value=_async_submitted("rnd-3"))
    with pytest.raises(ToolError, match="idempotency_key"):
        await daz_render_async("C:/out.png", idempotency_key=key)
    assert not route.called


@pytest.mark.parametrize("status, code, expected", [
    (409, "IDEMPOTENCY_KEY_IN_FLIGHT", "still being processed"),
    (422, "IDEMPOTENCY_KEY_REUSED", "already used with different arguments"),
])
async def test_idempotency_conflicts_become_clear_tool_errors(mock_daz, status, code, expected):
    mock_daz.post("/render").mock(return_value=httpx.Response(
        status, json={"success": False, "error_code": code, "error": "x", "retryable": False}))
    with pytest.raises(ToolError, match=expected):
        await daz_render_async("C:/out.png", idempotency_key="k1")


# ---------------------------------------------------------------------------
# daz_render_with_camera_async — now uses POST /render with camera param
# ---------------------------------------------------------------------------

async def test_daz_render_with_camera_async_ok(mock_daz):
    captured = {}

    def capture(request):
        captured.update(__import__("json").loads(request.content))
        return _async_submitted("rnd-cam-abc")

    mock_daz.post("/render").mock(side_effect=capture)
    result = await daz_render_with_camera_async("Camera 1", "C:/out.png")
    assert result["request_id"] == "rnd-cam-abc"
    assert captured["camera"] == "Camera 1"
    assert captured["output_path"] == "C:/out.png"


# ---------------------------------------------------------------------------
# daz_batch_render_cameras_async — now uses POST /render/batch
# ---------------------------------------------------------------------------

async def test_daz_batch_render_cameras_async_ok(mock_daz):
    cameras = ["Cam_0", "Cam_90", "Cam_180"]
    mock_daz.post("/render/batch").mock(
        return_value=httpx.Response(
            202,
            json={"request_ids": ["rnd-0", "rnd-1", "rnd-2"], "total": 3},
        )
    )
    result = await daz_batch_render_cameras_async(cameras, "/renders/turntable", "angle")
    assert result["total"] == 3
    assert len(result["request_ids"]) == 3
    assert result["cameras"] == cameras


async def test_daz_batch_render_cameras_async_passes_engine(mock_daz):
    captured = {}

    def capture(request):
        captured.update(__import__("json").loads(request.content))
        return httpx.Response(202, json={"request_ids": ["rnd-0"], "total": 1})

    mock_daz.post("/render/batch").mock(side_effect=capture)
    await daz_batch_render_cameras_async(["OnlyCam"], "/out", engine="3delight")
    assert captured.get("base", {}).get("engine") == "3delight"


async def test_daz_batch_render_cameras_async_single(mock_daz):
    mock_daz.post("/render/batch").mock(
        return_value=httpx.Response(202, json={"request_ids": ["rnd-single"], "total": 1})
    )
    result = await daz_batch_render_cameras_async(["OnlyCam"], "/out")
    assert result["total"] == 1
    assert result["request_ids"][0] == "rnd-single"


# ---------------------------------------------------------------------------
# daz_render_batch — new tool using POST /render/batch
# ---------------------------------------------------------------------------

async def test_daz_render_batch_ok(mock_daz):
    mock_daz.post("/render/batch").mock(
        return_value=httpx.Response(
            202,
            json={"request_ids": ["rnd-0", "rnd-1"], "total": 2},
        )
    )
    result = await daz_render_batch(
        variants=[
            {"output_path": "C:/out/neutral.png"},
            {"output_path": "C:/out/smile.png", "morphs": {"Smile": 1.0}},
        ]
    )
    assert result["total"] == 2
    assert result["request_ids"] == ["rnd-0", "rnd-1"]


async def test_daz_render_batch_with_base(mock_daz):
    captured = {}

    def capture(request):
        captured.update(__import__("json").loads(request.content))
        return httpx.Response(202, json={"request_ids": ["rnd-0"], "total": 1})

    mock_daz.post("/render/batch").mock(side_effect=capture)
    await daz_render_batch(
        base={"figure": "Genesis 9", "width": 1920, "height": 1080},
        variants=[{"output_path": "C:/out/v1.png"}],
    )
    assert captured["base"]["figure"] == "Genesis 9"
    assert captured["base"]["width"] == 1920
    assert len(captured["variants"]) == 1


# ---------------------------------------------------------------------------
# daz_render_animation_async
# ---------------------------------------------------------------------------

async def test_daz_render_animation_async_ok(mock_daz, mock_scene):
    mock_scene.anim_range.return_value = {"start": 0, "end": 3}
    mock_daz.post("/render/animation").mock(return_value=_async_submitted("anim-xyz"))
    result = await daz_render_animation_async("/renders/anim")
    assert result["frames"] == {"start": 0, "end": 3}
    assert result["request_id"] == "anim-xyz"


async def test_daz_render_animation_async_with_range(mock_daz):
    route = mock_daz.post("/render/animation").mock(return_value=_async_submitted("anim-range"))
    result = await daz_render_animation_async(
        "/renders/anim", start_frame=10, end_frame=50, camera="Camera 1"
    )
    body = route.calls.last.request.content
    assert b"Camera 1" in body and b"{frame}" in body
    assert result["request_id"] == "anim-range"


# ---------------------------------------------------------------------------
# daz_get_request_status
# ---------------------------------------------------------------------------

async def test_daz_get_request_status_queued(mock_daz):
    mock_daz.get("/requests/render-abc/status").mock(
        return_value=_status_response("render-abc", "queued")
    )
    result = await daz_get_request_status("render-abc")
    assert result["status"] == "queued"
    assert result["request_id"] == "render-abc"


async def test_daz_get_request_status_running(mock_daz):
    mock_daz.get("/requests/render-abc/status").mock(
        return_value=_status_response("render-abc", "running", progress=0.5)
    )
    result = await daz_get_request_status("render-abc")
    assert result["status"] == "running"
    assert result["progress"] == 0.5


async def test_daz_get_request_status_completed(mock_daz):
    mock_daz.get("/requests/render-abc/status").mock(
        return_value=_status_response("render-abc", "completed", progress=1.0)
    )
    result = await daz_get_request_status("render-abc")
    assert result["status"] == "completed"


async def test_daz_get_request_status_not_found(mock_daz):
    mock_daz.get("/requests/missing/status").mock(
        return_value=httpx.Response(404, json={"error": "Request not found: missing"})
    )
    with pytest.raises(ToolError, match="not found"):
        await daz_get_request_status("missing")


# ---------------------------------------------------------------------------
# daz_get_request_result
# ---------------------------------------------------------------------------

async def test_daz_get_request_result_completed(mock_daz):
    mock_daz.get("/requests/render-abc/result").mock(
        return_value=_result_response("render-abc", result={"success": True})
    )
    result = await daz_get_request_result("render-abc")
    assert result["status"] == "completed"
    assert result["result"]["success"] is True


async def test_daz_get_request_result_failed_raises(mock_daz):
    mock_daz.get("/requests/render-abc/result").mock(
        return_value=_result_response("render-abc", status="failed", error="Render crashed")
    )
    with pytest.raises(ToolError, match="Render crashed"):
        await daz_get_request_result("render-abc")


async def test_daz_get_request_result_cancelled_returns(mock_daz):
    """Cancelled is an intentional outcome, not an error — should return the status dict."""
    mock_daz.get("/requests/render-abc/result").mock(
        return_value=_result_response("render-abc", status="cancelled")
    )
    result = await daz_get_request_result("render-abc")
    assert result["status"] == "cancelled"


async def test_daz_get_request_result_no_wait(mock_daz):
    mock_daz.get("/requests/render-abc/result").mock(
        return_value=_result_response("render-abc", result=42)
    )
    result = await daz_get_request_result("render-abc", wait=False)
    assert result["result"] == 42


async def test_daz_get_request_result_returns_running_job_with_hint(mock_daz):
    """A bounded wait that runs out hands back the status instead of blocking."""
    mock_daz.get("/requests/script-1/result").mock(
        return_value=_result_response("script-1", status="running"))
    mock_daz.get("/requests/script-1/status").mock(
        return_value=_status_response("script-1", "running"))
    result = await daz_get_request_result("script-1", timeout_seconds=0)
    assert result["status"] == "running"
    assert result["done"] is False
    assert "Call again" in result["hint"]


async def test_daz_get_request_result_defaults_to_a_bounded_wait():
    import inspect
    from daz_mcp_server.tools import workflow
    from daz_mcp_server.tools.render import OBSERVE_WAIT_SECONDS
    assert OBSERVE_WAIT_SECONDS <= 30
    for fn in (daz_get_request_result, workflow.daz_observe_job):
        assert inspect.signature(fn).parameters["timeout_seconds"].default == OBSERVE_WAIT_SECONDS


async def test_daz_get_request_result_not_found(mock_daz):
    mock_daz.get("/requests/missing/result").mock(
        return_value=httpx.Response(404, json={"error": "Request not found"})
    )
    with pytest.raises(ToolError, match="Request not found"):
        await daz_get_request_result("missing")


# ---------------------------------------------------------------------------
# daz_cancel_request — routes rnd- to POST /render/:id/cancel, others to DELETE /requests/:id
# ---------------------------------------------------------------------------

async def test_daz_cancel_script_request(mock_daz):
    """Script request IDs (script-*) use DELETE /requests/:id."""
    mock_daz.delete("/requests/script-abc").mock(
        return_value=httpx.Response(
            200,
            json={
                "request_id": "script-abc",
                "status": "cancelled",
                "cancelled_at": "2026-04-08T12:00:05.000",
            },
        )
    )
    result = await daz_cancel_request("script-abc")
    assert result["status"] == "cancelled"


async def test_daz_cancel_render_request(mock_daz):
    """Render request IDs (rnd-*) use POST /render/:id/cancel."""
    mock_daz.post("/render/rnd-abc123/cancel").mock(
        return_value=httpx.Response(
            200,
            json={
                "request_id": "rnd-abc123",
                "status": "cancelled",
                "cancelled_at": "2026-04-08T12:00:05.000",
            },
        )
    )
    result = await daz_cancel_request("rnd-abc123")
    assert result["status"] == "cancelled"
    assert result["request_id"] == "rnd-abc123"


async def test_daz_cancel_request_already_done(mock_daz):
    mock_daz.delete("/requests/script-done").mock(
        return_value=httpx.Response(409, json={"error": "Cannot cancel completed request"})
    )
    with pytest.raises(ToolError, match="Cannot cancel completed request"):
        await daz_cancel_request("script-done")


async def test_daz_cancel_request_not_found(mock_daz):
    mock_daz.delete("/requests/script-missing").mock(
        return_value=httpx.Response(404, json={"error": "Request not found"})
    )
    with pytest.raises(ToolError, match="not found"):
        await daz_cancel_request("script-missing")


async def test_daz_cancel_render_not_found(mock_daz):
    mock_daz.post("/render/rnd-missing/cancel").mock(
        return_value=httpx.Response(404, json={"error": "Request not found"})
    )
    with pytest.raises(ToolError, match="not found"):
        await daz_cancel_request("rnd-missing")


# ---------------------------------------------------------------------------
# daz_list_requests
# ---------------------------------------------------------------------------

_LIST_RESPONSE = {
    "requests": [
        {
            "request_id": "render-aaa",
            "status": "completed",
            "progress": 1.0,
            "submitted_at": "2026-04-08T12:00:00.000",
        },
        {
            "request_id": "render-bbb",
            "status": "queued",
            "progress": 0.0,
            "submitted_at": "2026-04-08T12:01:00.000",
        },
    ],
    "total": 2,
    "queued": 1,
    "running": 0,
    "completed": 1,
    "failed": 0,
    "cancelled": 0,
}


async def test_daz_list_requests_all(mock_daz):
    mock_daz.get("/requests").mock(return_value=httpx.Response(200, json=_LIST_RESPONSE))
    result = await daz_list_requests()
    assert result["total"] == 2
    assert result["completed"] == 1
    assert result["queued"] == 1
    assert len(result["requests"]) == 2


async def test_daz_list_requests_filtered(mock_daz):
    filtered = {
        **_LIST_RESPONSE,
        "requests": [_LIST_RESPONSE["requests"][0]],
        "total": 1,
        "queued": 0,
    }
    mock_daz.get("/requests").mock(return_value=httpx.Response(200, json=filtered))
    result = await daz_list_requests(status_filter="completed")
    assert result["total"] == 1
    assert result["requests"][0]["status"] == "completed"


async def test_daz_list_requests_empty(mock_daz):
    mock_daz.get("/requests").mock(
        return_value=httpx.Response(
            200,
            json={"requests": [], "total": 0, "queued": 0, "running": 0,
                  "completed": 0, "failed": 0, "cancelled": 0},
        )
    )
    result = await daz_list_requests()
    assert result["total"] == 0
    assert result["requests"] == []


# ---------------------------------------------------------------------------
# daz_set_render_quality
# ---------------------------------------------------------------------------

async def test_daz_set_render_quality_applies_dazpy_preset(fake_render_settings):
    result = await daz_set_render_quality("draft")
    assert fake_render_settings.instances[0].presets == ["draft"]
    assert result["preset"] == "draft"
    assert result["propertiesSet"][0] == {"property": "Max Samples", "value": 100}


async def test_daz_set_render_quality_all_presets(fake_render_settings):
    for preset in ("draft", "preview", "good", "final"):
        result = await daz_set_render_quality(preset)
        assert result["preset"] == preset


async def test_daz_set_render_quality_invalid_preset():
    with pytest.raises(ToolError, match="Unknown render quality preset"):
        await daz_set_render_quality("ultra")


# ---------------------------------------------------------------------------
# daz_preview and camera checks
# ---------------------------------------------------------------------------

class _Cam:
    def __init__(self, label):
        self.label = label


def _scene_with_cameras(mock_scene, *labels, viewport="Perspective View"):
    mock_scene.camera_info.return_value = [_Cam(label) for label in labels]
    mock_scene.viewport_camera.return_value = _Cam(viewport)


async def test_camera_render_rejects_an_unknown_camera(mock_daz, mock_scene):
    _scene_with_cameras(mock_scene, "Cam A", "Cam B")
    route = mock_daz.post("/render").mock(return_value=_async_submitted("rnd-x"))
    with pytest.raises(ToolError, match="Camera not found.*'Nope'.*Cam A, Cam B"):
        await daz_render_with_camera("Nope", output_path="C:/out.png")
    assert not route.called


async def test_daz_preview_renders_viewport_and_returns_the_image(mock_daz, mock_scene):
    import base64
    import json as _json
    from daz_mcp_server.tools import render as render_mod
    render_mod._preview_folder_cache.clear()
    _scene_with_cameras(mock_scene, "Cam A")
    mock_daz.get("/capabilities").mock(return_value=httpx.Response(200, json={
        "security": {"artifact_roots": ["C:/Temp", "C:/Docs"]}}))
    bodies = []
    mock_daz.post("/render").mock(side_effect=lambda r: (
        bodies.append(_json.loads(r.content)), _async_submitted("rnd-p"))[1])
    mock_daz.get("/requests/rnd-p/status").mock(return_value=_status_response("rnd-p", "completed"))
    mock_daz.get("/requests/rnd-p/result").mock(return_value=_result_response("rnd-p"))
    mock_daz.get("/artifacts/rnd-p").mock(return_value=httpx.Response(200, json={
        "success": True, "request_id": "rnd-p", "status": "completed", "count": 1,
        "artifacts": [{"artifact_id": "0", "path": "C:/Temp/daz-mcp-preview.png", "url": "",
                       "available": True, "size": 4, "content_type": "image/png",
                       "filename": "daz-mcp-preview.png"}]}))
    mock_daz.get("/artifacts/rnd-p/0").mock(return_value=httpx.Response(200, content=b"PNG!"))
    mock_daz.post("/execute").mock(return_value=_ok(None))  # Render Settings save/restore
    image, text = await daz_preview(camera="Cam A", width=320, height=200)
    assert bodies[0]["engine"] == "viewport"
    assert bodies[0]["output_path"] == "C:/Temp/daz-mcp-preview.png"
    assert (bodies[0]["width"], bodies[0]["height"], bodies[0]["camera"]) == (320, 200, "Cam A")
    assert base64.b64decode(image.data) == b"PNG!" and image.mimeType == "image/png"
    assert "Cam A" in text.text
    mock_scene.set_viewport_camera.assert_called_once_with("Perspective View")


def _mock_preview_render(mock_daz, request_id="rnd-p", status="completed"):
    mock_daz.get("/capabilities").mock(return_value=httpx.Response(200, json={
        "security": {"artifact_roots": ["C:/Temp"]}}))
    mock_daz.post("/render").mock(return_value=_async_submitted(request_id))
    mock_daz.get(f"/requests/{request_id}/status").mock(
        return_value=_status_response(request_id, status))
    mock_daz.get(f"/requests/{request_id}/result").mock(return_value=_result_response(
        request_id, status=status, error="viewport broke" if status == "failed" else ""))
    mock_daz.get(f"/artifacts/{request_id}").mock(return_value=httpx.Response(200, json={
        "success": True, "request_id": request_id, "status": "completed", "count": 1,
        "artifacts": [{"artifact_id": "0", "path": "C:/Temp/daz-mcp-preview.png", "url": "",
                       "available": True, "size": 4, "content_type": "image/png",
                       "filename": "daz-mcp-preview.png"}]}))
    mock_daz.get(f"/artifacts/{request_id}/0").mock(
        return_value=httpx.Response(200, content=b"PNG!"))


@pytest.mark.parametrize("status", ["completed", "failed"])
async def test_daz_preview_restores_render_settings(mock_daz, mock_scene, status):
    """at7: the viewport preview left Render Settings on ScreenShot, with its own
    path and size, so the next render without engine= failed."""
    import json as _json
    from daz_mcp_server.tools import render as render_mod
    render_mod._preview_folder_cache.clear()
    _scene_with_cameras(mock_scene)
    saved = {"renderType": 2, "renderer": "DzIrayRenderer", "path": "C:/r/shot.png",
             "toId": 2, "width": 1920, "height": 1080}
    scripts = []

    def execute(request):
        scripts.append(_json.loads(request.content))
        return _ok(saved if len(scripts) == 1 else True)

    mock_daz.post("/execute").mock(side_effect=execute)
    _mock_preview_render(mock_daz, status=status)
    if status == "failed":
        with pytest.raises(ToolError, match="viewport broke"):
            await daz_preview()
    else:
        await daz_preview()
    assert len(scripts) == 2
    assert scripts[1]["args"] == {"state": saved}


@pytest.mark.parametrize("size", [{"width": 8}, {"height": 4096}])
async def test_daz_preview_rejects_odd_sizes(size):
    with pytest.raises(ToolError, match="16-2048"):
        await daz_preview(**size)


# ---------------------------------------------------------------------------
# daz_wait_for_request (non-tool helper)
# ---------------------------------------------------------------------------

async def test_daz_wait_for_request_already_completed(mock_daz):
    mock_daz.get("/requests/render-abc/status").mock(
        return_value=_status_response("render-abc", "completed")
    )
    mock_daz.get("/requests/render-abc/result").mock(
        return_value=_result_response("render-abc", result={"success": True})
    )
    result = await daz_wait_for_request("render-abc", poll_interval_seconds=0.0)
    assert result["status"] == "completed"


async def test_daz_wait_for_request_polls_until_complete(mock_daz):
    call_count = 0

    def status_side_effect(request):
        nonlocal call_count
        call_count += 1
        status = "running" if call_count < 3 else "completed"
        return _status_response("render-abc", status)

    mock_daz.get("/requests/render-abc/status").mock(side_effect=status_side_effect)
    mock_daz.get("/requests/render-abc/result").mock(
        return_value=_result_response("render-abc", result={"done": True})
    )

    result = await daz_wait_for_request("render-abc", poll_interval_seconds=0.0)
    assert call_count == 3
    assert result["result"]["done"] is True


@pytest.mark.parametrize("final", ["completed_after_cancel_request", "completed_after_stale"])
async def test_daz_wait_for_request_ends_on_every_completed_state(mock_daz, final):
    mock_daz.get("/requests/render-abc/status").mock(
        return_value=_status_response("render-abc", final))
    mock_daz.get("/requests/render-abc/result").mock(
        return_value=_result_response("render-abc", status=final, result=7))
    result = await daz_wait_for_request("render-abc", poll_interval_seconds=0.0,
                                        timeout_seconds=0.0)
    assert result["result"] == 7


async def test_daz_wait_for_request_failed(mock_daz):
    mock_daz.get("/requests/render-abc/status").mock(
        return_value=_status_response("render-abc", "failed")
    )
    mock_daz.get("/requests/render-abc/result").mock(
        return_value=_result_response("render-abc", status="failed"))
    with pytest.raises(ToolError, match="failed"):
        await daz_wait_for_request("render-abc", poll_interval_seconds=0.0)


async def test_daz_wait_for_request_failed_reports_the_result_error(mock_daz):
    """at7: plugin 2.20.0 sends no error with a failed status, only with the result."""
    mock_daz.get("/requests/rnd-f/status").mock(return_value=_status_response("rnd-f", "failed"))
    mock_daz.get("/requests/rnd-f/result").mock(return_value=_result_response(
        "rnd-f", status="failed", error="Line 95: iray_samples requires an Iray render"))
    with pytest.raises(ToolError, match="iray_samples requires an Iray render"):
        await daz_wait_for_request("rnd-f", poll_interval_seconds=0.0)


async def test_daz_wait_for_request_cancelled(mock_daz):
    """Cancelled is an intentional outcome — wait should return the status dict immediately."""
    mock_daz.get("/requests/render-abc/status").mock(
        return_value=_status_response("render-abc", "cancelled")
    )
    result = await daz_wait_for_request("render-abc", poll_interval_seconds=0.0)
    assert result["status"] == "cancelled"


async def test_daz_wait_for_request_timeout_names_the_running_request(mock_daz):
    mock_daz.get("/requests/render-abc/status").mock(
        return_value=_status_response("render-abc", "running")
    )
    with pytest.raises(StillRunningError, match="render-abc.*still running") as info:
        await daz_wait_for_request(
            "render-abc",
            poll_interval_seconds=0.0,
            timeout_seconds=0.0,
        )
    assert isinstance(info.value, ToolError)
    assert "daz_get_request_result" in str(info.value)


async def test_daz_wait_for_request_starts_with_short_polls(mock_daz, monkeypatch):
    """A fast job (a 0.3 s viewport preview) must not pay the full interval:
    sleeps start at 0.1 s and double up to poll_interval_seconds (hd6)."""
    from daz_mcp_server.tools import render  # pylint: disable=import-outside-toplevel

    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(render.asyncio, "sleep", fake_sleep)
    calls = 0

    def status_side_effect(request):
        nonlocal calls
        calls += 1
        return _status_response("render-abc", "running" if calls < 8 else "completed")

    mock_daz.get("/requests/render-abc/status").mock(side_effect=status_side_effect)
    mock_daz.get("/requests/render-abc/result").mock(
        return_value=_result_response("render-abc", result={"done": True}))
    await daz_wait_for_request("render-abc", poll_interval_seconds=2.0)
    assert sleeps == pytest.approx([0.1, 0.2, 0.4, 0.8, 1.6, 2.0, 2.0])


class _FakeContext:
    """Records MCP progress notifications; request-scoped state like FastMCP's."""

    def __init__(self):
        self.progress: list[tuple[float, float | None, str | None]] = []
        self._state: dict = {}

    async def get_state(self, key):
        return self._state.get(key)

    async def set_state(self, key, value, *, serializable=True):
        self._state[key] = value

    async def report_progress(self, progress, total=None, message=None):
        self.progress.append((progress, total, message))


async def test_daz_wait_for_request_reports_frame_progress(mock_daz, monkeypatch):
    from daz_mcp_server.tools import render as render_mod
    ctx = _FakeContext()
    monkeypatch.setattr(render_mod, "get_context", lambda: ctx)
    steps = iter([("running", 0.25), ("running", 0.25), ("running", 0.5), ("completed", 1.0)])

    def status(request):
        state, progress = next(steps)
        response = _status_response("rnd-anim", state, progress)
        body = response.json()
        body["progress_supported"] = True
        return httpx.Response(200, json=body)

    mock_daz.get("/requests/rnd-anim/status").mock(side_effect=status)
    mock_daz.get("/requests/rnd-anim/result").mock(
        return_value=_result_response("rnd-anim", result={"frames": 4}))
    await daz_wait_for_request("rnd-anim", poll_interval_seconds=0.0)
    # the repeated 25% is not re-sent: MCP progress must increase
    assert [(p, t) for p, t, _ in ctx.progress] == [(25.0, 100.0), (50.0, 100.0), (100.0, 100.0)]
    assert "25%" in ctx.progress[0][2]


async def test_progress_without_frames_reports_seconds_waited(mock_daz, monkeypatch):
    from daz_mcp_server.tools import render as render_mod
    ctx = _FakeContext()
    monkeypatch.setattr(render_mod, "get_context", lambda: ctx)
    steps = iter(["queued", "running", "completed"])
    mock_daz.get("/requests/rnd-1/status").mock(
        side_effect=lambda request: _status_response("rnd-1", next(steps)))
    mock_daz.get("/requests/rnd-1/result").mock(return_value=_result_response("rnd-1"))
    await daz_wait_for_request("rnd-1", poll_interval_seconds=0.01)
    values = [p for p, _, _ in ctx.progress]
    assert values == sorted(values) and len(set(values)) == len(values)
    assert all(total is None for _, total, _ in ctx.progress)


async def test_progress_failure_never_fails_the_wait(mock_daz, monkeypatch):
    from daz_mcp_server.tools import render as render_mod

    class Broken(_FakeContext):
        async def report_progress(self, progress, total=None, message=None):
            raise RuntimeError("client went away")

    monkeypatch.setattr(render_mod, "get_context", Broken)
    mock_daz.get("/requests/rnd-2/status").mock(return_value=_status_response("rnd-2", "completed"))
    mock_daz.get("/requests/rnd-2/result").mock(return_value=_result_response("rnd-2"))
    assert (await daz_wait_for_request("rnd-2", poll_interval_seconds=0.0))["status"] == "completed"


# ---------------------------------------------------------------------------
# daz_save_scene_copy — routes through get_scene().save_copy(), not the
# script registry or the httpx client directly (dazpy's DazScene wraps
# POST /scene/save-copy over its own connection).
# ---------------------------------------------------------------------------

async def test_daz_save_scene_copy_ok(mock_scene):
    mock_scene.save_copy.return_value = {
        "ok": True,
        "path": "C:/backups/hero_v02.duf",
        "source": "C:/scenes/hero.duf",
        "method": "file-copy",
    }
    result = await daz_save_scene_copy("C:/backups/hero_v02.duf")
    assert result["ok"] is True
    assert result["path"] == "C:/backups/hero_v02.duf"
    assert result["source"] == "C:/scenes/hero.duf"
    assert result["method"] == "file-copy"


async def test_daz_save_scene_copy_sends_correct_path(mock_scene):
    mock_scene.save_copy.return_value = {
        "ok": True,
        "path": "C:/out/copy.duf",
        "source": "C:/scenes/orig.duf",
        "method": "file-copy",
    }
    await daz_save_scene_copy("C:/out/copy.duf")
    mock_scene.save_copy.assert_called_once_with("C:/out/copy.duf")


async def test_daz_save_scene_copy_dirty_scene(mock_scene):
    mock_scene.save_copy.return_value = {
        "ok": True,
        "path": "C:/backups/dirty.duf",
        "source": "C:/scenes/active.duf",
        "method": "save-restore",
    }
    result = await daz_save_scene_copy("C:/backups/dirty.duf")
    assert result["method"] == "save-restore"


async def test_daz_save_scene_copy_connect_error(mock_scene):
    mock_scene.save_copy.side_effect = daz_exc.ConnectionError("refused")
    with pytest.raises(ToolError, match="DAZ Studio is running"):
        await daz_save_scene_copy("C:/backups/hero.duf")


async def test_daz_save_scene_copy_does_not_use_script_registry(mock_daz, mock_scene):
    """Verify the tool calls get_scene().save_copy() and never hits the script registry."""
    registry_called = False

    def fail_if_registry(request):
        nonlocal registry_called
        registry_called = True
        return httpx.Response(200, json={})

    mock_daz.post("/scripts/vangard-save-scene/execute").mock(side_effect=fail_if_registry)
    mock_scene.save_copy.return_value = {
        "ok": True, "path": "C:/out.duf", "source": "C:/src.duf", "method": "file-copy",
    }
    await daz_save_scene_copy("C:/out.duf")
    assert not registry_called, "daz_save_scene_copy must not use the script registry"


# ---------------------------------------------------------------------------
# daz_wait_for_scene_event
# ---------------------------------------------------------------------------

import json as _json


def _sse_body(*events: dict) -> bytes:
    """Build a minimal SSE body from a list of event dicts."""
    lines = []
    for event in events:
        lines.append(f"data: {_json.dumps(event)}\n\n")
    return "".join(lines).encode()


async def test_daz_wait_for_scene_event_returns_matching_event(mock_daz):
    event = {"type": "render.finished", "ts": "2026-01-01T00:00:00Z", "data": {"path": "/out.png"}}
    mock_daz.get("/scene/events").mock(
        return_value=httpx.Response(
            200,
            content=_sse_body(event),
            headers={"content-type": "text/event-stream"},
        )
    )
    result = await daz_wait_for_scene_event(["render.finished"], timeout_seconds=5)
    assert result["type"] == "render.finished"
    assert result["data"]["path"] == "/out.png"


async def test_daz_wait_for_scene_event_skips_non_matching_events(mock_daz):
    """Events before the matching one should be skipped."""
    events = [
        {"type": "time.changed", "ts": "2026-01-01T00:00:00Z", "data": {}},
        {"type": "scene.loaded", "ts": "2026-01-01T00:00:01Z", "data": {"file": "hero.duf"}},
    ]
    mock_daz.get("/scene/events").mock(
        return_value=httpx.Response(
            200,
            content=_sse_body(*events),
            headers={"content-type": "text/event-stream"},
        )
    )
    result = await daz_wait_for_scene_event(["scene.loaded"], timeout_seconds=5)
    assert result["type"] == "scene.loaded"


async def test_daz_wait_for_scene_event_multiple_types(mock_daz):
    """Returns first event whose type is in the requested set."""
    events = [
        {"type": "node.added", "ts": "2026-01-01T00:00:00Z", "data": {}},
        {"type": "render.started", "ts": "2026-01-01T00:00:01Z", "data": {}},
    ]
    mock_daz.get("/scene/events").mock(
        return_value=httpx.Response(
            200,
            content=_sse_body(*events),
            headers={"content-type": "text/event-stream"},
        )
    )
    result = await daz_wait_for_scene_event(
        ["render.started", "render.finished"], timeout_seconds=5
    )
    assert result["type"] == "render.started"


async def test_daz_wait_for_scene_event_stream_closed_without_match_raises(mock_daz):
    """If the stream ends without a matching event, ToolError is raised."""
    events = [
        {"type": "time.changed", "ts": "2026-01-01T00:00:00Z", "data": {}},
    ]
    mock_daz.get("/scene/events").mock(
        return_value=httpx.Response(
            200,
            content=_sse_body(*events),
            headers={"content-type": "text/event-stream"},
        )
    )
    with pytest.raises(ToolError, match="SSE stream closed"):
        await daz_wait_for_scene_event(["render.finished"], timeout_seconds=5)


async def test_daz_wait_for_scene_event_connect_error_raises(mock_daz):
    mock_daz.get("/scene/events").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(ToolError, match="DAZ Studio is running"):
        await daz_wait_for_scene_event(["render.finished"], timeout_seconds=5)


async def test_daz_wait_for_scene_event_empty_event_types_raises(mock_daz):
    with pytest.raises(ToolError, match="empty"):
        await daz_wait_for_scene_event([], timeout_seconds=5)


async def test_daz_wait_for_scene_event_filter_param_derived_from_categories(mock_daz):
    """The ?filter query param should use category prefixes, not full event type names."""
    event = {"type": "render.finished", "ts": "2026-01-01T00:00:00Z", "data": {}}

    captured_params = {}

    def capture_request(request):
        captured_params["filter"] = request.url.params.get("filter", "")
        return httpx.Response(
            200,
            content=_sse_body(event),
            headers={"content-type": "text/event-stream"},
        )

    mock_daz.get("/scene/events").mock(side_effect=capture_request)
    await daz_wait_for_scene_event(["render.finished", "scene.loaded"], timeout_seconds=5)

    # Filter should contain category prefixes, not full dotted names
    filter_val = captured_params["filter"]
    assert "render" in filter_val
    assert "scene" in filter_val
    assert "render.finished" not in filter_val


# ---------------------------------------------------------------------------
# Merged sync/async tools and their deprecated aliases (a4m.25)
# ---------------------------------------------------------------------------

async def test_daz_render_wait_false_submits_and_returns(mock_daz):
    import json as _json
    seen = {}

    def capture(request):
        seen["body"] = _json.loads(request.content)
        seen["key"] = request.headers.get("Idempotency-Key")
        return _async_submitted("rnd-nowait")

    mock_daz.post("/render").mock(side_effect=capture)
    status = mock_daz.get("/requests/rnd-nowait/status")
    out = await daz_render("C:/o.png", width=640, height=480, engine="iray",
                           wait=False, idempotency_key="k-1")
    assert out["request_id"] == "rnd-nowait" and out["status"] == "queued"
    assert seen["body"]["width"] == 640 and seen["body"]["engine"] == "iray"
    assert seen["key"] == "k-1"
    assert not status.called  # did not wait


async def test_daz_render_wait_true_passes_options_and_key(mock_daz):
    import json as _json
    seen = {}
    route = _mock_render_done(mock_daz)
    route.mock(side_effect=lambda request: (seen.update(
        body=_json.loads(request.content), key=request.headers.get("Idempotency-Key"))
        or _async_submitted("rnd-1")))
    out = await daz_render("C:/o.png", iray_samples=50, idempotency_key="k-2")
    assert out["success"] is True and out["request_id"] == "rnd-1"
    assert seen["body"]["iray_samples"] == 50 and seen["key"] == "k-2"


async def test_daz_batch_render_cameras_wait_false_sanitizes_filenames(mock_daz):
    import json as _json
    seen = {}

    def capture(request):
        seen.update(_json.loads(request.content))
        return httpx.Response(202, json={"request_ids": ["rnd-0"], "total": 1})

    mock_daz.post("/render/batch").mock(side_effect=capture)
    from daz_mcp_server.tools.render import daz_batch_render_cameras
    out = await daz_batch_render_cameras(["Cam: Wide"], "/r", "shot", wait=False)
    assert out == {"request_ids": ["rnd-0"], "total": 1, "cameras": ["Cam: Wide"]}
    assert seen["variants"][0]["output_path"].endswith("shot_Cam__Wide.png")


async def test_daz_execute_script_file(mock_daz):
    import json as _json
    seen = {}

    def capture(request):
        seen.update(_json.loads(request.content))
        return _ok("from file")

    mock_daz.post("/execute").mock(side_effect=capture)
    out = await daz_execute(script_file="C:/s/x.dsa", args={"a": 1})
    assert out["result"] == "from file"
    assert seen["scriptFile"] == "C:/s/x.dsa" and "script" not in seen


@pytest.mark.parametrize("kwargs", [{}, {"script": "1", "script_file": "C:/x.dsa"}])
async def test_daz_execute_needs_exactly_one_source(mock_daz, kwargs):
    with pytest.raises(ToolError, match="exactly one of script or script_file"):
        await daz_execute(**kwargs)


async def test_deprecated_aliases_name_their_replacement():
    from daz_mcp_server._mcp import mcp
    tools = {t.name: t for t in await mcp.list_tools(run_middleware=False)}
    expected = {
        "daz_render_async": "daz_render(..., wait=False)",
        "daz_render_with_camera_async": "daz_render_with_camera(..., wait=False)",
        "daz_batch_render_cameras_async": "daz_batch_render_cameras(..., wait=False)",
        "daz_render_animation_async": "daz_render_animation(..., wait=False)",
        "daz_execute_file": "daz_execute(script_file=...)",
        "daz_execute_file_async": "daz_run_script_job",
    }
    for name, replacement in expected.items():
        desc = tools[name].description
        assert desc.startswith("Deprecated, removed in 0.12.0"), name
        assert replacement in desc, name


async def test_daz_execute_timeout_says_studio_may_still_be_busy(mock_daz):
    mock_daz.post("/execute").mock(side_effect=httpx.ReadTimeout("timed out"))
    with pytest.raises(ToolError) as info:
        await daz_execute(script="while(true){}")
    message = str(info.value)
    assert "may still be running" in message
    assert "Don't retry" in message
    assert "main_thread_state" in message


async def test_daz_execute_busy_passes_the_server_reason_through(mock_daz):
    reason = ("a script has been running on DAZ Studio's main thread for 42 s "
              "(it may be long-running, or waiting on a dialog in DAZ Studio)")
    mock_daz.post("/execute").mock(return_value=httpx.Response(
        503, headers={"Retry-After": "2"},
        json={"success": False, "error_code": "STUDIO_BUSY", "error": "DAZ Studio is busy",
              "detail": reason, "retryable": True}))
    with pytest.raises(ToolError) as info:
        await daz_execute(script="return 1;")
    assert "42 s" in str(info.value)
    assert "other DAZ tools get the same answer" in str(info.value)


def test_client_timeout_stays_above_the_plugin_queue_timeout():
    from daz_mcp_server import _client  # pylint: disable=import-outside-toplevel

    assert _client.DAZ_TIMEOUT > 30  # the plugin's DEFAULT_QUEUE_TIMEOUT_SEC
