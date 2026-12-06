"""daz_render cull_offscreen (dhu.16): hide meshes outside the camera, restore after."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ToolError

from daz_mcp_server.tools import render


class _FakeScene:
    def __init__(self, hidden=("Crate", "Barrel")):
        self.calls: list[tuple] = []
        self.hidden = tuple(hidden)
        self.restore_fails = False

    def viewport_camera(self):
        return SimpleNamespace(label="Main")

    def camera_info(self):
        return [SimpleNamespace(label="Main"), SimpleNamespace(label="Side")]

    def set_viewport_camera(self, label):
        self.calls.append(("viewport", label))

    def cull_offscreen(self, camera, *, margin, resolution):
        self.calls.append(("cull", camera, margin, resolution))
        return SimpleNamespace(token=f"tok-{camera}", camera=camera or "Main",
                               hidden=self.hidden, considered=5, margin=margin)

    def restore_culled(self, token=None, *, keep_tokens=()):
        if token is not None and self.restore_fails:
            raise RuntimeError("Studio went away")
        self.calls.append(("restore", token, tuple(keep_tokens)))
        return list(self.hidden)


@pytest.fixture
def fake(monkeypatch):
    scene = _FakeScene()
    submitted: list[dict] = []
    state = SimpleNamespace(outcome="completed")

    async def fake_execute_render(params, key=None):
        submitted.append(params)
        scene.calls.append(("render", params.get("camera")))
        return {"request_id": f"rnd-{len(submitted)}"}

    async def fake_wait(request_id, poll_interval_seconds=5.0, timeout_seconds=None):
        if state.outcome == "failed":
            raise ToolError("Async request failed: boom")
        if state.outcome == "still_running":
            raise render.StillRunningError(request_id, "running", 300)
        return {"status": state.outcome}

    monkeypatch.setattr(render, "get_scene", lambda: scene)
    monkeypatch.setattr(render, "_execute_render", fake_execute_render)
    monkeypatch.setattr(render, "daz_wait_for_request", fake_wait)
    monkeypatch.setattr(render, "_PENDING_CULLS", {})
    return SimpleNamespace(scene=scene, submitted=submitted, state=state)


def _kinds(scene):
    return [c[0] for c in scene.calls]


async def test_cull_hides_before_and_restores_after(fake):
    out = await render.daz_render("C:/r/a.png", 1920, 1080, "Side", cull_offscreen=True,
                                  cull_margin=0.3)
    assert _kinds(fake.scene) == ["restore", "cull", "render", "restore", "viewport"]
    assert fake.scene.calls[0] == ("restore", None, ())  # leftovers first
    assert fake.scene.calls[1] == ("cull", "Side", 0.3, (1920, 1080))
    assert fake.scene.calls[3] == ("restore", "tok-Side", ())
    assert out["culled"] == {"camera": "Side", "hiddenCount": 2, "hidden": ["Crate", "Barrel"],
                             "considered": 5, "margin": 0.3}
    assert "cull" not in str(fake.submitted)  # nothing extra goes to /render


async def test_no_cull_by_default(fake):
    out = await render.daz_render("C:/r/a.png")
    assert _kinds(fake.scene) == ["render"]
    assert "culled" not in out


async def test_restored_when_the_render_fails(fake):
    fake.state.outcome = "failed"
    with pytest.raises(ToolError, match="boom"):
        await render.daz_render("C:/r/a.png", cull_offscreen=True)
    assert fake.scene.calls[-1] == ("restore", "tok-None", ())


async def test_restored_when_the_render_is_cancelled(fake):
    fake.state.outcome = "cancelled"
    await render.daz_render("C:/r/a.png", cull_offscreen=True)
    assert fake.scene.calls[-1] == ("restore", "tok-None", ())


async def test_still_running_defers_the_restore_until_the_request_ends(fake, monkeypatch):
    fake.state.outcome = "still_running"
    with pytest.raises(render.StillRunningError):
        await render.daz_render("C:/r/a.png", camera="Side", cull_offscreen=True)
    assert render._PENDING_CULLS == {"rnd-1": "tok-Side"}
    assert ("restore", "tok-Side", ()) not in fake.scene.calls
    assert ("viewport", "Main") not in fake.scene.calls  # scene stays locked

    class _Client:
        async def get_request_result(self, request_id, wait, wait_timeout):
            return {"status": "completed", "request_id": request_id}
    monkeypatch.setattr(render, "get_async_daz_client", lambda: _Client())
    await render.daz_get_request_result("rnd-1", wait=False)
    assert fake.scene.calls[-1] == ("restore", "tok-Side", ())
    assert render._PENDING_CULLS == {}


async def test_next_cull_keeps_a_pending_render_hidden(fake):
    render._PENDING_CULLS["rnd-9"] = "tok-old"
    await render.daz_render("C:/r/a.png", cull_offscreen=True)
    assert fake.scene.calls[0] == ("restore", None, ("tok-old",))


async def test_a_failed_restore_is_a_warning_not_a_lost_render(fake):
    fake.scene.restore_fails = True
    out = await render.daz_render("C:/r/a.png", cull_offscreen=True)
    assert out["success"] is True
    assert "next culled render restores" in out["cullWarning"]


async def test_nothing_hidden_means_no_restore(fake):
    fake.scene.hidden = ()
    out = await render.daz_render("C:/r/a.png", cull_offscreen=True)
    assert _kinds(fake.scene) == ["restore", "cull", "render"]
    assert out["culled"]["hiddenCount"] == 0


async def test_long_hidden_lists_are_truncated(fake):
    fake.scene.hidden = tuple(f"Rock {i}" for i in range(80))
    out = await render.daz_render("C:/r/a.png", cull_offscreen=True)
    assert out["culled"]["hiddenCount"] == 80
    assert len(out["culled"]["hidden"]) == render._CULL_LABELS_SHOWN
    assert out["culled"]["hiddenTruncated"] is True


async def test_with_camera_and_batch_pass_the_cull_through(fake, tmp_path):
    out = await render.daz_render_with_camera("Side", "C:/r/a.png", cull_offscreen=True)
    assert out["culled"]["camera"] == "Side"
    fake.scene.calls.clear()
    batch = await render.daz_batch_render_cameras(["Main", "Side", "Nope"], str(tmp_path),
                                                  cull_offscreen=True)
    culls = [c[1] for c in fake.scene.calls if c[0] == "cull"]
    assert culls == ["Main", "Side"]  # one cull per camera rendered
    assert [r["culled"]["camera"] for r in batch["rendered"]] == ["Main", "Side"]


@pytest.mark.parametrize("call, match", [
    (lambda: render.daz_render("C:/r/a.png", wait=False, cull_offscreen=True), "wait=True"),
    (lambda: render.daz_render("C:/r/a.png", cull_offscreen=True, cull_margin=3), "0-2"),
    (lambda: render.daz_batch_render_cameras(["Main"], "C:/r", wait=False,
                                             cull_offscreen=True), "wait=True"),
])
async def test_validation(fake, call, match):
    with pytest.raises(ToolError, match=match):
        await call()
    assert fake.scene.calls == []
