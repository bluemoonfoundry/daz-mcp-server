"""Tests for the scene-recipe tools (thin wrappers over dazpy.recipe)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ResourceError
from dazpy.exceptions import RecipeNotAppliedError

from daz_mcp_server.tools import recipe
from test_workflow_profile import _profile_snapshot

RECIPE_TOOLS = {
    "daz_recipe_validate",
    "daz_recipe_plan",
    "daz_recipe_apply",
    "daz_recipe_observe",
    "daz_recipe_render",
}


class _Result:
    def __init__(self, payload):
        self._payload = payload

    def to_dict(self):
        return self._payload


@pytest.fixture(autouse=True)
def _scene(monkeypatch):
    monkeypatch.setattr(recipe, "get_scene", lambda: "SCENE")


async def test_apply_passes_policy_and_resolutions(monkeypatch):
    calls = []

    def fake_apply(rec, scene, *, on_conflict, resolutions):
        calls.append((rec, scene, on_conflict, resolutions))
        return _Result({"applied": True})

    monkeypatch.setattr(recipe.dz_recipe, "apply", fake_apply)
    out = await recipe.daz_recipe_apply(
        {"id": "x"}, "recipe_wins", {"actors.a.pose": "scene"}
    )
    assert out == {"applied": True}
    assert calls == [({"id": "x"}, "SCENE", "recipe_wins", {"actors.a.pose": "scene"})]


async def test_plan_passes_policy_and_resolutions(monkeypatch):
    calls = []

    def fake_plan(rec, scene, *, on_conflict, resolutions):
        calls.append((on_conflict, resolutions))
        return _Result({"steps": []})

    monkeypatch.setattr(recipe.dz_recipe, "plan", fake_plan)
    assert await recipe.daz_recipe_plan({"id": "x"}) == {"steps": []}
    assert calls == [("ask", None)]


async def test_validate_returns_report(monkeypatch):
    monkeypatch.setattr(
        recipe.dz_recipe, "validate", lambda rec, scene=None: _Result({"ok": True})
    )
    assert await recipe.daz_recipe_validate({"id": "x"}) == {"ok": True}


async def test_validate_error_returned_as_data_not_toolerror():
    out = await recipe.daz_recipe_apply({"recipe_version": 1})
    assert out["ok"] is False
    assert out["errors"][0]["code"] == "missing_field"


async def test_invalid_policy_returned_as_data(monkeypatch):
    def boom(*a, **k):
        raise ValueError("bad on_conflict 'nope'")

    monkeypatch.setattr(recipe.dz_recipe, "plan", boom)
    out = await recipe.daz_recipe_plan({"id": "x"}, "nope")
    assert out == {"ok": False, "error": "bad on_conflict 'nope'"}


async def test_observe(monkeypatch):
    monkeypatch.setattr(
        recipe.dz_recipe, "observe", lambda rec, scene: _Result({"in_sync": True})
    )
    assert await recipe.daz_recipe_observe({"id": "x"}) == {"in_sync": True}


def _shot(shot_id, request_id):
    return _Result({"shot_id": shot_id, "camera_label": f"x:{shot_id}", "output": f"C:/o/{shot_id}.png",
                    "result": {"success": True, "output_path": f"C:/o/{shot_id}.png",
                               "file_size_bytes": -1, "duration_ms": 0, "error": "",
                               "request_id": request_id}})


@pytest.fixture()
def shot_waits(monkeypatch):
    """Stand-in for render.daz_wait_for_request keyed by request id."""
    outcomes, calls = {}, []

    async def fake_wait(request_id, poll_interval_seconds=5.0, timeout_seconds=None):
        calls.append((request_id, timeout_seconds))
        outcome = outcomes.get(request_id, {"status": "completed", "duration_ms": 1200,
                                            "result": {"file_size_bytes": 99}})
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(recipe, "daz_wait_for_request", fake_wait)
    return outcomes, calls


async def test_render_submits_without_blocking_then_waits(monkeypatch, shot_waits):
    """Shots are submitted with wait=False and awaited here, bounded (a4m.24)."""
    calls = []

    def fake_render(rec, scene, *, shots, force, wait):
        calls.append((shots, force, wait))
        return [_shot("a", "rnd-1"), _shot("b", "rnd-2")]

    monkeypatch.setattr(recipe.dz_recipe, "render", fake_render)
    out = await recipe.daz_recipe_render({"id": "x"}, ["a", "b"], True)
    assert calls == [(["a", "b"], True, False)]
    assert [w[0] for w in shot_waits[1]] == ["rnd-1", "rnd-2"]
    assert [s["status"] for s in out["shots"]] == ["completed", "completed"]
    assert out["shots"][0]["result"]["duration_ms"] == 1200
    assert out["shots"][0]["result"]["file_size_bytes"] == 99
    assert "done" not in out


async def test_render_still_running_returns_pending_ids(monkeypatch, shot_waits):
    from daz_mcp_server.tools.render import StillRunningError
    outcomes, _ = shot_waits
    outcomes["rnd-2"] = StillRunningError("rnd-2", "running", 300)
    monkeypatch.setattr(recipe.dz_recipe, "render",
                        lambda rec, scene, *, shots, force, wait: [_shot("a", "rnd-1"),
                                                                   _shot("b", "rnd-2")])
    out = await recipe.daz_recipe_render({"id": "x"})
    assert [s["status"] for s in out["shots"]] == ["completed", "running"]
    assert out["done"] is False and out["pending"] == ["rnd-2"]
    assert "daz_observe_job" in out["hint"]


async def test_render_failed_shot_is_reported_per_shot(monkeypatch, shot_waits):
    from fastmcp.exceptions import ToolError
    outcomes, _ = shot_waits
    outcomes["rnd-1"] = ToolError("Async request failed: out of memory")
    monkeypatch.setattr(recipe.dz_recipe, "render",
                        lambda rec, scene, *, shots, force, wait: [_shot("a", "rnd-1"),
                                                                   _shot("b", "rnd-2")])
    out = await recipe.daz_recipe_render({"id": "x"})
    assert out["shots"][0]["status"] == "failed"
    assert out["shots"][0]["result"]["success"] is False
    assert "out of memory" in out["shots"][0]["result"]["error"]
    assert out["shots"][1]["status"] == "completed"


async def test_render_not_applied_returns_reason(monkeypatch):
    def fake_render(rec, scene, *, shots, force, wait):
        raise RecipeNotAppliedError("apply first", _Result({"applied": False}))

    monkeypatch.setattr(recipe.dz_recipe, "render", fake_render)
    out = await recipe.daz_recipe_render({"id": "x"})
    assert out == {"ok": False, "reason": "apply first", "observe": {"applied": False}}


async def test_render_unknown_shot_returned_as_data(monkeypatch):
    def fake_render(rec, scene, *, shots, force, wait):
        raise ValueError("unknown shot id(s): z")

    monkeypatch.setattr(recipe.dz_recipe, "render", fake_render)
    out = await recipe.daz_recipe_render({"id": "x"}, ["z"])
    assert out == {"ok": False, "error": "unknown shot id(s): z"}


def test_schema_resource_serves_v1_and_v2():
    v1 = json.loads(recipe.daz_recipe_schema_version_resource("1"))
    v2 = json.loads(recipe.daz_recipe_schema_version_resource("2"))
    assert v2 != v1
    assert v2["properties"]["recipe_version"] == {"const": 2}
    # the unversioned resource serves the current (latest) version
    assert json.loads(recipe.daz_recipe_schema_resource()) == v2


def test_schema_resource_unsupported_version_is_clear():
    with pytest.raises(ResourceError, match="unsupported recipe schema version.*available: 1, 2"):
        recipe.daz_recipe_schema_version_resource("3")


def test_schema_resource_non_numeric_version_is_clear():
    """daz://recipe/schema/abc names the supported versions instead of crashing (a4m.18)."""
    with pytest.raises(ResourceError, match="unsupported recipe schema version 'abc'.*1, 2"):
        recipe.daz_recipe_schema_version_resource("abc")


async def test_validate_tool_accepts_v2_recipe(monkeypatch):
    v2 = {
        "recipe_version": 2,
        "id": "x",
        "actors": {
            "abby": {
                "node": "Abby",
                "presets": [{"find": "Young Shape"}],
                "wearing": [{"add": {"sku": "12345"}, "key": "outfit"}],
            }
        },
    }
    seen = []

    def fake_validate(rec, scene=None):
        seen.append((rec, scene))
        return _Result({"ok": True})

    monkeypatch.setattr(recipe.dz_recipe, "validate", fake_validate)
    assert await recipe.daz_recipe_validate(v2) == {"ok": True}
    assert seen == [(v2, "SCENE")]


@pytest.mark.parametrize(
    "tool", [recipe.daz_recipe_validate, recipe.daz_recipe_plan, recipe.daz_recipe_apply]
)
def test_tool_docs_describe_v2(tool):
    doc = tool.__doc__
    for word in ("recipe_version", "find", "node", "presets", "wearing", "add",
                 "replace", "with", "remove", "key", "if_missing", "ignore"):
        assert word in doc, word


def test_compact_profile_includes_recipe_tools():
    assert RECIPE_TOOLS <= set(_profile_snapshot("compact")["tools"])


def test_schema_resource_available_in_compact():
    snap = _profile_snapshot("compact")
    assert "daz://recipe/schema" in snap["resources"]
    assert "daz://recipe/schema/{version}" in snap["templates"]
