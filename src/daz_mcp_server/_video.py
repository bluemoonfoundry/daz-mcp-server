"""Package a rendered PNG sequence as .mp4 or .gif with ffmpeg (dhu.15).

Local-first (decision dhu.14): when the frame folder Studio wrote is readable
here (same machine or a shared path), ffmpeg runs on those files and the video
lands next to them. Otherwise the frames are downloaded through the render
job's artifacts into a temporary folder and encoded on this machine.
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import tempfile
from typing import Any, Awaitable, Callable

from fastmcp.exceptions import ToolError

FORMATS = ("mp4", "gif")
FFMPEG_ENV = "DAZ_MCP_FFMPEG"
_TIMEOUT_SECONDS = float(os.environ.get("DAZ_MCP_FFMPEG_TIMEOUT", "600"))


def ffmpeg_path() -> str:
    """The ffmpeg executable: $DAZ_MCP_FFMPEG, else ffmpeg on PATH."""
    configured = os.environ.get(FFMPEG_ENV)
    found = configured if configured and os.path.isfile(configured) else shutil.which(
        configured or "ffmpeg")
    if not found:
        raise ToolError(
            "ffmpeg was not found. Install it (https://ffmpeg.org/download.html, or "
            "'winget install ffmpeg' on Windows) and put it on PATH, or set "
            f"{FFMPEG_ENV} to the ffmpeg executable. The PNG frames are unaffected.")
    return found


def frame_numbers(folder: str, prefix: str) -> list[int]:
    """Frame numbers of ``<prefix>_NNNN.png`` files in *folder*, sorted."""
    pattern = re.compile(rf"^{re.escape(prefix)}_(\d{{4,}})\.png$", re.I)
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return sorted(int(m.group(1)) for m in map(pattern.match, names) if m)


def _join(folder: str, name: str) -> str:
    """*folder*/*name* with the separator *folder* already uses."""
    sep = "/" if "/" in folder and "\\" not in folder else os.sep
    return folder.rstrip("/\\") + sep + name


def ffmpeg_args(ffmpeg: str, folder: str, prefix: str, start: int, fps: int,
                fmt: str, out: str) -> list[str]:
    """The ffmpeg command for one sequence."""
    args = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-framerate", str(fps), "-start_number", str(start),
            "-i", _join(folder, f"{prefix}_%04d.png")]
    if fmt == "mp4":
        # H.264 in yuv420p needs even dimensions; pad by at most one pixel.
        args += ["-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264",
                 "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    else:
        # One-pass palette: palettegen + paletteuse keeps gradients from banding.
        args += ["-filter_complex", "[0:v]split[a][b];[a]palettegen[p];[b][p]paletteuse",
                 "-loop", "0"]
    return args + [out]


async def _run(args: list[str]) -> None:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        _, err = await asyncio.wait_for(proc.communicate(), _TIMEOUT_SECONDS)
    except asyncio.TimeoutError as exc:
        proc.kill()
        raise ToolError(f"ffmpeg took longer than {_TIMEOUT_SECONDS:g}s and was stopped "
                        "(raise DAZ_MCP_FFMPEG_TIMEOUT for long sequences).") from exc
    if proc.returncode != 0:
        tail = err.decode("utf-8", "replace").strip()[-800:]
        raise ToolError(f"ffmpeg failed (exit {proc.returncode}): {tail}")


async def encode(folder: str, prefix: str, fmt: str, fps: int,
                 fetch: Callable[[str], Awaitable[list[str]]] | None = None) -> dict[str, Any]:
    """Encode ``<folder>/<prefix>_NNNN.png`` as *fmt*; see the module docstring.

    *fetch* downloads the frames into a folder it is given and returns their
    paths; it is used only when *folder* isn't readable here.
    """
    if fmt not in FORMATS:
        raise ToolError(f"format must be one of {', '.join(FORMATS)}; got {fmt!r}")
    if not 1 <= fps <= 120:
        raise ToolError("fps must be between 1 and 120")
    ffmpeg = ffmpeg_path()
    frames = frame_numbers(folder, prefix)
    if frames:
        out = _join(folder, f"{prefix}.{fmt}")
        await _run(ffmpeg_args(ffmpeg, folder, prefix, frames[0], fps, fmt, out))
        return {"format": fmt, "path": out, "frames": len(frames), "fps": fps,
                "encodedOn": "local"}
    if fetch is None:
        raise ToolError(
            f"No {prefix}_NNNN.png frames are readable in {folder!r} from this machine. "
            "If DAZ Studio runs elsewhere, pass the render's request_id so the frames "
            "can be fetched through its artifacts.")
    work = tempfile.mkdtemp(prefix="daz-mcp-frames-")
    await fetch(work)
    frames = frame_numbers(work, prefix)
    if not frames:
        raise ToolError(f"The render's artifacts had no {prefix}_NNNN.png frames.")
    out = os.path.join(work, f"{prefix}.{fmt}")
    await _run(ffmpeg_args(ffmpeg, work, prefix, frames[0], fps, fmt, out))
    return {"format": fmt, "path": out, "frames": len(frames), "fps": fps,
            "encodedOn": "fetched",
            "note": "DAZ Studio's frame folder isn't readable here, so the frames were "
                    "downloaded and the video was written on the MCP server's machine."}
