"""Unit tests (no Studio) for utility tools on dazpy: batch property set,
property inspection, scene validation and auto-improve (daz-mcp-server-ksl)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from dazpy import BatchPropertyResult, CheckFinding, CheckReport, PropertyDetails
from dazpy.exceptions import AmbiguousNodeError, NodeNotFoundError, PropertyNotFoundError
from fastmcp.exceptions import ToolError

from daz_mcp_server.tools import utility

XT = PropertyDetails("X Translate", "XTranslate", "DzFloatProperty", 0.0, -1e4, 1e4, 0.0,
                     "/General/Transforms/Translation", True)


def _box(x0, x1):
    return {"min": {"x": x0, "y": 0, "z": 0}, "max": {"x": x1, "y": 180, "z": 30}}


class FakeScene:
    def __init__(self):
        self.lights = []
        self.created = []
        self.findings: tuple = ()
        self.figures = [{"name": "Genesis9", "label": "Alice", "type": "DzFigure"},
                        {"name": "Genesis9_2", "label": "Bob", "type": "DzFigure"}]
        self.boxes = {"Alice": _box(0, 50), "Bob": _box(100, 150)}
        self.cameras = [{"name": "Camera", "label": "Camera"}]
        self.batch_calls = []

    def overview(self):
        return {"scene_file": "", "selected_node": None, "figures": self.figures,
                "cameras": self.cameras, "lights": self.lights, "total_nodes": 10}

    def check(self):
        return CheckReport(self.findings)

    def resolve_node(self, ref):
        if ref == "Twin":
            raise AmbiguousNodeError("Twin", 2, [])
        if ref not in self.boxes and ref != "Light":
            raise NodeNotFoundError(f"Node not found: {ref!r}")
        return SimpleNamespace(
            bounding_box=lambda: self.boxes[ref],
            describe=lambda: SimpleNamespace(label=ref),
            property_details=lambda kind="all": [XT],
            property_detail=self._detail)

    @staticmethod
    def _detail(name):
        if name.lower() not in ("xtranslate", "x translate"):
            raise PropertyNotFoundError(f"Property not found: {name!r}")
        return XT

    def set_numeric_properties(self, ops):
        self.batch_calls.append(list(ops))
        return [BatchPropertyResult(True, "Alice", "X Translate", 10.0),
                BatchPropertyResult(False, None, error="Property not found: Nope")]

    def create_light(self, light_type, name=None):
        light = SimpleNamespace(label=None)
        self.created.append((light_type, light))
        return light


@pytest.fixture()
def scene(monkeypatch):
    s = FakeScene()
    monkeypatch.setattr(utility, "get_scene", lambda: s)
    return s


async def test_batch_set_properties_one_call(scene):
    r = await utility.daz_batch_set_properties([
        {"nodeLabel": "Alice", "propertyName": "XTranslate", "value": 10},
        {"nodeLabel": "Alice", "propertyName": "Nope", "value": 1}])
    assert scene.batch_calls == [[("Alice", "XTranslate", 10), ("Alice", "Nope", 1)]]
    assert r["successCount"] == 1 and r["failureCount"] == 1 and r["total"] == 2
    assert r["results"][0] == {"success": True, "node": "Alice", "property": "X Translate",
                               "value": 10.0}
    assert r["results"][1] == {"success": False, "node": "Alice",
                               "error": "Property not found: Nope"}


async def test_batch_set_properties_rejects_malformed_ops(scene):
    with pytest.raises(ToolError, match="nodeLabel"):
        await utility.daz_batch_set_properties([{"propertyName": "X", "value": 1}])


async def test_inspect_properties(scene):
    r = await utility.daz_inspect_properties("Alice", "transform")
    assert r["node"] == "Alice" and r["count"] == 1
    assert r["properties"][0] == {"label": "X Translate", "name": "XTranslate",
                                  "type": "DzFloatProperty", "value": 0.0, "min": -1e4,
                                  "max": 1e4, "path": "/General/Transforms/Translation",
                                  "is_animatable": True}


async def test_inspect_properties_bad_type(scene):
    with pytest.raises(ToolError, match="property_type"):
        await utility.daz_inspect_properties("Alice", "colour")


async def test_property_metadata(scene):
    r = await utility.daz_get_property_metadata("Alice", "x translate")
    assert r["current_value"] == 0.0 and r["default_value"] == 0.0 and r["node"] == "Alice"
    with pytest.raises(ToolError, match="Property not found"):
        await utility.daz_get_property_metadata("Alice", "Nope")


async def test_validate_clean_scene(scene):
    scene.lights = [{"name": "L1", "label": "L1"}, {"name": "L2", "label": "L2"}]
    r = await utility.daz_validate_scene()
    assert r["valid"] is True and r["issues"] == [] and r["score"] == 100
    assert r["summary"] == {"figures": 2, "cameras": 1, "lights": 2, "lit": True}


async def test_validate_flags_collision_and_no_light(scene):
    scene.boxes["Bob"] = _box(40, 90)
    scene.findings = (CheckFinding("error", "no_light", "scene", "Nothing lights the render"),)
    r = await utility.daz_validate_scene()
    types = [i["type"] for i in r["issues"]]
    assert "collision" in types and "no_light" in types and r["valid"] is False
    collision = next(i for i in r["issues"] if i["type"] == "collision")
    assert collision["nodes"] == ["Alice", "Bob"]
    assert r["score_breakdown"]["lighting"] == 0 and r["score_breakdown"]["collision"] == 30
    assert r["summary"]["lit"] is False
    assert r["findings"][0]["code"] == "no_light"


async def test_validate_framing_warning_and_single_light(scene):
    scene.lights = [{"name": "L1", "label": "L1"}]
    scene.findings = (CheckFinding("warning", "subject_out_of_frame", "Alice",
                                   "Alice is partly out of frame", sides=("top",)),)
    r = await utility.daz_validate_scene()
    types = [w["type"] for w in r["warnings"]]
    assert types == ["subject_out_of_frame", "poor-lighting"]
    assert r["valid"] is True and r["score_breakdown"]["lighting"] == 50


async def test_validate_skips_ambiguous_figures(scene):
    scene.figures.append({"name": "T", "label": "Twin", "type": "DzFigure"})
    r = await utility.daz_validate_scene()
    assert r["summary"]["figures"] == 3


async def test_auto_improve_adds_light_for_no_light(scene):
    scene.findings = (CheckFinding("error", "no_light", "scene", "Nothing lights the render"),)
    r = await utility.daz_auto_improve_scene()
    assert r["fixed"] == ["Added missing light"] and r["count"] == 1
    light_type, light = scene.created[0]
    assert light_type == "distant" and light.label == "Auto Light"


# ---------------------------------------------------------------------------
# daz_status capabilities summary (a4m.21)
# ---------------------------------------------------------------------------

CAPS = {
    "schema_version": 1,
    "server": {"instance_id": "srv-1", "name": "DazScriptServer", "version": "2.17.0"},
    "studio": {"version": "4.24", "sdk_major": 4, "qt_version": "4.8.7"},
    "routes": [{"method": "GET", "path": "/status"}, {"method": "POST", "path": "/render"}],
    "plugin_routes": [{"method": "POST", "path": "/x/y"}],
    "companion_plugins": [{"name": "MotionKit", "version": "1.0"}],
    "features": {"geometry_frames": True, "idempotency_key": True, "companion_plugins": False},
    "limits": {"max_batch_variants": 100},
    "security": {"artifact_roots": ["C:/Temp"], "auth_enabled": True},
    "render_engines": {"selectable": ["viewport", "iray"], "active_class": "DzIrayRenderer"},
    "compatibility_hash": "abc",
}


class _FakeStatusClient:
    def __init__(self, caps=CAPS, caps_error=None):
        self.caps, self.caps_error = caps, caps_error

    async def health(self):
        return {"running": True, "version": "2.17.0", "main_thread_state": "ready",
                "modal": {"active": False}}

    async def capabilities(self):
        if self.caps_error:
            raise self.caps_error
        return self.caps


async def test_status_includes_capabilities_summary(monkeypatch):
    monkeypatch.setattr(utility, "get_async_daz_client", lambda: _FakeStatusClient())
    r = await utility.daz_status()
    caps = r["capabilities"]
    assert caps["studio"] == {"version": "4.24", "sdk_major": 4, "qt_version": "4.8.7"}
    assert caps["features"] == ["geometry_frames", "idempotency_key"]
    assert caps["render_engines"] == {"selectable": ["viewport", "iray"],
                                      "active_class": "DzIrayRenderer"}
    assert caps["companion_plugins"] == [{"name": "MotionKit", "version": "1.0"}]
    assert caps["route_count"] == 2 and caps["plugin_route_count"] == 1
    assert caps["artifact_roots"] == ["C:/Temp"]
    assert caps["limits"] == {"max_batch_variants": 100}
    assert "routes" not in caps  # the full route table stays out of context


async def test_status_without_capabilities_route(monkeypatch):
    from dazpy.exceptions import ServerResponseError
    client = _FakeStatusClient(caps_error=ServerResponseError("Not found", status_code=404))
    monkeypatch.setattr(utility, "get_async_daz_client", lambda: client)
    r = await utility.daz_status()
    assert r["running"] is True
    assert r["capabilities"] is None and "capabilities" in r["capabilities_note"]


async def test_status_reads_health_with_the_main_thread_state(monkeypatch):
    monkeypatch.setattr(utility, "get_async_daz_client", lambda: _FakeStatusClient())
    r = await utility.daz_status()
    assert r["main_thread_state"] == "ready" and r["modal"] == {"active": False}


async def test_status_falls_back_to_status_on_a_plugin_without_health(monkeypatch):
    from dazpy.exceptions import ServerResponseError

    class Old(_FakeStatusClient):
        async def health(self):
            raise ServerResponseError("Not found", status_code=404)

        async def status(self):
            return {"running": True, "version": "2.0.0"}

    monkeypatch.setattr(utility, "get_async_daz_client", lambda: Old())
    r = await utility.daz_status()
    assert r["version"] == "2.0.0" and "main_thread_state" not in r
