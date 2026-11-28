"""Mock tests for the rigging tools (daz_create_child_bone, daz_set_skin_weights;
Bug-Katalog #30) and the geometry shell tools (Bug-Katalog #31/#35).

respx intercepts HTTP at the transport layer; no DAZ Studio needed. The
DazScript itself was checked live to parse; running it changes the scene.
"""

from __future__ import annotations

import json

import httpx
import pytest
import pytest_asyncio
import respx
from dazpy.aio import AsyncDazClient
from fastmcp.exceptions import ToolError

from daz_mcp_server import _ui_automation
from daz_mcp_server._client import set_async_daz_client
from daz_mcp_server._registry import _REGISTRY
from daz_mcp_server.tools import shell
from daz_mcp_server.tools.figure import daz_create_child_bone, daz_set_skin_weights
from daz_mcp_server.tools.shell import (
    daz_create_geometry_shell,
    daz_get_shell_visibility,
    daz_list_geometry_shells,
    daz_set_shell_visibility,
)

BASE_URL = "http://localhost:18811"


def _ok(result):
    return httpx.Response(200, json={"success": True, "result": result, "output": [],
                                     "error": None})


@pytest_asyncio.fixture(autouse=True)
async def daz_client():
    async with AsyncDazClient(host="localhost", port=18811, token="",
                              check_version=False) as client:
        set_async_daz_client(client)
        yield client
    set_async_daz_client(None)


@pytest.fixture
def mock_daz():
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as router:
        yield router


def _capture(mock_daz, script_id, result, path_suffix="execute"):
    sent = []

    def handler(request):
        sent.append(json.loads(request.content or b"{}"))
        return _ok(result)

    route = mock_daz.post(f"/scripts/{script_id}/{path_suffix}").mock(side_effect=handler)
    return route, sent


# --- rigging -----------------------------------------------------------------

async def test_create_child_bone_sends_parent_name_and_points(mock_daz):
    _, sent = _capture(mock_daz, "vangard-create-child-bone",
                       {"success": True, "bone": "hairTail1", "vertexCount": 100})
    result = await daz_create_child_bone("Genesis 9/head", "hairTail1", [0, 162.5, -1.8],
                                         endpoint=[0, 158, -3])
    assert result["bone"] == "hairTail1"
    assert sent[0]["args"] == {"parentLabel": "Genesis 9/head", "name": "hairTail1",
                               "origin": [0, 162.5, -1.8], "endpoint": [0, 158, -3]}


async def test_create_child_bone_omits_a_default_endpoint(mock_daz):
    _, sent = _capture(mock_daz, "vangard-create-child-bone", {"success": True})
    await daz_create_child_bone("head", "tail", [0, 1, 2])
    assert "endpoint" not in sent[0]["args"]


@pytest.mark.parametrize("kwargs", [{"origin": [0, 1]},
                                    {"origin": [0, 1, 2], "endpoint": [1, 2, 3, 4]}])
async def test_create_child_bone_rejects_bad_vectors(mock_daz, kwargs):
    route, _ = _capture(mock_daz, "vangard-create-child-bone", {})
    with pytest.raises(ToolError, match="exactly 3 values"):
        await daz_create_child_bone("head", "tail", **kwargs)
    assert not route.called


async def test_set_skin_weights_passes_dense_and_sparse_maps(mock_daz):
    _, sent = _capture(mock_daz, "vangard-set-skin-weights",
                       {"success": True, "updated": [], "errors": []})
    weights = {"hairTail1": {"40": 0.9}, "hairTail2": [0.0, 0.5]}
    await daz_set_skin_weights("Genesis 9", weights)
    assert sent[0]["args"] == {"figureLabel": "Genesis 9", "boneWeights": weights}


def test_rigging_scripts_normalize_so_the_deformer_sees_the_weights():
    # Bug-Katalog #30: without checkAndNormalize() the new binding is ignored.
    for sid in ("vangard-create-child-bone", "vangard-set-skin-weights"):
        script = _REGISTRY[sid][1]
        assert "checkAndNormalize()" in script, sid
        assert "getCachedGeom" not in script, sid  # weights size to the base mesh


# --- geometry shells -----------------------------------------------------------

async def test_create_geometry_shell_without_auto_confirm_returns_the_request(mock_daz):
    route = mock_daz.post("/scripts/vangard-create-geometry-shell/async").mock(
        return_value=httpx.Response(202, json={"request_id": "script-1", "status": "queued"}))
    result = await daz_create_geometry_shell("Genesis 9", auto_confirm=False)
    assert route.called and result["request_id"] == "script-1"
    assert json.loads(route.calls[0].request.content)["args"] == {"targetNodeLabel": "Genesis 9"}


async def test_create_geometry_shell_confirms_the_dialog_and_waits(mock_daz, monkeypatch):
    confirmed = []
    monkeypatch.setattr(_ui_automation, "_require_pywinauto", lambda: None)
    monkeypatch.setattr(_ui_automation, "drive_geometry_shell_create",
                        lambda timeout: confirmed.append(timeout))

    async def wait(request_id, poll_interval_seconds, timeout_seconds):
        return {"status": "completed", "request_id": request_id,
                "result": {"success": True, "node": "Genesis 9 Shell"}}

    monkeypatch.setattr(shell, "daz_wait_for_request", wait)
    mock_daz.post("/scripts/vangard-create-geometry-shell/async").mock(
        return_value=httpx.Response(202, json={"request_id": "script-2", "status": "queued"}))
    result = await daz_create_geometry_shell("Genesis 9", dialog_timeout=12)
    assert confirmed == [12]
    assert result["result"]["node"] == "Genesis 9 Shell"


async def test_create_geometry_shell_needs_pywinauto_before_submitting(mock_daz, monkeypatch):
    def missing():
        raise ToolError("pywinauto is not installed")

    monkeypatch.setattr(_ui_automation, "_require_pywinauto", missing)
    route = mock_daz.post("/scripts/vangard-create-geometry-shell/async")
    with pytest.raises(ToolError, match="pywinauto"):
        await daz_create_geometry_shell("Genesis 9")
    assert not route.called


async def test_list_geometry_shells(mock_daz):
    listing = {"count": 1, "nodes": [{"label": "G9 Shell", "target": "G9"}]}
    _capture(mock_daz, "vangard-list-geometry-shells", listing)
    assert await daz_list_geometry_shells() == listing


async def test_shell_visibility_round_trip(mock_daz):
    _, got = _capture(mock_daz, "vangard-get-shell-visibility",
                      {"node": "G9 Shell", "count": 1,
                       "groups": [{"name": "facet_group_Head_vis", "label": "Head",
                                   "visible": True}]})
    _, put = _capture(mock_daz, "vangard-set-shell-visibility",
                      {"node": "G9 Shell", "applied": [], "errors": []})
    groups = (await daz_get_shell_visibility("G9 Shell"))["groups"]
    await daz_set_shell_visibility("G9 Shell", {groups[0]["label"]: False})
    assert got[0]["args"] == {"shellLabel": "G9 Shell"}
    assert put[0]["args"] == {"shellLabel": "G9 Shell", "groupVisibility": {"Head": False}}


async def test_set_shell_visibility_rejects_an_empty_map(mock_daz):
    with pytest.raises(ToolError, match="empty"):
        await daz_set_shell_visibility("G9 Shell", {})


def test_shell_visibility_scripts_refuse_non_shell_nodes():
    for sid in ("vangard-get-shell-visibility", "vangard-set-shell-visibility"):
        script = _REGISTRY[sid][1]
        assert 'inherits("DzGeometryShellNode")' in script
        assert "function resolveNode" in script  # elementID / Parent/Label lookups


def test_skin_weight_script_normalizes_other_bones_itself():
    """checkAndNormalize() alone diluted the weights just written (1.0 read back
    as 0.03-0.29 live, vtm); the script must scale the *other* bones' weights at
    each touched vertex and apply all requested bones together."""
    from daz_mcp_server._registry import _REGISTRY
    script = _REGISTRY["vangard-set-skin-weights"][1]
    assert "getNumBoneBindings" in script and "remainder" in script
    assert script.index("var wanted = {}") < script.index("for (var v in wanted)")
    assert script.index("for (var v in wanted)") < script.index("skin.checkAndNormalize()")


def test_skin_weight_script_skips_inherited_keys():
    """DS6's engine has enumerable functions on Object.prototype: every for..in
    in the script must skip inherited keys (a bare loop crashed live on 6.26)."""
    import re
    from daz_mcp_server._registry import _REGISTRY
    script = _REGISTRY["vangard-set-skin-weights"][1]
    loops = re.findall(r"for \(var (\w+) in (\w+)\)[^
]*
?[^
]*", script)
    assert loops
    for var, obj, in [(m[0], m[1]) for m in loops]:
        assert f"own({obj}, {var})" in script, (var, obj)
    assert " in maps)" not in script

