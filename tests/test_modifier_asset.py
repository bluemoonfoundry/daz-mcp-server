"""Mock tests for daz_save_modifier_asset (Bug-Katalog #37, harvested from fork 6728ebb).

The dialog itself (``_ui_automation.drive_modifier_asset_save``) needs a real
DAZ Studio window and is mocked out; these tests cover the preflight
validation, the async-only trigger, and the written-file check.
"""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio
import respx
from dazpy.aio import AsyncDazClient
from fastmcp.exceptions import ToolError

from daz_mcp_server._client import set_async_daz_client
from daz_mcp_server.tools import content
from daz_mcp_server.tools.content import _find_saved_modifier_files, daz_save_modifier_asset

BASE_URL = "http://localhost:18811"
LIB = "C:/Users/me/Documents/DAZ 3D/Studio/My Library"
UI = "daz_mcp_server.tools.content._ui_automation"
PREFLIGHT = "/scripts/vangard-modifier-asset-preflight/execute"
TRIGGER = "/scripts/vangard-trigger-modifier-asset-save/async"


def _ok(result):
    return httpx.Response(200, json={"success": True, "result": result, "output": [],
                                     "error": None})


def _async_submitted(request_id: str) -> httpx.Response:
    return httpx.Response(202, json={"request_id": request_id, "status": "queued"})


def _preflight(missing=None):
    return {
        "node": "Leather Dress",
        "nodeName": "Dress",
        "morphs": [{"name": "LD_PullDown", "label": "Pull Down", "type": "DzMorph"}],
        "missing": missing or [],
        "available": [{"name": "LD_PullDown", "label": "Pull Down", "type": "DzMorph"}],
        "contentDirectories": [LIB, "C:/Users/Public/Documents/My DAZ 3D Library"],
    }


@pytest_asyncio.fixture(autouse=True)
async def daz_client():
    async with AsyncDazClient(host="localhost", port=18811, token="") as client:
        set_async_daz_client(client)
        yield client
    set_async_daz_client(None)


@pytest.fixture
def mock_daz():
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as router:
        yield router


@pytest.fixture
def desktop_ok():
    with patch(f"{UI}.require_interactive_desktop"):
        yield


@pytest.fixture
def job_done(monkeypatch):
    wait = AsyncMock(return_value={"status": "completed", "result": {"success": True}})
    monkeypatch.setattr(content, "daz_wait_for_request", wait)
    return wait


class TestSaveModifierAsset:
    async def test_refuses_on_studio_4_before_opening_the_dialog(self, mock_daz, desktop_ok):
        mock_daz.post(PREFLIGHT).mock(
            return_value=_ok({**_preflight(), "studioVersion": "4.24.0.4"}))
        trigger = mock_daz.post(TRIGGER).mock(return_value=_async_submitted("mod-0"))
        with pytest.raises(ToolError, match="needs DAZ Studio 6"):
            await daz_save_modifier_asset("Leather Dress", ["LD_PullDown"], "v", "p",
                                          use_ui_automation=True)
        assert not trigger.called

    async def test_success(self, mock_daz, desktop_ok, job_done):
        mock_daz.post(PREFLIGHT).mock(return_value=_ok(_preflight()))
        trigger = mock_daz.post(TRIGGER).mock(return_value=_async_submitted("mod-1"))
        written = f"{LIB}/data/V/P/Dress/Morphs/blackbyte.de/Product/LD_PullDown.dsf"
        with patch(f"{UI}.drive_modifier_asset_save",
                   return_value={"baseDataPath": LIB, "ticked": ["Pull Down"]}) as drive, \
             patch.object(content, "_find_saved_modifier_files",
                          return_value={"LD_PullDown": written}):
            result = await daz_save_modifier_asset(
                "Leather Dress", ["LD_PullDown"], "blackbyte.de", "Product", base_data_path=LIB,
                use_ui_automation=True,
            )
        assert trigger.called
        assert job_done.await_args.args[0] == "mod-1"
        args = drive.call_args.args
        assert args[0] == _preflight()["morphs"]
        assert args[1:4] == ("blackbyte.de", "Product", LIB)
        assert result["success"] is True
        assert result["files"] == {"LD_PullDown": written}
        assert result["morphs"] == ["Pull Down"]

    async def test_missing_morph_fails_before_dialog(self, mock_daz, desktop_ok):
        mock_daz.post(PREFLIGHT).mock(return_value=_ok(_preflight(missing=["LD_Typo"])))
        trigger = mock_daz.post(TRIGGER).mock(return_value=_async_submitted("mod-2"))
        with patch(f"{UI}.drive_modifier_asset_save") as drive:
            with pytest.raises(ToolError, match="LD_Typo"):
                await daz_save_modifier_asset("Leather Dress", ["LD_Typo"], "v", "p")
        assert not trigger.called
        drive.assert_not_called()

    async def test_base_data_path_must_be_content_dir(self, mock_daz, desktop_ok):
        mock_daz.post(PREFLIGHT).mock(return_value=_ok(_preflight()))
        trigger = mock_daz.post(TRIGGER).mock(return_value=_async_submitted("mod-3"))
        with pytest.raises(ToolError, match="not a configured content directory"):
            await daz_save_modifier_asset(
                "Leather Dress", ["LD_PullDown"], "v", "p", base_data_path="D:/Elsewhere",
            )
        assert not trigger.called

    async def test_preflight_receives_node_and_morphs(self, mock_daz, desktop_ok):
        captured = {}

        def capture(request):
            captured.update(json.loads(request.content))
            return _ok(_preflight(missing=["x"]))

        mock_daz.post(PREFLIGHT).mock(side_effect=capture)
        with pytest.raises(ToolError):
            await daz_save_modifier_asset("Leather Dress", ["LD_PullDown"], "v", "p")
        assert captured["args"] == {"nodeLabel": "Leather Dress", "morphNames": ["LD_PullDown"]}

    async def test_no_written_file_raises(self, mock_daz, desktop_ok, job_done):
        mock_daz.post(PREFLIGHT).mock(return_value=_ok(_preflight()))
        mock_daz.post(TRIGGER).mock(return_value=_async_submitted("mod-4"))
        with patch(f"{UI}.drive_modifier_asset_save",
                   return_value={"baseDataPath": LIB, "ticked": ["Pull Down"]}), \
             patch.object(content, "_find_saved_modifier_files", return_value={}):
            with pytest.raises(ToolError, match="no new .dsf"):
                await daz_save_modifier_asset(
                    "Leather Dress", ["LD_PullDown"], "v", "p", dialog_timeout=0.5,
                    use_ui_automation=True,
                )

    async def test_empty_morph_list_rejected(self, mock_daz, desktop_ok):
        with pytest.raises(ToolError, match="at least one"):
            await daz_save_modifier_asset("Leather Dress", [], "v", "p")

    async def test_refuses_without_interactive_desktop(self, mock_daz):
        preflight = mock_daz.post(PREFLIGHT).mock(return_value=_ok(_preflight()))
        with patch(f"{UI}.require_interactive_desktop", side_effect=ToolError("locked")):
            with pytest.raises(ToolError, match="locked"):
                await daz_save_modifier_asset("Leather Dress", ["LD_PullDown"], "v", "p",
                                              use_ui_automation=True)
        assert not preflight.called


SAVE = "/scripts/vangard-save-modifier-asset/execute"


class TestHeadless:
    async def test_saves_into_the_assets_content_dir(self, mock_daz, tmp_path):
        lib = str(tmp_path)
        mock_daz.post(PREFLIGHT).mock(return_value=_ok(
            {**_preflight(), "isSavedAsset": True, "assetContentDir": lib}))
        morph_dir = tmp_path / "data" / "V" / "P" / "Dress" / "Morphs" / "me" / "Mine"

        def save(request):
            morph_dir.mkdir(parents=True)
            (morph_dir / "LD_PullDown.dsf").write_text("{}")
            save.args = json.loads(request.content)["args"]
            return _ok({"success": True, "node": "Leather Dress"})

        mock_daz.post(SAVE).mock(side_effect=save)
        trigger = mock_daz.post(TRIGGER)
        r = await daz_save_modifier_asset("Leather Dress", ["Pull Down"], "me", "Mine",
                                          compress=False)
        assert save.args["baseDataPath"] == lib and save.args["morphNames"] == ["LD_PullDown"]
        assert save.args["compress"] is False and save.args["forceUniqueIds"] is False
        assert r["files"]["LD_PullDown"].endswith("LD_PullDown.dsf")
        assert not trigger.called

    async def test_refuses_a_node_not_from_a_saved_asset(self, mock_daz):
        mock_daz.post(PREFLIGHT).mock(return_value=_ok(
            {**_preflight(), "isSavedAsset": False, "assetFile": ""}))
        save = mock_daz.post(SAVE)
        with pytest.raises(ToolError, match="daz_save_prop_asset first"):
            await daz_save_modifier_asset("Leather Dress", ["LD_PullDown"], "v", "p")
        assert not save.called

    async def test_headless_works_on_studio_4_without_a_desktop(self, mock_daz, tmp_path):
        mock_daz.post(PREFLIGHT).mock(return_value=_ok(
            {**_preflight(), "studioVersion": "4.24.0.4", "isSavedAsset": True,
             "assetContentDir": "Z:/not/on/this/machine"}))
        mock_daz.post(SAVE).mock(return_value=_ok({"success": True}))
        with patch(f"{UI}.require_interactive_desktop", side_effect=ToolError("locked")):
            r = await daz_save_modifier_asset("Leather Dress", ["LD_PullDown"], "v", "p")
        assert r["success"] and r["files"] is None


class TestFindSavedModifierFiles:
    def test_finds_new_file_by_name_or_label(self, tmp_path):
        morph_dir = tmp_path / "data" / "Vend" / "Prod" / "Item" / "Morphs" / "me" / "Mine"
        morph_dir.mkdir(parents=True)
        (morph_dir / "LD_PullDown.dsf").write_text("{}")
        (morph_dir / "Labelled.dsf").write_text("{}")
        morphs = [{"name": "LD_PullDown", "label": "Pull Down"},
                  {"name": "internal", "label": "Labelled"},
                  {"name": "absent", "label": "absent"}]
        found = _find_saved_modifier_files(str(tmp_path), "me", "Mine", morphs, since=0)
        assert set(found) == {"LD_PullDown", "internal"}
        assert found["internal"].endswith("Labelled.dsf")

    def test_ignores_files_older_than_the_save(self, tmp_path):
        morph_dir = tmp_path / "data" / "V" / "P" / "I" / "Morphs" / "me" / "Mine"
        morph_dir.mkdir(parents=True)
        (morph_dir / "Old.dsf").write_text("{}")
        found = _find_saved_modifier_files(str(tmp_path), "me", "Mine",
                                           [{"name": "Old", "label": "Old"}], since=9e12)
        assert not found


POSE = "/scripts/vangard-save-pose-preset/execute"


class TestSavePosePreset:
    async def test_payload_and_stats(self, mock_daz, tmp_path):
        import gzip as _gzip

        from daz_mcp_server.tools.content import daz_save_pose_preset

        duf = tmp_path / "Walk.duf"

        def save(request):
            save.args = json.loads(request.content)["args"]
            doc = {"scene": {"animations": [{"url": "a", "keys": [[0, 1], [1, 2]]},
                                            {"url": "b", "keys": [[0, 3]]}]}}
            duf.write_bytes(_gzip.compress(json.dumps(doc).encode()))
            return _ok({"success": True, "figure": "G8F", "outputPath": duf.as_posix()})

        mock_daz.post(POSE).mock(side_effect=save)
        r = await daz_save_pose_preset("G8F", str(tmp_path / "Walk.json"), start_frame=0,
                                       end_frame=10)
        assert save.args["outputPath"].endswith("Walk.duf")
        assert save.args["startFrame"] == 0 and save.args["endFrame"] == 10
        assert save.args["overwrite"] is False and "compressOutput" not in save.args
        assert (r["channels"], r["animatedChannels"], r["maxKeys"]) == (2, 1, 2)

    async def test_bad_range_refused_before_studio(self, mock_daz):
        from daz_mcp_server.tools.content import daz_save_pose_preset

        route = mock_daz.post(POSE)
        with pytest.raises(ToolError, match="before start_frame"):
            await daz_save_pose_preset("G8F", "C:/x.duf", start_frame=5, end_frame=2)
        assert not route.called

    async def test_empty_preset_raises(self, mock_daz, tmp_path):
        from daz_mcp_server.tools.content import daz_save_pose_preset

        duf = tmp_path / "Empty.duf"

        def save(_request):
            duf.write_text(json.dumps({"scene": {"animations": []}}))
            return _ok({"success": True, "figure": "G8F", "outputPath": duf.as_posix()})

        mock_daz.post(POSE).mock(side_effect=save)
        with pytest.raises(ToolError, match="no channels"):
            await daz_save_pose_preset("G8F", str(duf), current_frame_only=True)
