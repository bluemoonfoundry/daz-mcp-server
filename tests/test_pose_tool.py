"""daz_pose_upper_body: thin MCP tool over dazpy's DazSkeleton.pose_upper_body (8hq)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from dazpy import POSE_GOALS
from dazpy.exceptions import NodeNotFoundError, UnsupportedRigError
from fastmcp.exceptions import ToolError

from daz_mcp_server.tools import figure
from test_workflow_profile import _profile_snapshot

GUIDE = Path(__file__).parents[1] / "src" / "daz_mcp_server" / "guides" / "posing.md"


class FakeResult:
    def __init__(self, reached=True):
        self.reached = reached

    def to_dict(self):
        out = {"figure": "Bob", "reached": self.reached, "timings_ms": {"total": 300.0}}
        if not self.reached:
            out["unreachable"] = ["left_hand"]
            out["readback"] = [{"name": "left_hand", "error_cm": 42.0, "reached": False}]
        return out


class FakeSkel:
    def __init__(self, result=None, error=None):
        self.calls = []
        self.result = result or FakeResult()
        self.error = error

    def pose_upper_body(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.result


class FakeScene:
    def __init__(self, skel):
        self.skel = skel

    def resolve_node(self, ref):
        if ref != "Bob":
            raise NodeNotFoundError(f"Node not found: {ref!r}")
        return self.skel


@pytest.fixture()
def use_skel(monkeypatch):
    def install(skel):
        monkeypatch.setattr(figure, "get_scene", lambda: FakeScene(skel))
        return skel
    return install


async def test_tool_calls_pose_upper_body_with_args(use_skel):
    skel = use_skel(FakeSkel())
    r = await figure.daz_pose_upper_body("Bob", goal="chin_in_hands", surface="Table",
                                         allow_spine=False)
    assert skel.calls == [{"goal": "chin_in_hands", "targets": None, "side": None,
                           "surface": "Table", "allow_spine": False}]
    assert r == FakeResult().to_dict()


async def test_tool_requires_goal_or_targets(use_skel):
    skel = use_skel(FakeSkel())
    with pytest.raises(ToolError) as e:
        await figure.daz_pose_upper_body("Bob")
    assert "goal" in str(e.value) and "targets" in str(e.value)
    assert not skel.calls


async def test_tool_maps_unsupported_rig_error(use_skel):
    use_skel(FakeSkel(error=UnsupportedRigError(
        "Upper-body posing supports Genesis 9 figures only. Missing: l_upperarm.")))
    with pytest.raises(ToolError, match="Genesis 9"):
        await figure.daz_pose_upper_body("Bob", goal="fold_arms")


async def test_tool_reports_unreachable_without_error(use_skel):
    use_skel(FakeSkel(result=FakeResult(reached=False)))
    r = await figure.daz_pose_upper_body(
        "Bob", targets=[{"effector": "left_hand", "at": [0, 100, 400]}])
    assert r["reached"] is False and r["unreachable"] == ["left_hand"]


def test_tool_in_compact_and_desktop():
    for profile in ("compact", "desktop"):
        assert "daz_pose_upper_body" in _profile_snapshot(profile)["tools"], profile


def test_posing_guide_lists_every_goal():
    text = GUIDE.read_text(encoding="utf-8")
    for goal in POSE_GOALS:
        assert goal in text, goal
    assert "targets" in text


class ReachSkel:
    """A skeleton with both solvers; pose_upper_body may refuse the rig."""

    def __init__(self, refuse=False):
        self.refuse = refuse
        self.pose_calls = []
        self.reach_calls = []

    def describe(self):
        return SimpleNamespace(label="Bob")

    def pose_upper_body(self, **kwargs):
        self.pose_calls.append(kwargs)
        if self.refuse:
            raise UnsupportedRigError("Upper-body posing supports Genesis 9 figures only.")
        hand = SimpleNamespace(name="left_hand", kind="position", error=0.6, reached=True)
        return SimpleNamespace(reached=True, readback=[hand],
                               changed_bones=["l_upperarm", "l_forearm"])

    def hand_to_target(self, point, *, source_anchor, max_iterations):
        self.reach_calls.append((tuple(point), source_anchor))
        return SimpleNamespace(converged=True, final_error=0.4, iterations=5,
                               chain=["lShldrBend", "lForearmBend", "lHand"])


async def test_reach_toward_uses_pose_solver_on_g9(use_skel):
    skel = use_skel(ReachSkel())
    r = await figure.daz_reach_toward("Bob", "left", 30, 120, 60)
    assert skel.pose_calls == [{"targets": [{"effector": "left_hand", "at": [30, 120, 60]}],
                                "allow_spine": False}]
    assert not skel.reach_calls
    assert r["success"] is True and r["converged"] is True
    assert r["finalError"] == 0.6
    assert r["bones"] == ["l_upperarm", "l_forearm"]


async def test_reach_toward_falls_back_on_other_rigs(use_skel):
    skel = use_skel(ReachSkel(refuse=True))
    r = await figure.daz_reach_toward("Bob", "left", 30, 120, 60)
    assert skel.reach_calls == [((30, 120, 60), "l_hand")]
    assert r["finalError"] == 0.4 and r["bones"] == ["lShldrBend", "lForearmBend", "lHand"]
