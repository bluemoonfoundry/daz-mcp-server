"""Unit tests (no Studio) for the scene tools on dazpy: daz_scene_info,
daz_load_file (replace), daz_get_node_hierarchy and the checkpoint tools
(daz-mcp-server-14w)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from dazpy import UndoStatus
from dazpy.exceptions import NodeNotFoundError
from fastmcp.exceptions import ToolError

from daz_mcp_server.tools import scene as scene_tools
from daz_mcp_server.tools import utility

OVERVIEW = {
    "scene_file": "C:/scenes/test.duf", "selected_node": "Genesis 9",
    "figures": [{"name": "Genesis9", "label": "Genesis 9", "type": "DzFigure"}],
    "cameras": [{"name": "Camera", "label": "Camera"}],
    "lights": [], "total_nodes": 140,
}


class FakeState:
    captured = 0

    def __init__(self):
        self.skeleton_poses = {"Genesis9": object(), "Genesis9Eyes": object()}
        self.camera_transforms = {"Camera": {}}
        self.light_transforms = {}

    @classmethod
    def capture(cls, scene):
        cls.captured += 1
        return cls()

    def apply(self, scene):
        return {"restored": ["Genesis9", "Camera"], "skipped": [], "errors": [],
                "complete": True, "backup": None}


class FakeScene:
    def __init__(self):
        self.loads = []
        self.hier_calls = []

    def overview(self):
        return dict(OVERVIEW)

    def load(self, path, *, replace=False):
        self.loads.append((path, replace))

    def resolve_node(self, ref):
        if ref != "Genesis 9":
            raise NodeNotFoundError(f"Node not found: {ref!r}")
        calls = self.hier_calls

        def hierarchy(max_depth=None):
            calls.append(max_depth)
            return {"node": "Genesis 9", "total_descendants": 1,
                    "hierarchy": {"label": "Genesis 9", "name": "Genesis9", "type": "DzFigure",
                                  "element_id": 5,
                                  "children": [{"label": "Hip", "name": "hip", "type": "DzBone",
                                                "element_id": 6}]}}
        return SimpleNamespace(hierarchy=hierarchy)


@pytest.fixture()
def scene(monkeypatch):
    s = FakeScene()
    monkeypatch.setattr(scene_tools, "get_scene", lambda: s)
    monkeypatch.setattr(scene_tools, "DazSceneState", FakeState)
    monkeypatch.setattr(scene_tools, "_CHECKPOINTS", {})
    return s


async def test_scene_info_keeps_camel_case_shape(scene):
    r = await scene_tools.daz_scene_info()
    assert r == {"sceneFile": "C:/scenes/test.duf", "selectedNode": "Genesis 9",
                 "figures": OVERVIEW["figures"], "cameras": OVERVIEW["cameras"],
                 "lights": [], "totalNodes": 140}


async def test_load_file_replace(scene):
    r = await scene_tools.daz_load_file("C:/scenes/a.duf", merge=False)
    assert scene.loads == [("C:/scenes/a.duf", True)]
    assert r == {"success": True, "file": "C:/scenes/a.duf"}


async def test_hierarchy_default_depth_and_element_ids(scene):
    r = await scene_tools.daz_get_node_hierarchy("Genesis 9")
    assert scene.hier_calls == [10]
    assert r["totalDescendants"] == 1
    assert r["hierarchy"]["elementID"] == 5
    assert r["hierarchy"]["children"][0] == {"label": "Hip", "name": "hip", "type": "DzBone",
                                             "elementID": 6}


async def test_hierarchy_zero_is_unlimited(scene):
    await scene_tools.daz_get_node_hierarchy("Genesis 9", max_depth=0)
    assert scene.hier_calls == [0]


async def test_hierarchy_requires_node(scene):
    with pytest.raises(ToolError, match="node_label"):
        await scene_tools.daz_get_node_hierarchy()


async def test_checkpoint_round_trip(scene):
    saved = await scene_tools.daz_save_scene_state("before")
    assert saved["checkpoint_name"] == "before" and saved["node_count"] == 3
    listed = await scene_tools.daz_list_checkpoints()
    assert listed["count"] == 1 and listed["checkpoints"][0]["node_count"] == 3
    restored = await scene_tools.daz_restore_scene_state("before")
    assert restored["checkpoint_name"] == "before"
    assert restored["restored"] == ["Genesis9", "Camera"] and restored["complete"] is True


async def test_restore_unknown_checkpoint(scene):
    with pytest.raises(ToolError, match="not found"):
        await scene_tools.daz_restore_scene_state("nope")


# ---------------------------------------------------------------------------
# daz_undo (a4m.20)
# ---------------------------------------------------------------------------

class FakeUndoScene:
    """Records the dazpy undo calls daz_undo makes (on DazScene, dazpy 8pwm)."""

    def __init__(self):
        self.calls = []

    def undo_last(self, steps):
        self.calls.append(("undo", steps))
        return ["Set Pose", "Add Camera"][:steps]

    def redo_last(self, steps):
        self.calls.append(("redo", steps))
        return ["Set Pose", "Add Camera"][:steps]

    def undo_status(self):
        self.calls.append(("status",))
        return UndoStatus(can_undo=True, can_redo=True, undo_caption="Move Genesis 9",
                          redo_caption="Add Light", undo_steps=4, redo_steps=1)


@pytest.fixture()
def undo_scene(monkeypatch):
    s = FakeUndoScene()
    monkeypatch.setattr(scene_tools, "get_scene", lambda: s)
    return s


async def test_undo_steps_back_and_reports_captions(undo_scene):
    r = await scene_tools.daz_undo(2)
    assert undo_scene.calls == [("undo", 2), ("status",)]
    assert r["undone"] == ["Set Pose", "Add Camera"] and "redone" not in r
    assert r["next_undo"] == "Move Genesis 9" and r["next_redo"] == "Add Light"
    assert r["undo_steps"] == 4 and r["redo_steps"] == 1


async def test_redo_and_status_only(undo_scene):
    r = await scene_tools.daz_undo(1, redo=True)
    assert undo_scene.calls[0] == ("redo", 1)
    assert r["redone"] == ["Set Pose"]
    r = await scene_tools.daz_undo(0)
    assert r["undone"] == [] and r["can_undo"] is True


@pytest.mark.parametrize("steps", [-1, 51])
async def test_undo_rejects_out_of_range_steps(undo_scene, steps):
    with pytest.raises(ToolError, match="steps"):
        await scene_tools.daz_undo(steps)
    assert undo_scene.calls == []


# --- daz_load_file(dismiss_missing_files=True) (daz-mcp-server-949.10) ---

async def test_load_file_dismisses_missing_files_on_request(scene, monkeypatch, tmp_path):
    log = tmp_path / "log.txt"
    log.write_text("old: Could not resolve: /stale.jpg\n")
    client = SimpleNamespace(execute=lambda js: SimpleNamespace(value=str(log)))
    monkeypatch.setattr(scene_tools, "get_daz_client", lambda: client)

    async def driver(work):
        result = await work
        with log.open("a") as fh:
            fh.write("Begin asset load (merge): /x.duf\n"
                     "[WARNING] :: Could not resolve: /Runtime/Textures/a.jpg\n"
                     "Finished asset load (merge): /x.duf\n"
                     "[WARNING] :: Could not resolve: /Runtime/Textures/late.jpg\n")
        return result, 2

    monkeypatch.setattr(scene_tools._ui_automation, "run_with_missing_files_driver", driver)
    r = await scene_tools.daz_load_file("C:/x.duf", dismiss_missing_files=True)
    assert scene.loads == [("C:/x.duf", False)]  # merge: load(path)
    assert r == {"success": True, "file": "C:/x.duf", "dialogs_dismissed": 2,
                 "missing_files": ["/Runtime/Textures/a.jpg"]}


async def test_load_file_default_never_starts_the_driver(scene, monkeypatch):
    async def driver(work):  # pragma: no cover - must not run
        raise AssertionError("driver started")

    monkeypatch.setattr(scene_tools._ui_automation, "run_with_missing_files_driver", driver)
    r = await scene_tools.daz_load_file("C:/x.duf")
    assert r == {"success": True, "file": "C:/x.duf"}


async def test_load_file_dismiss_refused_without_ui_automation(scene, monkeypatch, tmp_path):
    client = SimpleNamespace(execute=lambda js: SimpleNamespace(value=str(tmp_path / "log.txt")))
    monkeypatch.setattr(scene_tools, "get_daz_client", lambda: client)
    monkeypatch.setattr(scene_tools._ui_automation, "_PYWINAUTO_AVAILABLE", False)
    with pytest.raises(ToolError, match="pywinauto"):
        await scene_tools.daz_load_file("C:/x.duf", dismiss_missing_files=True)
    assert scene.loads == []  # refused before anything was loaded


def test_missing_file_prompt_never_presses_enter(monkeypatch):
    from daz_mcp_server import _ui_automation as ua

    acts = []
    monkeypatch.setattr(ua, "Application", None, raising=False)  # UIA unavailable: Qt 4
    monkeypatch.setattr(ua, "_close_dialog", lambda h: acts.append(("close", h)))
    monkeypatch.setattr(ua, "_post_enter", lambda h: acts.append(("enter", h)))
    ua._dismiss_missing_file_prompt(1, "Missing File")   # per-file box: Locate... may be default
    ua._dismiss_missing_file_prompt(2, "Missing Files")  # summary: Enter accepts it
    assert acts == [("close", 1), ("enter", 2)]
