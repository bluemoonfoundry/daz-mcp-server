"""ffmpeg packaging of rendered frames (dhu.15): daz_encode_frames and
daz_render_animation(video=...), with ffmpeg mocked."""
from __future__ import annotations

import os

import pytest
from fastmcp.exceptions import ToolError

from daz_mcp_server import _video
from daz_mcp_server.tools import render


@pytest.fixture
def ffmpeg(monkeypatch):
    """Record ffmpeg commands instead of running them."""
    calls = []

    async def fake_run(args):
        calls.append(args)
        with open(args[-1], "wb") as fh:
            fh.write(b"video")

    monkeypatch.setattr(_video, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(_video, "_run", fake_run)
    return calls


def _frames(folder, prefix="frame", numbers=(10, 11, 12)):
    for n in numbers:
        (folder / f"{prefix}_{n:04d}.png").write_bytes(b"png")


async def test_mp4_runs_locally_next_to_the_frames(tmp_path, ffmpeg):
    _frames(tmp_path)
    (tmp_path / "frame_notes.txt").write_text("ignored")
    out = await render.daz_encode_frames(str(tmp_path), fps=30)
    assert out["encodedOn"] == "local" and out["frames"] == 3 and out["fps"] == 30
    assert out["path"] == os.path.join(str(tmp_path), "frame.mp4")
    args = ffmpeg[0]
    assert args[args.index("-start_number") + 1] == "10"
    assert args[args.index("-framerate") + 1] == "30"
    assert args[args.index("-pix_fmt") + 1] == "yuv420p"
    assert "libx264" in args
    assert args[args.index("-i") + 1].endswith("frame_%04d.png")


async def test_gif_uses_a_palette(tmp_path, ffmpeg):
    _frames(tmp_path, "shot")
    out = await render.daz_encode_frames(str(tmp_path), "shot", video="gif")
    assert out["path"].endswith("shot.gif")
    graph = ffmpeg[0][ffmpeg[0].index("-filter_complex") + 1]
    assert "palettegen" in graph and "paletteuse" in graph


async def test_forward_slash_folders_keep_their_separator(tmp_path, ffmpeg):
    _frames(tmp_path)
    folder = str(tmp_path).replace("\\", "/")
    out = await render.daz_encode_frames(folder)
    assert out["path"] == folder + "/frame.mp4"


async def test_unreadable_folder_fetches_the_artifacts(tmp_path, ffmpeg, monkeypatch):
    fetched = {}

    def fetcher(request_id):
        async def fetch(folder):
            fetched["id"] = request_id
            for n in (0, 1):
                with open(os.path.join(folder, f"frame_{n:04d}.png"), "wb") as fh:
                    fh.write(b"png")
            return []
        return fetch

    monkeypatch.setattr(render, "_artifact_fetcher", fetcher)
    out = await render.daz_encode_frames(str(tmp_path / "missing"), request_id="rnd-9")
    assert fetched["id"] == "rnd-9"
    assert out["encodedOn"] == "fetched" and out["frames"] == 2
    assert os.path.exists(out["path"])


async def test_unreadable_folder_without_request_id_says_what_to_pass(tmp_path, ffmpeg):
    with pytest.raises(ToolError, match="request_id"):
        await render.daz_encode_frames(str(tmp_path / "missing"))


async def test_missing_ffmpeg_is_explained(tmp_path, monkeypatch):
    monkeypatch.delenv(_video.FFMPEG_ENV, raising=False)
    monkeypatch.setattr(_video.shutil, "which", lambda name: None)
    _frames(tmp_path)
    with pytest.raises(ToolError, match="ffmpeg was not found.*DAZ_MCP_FFMPEG"):
        await render.daz_encode_frames(str(tmp_path))


def test_ffmpeg_env_override(tmp_path, monkeypatch):
    exe = tmp_path / "my-ffmpeg.exe"
    exe.write_bytes(b"")
    monkeypatch.setenv(_video.FFMPEG_ENV, str(exe))
    assert _video.ffmpeg_path() == str(exe)


@pytest.mark.parametrize("kwargs, match", [
    ({"video": "avi"}, "mp4, gif"),
    ({"fps": 0}, "fps"),
])
async def test_encode_validation(tmp_path, ffmpeg, kwargs, match):
    _frames(tmp_path)
    with pytest.raises(ToolError, match=match):
        await render.daz_encode_frames(str(tmp_path), **kwargs)


async def test_ffmpeg_failure_reports_its_stderr(tmp_path, monkeypatch):
    monkeypatch.setattr(_video, "ffmpeg_path", lambda: "ffmpeg")

    class Proc:
        returncode = 1

        async def communicate(self):
            return b"", b"Invalid data found when processing input"

    async def fake_exec(*args, **kwargs):
        return Proc()

    monkeypatch.setattr(_video.asyncio, "create_subprocess_exec", fake_exec)
    _frames(tmp_path)
    with pytest.raises(ToolError, match="exit 1.*Invalid data"):
        await render.daz_encode_frames(str(tmp_path))


# --- daz_render_animation(video=...) ---------------------------------------------

@pytest.fixture
def anim(monkeypatch, tmp_path):
    async def submit(output_dir, start, end, prefix, camera, key=None):
        _frames(tmp_path, prefix, range(start, end + 1))
        return {"request_id": "rnd-a", "pattern": os.path.join(output_dir, f"{prefix}_{{frame}}.png"),
                "frames": {"start": start, "end": end}}

    async def wait(request_id, poll_interval_seconds=2.0):
        return {"status": "completed"}

    monkeypatch.setattr(render, "_submit_animation", submit)
    monkeypatch.setattr(render, "daz_wait_for_request", wait)
    return tmp_path


async def test_render_animation_packages_video(anim, ffmpeg):
    out = await render.daz_render_animation(str(anim), 0, 3, video="gif", fps=12)
    assert out["total"] == 4
    assert out["video"]["format"] == "gif" and out["video"]["frames"] == 4


async def test_render_animation_without_video_runs_no_ffmpeg(anim, ffmpeg):
    out = await render.daz_render_animation(str(anim), 0, 1)
    assert "video" not in out and ffmpeg == []


async def test_render_animation_video_needs_wait(anim, ffmpeg):
    with pytest.raises(ToolError, match="daz_encode_frames"):
        await render.daz_render_animation(str(anim), 0, 1, wait=False, video="mp4")


async def test_render_animation_checks_ffmpeg_before_rendering(anim, monkeypatch):
    submitted = []

    def missing():
        raise ToolError("ffmpeg was not found")

    monkeypatch.setattr(_video, "ffmpeg_path", missing)
    monkeypatch.setattr(render, "_submit_animation",
                        lambda *a, **k: submitted.append(a))
    with pytest.raises(ToolError, match="ffmpeg"):
        await render.daz_render_animation(str(anim), 0, 1, video="mp4")
    assert submitted == []
