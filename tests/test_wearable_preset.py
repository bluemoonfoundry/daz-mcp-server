"""Mock tests for daz_save_wearable_preset: the headless default (TestHeadless)
and the use_ui_automation=True dialog path (TestSaveWearablePreset).

For the dialog path only the tool's own orchestration is under test here: firing the async
DazScript trigger, requiring pywinauto, and delegating the dialog-driving
work to ``_ui_automation.drive_wearable_preset_save``. The Windows UI
Automation internals of that function are exercised live only (see
SKILL_DAZSCRIPT.md) — they have no meaningful mock-test surface, same as
the fork commit that introduced them shipped none.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
import respx
import httpx

from fastmcp.exceptions import ToolError

from dazpy.aio import AsyncDazClient
from daz_mcp_server._client import set_async_daz_client
from daz_mcp_server.tools import content

BASE_URL = "http://localhost:18811"


@pytest_asyncio.fixture(autouse=True)
async def daz_client():
    """Provide the protocol client (respx patches its internal transport)."""
    # check_version=False keeps the version probe out of the recorded calls.
    async with AsyncDazClient(
        host="localhost", port=18811, token="", check_version=False
    ) as client:
        set_async_daz_client(client)
        yield client
    set_async_daz_client(None)


@pytest.fixture
def mock_daz():
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as router:
        router.get("/capabilities").mock(
            return_value=httpx.Response(200, json={"studio": {"version": "6.26"}}))
        yield router


class TestSaveWearablePreset:
    async def test_successful_save(self, mock_daz, monkeypatch):
        mock_daz.post("/scripts/vangard-trigger-wearable-save/async").mock(
            return_value=httpx.Response(200, json={"request_id": "req-1"})
        )
        monkeypatch.setattr(content._ui_automation, "_require_pywinauto", lambda: None)
        driven: dict = {}

        def fake_drive(output_path, dialog_timeout, **options):
            driven["output_path"] = output_path
            driven["dialog_timeout"] = dialog_timeout
            driven["options"] = options
            return {"success": True, "outputPath": output_path}

        monkeypatch.setattr(
            content._ui_automation, "drive_wearable_preset_save", fake_drive
        )

        result = await content.daz_save_wearable_preset(
            "Genesis 8 Female", "C:/Library/Presets/Wearables/My Hair.duf",
            use_ui_automation=True)

        assert result == {
            "success": True,
            "outputPath": "C:/Library/Presets/Wearables/My Hair.duf",
        }
        assert driven["options"] == {"overwrite": False, "include_pose": False,
                                     "pose_selection": "modified",
                                     "include_simulation_data": True, "compress": True}
        assert driven["output_path"] == "C:/Library/Presets/Wearables/My Hair.duf"
        assert driven["dialog_timeout"] == 30.0
        trigger_call = next(c for c in mock_daz.calls if c.request.method == "POST")
        assert trigger_call.request.content
        import json as _json

        assert _json.loads(trigger_call.request.content) == {
            "args": {"figureLabel": "Genesis 8 Female"}
        }

    async def test_custom_dialog_timeout_forwarded(self, mock_daz, monkeypatch):
        mock_daz.post("/scripts/vangard-trigger-wearable-save/async").mock(
            return_value=httpx.Response(200, json={"request_id": "req-2"})
        )
        monkeypatch.setattr(content._ui_automation, "_require_pywinauto", lambda: None)
        driven: dict = {}

        def fake_drive(output_path, dialog_timeout, **options):
            driven["dialog_timeout"] = dialog_timeout
            return {"success": True, "outputPath": output_path}

        monkeypatch.setattr(
            content._ui_automation, "drive_wearable_preset_save", fake_drive
        )

        await content.daz_save_wearable_preset(
            "Genesis 8 Female", "C:/out.duf", dialog_timeout=60.0, use_ui_automation=True)

        assert driven["dialog_timeout"] == 60.0

    async def test_requires_pywinauto(self, mock_daz, monkeypatch):
        def raise_missing():
            raise ToolError("pywinauto/pywin32 required")

        monkeypatch.setattr(content._ui_automation, "_require_pywinauto", raise_missing)

        with pytest.raises(ToolError, match="pywinauto"):
            await content.daz_save_wearable_preset("Genesis 8 Female", "C:/out.duf",
                                                   use_ui_automation=True)

        assert not mock_daz.calls

    async def test_trigger_failure_propagates(self, mock_daz, monkeypatch):
        mock_daz.post("/scripts/vangard-trigger-wearable-save/async").mock(
            return_value=httpx.Response(503)
        )
        monkeypatch.setattr(content._ui_automation, "_require_pywinauto", lambda: None)

        with pytest.raises(ToolError, match="HTTP 503"):
            await content.daz_save_wearable_preset("Genesis 8 Female", "C:/out.duf",
                                                   use_ui_automation=True)

    async def test_resave_options_reach_the_driver(self, mock_daz, monkeypatch, tmp_path):
        """Ruris Studio's re-save: overwrite + pose (modified only) + file options."""
        mock_daz.post("/scripts/vangard-trigger-wearable-save/async").mock(
            return_value=httpx.Response(200, json={"request_id": "req-9"}))
        monkeypatch.setattr(content._ui_automation, "_require_pywinauto", lambda: None)
        seen = {}
        monkeypatch.setattr(content._ui_automation, "drive_wearable_preset_save",
                            lambda path, timeout, **o: seen.update(o) or {"success": True})
        existing = tmp_path / "Heels.duf"
        existing.write_text("{}")
        await content.daz_save_wearable_preset("Genesis 9", str(existing), overwrite=True, use_ui_automation=True,
                                               include_pose=True, compress=False)
        assert seen == {"overwrite": True, "include_pose": True, "pose_selection": "modified",
                        "include_simulation_data": True, "compress": False}

    async def test_existing_file_refused_without_overwrite(self, mock_daz, monkeypatch, tmp_path):
        # CI runs on Linux without pywinauto; the check under test comes after it.
        monkeypatch.setattr(content._ui_automation, "_require_pywinauto", lambda: None)
        trigger = mock_daz.post("/scripts/vangard-trigger-wearable-save/async")
        existing = tmp_path / "Heels.duf"
        existing.write_text("{}")
        with pytest.raises(ToolError, match="overwrite=True"):
            await content.daz_save_wearable_preset("Genesis 9", str(existing), use_ui_automation=True)
        assert not trigger.called

    async def test_refuses_on_studio_4_before_any_dialog(self, monkeypatch, tmp_path):
        monkeypatch.setattr(content._ui_automation, "_require_pywinauto", lambda: None)
        with respx.mock(base_url=BASE_URL, assert_all_called=False) as router:
            router.get("/capabilities").mock(
                return_value=httpx.Response(200, json={"studio": {"version": "4.24"}}))
            trigger = router.post("/scripts/vangard-trigger-wearable-save/async")
            with pytest.raises(ToolError, match="needs DAZ Studio 6"):
                await content.daz_save_wearable_preset("Genesis 9", str(tmp_path / "x.duf"),
                                                       use_ui_automation=True)
            assert not trigger.called



class TestHeadless:
    async def test_default_saves_headless_then_renders_thumbnail(self, mock_daz):
        save = mock_daz.post("/scripts/vangard-save-wearable-preset/execute").mock(
            return_value=httpx.Response(200, json={"success": True, "result": {
                "success": True, "figure": "Genesis 9", "outputPath": "D:/Lib/Shoes.duf",
                "items": ["Heels"], "overwrote": False, "poseProperties": 2}}))
        thumb = mock_daz.post("/scripts/vangard-render-asset-thumbnail/execute").mock(
            return_value=httpx.Response(200, json={"success": True, "result": {
                "success": True, "files": [{"path": "D:/Lib/Shoes.duf.png", "size": 91}]}}))
        r = await content.daz_save_wearable_preset(
            "Genesis 9", "D:/Lib/Shoes.duf", items=["Heels"], include_pose=True)
        import json as _json

        args = _json.loads(save.calls[0].request.content)["args"]
        assert args["items"] == ["Heels"] and args["includePose"] is True
        assert args["poseSelection"] == "modified" and args["overwrite"] is False
        assert _json.loads(thumb.calls[0].request.content)["args"]["nodeLabels"] == ["Heels"]
        assert r["thumbnails"] == [{"path": "D:/Lib/Shoes.duf.png", "size": 91}]
        assert not any("/async" in str(c.request.url) for c in mock_daz.calls)

    async def test_thumbnail_failure_does_not_fail_the_save(self, mock_daz):
        mock_daz.post("/scripts/vangard-save-wearable-preset/execute").mock(
            return_value=httpx.Response(200, json={"success": True, "result": {
                "success": True, "outputPath": "D:/Lib/Shoes.duf", "items": ["Heels"]}}))
        mock_daz.post("/scripts/vangard-render-asset-thumbnail/execute").mock(
            return_value=httpx.Response(200, json={"success": False, "error": "no viewport"}))
        r = await content.daz_save_wearable_preset("Genesis 9", "D:/Lib/Shoes.duf")
        assert r["success"] and "thumbnailError" in r

    async def test_items_refused_with_ui_automation(self, mock_daz):
        with pytest.raises(ToolError, match="always bundles every item"):
            await content.daz_save_wearable_preset("Genesis 9", "D:/x.duf", items=["Heels"],
                                                   use_ui_automation=True)
