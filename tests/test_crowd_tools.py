"""daz_populate_crowd / daz_orient_crowd / daz_remove_crowd (dhu.11), with a
fake client and the dazpy crowd pieces stubbed where they touch Studio."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ToolError

from daz_mcp_server import _crowd
from daz_mcp_server.tools import cinematic_performance as perf

pytest.importorskip("dazpy.crowd_scene")

# After the skip: released dazpy 2.19.0 has no crowd_scene.
from dazpy import crowd_scene, impostor  # noqa: E402  # pylint: disable=wrong-import-position,wrong-import-order

# Camera at z=600 looking down -Z, focused 400 cm away at f/2.8: sharp ~350-460 cm.
CAMERA = {"label": "Cam", "pos": [0.0, 150.0, 600.0], "fwd": [0.0, 0.0, -1.0],
          "focal_length": 50.0, "f_stop": 2.8, "focal_distance": 400.0, "dof": True}
GROUND = {"label": "Ground", "figure": False, "box": [-1000, 0, -1900, 1000, 0, 100]}


class FakeClient:  # pylint: disable=too-few-public-methods
    def __init__(self, camera=None, nodes=None, existing=False):
        self.camera = CAMERA if camera is None else camera
        self.nodes = nodes or {}
        self.existing = existing
        self.calls = []

    def execute(self, script, args=None, timeout=None):
        self.calls.append((script, args))
        if "return !!Scene.findNodeByLabel(l)" in script:
            return SimpleNamespace(value=self.existing)
        if "DzBasicCamera" in script:
            return SimpleNamespace(value=self.camera)
        if "getWSBoundingBox" in script:
            return SimpleNamespace(value=[self.nodes.get(r) for r in args["refs"]])
        if "getTempPath" in script:
            return SimpleNamespace(value="C:/temp/daz-mcp-crowd")
        if "openFile" in script:
            return SimpleNamespace(value="Genesis 9 (2)")
        return SimpleNamespace(value=1)


@pytest.fixture
def studio(monkeypatch):
    built, baked = [], []

    def build(client, sources, members, **kw):
        built.append((list(sources), list(members), kw))
        return SimpleNamespace(count=len(members), build_ms=5,
                               members_by_source={s: 0 for s in sources})

    def bake(client, node, out_dir, **kw):
        baked.append((node, out_dir, kw))
        card = SimpleNamespace(describe=lambda: SimpleNamespace(label=f"{node} card 000"))
        return SimpleNamespace(cards={0.0: card}, tiles={0.0: f"{out_dir}/{node}_000.png"})

    monkeypatch.setattr(crowd_scene, "build_instanced_crowd", build)
    monkeypatch.setattr(impostor, "bake_impostor", bake)

    def use(client):
        monkeypatch.setattr(_crowd, "get_daz_client", lambda: client)
        return client

    return SimpleNamespace(built=built, baked=baked, use=use)


def _nodes(**extra):
    nodes = {"Ground": GROUND, "Card A": {"label": "Card A", "figure": False, "box": [0] * 6},
             "Card B": {"label": "Card B", "figure": False, "box": [0] * 6}}
    nodes.update(extra)
    return nodes


async def test_cards_go_only_where_the_lens_blurs(studio):
    studio.use(FakeClient(nodes=_nodes()))
    out = await perf.daz_populate_crowd("Ground", "Cam", ["Card A", "Card B"], count=40,
                                        min_spacing=90, seed=3)
    sources, members, kw = studio.built[0]
    assert sources == ["Card A", "Card B"] and kw["label"] == "Crowd" and kw["seed"] == 3
    near, far = out["sharpRange"]["near"], out["sharpRange"]["far"]
    assert 340 < near < 360 and 450 < far < 470
    for m in members:  # every card stands wholly outside the sharp range
        depth = 600.0 - m.z
        assert depth < near or depth > far
        assert m.y == 0.0
    assert out["cards"] == len(members) and out["figures"] == []
    assert out["removeWith"] == "daz_remove_crowd('Crowd')"


async def test_cards_face_the_camera(studio):
    studio.use(FakeClient(nodes=_nodes()))
    await perf.daz_populate_crowd("Ground", "Cam", ["Card A"], count=20)
    for m in studio.built[0][1]:
        dx = 0.0 - m.x
        if abs(dx) > 1:  # yaw turns the card's +Z toward the camera
            assert (m.yaw > 0) == (dx > 0)


async def test_figure_sources_are_baked_into_cards_first(studio):
    figure = {"label": "Genesis 9", "figure": True, "box": [0] * 6}
    studio.use(FakeClient(nodes=_nodes(**{"Genesis 9": figure})))
    out = await perf.daz_populate_crowd("Ground", "Cam", ["Genesis 9", "Card A"], count=10)
    node, out_dir, kw = studio.baked[0]
    assert node == "Genesis 9" and out_dir == "C:/temp/daz-mcp-crowd"
    assert kw["angles"] == 1 and kw["make_cards"] and kw["remove_source"]
    assert studio.built[0][0] == ["Genesis 9 card 000", "Card A"]
    assert out["baked"][0]["card"] == "Genesis 9 card 000"


async def test_sharp_points_get_real_figures_with_nothing_selected(studio):
    cam = {**CAMERA, "focal_distance": 900.0}  # sharp zone now lies on the ground
    client = studio.use(FakeClient(camera=cam, nodes=_nodes()))
    out = await perf.daz_populate_crowd("Ground", "Cam", ["Card A"], count=40, min_spacing=90,
                                        sharp_figures=["C:/lib/G9.duf"], max_figures=2)
    assert len(out["figures"]) == 2 and out["figures"][0]["label"] == "Genesis 9 (2)"
    loads = [(s, a) for s, a in client.calls if "openFile" in s]
    assert len(loads) == 2 and loads[0][1]["group"] == "Crowd"
    # A selected figure makes a character preset open a blocking dialog.
    assert loads[0][0].index("selectAllNodes(false)") < loads[0][0].index("openFile")
    assert out["skippedSharpPoints"] >= 0


async def test_depth_of_field_off_is_refused_unless_allowed(studio):
    studio.use(FakeClient(camera={**CAMERA, "dof": False}, nodes=_nodes()))
    with pytest.raises(ToolError, match="Depth of field is off"):
        await perf.daz_populate_crowd("Ground", "Cam", ["Card A"])
    out = await perf.daz_populate_crowd("Ground", "Cam", ["Card A"], count=10,
                                        allow_sharp_cards=True)
    assert out["cards"] == 10 and out["depthOfField"] is False


async def test_missing_nodes_and_taken_label(studio):
    studio.use(FakeClient(nodes=_nodes()))
    with pytest.raises(ToolError, match="Not in the scene: 'Nope'"):
        await perf.daz_populate_crowd("Ground", "Cam", ["Card A", "Nope"])
    studio.use(FakeClient(nodes=_nodes(), existing=True))
    with pytest.raises(ToolError, match="already exists"):
        await perf.daz_populate_crowd("Ground", "Cam", ["Card A"])
    studio.use(FakeClient(camera={}, nodes=_nodes()))
    with pytest.raises(ToolError, match="Camera not found"):
        await perf.daz_populate_crowd("Ground", "Cam", ["Card A"])


async def test_keep_out_clears_the_hero(studio):
    hero = {"label": "Hero", "figure": True, "box": [-50, 0, -350, 50, 180, -250]}
    studio.use(FakeClient(nodes=_nodes(Hero=hero)))
    await perf.daz_populate_crowd("Ground", "Cam", ["Card A"], count=60, min_spacing=80,
                                  keep_out=["Hero"])
    for m in studio.built[0][1]:
        assert ((m.x - 0) ** 2 + (m.z + 300) ** 2) ** 0.5 >= 70 + 40 - 1e-6


@pytest.mark.parametrize("kwargs, match", [
    ({"count": 0}, "count"), ({"min_spacing": 0}, "min_spacing"),
    ({"scale_jitter": 1.0}, "scale_jitter"), ({"sources": []}, "sources"),
])
async def test_validation(studio, kwargs, match):
    studio.use(FakeClient(nodes=_nodes()))
    args = {"ground": "Ground", "camera": "Cam", "sources": ["Card A"], **kwargs}
    with pytest.raises(ToolError, match=match):
        await perf.daz_populate_crowd(**args)


async def test_orient_and_remove(studio, monkeypatch):
    studio.use(FakeClient())
    seen = {}
    monkeypatch.setattr(crowd_scene, "orient_crowd",
                        lambda client, label, xz: seen.update(label=label, xz=xz) or 12)
    out = await perf.daz_orient_crowd("Crowd", "Cam")
    assert out == {"label": "Crowd", "camera": "Cam", "turned": 12}
    assert seen == {"label": "Crowd", "xz": (0.0, 600.0)}
    monkeypatch.setattr(crowd_scene, "remove_crowd", lambda client, label: 31)
    assert (await perf.daz_remove_crowd("Crowd"))["removedNodes"] == 31
    monkeypatch.setattr(crowd_scene, "remove_crowd", lambda client, label: 0)
    with pytest.raises(ToolError, match="No crowd called"):
        await perf.daz_remove_crowd("Crowd")
