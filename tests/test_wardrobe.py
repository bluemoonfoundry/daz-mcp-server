"""Unit tests (no Studio) for the wardrobe tools on dazpy: fitting, figure
info, subdivision, dForce simulation and FBX/OBJ export (daz-mcp-server-1kd)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from dazpy import FittedItem, NodeInfo, NumericPropertyWrite, PropertyDetails
from dazpy.exceptions import DazError, NodeNotFoundError, PropertyNotFoundError
from fastmcp.exceptions import ToolError

from daz_mcp_server.tools import wardrobe


def _detail(name, label, value, path):
    return PropertyDetails(label, name, "DzFloatProperty", value, 0.0, 1.0, 0.0, path, True)


class FakeNode:
    def __init__(self, scene, label, eid, *, name=None, bones=(), props=None):
        self.scene = scene
        self.label = label
        self.eid = eid
        self.name = name or label.replace(" ", "")
        self.bones = list(bones)
        self.props = dict(props or {})
        self.fitted: list[FittedItem] = []
        self.fit_calls = []
        self.selected = False

    def describe(self):
        return NodeInfo(self.label, self.name, "DzFigure", self.eid, None, 0)

    def fitted_item_info(self):
        return list(self.fitted)

    def fit_to(self, figure):
        self.fit_calls.append(figure.label)
        return "setFollowTarget"

    def unfit(self):
        return {"previous_figure": "Genesis9", "actions": ["cleared follow target"]}

    def bone_names(self):
        return list(self.bones)

    def property_details(self, kind="all"):
        return [_detail(n, n, v, p) for n, (v, p) in self.props.items()]

    def property_detail(self, name):
        if name not in self.props:
            raise PropertyNotFoundError(name)
        v, p = self.props[name]
        return _detail(name, name, v, p)

    def set_numeric_property(self, name, value, **_):
        if name not in self.props:
            raise PropertyNotFoundError(name)
        self.props[name] = (value, self.props[name][1])
        return NumericPropertyWrite(name, name, value)

    def select(self, on=True):
        self.selected = on

    def subdivision(self):
        return {"view": 1, "render": 3} if self.bones else None

    def set_subdivision(self, view, render=None):
        if not self.bones:
            raise PropertyNotFoundError("no SubD")
        return {"previous": {"view": 1, "render": 3}, "current": {"view": view, "render": 3}}


class FakeScene:
    def __init__(self):
        self.nodes = {}
        g9 = FakeNode(self, "Genesis 9", 1, name="Genesis9", bones=["hip", "l_upperarm"],
                      props={"SubDivision Level": (1, "/Mesh Resolution"),
                             "Smile": (0.5, "/Pose Controls/Head/Expressions"),
                             "Height": (0.0, "/Actor/Body"),
                             "XTranslate": (3.0, "/General/Transforms")})
        g9.fitted = [FittedItem("Shirt", "Shirt", "clothing", 5),
                     FittedItem("Hair", "Hair", "hair", 6)]
        self.nodes = {"Genesis 9": g9, "Shirt": FakeNode(self, "Shirt", 5),
                      "Box": FakeNode(self, "Box", 7)}
        self.sim_calls = []
        self.exports = []
        self.select_all_calls = []
        self.sim_waits = []

    def resolve_node(self, ref):
        for n in self.nodes.values():
            if ref in (n.label, str(n.eid)):
                return n
        raise NodeNotFoundError(f"Node not found: {ref!r}")

    def run_dforce_simulation(self, nodes=None, *, wait=True, **_):
        self.sim_calls.append([n.label for n in nodes] if nodes else None)
        self.sim_waits.append(wait)
        return None if wait else f"job-{len(self.sim_calls)}"

    def select_all(self, on=True):
        self.select_all_calls.append(on)

    def export_fbx(self, path, **kw):
        if path.endswith("fail.fbx"):
            raise DazError("DzFbxExporter failed writing")
        self.exports.append(("fbx", path, kw))

    def export_obj(self, path, **kw):
        self.exports.append(("obj", path, kw))


@pytest.fixture()
def scene(monkeypatch):
    s = FakeScene()
    monkeypatch.setattr(wardrobe, "get_scene", lambda: s)
    return s


async def test_list_fitted_items(scene):
    r = await wardrobe.daz_list_fitted_items("Genesis 9")
    assert r == {"figure": "Genesis 9", "fitted_count": 2, "fitted_items": [
        {"label": "Shirt", "name": "Shirt", "type": "clothing", "element_id": 5},
        {"label": "Hair", "name": "Hair", "type": "hair", "element_id": 6}]}


async def test_list_fitted_items_missing_figure(scene):
    with pytest.raises(ToolError, match="Node not found"):
        await wardrobe.daz_list_fitted_items("Ghost")


async def test_fit_and_unfit(scene):
    r = await wardrobe.daz_fit_clothing("Shirt", "Genesis 9")
    assert r == {"success": True, "clothing": "Shirt", "figure": "Genesis 9",
                 "method": "setFollowTarget"}
    assert scene.nodes["Shirt"].fit_calls == ["Genesis 9"]
    r = await wardrobe.daz_unfit_item("Shirt")
    assert r == {"success": True, "item": "Shirt", "previous_figure": "Genesis9",
                 "actions": ["cleared follow target"]}


async def test_unfit_nothing_fitted(scene, monkeypatch):
    monkeypatch.setattr(FakeNode, "unfit", lambda self: {"previous_figure": None, "actions": []})
    r = await wardrobe.daz_unfit_item("Box")
    assert r["actions"] == ["no fitting relationship found"]


async def test_set_subdivision_reports_old_level(scene):
    r = await wardrobe.daz_set_subdivision("Genesis 9", 3)
    assert r == {"success": True, "node": "Genesis 9", "property": "SubDIALevel",
                 "old_level": 1, "new_level": 3, "render_level": 3}
    with pytest.raises(ToolError, match="between 0 and 4"):
        await wardrobe.daz_set_subdivision("Genesis 9", 7)


async def test_set_subdivision_unsupported(scene):
    with pytest.raises(ToolError, match="No subdivision property"):
        await wardrobe.daz_set_subdivision("Box", 1)


async def test_figure_info(scene):
    r = await wardrobe.daz_get_figure_info("Genesis 9")
    assert r["generation"] == "Genesis9" and r["fitted_item_count"] == 2
    assert r["subdivision_level"] == 1
    assert [m["name"] for m in r["active_morphs"]] == ["Smile"]


@pytest.fixture()
def sim_wait(monkeypatch):
    """Stand-in for render.daz_wait_for_request: records the waits, returns *result*."""
    state = SimpleNamespace(calls=[], result={"status": "completed",
                                              "result": {"error": None, "code": 0}})

    async def fake_wait(request_id, poll_interval_seconds=5.0, timeout_seconds=None):
        state.calls.append(request_id)
        if isinstance(state.result, Exception):
            raise state.result
        return state.result

    monkeypatch.setattr(wardrobe, "daz_wait_for_request", fake_wait)
    return state


async def test_run_dforce_simulation(scene, sim_wait):
    r = await wardrobe.daz_run_dforce_simulation("Shirt")
    assert scene.sim_calls == [["Shirt"]] and r["node"] == "Shirt"
    r = await wardrobe.daz_run_dforce_simulation()
    assert scene.sim_calls[-1] is None and r["node"] == "all simulatable nodes"


async def test_run_dforce_simulation_uses_dazpy_without_blocking(scene, sim_wait):
    """dazpy >= 2.18 has the DzError fix (42c8), so the stopgap script is gone (a4m.28)."""
    assert not hasattr(wardrobe, "_DFORCE_SIMULATE_SCRIPT")
    await wardrobe.daz_run_dforce_simulation()
    assert scene.sim_waits == [False]


async def test_run_dforce_simulation_unknown_node(scene, sim_wait):
    with pytest.raises(ToolError, match="Node not found"):
        await wardrobe.daz_run_dforce_simulation("Nope")
    assert scene.sim_calls == []


async def test_run_dforce_simulation_submits_async_and_waits(scene, sim_wait):
    """The sim runs as an async job so the wait is bounded and reports progress (a4m.24)."""
    r = await wardrobe.daz_run_dforce_simulation("Shirt")
    assert sim_wait.calls == ["job-1"]
    assert r == {"success": True, "node": "Shirt", "request_id": "job-1"}


async def test_run_dforce_simulation_engine_error(scene, sim_wait):
    sim_wait.result = {"status": "completed",
                       "result": {"error": "no dForce-enabled nodes in the scene", "code": -1}}
    with pytest.raises(ToolError, match="dForce simulation failed: no dForce-enabled nodes"):
        await wardrobe.daz_run_dforce_simulation()


async def test_run_dforce_simulation_still_running_names_the_job(scene, sim_wait):
    from daz_mcp_server.tools.render import StillRunningError
    sim_wait.result = StillRunningError("job-1", "running", 300)
    with pytest.raises(StillRunningError, match="job-1"):
        await wardrobe.daz_run_dforce_simulation()


async def test_run_dforce_simulation_cancelled(scene, sim_wait):
    sim_wait.result = {"status": "cancelled"}
    r = await wardrobe.daz_run_dforce_simulation()
    assert r["success"] is False and r["status"] == "cancelled" and r["request_id"] == "job-1"


async def test_export_selected_nodes(scene):
    r = await wardrobe.daz_export_fbx("C:/out/a.fbx", ["Genesis 9", "Shirt"], scale_factor=2.0)
    kind, path, kw = scene.exports[0]
    assert (kind, path, kw["selected_only"]) == ("fbx", "C:/out/a.fbx", True)
    assert kw["options"]["Scale"] == 2.0 and kw["options"]["Morphs"] is True
    assert scene.select_all_calls[0] is False
    assert scene.nodes["Shirt"].selected and r["exported_nodes"] == ["Genesis 9", "Shirt"]


async def test_export_whole_scene_and_errors(scene):
    r = await wardrobe.daz_export_obj("C:/out/a.obj")
    assert scene.exports[0][2]["selected_only"] is False and r["format"] == "Wavefront Object"
    assert scene.exports[0][2]["ignore_invisible"] is True and r["include_hidden"] is False
    # include_hidden clears IgnoreInvisible so Geometry-Editor-hidden faces stay (fork Bug 39).
    r = await wardrobe.daz_export_obj("C:/out/h.obj", include_hidden=True)
    assert scene.exports[1][2]["ignore_invisible"] is False and r["include_hidden"] is True
    with pytest.raises(ToolError, match="None of the specified nodes"):
        await wardrobe.daz_export_obj("C:/out/b.obj", ["Ghost"])
    with pytest.raises(ToolError, match="failed"):
        await wardrobe.daz_export_fbx("C:/out/fail.fbx")


# --- morph projection (daz-mcp-server-949.6, harvested from fork 4a1604e) ---

class FakeProjection:
    """Stands in for _execute_by_id("vangard-morph-projection", ...)."""

    def __init__(self, *results, busy=0):
        self.results = list(results)
        self.calls = []
        self.busy = busy

    async def __call__(self, script_id, args):
        assert script_id == "vangard-morph-projection"
        self.calls.append(args)
        if self.busy:
            self.busy -= 1
            raise ToolError("DAZ Studio is busy: try again")
        return {"results": [self.results.pop(0)]}


def test_projection_script_recognises_projections_by_owner():
    from daz_mcp_server._registry import _REGISTRY

    script = _REGISTRY["vangard-morph-projection"][1]
    assert "disableMorphProjection" in script and "removeModifier" in script
    assert "assetUri.filePath" in script
    # Wrappers of one property are not === on DS 4.24: compare the owner's elementID.
    assert "owner.elementID !== tm.elementID" in script
    assert "fp !== tm.getValueControl()" not in script
    assert "clearGeneratedMorphs" not in script


async def test_set_morph_projection_default_payload(monkeypatch):
    fake = FakeProjection({"node": "Hair", "enabled": False, "removed_morphs": ["pJCM"]})
    monkeypatch.setattr(wardrobe, "_execute_by_id", fake)
    r = await wardrobe.daz_set_morph_projection(["Hair"])
    assert r["results"][0]["removed_morphs"] == ["pJCM"]
    assert fake.calls == [{"nodeLabels": ["Hair"], "enabled": False, "removeExisting": True}]


async def test_set_morph_projection_report_only_and_empty(monkeypatch):
    fake = FakeProjection({"node": "A"})
    monkeypatch.setattr(wardrobe, "_execute_by_id", fake)
    await wardrobe.daz_set_morph_projection(["A"], enabled=None, remove_existing=False)
    assert fake.calls[0]["enabled"] is None and fake.calls[0]["removeExisting"] is False
    with pytest.raises(ToolError, match="at least one"):
        await wardrobe.daz_set_morph_projection([])


async def test_fit_default_leaves_projection_alone(scene, monkeypatch):
    fake = FakeProjection()
    monkeypatch.setattr(wardrobe, "_execute_by_id", fake)
    r = await wardrobe.daz_fit_clothing("Shirt", "Genesis 9")
    assert fake.calls == [] and "morph_projection" not in r


async def test_fit_without_projection_switches_off_first_and_cleans_up_after(scene, monkeypatch):
    order = []
    before = {"node": "Shirt", "target": None, "enabled": False, "projected_morphs": [],
              "removed_morphs": []}
    after = {"node": "Shirt", "target": "Genesis 9", "enabled": False, "projected_morphs": [],
             "removed_morphs": ["FBMOld"]}
    fake = FakeProjection(before, after, busy=0)

    async def recording(script_id, args):
        order.append("projection")
        return await fake(script_id, args)

    real_fit = FakeNode.fit_to
    monkeypatch.setattr(FakeNode, "fit_to",
                        lambda self, fig: (order.append("fit"), real_fit(self, fig))[1])
    monkeypatch.setattr(wardrobe, "_execute_by_id", recording)
    r = await wardrobe.daz_fit_clothing("Shirt", "Genesis 9", morph_projection=False)
    assert order == ["projection", "fit", "projection"]
    assert fake.calls[0] == {"nodeLabels": ["Shirt"], "enabled": False,
                             "removeExisting": True, "allowUnfitted": True}
    assert r["morph_projection"]["removed_morphs"] == ["FBMOld"]
    assert r["morph_projection"]["target"] == "Genesis 9"


async def test_fit_without_projection_retries_while_busy(scene, monkeypatch):
    entry = {"node": "Shirt", "enabled": False, "removed_morphs": []}
    fake = FakeProjection(entry, dict(entry))
    calls = {"n": 0}

    async def busy_once_after_fit(script_id, args):
        calls["n"] += 1
        if calls["n"] == 2:
            raise ToolError("DAZ Studio is busy loading background content")
        return await fake(script_id, args)

    monkeypatch.setattr(wardrobe, "_execute_by_id", busy_once_after_fit)
    monkeypatch.setattr(wardrobe.asyncio, "sleep", _no_sleep)
    r = await wardrobe.daz_fit_clothing("Shirt", "Genesis 9", morph_projection=False)
    assert calls["n"] == 3 and "error" not in r["morph_projection"]


async def test_fit_without_projection_on_a_prop_reports_the_error(scene, monkeypatch):
    fake = FakeProjection({"node": "Shirt", "error": "not a figure"})
    monkeypatch.setattr(wardrobe, "_execute_by_id", fake)
    r = await wardrobe.daz_fit_clothing("Shirt", "Genesis 9", morph_projection=False)
    assert len(fake.calls) == 1 and r["morph_projection"]["error"] == "not a figure"


async def _no_sleep(_seconds):
    return None


# --- rigidity weights (daz-mcp-server-949.8, harvested from fork dcd32ca) ---

@pytest.fixture
def script_calls(monkeypatch):
    seen = []

    async def fake(script_id, args):
        seen.append((script_id, args))
        return {"node": "Jacket"}

    monkeypatch.setattr(wardrobe, "_execute_by_id", fake)
    return seen


async def test_get_rigidity_weights_payload(script_calls):
    await wardrobe.daz_get_rigidity_weights("Jacket", include_weights=True)
    assert script_calls == [("vangard-get-rigidity-weights",
                             {"nodeLabel": "Jacket", "includeWeights": True})]


async def test_set_rigidity_weights_payload(script_calls):
    await wardrobe.daz_set_rigidity_weights("Jacket", weights={"3": 1.0},
                                            material_groups={"Buttons": 1.0})
    assert script_calls == [("vangard-set-rigidity-weights", {
        "nodeLabel": "Jacket", "weights": {"3": 1.0}, "faceGroups": {},
        "materialGroups": {"Buttons": 1.0}, "clear": False})]


async def test_set_rigidity_weights_needs_something_to_write(script_calls):
    with pytest.raises(ToolError, match="clear=True"):
        await wardrobe.daz_set_rigidity_weights("Jacket")
    assert script_calls == []
    await wardrobe.daz_set_rigidity_weights("Jacket", weights=[0.0, 1.0])
    assert script_calls[0][1]["weights"] == [0.0, 1.0]


def test_rigidity_scripts_use_the_shape_map():
    from daz_mcp_server._registry import _REGISTRY

    get = _REGISTRY["vangard-get-rigidity-weights"][1]
    put = _REGISTRY["vangard-set-rigidity-weights"][1]
    assert "getRigidityMap()" in get and "setRigidityMap" not in get
    # Created on demand, sized to the base vertex count, clamped to 0-1.
    assert "new DzWeightMap()" in put and "setRigidityMap(map)" in put
    assert "setNumWeights(t.numVerts)" in put and "Math.max(0, Math.min(1, w))" in put
