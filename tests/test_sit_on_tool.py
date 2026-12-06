"""daz_sit_on (dhu.23): wraps dazpy.seat.sit_on, stubbed where it touches Studio."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ToolError

from daz_mcp_server.tools import figure

seat = pytest.importorskip("dazpy.seat")  # released dazpy 2.19.0 has no seat module


def _result(passed=True):
    surface = seat.SeatSurface(height=45.0, center=(0.0, 45.0, 0.0), heights={(0, 0): 45.0},
                               area=1600.0, back_direction=(0.0, -1.0))
    fit = seat.FitCheck(pelvis_gap=0.4 if passed else 6.0, penetration=0.2, penetrating_vertices=0)
    plan = seat.SitPlan(yaw_degrees=0.0, forward=(0.0, 1.0), against_back=True,
                        seat_point=(0.0, 55.0, -8.0), fit=fit)
    return seat.SitResult(figure="Alice", prop="Chair", surface=surface, plan=plan, fit=fit,
                          plans=[plan])


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def fake_sit_on(scene, fig, prop, **kw):
        seen.append((scene, fig, prop, kw))
        return _result(passed=kw.get("max_gap", 2.0) >= 2.0)

    monkeypatch.setattr(seat, "sit_on", fake_sit_on)
    monkeypatch.setattr(figure, "get_scene", lambda: "SCENE")
    return seen


async def test_seats_the_figure_and_reports_the_fit(calls):
    out = await figure.daz_sit_on("Alice", "Chair")
    assert calls == [("SCENE", "Alice", "Chair",
                      {"footprint": None, "turn": True, "seat": None, "near": None,
                       "max_gap": seat.MAX_PELVIS_GAP_CM,
                       "max_penetration": seat.MAX_PENETRATION_CM,
                       "include_clothing": False, "drape_dforce": False})]
    assert out["success"] is True
    assert out["passed"] is True
    assert out["seat_point"] == [0.0, 55.0, -8.0]
    assert out["against_back"] is True
    assert out["fit_check"]["pelvis_gap"] == 0.4
    assert out["surface"]["height"] == 45.0
    assert len(out["plans"]) == 1
    assert out["seat"] == {"index": 0, "count": 1}


async def test_passes_footprint_turn_and_limits(calls):
    out = await figure.daz_sit_on("Alice", "Sofa", footprint=[-50, -40, 0, 40], turn=False,
                                  max_gap=1.0, max_penetration=0.5)
    assert calls[0][3] == {"footprint": (-50.0, -40.0, 0.0, 40.0), "turn": False,
                           "seat": None, "near": None, "max_gap": 1.0, "max_penetration": 0.5,
                           "include_clothing": False, "drape_dforce": False}
    assert out["success"] is True  # it was seated ...
    assert out["passed"] is False  # ... but outside the fit limits


async def test_passes_include_clothing(calls):
    await figure.daz_sit_on("Alice", "Sofa", include_clothing=True)
    assert calls[0][3]["include_clothing"] is True


async def test_passes_drape_dforce(calls):
    out = await figure.daz_sit_on("Alice", "Sofa", drape_dforce=True)
    assert calls[0][3]["drape_dforce"] is True
    assert "drape" in out


async def test_passes_seat_and_near(calls):
    await figure.daz_sit_on("Alice", "Sofa", seat=-1)
    await figure.daz_sit_on("Alice", "Sofa", near=[-70, 12])
    assert calls[0][3]["seat"] == -1 and calls[0][3]["near"] is None
    assert calls[1][3]["near"] == (-70.0, 12.0) and calls[1][3]["seat"] is None


async def test_bad_seat_or_near_is_refused_before_touching_studio(calls):
    with pytest.raises(ToolError, match="near"):
        await figure.daz_sit_on("Alice", "Sofa", near=[1, 2, 3])
    with pytest.raises(ToolError, match="seat or near"):
        await figure.daz_sit_on("Alice", "Sofa", seat=0, near=[1, 2])
    assert not calls


async def test_bad_footprint_is_refused_before_touching_studio(calls):
    with pytest.raises(ToolError, match="footprint"):
        await figure.daz_sit_on("Alice", "Chair", footprint=[0, 0, 10])
    with pytest.raises(ToolError, match="footprint"):
        await figure.daz_sit_on("Alice", "Chair", footprint=[10, 0, 0, 10])
    assert not calls


async def test_no_seat_surface_becomes_a_tool_error(monkeypatch):
    def fail(*_a, **_kw):
        raise ValueError("no seat surface found on 'Lamp': no flat band wide enough to sit on")

    monkeypatch.setattr(seat, "sit_on", fail)
    monkeypatch.setattr(figure, "get_scene", lambda: SimpleNamespace())
    with pytest.raises(ToolError, match="no seat surface"):
        await figure.daz_sit_on("Alice", "Lamp")
