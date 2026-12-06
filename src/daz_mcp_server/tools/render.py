"""Render tools for the Vangard DAZ MCP server."""
from __future__ import annotations

import asyncio
import base64
import math
import os
import re
import time
from typing import Any

import dazpy.exceptions as daz_exc
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_context

from dazpy import DazRenderSettings
from mcp.types import ImageContent, TextContent

from .._annotations import CREATE, EDIT, READ_ONLY
from .._mcp import mcp, _execute, _execute_render, _execute_render_batch, check_idempotency_key
from .._client import get_async_daz_client, get_daz_client, get_scene
from .._errors import handle_dazpy_error, run_tool
from .. import _video
from .._render_canvases import (
    CANVAS_RESTORE, CANVAS_SETUP, DEAD_CANVAS_HINT, canvas_results, canvas_types, fetch_canvas,
    setup_error)


# One waiting tool call returns before most MCP clients' tool-call timeouts
# (often 60 s to 5 min), which would otherwise kill the call while the DAZ job
# keeps running. A wait that runs out returns the current status and a hint
# to call again.
OBSERVE_WAIT_SECONDS = 25
# How long the synchronous tools (renders, dForce simulation, recipe render)
# wait before handing back the request id of a job that is still running.
SYNC_WAIT_SECONDS = float(os.environ.get("DAZ_MCP_SYNC_WAIT_SECONDS", "300"))
# Longest single server long-poll inside one wait, so progress can be
# reported between polls.
_LONG_POLL_CHUNK_SECONDS = 5
# The server's final job states (openapi RequestStatus). ``stale`` and
# ``cancel_requested`` are not final: the script may still return.
_COMPLETED = frozenset({"completed", "completed_after_cancel_request", "completed_after_stale"})
_TERMINAL = _COMPLETED | {"failed", "cancelled"}


class StillRunningError(ToolError):
    """A synchronous wait ran out while the DAZ job keeps running."""

    def __init__(self, request_id: str, state: str, waited: float) -> None:
        super().__init__(
            f"Request {request_id} is still {state} after {waited:g}s. It keeps "
            f"running in DAZ Studio: collect it with daz_get_request_result("
            f"{request_id!r}) or daz_observe_job({request_id!r}, 'result'), or "
            "stop it with daz_cancel_request. Set DAZ_MCP_SYNC_WAIT_SECONDS to "
            "make the synchronous tools wait longer."
        )
        self.request_id = request_id
        self.state = state


def _progress_message(status: dict[str, Any]) -> str:
    """One line describing a job status, for MCP progress notifications."""
    state = status.get("status", "unknown")
    parts = [str(state)]
    if state == "queued" and status.get("queue_position") is not None:
        parts.append(f"queue position {status['queue_position']}")
    observed = (status.get("observation") or {}).get("progress") or {}
    if observed.get("phase"):
        parts.append(str(observed["phase"]))
    if status.get("progress_supported"):
        parts.append(f"{float(status.get('progress') or 0.0) * 100:.0f}%")
    if status.get("elapsed_ms") is not None:
        parts.append(f"{status['elapsed_ms'] / 1000:.0f}s elapsed")
    return ", ".join(parts)


_PROGRESS_STATE_KEY = "daz_mcp_job_progress"


class _ProgressReporter:
    """Report job status polls as MCP progress notifications.

    A job with real progress (``progress_supported``: animation renders,
    report-file jobs on Studio 6) reports a percentage; any other job reports
    seconds waited, so clients that reset their timeout on progress keep the
    call alive. Outside a tool call (no FastMCP context) it does nothing, and
    a failed notification never fails the tool.
    """

    def __init__(self) -> None:
        try:
            self._ctx: Any = get_context()
        except RuntimeError:
            self._ctx = None
        self._state: list[float] | None = None

    async def _call_state(self) -> list[float]:
        """[monotonic start, last value sent] for the current tool call.

        One call can wait for several jobs (daz_batch_render_cameras), all
        under the same progress token, so this lives in the call's
        request-scoped state rather than in each reporter.
        """
        if self._state is None:
            state = await self._ctx.get_state(_PROGRESS_STATE_KEY)
            if state is None:
                state = [time.monotonic(), -1.0]
                await self._ctx.set_state(_PROGRESS_STATE_KEY, state, serializable=False)
            self._state = state
        return self._state

    @property
    def active(self) -> bool:
        """True inside a tool call, where notifications can be sent."""
        return self._ctx is not None

    async def report(self, status: dict[str, Any]) -> None:
        """Send one notification for *status* if its progress moved forward."""
        if self._ctx is None:
            return
        try:
            state = await self._call_state()
            if status.get("progress_supported"):
                value, total = float(status.get("progress") or 0.0) * 100.0, 100.0
            else:
                value, total = time.monotonic() - state[0], None
            if value <= state[1]:  # MCP progress must increase with each notification
                return
            state[1] = value
            await self._ctx.report_progress(value, total, _progress_message(status))
        except Exception:  # pylint: disable=broad-exception-caught
            pass


def _stored_output_path() -> str:
    """Render Settings' output path, or a ToolError (Studio would open a filename dialog)."""
    path = DazRenderSettings(get_daz_client()).output_path
    if not path:
        raise ToolError("Render output path is not set. Pass output_path or call "
                        "daz_set_render_output first; otherwise Studio opens a filename dialog.")
    return path


async def _submit_animation(output_dir: str, start_frame: int | None, end_frame: int | None,
                            filename_pattern: str, camera: str | None,
                            idempotency_key: str | None = None) -> dict[str, Any]:
    """Submit an animation render (POST /render/animation) for frames start..end.

    Missing frames default to the scene's animation range, in frames (the
    old script read Scene.getAnimRange() DzTime ticks as frame numbers).
    Returns the submission plus ``pattern`` and ``frames``.
    """
    if start_frame is None or end_frame is None:
        rng = await run_tool(lambda: get_scene().anim_range())
        start_frame = rng["start"] if start_frame is None else start_frame
        end_frame = rng["end"] if end_frame is None else end_frame
    if end_frame < start_frame:
        raise ToolError(f"end_frame ({end_frame}) is before start_frame ({start_frame})")
    pattern = os.path.join(output_dir, f"{filename_pattern}_{{frame}}.png")
    check_idempotency_key(idempotency_key)
    try:
        sub = await get_async_daz_client().render_animation_submit(
            pattern, start_frame, end_frame, frame_padding=4, camera=camera or "",
            idempotency_key=idempotency_key)
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)
    return {**sub, "pattern": pattern, "frames": {"start": start_frame, "end": end_frame}}


# Frustum culls (daz_render cull_offscreen) whose render was still running when
# the wait ran out: request id -> cull token. The nodes come back when a later
# call sees the request end (daz_wait_for_request, daz_get_request_result), or
# at the next culled render, which first restores every cull not listed here.
_PENDING_CULLS: dict[str, str] = {}
# Most hidden labels a render result lists; hiddenCount has the full number.
_CULL_LABELS_SHOWN = 50
_CULL_MARGIN_MAX = 2.0


def _check_cull_margin(cull_offscreen: bool, cull_margin: float) -> float | None:
    """The margin to cull with, or None when culling is off."""
    if not cull_offscreen:
        return None
    if not 0.0 <= cull_margin <= _CULL_MARGIN_MAX:
        raise ToolError(f"cull_margin must be 0-{_CULL_MARGIN_MAX:g}; got {cull_margin}")
    return cull_margin


async def _cull(params: dict[str, Any], margin: float) -> Any:
    """Hide the nodes outside the render camera's view; returns the dazpy CullResult."""
    size = ((params["width"], params["height"])
            if params.get("width") and params.get("height") else None)

    def _run() -> Any:
        scene = get_scene()
        scene.restore_culled(keep_tokens=list(_PENDING_CULLS.values()))  # leftovers
        return scene.cull_offscreen(params.get("camera"), margin=margin, resolution=size)

    return await run_tool(_run)


async def _restore_cull(token: str) -> None:
    await run_tool(lambda: get_scene().restore_culled(token))


async def _restore_pending_cull(request_id: str) -> None:
    """Restore the nodes culled for *request_id*, if its render outlived its wait."""
    token = _PENDING_CULLS.pop(request_id, None)
    if token:
        await _restore_cull(token)


def _cull_summary(cull: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"camera": cull.camera, "hiddenCount": len(cull.hidden),
                           "hidden": list(cull.hidden[:_CULL_LABELS_SHOWN]),
                           "considered": cull.considered, "margin": cull.margin}
    if len(cull.hidden) > _CULL_LABELS_SHOWN:
        out["hiddenTruncated"] = True
    return out


async def _render_and_wait(params: dict[str, Any], idempotency_key: str | None = None,
                           cull_margin: float | None = None) -> dict[str, Any]:
    """Submit a render through dazpy and wait for it; returns request_id and result.

    With a camera, the viewport is switched back to its previous camera
    afterwards (the /render endpoint leaves it on the render camera). With
    *cull_margin*, nodes outside the camera's view (widened by that margin)
    are hidden for the render and shown again after it, also when it fails or
    is cancelled; ``culled`` in the result says which.
    """
    previous = None
    if params.get("camera"):
        def _cameras() -> tuple[set[str], str | None]:
            scene = get_scene()
            vc = scene.viewport_camera()
            return {c.label for c in scene.camera_info()}, (vc.label if vc else None)

        known, previous = await run_tool(_cameras)
        # /render renders from the current camera when the label matches none
        # (unlike /render/batch, which answers 400), so check here.
        if params["camera"] not in known:
            raise ToolError(f"Camera not found in scene: {params['camera']!r}. "
                            f"Scene cameras: {', '.join(sorted(known)) or 'none'}")
    cull = await _cull(params, cull_margin) if cull_margin is not None else None
    still_running: StillRunningError | None = None
    restore_error: ToolError | None = None
    try:
        sub = await _execute_render(params, idempotency_key)
        result = await daz_wait_for_request(sub["request_id"], poll_interval_seconds=2.0)
    except StillRunningError as exc:
        still_running = exc  # the scene stays locked until the render ends
        raise
    finally:
        if cull is not None and cull.hidden:
            if still_running is not None:
                _PENDING_CULLS[still_running.request_id] = cull.token
            else:
                try:
                    await _restore_cull(cull.token)
                except ToolError as exc:
                    restore_error = exc
        if previous and previous != params.get("camera") and still_running is None:
            await run_tool(lambda: get_scene().set_viewport_camera(previous))
    out: dict[str, Any] = {"request_id": sub["request_id"], "result": result}
    if cull is not None:
        out["culled"] = _cull_summary(cull)
        if restore_error is not None:
            out["cullWarning"] = (f"The render finished but the culled nodes were not shown "
                                  f"again ({restore_error}); the next culled render restores "
                                  "them, or show them with daz_batch_visibility.")
    return out


# ---------------------------------------------------------------------------
# Synchronous render tools
# ---------------------------------------------------------------------------

@mcp.tool(annotations=CREATE)
async def daz_render(
    output_path: str | None = None,
    width: int | None = None,
    height: int | None = None,
    camera: str | None = None,
    engine: str | None = None,
    iray_samples: int | None = None,
    wait: bool = True,
    idempotency_key: str | None = None,
    canvases: list[str] | None = None,
    depth_png: int | None = None,
    cull_offscreen: bool = False,
    cull_margin: float = 0.2,
) -> dict[str, Any]:
    """Render the scene to an image file.

    Unset options use DAZ Studio's current Render Settings. With ``wait=True``
    (default) waits for the render (up to DAZ_MCP_SYNC_WAIT_SECONDS, default
    300 s; a render still running then returns an error naming its request id)
    and restores the viewport camera. With ``wait=False`` returns at once with
    ``request_id`` (prefix ``rnd-``): poll with daz_get_request_status /
    daz_get_request_result, stop with daz_cancel_request, and don't change the
    scene until it finishes.

    Args:
        output_path: Absolute path for the image (e.g. "C:/renders/scene.png").
            Required unless daz_set_render_output set one; otherwise Studio
            opens a filename dialog.
        width: Width in pixels; pair with height. Also overrides a camera's
            own (local) dimensions for this render.
        height: Height in pixels; pair with width.
        camera: Camera label to render from (default: active render camera).
        engine: "iray", "3delight" or "filament".
        iray_samples: Iray max samples.
        wait: Wait for the render (default) or return its request id at once.
        idempotency_key: Optional key (1-255 printable ASCII, no spaces): a
            retry with the same key and arguments returns the original request.
        canvases: Extra Iray passes as EXR, e.g. ["depth", "normal"] (also
            distance, alpha, diffuse, specular, glossy, emission, irradiance,
            shadow, ambientocclusion, materialid, objectid, texturecoordinate,
            worldposition). Needs wait=True; Render Settings are restored after.
        depth_png: 8 or 16: also write the depth canvas as a grayscale PNG
            (near = white, background black) next to its EXR, or in a temp
            folder here if Studio is remote.
        cull_offscreen: Hide meshes wholly outside the camera's view for this
            render only (less Iray memory); needs wait=True. Lights and
            emissive meshes stay; hidden ones leave shadows and reflections.
        cull_margin: Keep meshes this far past the frame edge, as a fraction
            of the half-frame (0-2, default 0.2).

    Returns:
        wait=True: ``{success, outputPath, request_id, result}``, plus
        ``canvases`` (pass -> EXR path) and ``depthPng`` ({path, near_cm,
        far_cm}) when asked, and ``culled`` with cull_offscreen.
        wait=False: ``{request_id, status, submitted_at}``.
    """
    types = canvas_types(canvases or [])
    if depth_png is not None:
        if depth_png not in (8, 16):
            raise ToolError("depth_png must be 8 or 16")
        if "Depth" not in types:
            types.append("Depth")
    if types and not wait:
        raise ToolError("canvases need wait=True: Render Settings are restored after the render")
    margin = _check_cull_margin(cull_offscreen, cull_margin)
    if margin is not None and not wait:
        raise ToolError("cull_offscreen needs wait=True: the hidden nodes are shown again "
                        "after the render")
    path = output_path or await run_tool(_stored_output_path)
    params: dict[str, Any] = {"output_path": path}
    for key, value in (("width", width), ("height", height), ("camera", camera),
                       ("engine", engine), ("iray_samples", iray_samples)):
        if value is not None:
            params[key] = value
    if not wait:
        return await _execute_render(params, idempotency_key)
    if not types:
        done = await _render_and_wait(params, idempotency_key, margin)
        return {"success": True, "outputPath": path, **done}
    state = await run_tool(lambda: get_daz_client().execute(
        CANVAS_SETUP, {"types": types}).value)
    if state is None:
        raise ToolError("Canvases need the Iray renderer: set engine='iray' or switch "
                        "Render Settings to NVIDIA Iray.")
    if state.get("error"):
        raise setup_error(state)
    try:
        done = await _render_and_wait(params, idempotency_key, margin)
    finally:
        restored = await run_tool(lambda: get_daz_client().execute(
            CANVAS_RESTORE, {"state": state}).value)
    request_id = done.get("request_id")
    fetch = ((lambda kind: fetch_canvas(get_daz_client(), request_id, kind))
             if request_id else None)
    out = {"success": True, "outputPath": path, **done,
           **await run_tool(lambda: canvas_results(path, types, depth_png, fetch))}
    if isinstance(restored, dict) and restored.get("dead"):
        out["canvasWarning"] = DEAD_CANVAS_HINT.format(dead=restored["dead"])
    return out



@mcp.tool(annotations=CREATE)
async def daz_render_with_camera(
    camera_label: str,
    output_path: str | None = None,
    width: int | None = None,
    height: int | None = None,
    engine: str | None = None,
    iray_samples: int | None = None,
    wait: bool = True,
    idempotency_key: str | None = None,
    cull_offscreen: bool = False,
    cull_margin: float = 0.2,
) -> dict[str, Any]:
    """Render from a specific camera; the viewport camera is left unchanged.

    Same as daz_render with ``camera`` required. ``wait=False`` returns the
    request id at once (see daz_render).

    Args:
        camera_label: Display label of the camera to render from.
        output_path: Absolute image path (default: the Render Settings path).
        width: Width in pixels; pair with height.
        height: Height in pixels; pair with width.
        engine: "iray", "3delight" or "filament".
        iray_samples: Iray max samples.
        wait: Wait for the render (default) or return its request id at once.
        idempotency_key: Optional retry key (see daz_render).
        cull_offscreen: See daz_render.
        cull_margin: See daz_render.

    Returns:
        wait=True: ``{success, camera, renderedFromCamera, outputPath,
        request_id, result}``. wait=False: ``{request_id, status, submitted_at}``.
    """
    out = await daz_render(output_path, width, height, camera_label, engine, iray_samples,
                           wait, idempotency_key, cull_offscreen=cull_offscreen,
                           cull_margin=cull_margin)
    if not wait:
        return out
    return {"success": True, "camera": camera_label, "renderedFromCamera": camera_label, **out}



@mcp.tool(tags={"desktop"}, annotations=READ_ONLY)
async def daz_get_render_settings() -> dict[str, Any]:
    """Get current render settings and configuration.

    Returns information about the current render configuration, including
    render target, output path, aspect ratio, and render camera.

    Returns:
      - renderToFile: true if rendering to file, false if to viewport
      - outputPath: current output file path (or null)
      - currentCamera: label of current render camera (or null for viewport camera)
      - aspectRatio: aspect ratio value
      - aspectWidth: aspect width component
      - aspectHeight: aspect height component
      - width: render image width in pixels
      - height: render image height in pixels
      - engine: viewport | multi_pass_opengl | iray | other
      - renderType: 0 ScreenShot / 1 HardwareAssisted / 2 Software
      - renderTypeName: ScreenShot | HardwareAssisted | Software
      - activeRenderer: DzRenderer display name (usually NVIDIA Iray)
      - activeRendererClass: DzRenderer class name
      - warning: present when engine is viewport (needs DirectToFile + output path)

    Note:
        - width/height come from DzRenderOptions.imageSize (pixels)
        - Use daz_set_render_output to persist DirectToFile + path + size
        - currentCamera may be null if using active viewport camera
        - DS6 Engine dropdown is opts.renderType, not getActiveRenderer()
        - Use daz_set_render_engine to change engine
    """
    def _run() -> dict[str, Any]:
        rs = DazRenderSettings(get_daz_client())
        state = rs.render_engine_state()
        size = rs.resolution or {}
        out = rs.output_path
        cam = get_scene().viewport_camera()
        engine = rs.active_engine()
        result = {
            "outputPath": out or None,
            "width": size.get("width"),
            "height": size.get("height"),
            "engine": engine,
            "renderTypeName": (state.get("render_type") or {}).get("name"),
            "activeRenderer": (state.get("active_renderer") or {}).get("name"),
            "activeRendererClass": (state.get("active_renderer") or {}).get("class_name"),
            "currentCamera": cam.label if cam else None,
            "engineState": state,
        }
        if engine == "viewport":
            result["warning"] = ("Engine Viewport opens a filename dialog unless an output "
                                 "path is set; the render tools always pass one.")
        return result

    return await run_tool(_run)



@mcp.tool(annotations=CREATE)
async def daz_batch_render_cameras(
    cameras: list[str],
    output_dir: str,
    base_filename: str = "render",
    engine: str | None = None,
    iray_samples: int | None = None,
    wait: bool = True,
    idempotency_key: str | None = None,
    cull_offscreen: bool = False,
    cull_margin: float = 0.2,
) -> dict[str, Any]:
    """Render the scene from several cameras, one image each.

    Files are ``<output_dir>/<base_filename>_<camera>.png``, with
    non-alphanumeric characters in the camera label replaced by ``_``.
    ``wait=True`` (default) renders one camera after another, skipping
    cameras that don't exist, and restores the viewport camera. ``wait=False``
    queues them as one validated batch (any unknown camera rejects the whole
    batch) and returns the request ids at once.

    Args:
        cameras: Camera display labels.
        output_dir: Directory for the images.
        base_filename: Filename prefix (default "render").
        engine: "iray", "3delight" or "filament", for every render.
        iray_samples: Iray max samples, for every render.
        wait: Wait for the renders (default) or queue them and return.
        idempotency_key: Optional retry key, used with ``wait=False``.
        cull_offscreen: See daz_render; culls per camera.
        cull_margin: See daz_render.

    Returns:
        wait=True: ``{success, rendered: [{camera, outputPath}], total}``.
        wait=False: ``{request_ids, total, cameras}``.
    """
    def _path(cam: str) -> str:
        return os.path.join(output_dir,
                            f"{base_filename}_{re.sub(r'[^a-zA-Z0-9]', '_', cam)}.png")

    base: dict[str, Any] = {}
    if engine is not None:
        base["engine"] = engine
    if iray_samples is not None:
        base["iray_samples"] = iray_samples
    margin = _check_cull_margin(cull_offscreen, cull_margin)
    if margin is not None and not wait:
        raise ToolError("cull_offscreen needs wait=True: each camera's render hides "
                        "different nodes")
    if not wait:
        body: dict[str, Any] = {
            "variants": [{"output_path": _path(cam), "camera": cam} for cam in cameras]}
        if base:
            body["base"] = base
        data = await _execute_render_batch(body, idempotency_key)
        return {"request_ids": data.get("request_ids", []),
                "total": data.get("total", len(cameras)), "cameras": cameras}

    def _known() -> set[str]:
        return {c.label for c in get_scene().camera_info()}

    known = await run_tool(_known)
    rendered = []
    for cam in cameras:
        if cam not in known:
            continue  # unknown cameras are skipped, as before
        done = await _render_and_wait({"output_path": _path(cam), "camera": cam, **base},
                                      None, margin)
        entry = {"camera": cam, "renderedFromCamera": cam, "outputPath": _path(cam)}
        for key in ("culled", "cullWarning"):
            if key in done:
                entry[key] = done[key]
        rendered.append(entry)
    return {"success": True, "rendered": rendered, "total": len(cameras)}



@mcp.tool(annotations=CREATE)
async def daz_render_animation(
    output_dir: str,
    start_frame: int | None = None,
    end_frame: int | None = None,
    filename_pattern: str = "frame",
    camera: str | None = None,
    wait: bool = True,
    idempotency_key: str | None = None,
    video: str | None = None,
    fps: int = 24,
) -> dict[str, Any]:
    """Render a frame range as an image sequence.

    Files are ``<output_dir>/<filename_pattern>_0000.png`` and so on (4-digit
    frame numbers; ffmpeg: ``-i frame_%04d.png``). ``wait=True`` (default)
    waits with progress up to DAZ_MCP_SYNC_WAIT_SECONDS; long animations
    should use ``wait=False``, which returns the request id at once (monitor
    with daz_get_request_status).

    Args:
        output_dir: Directory for the frames.
        start_frame: First frame (default: animation range start).
        end_frame: Last frame (default: animation range end).
        filename_pattern: Filename prefix (default "frame").
        camera: Camera label (default: current render camera).
        wait: Wait for the render (default) or return its request id at once.
        idempotency_key: Optional retry key (see daz_render).
        video: "mp4" or "gif": also package the frames with ffmpeg (wait=True;
            after wait=False use daz_encode_frames).
        fps: Frames per second for video (default 24).

    Returns:
        wait=True: ``{success, rendered: [{frame, outputPath}], total, frames,
        request_id, result}``, plus ``video`` ({format, path, frames, fps,
        encodedOn}). wait=False: ``{request_id, status, pattern, frames}``.
    """
    if video is not None:
        if video not in _video.FORMATS:
            raise ToolError(f"video must be one of {', '.join(_video.FORMATS)}; got {video!r}")
        if not wait:
            raise ToolError("video needs wait=True; after a wait=False render finishes, "
                            "call daz_encode_frames with its request_id.")
        _video.ffmpeg_path()  # fail before rendering, not after
    sub = await _submit_animation(output_dir, start_frame, end_frame, filename_pattern, camera,
                                  idempotency_key)
    if not wait:
        return sub
    result = await daz_wait_for_request(sub["request_id"], poll_interval_seconds=2.0)
    rendered = [{"frame": f, "outputPath": sub["pattern"].replace("{frame}", f"{f:04d}")}
                for f in range(sub["frames"]["start"], sub["frames"]["end"] + 1)]
    out = {"success": True, "rendered": rendered, "total": len(rendered),
           "renderedFromCamera": camera, "frames": sub["frames"],
           "request_id": sub["request_id"], "result": result}
    if video:
        out["video"] = await _video.encode(output_dir, filename_pattern, video, fps,
                                           _artifact_fetcher(sub["request_id"]))
    return out


def _artifact_fetcher(request_id: str):
    """Download a render job's PNG artifacts into a folder (keeping their names)."""
    async def fetch(folder: str) -> list[str]:
        def _run() -> list[str]:
            client = get_daz_client()
            paths = []
            for art in client.list_artifacts(request_id).get("artifacts", []):
                name = os.path.basename(str(art.get("filename") or ""))
                if art.get("available") and name.lower().endswith(".png"):
                    dest = os.path.join(folder, name)
                    client.download_artifact(request_id, art["artifact_id"], dest)
                    paths.append(dest)
            return paths
        return await run_tool(_run)
    return fetch


@mcp.tool(annotations=CREATE)
async def daz_encode_frames(
    output_dir: str,
    filename_pattern: str = "frame",
    video: str = "mp4",
    fps: int = 24,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Package rendered frames (``<output_dir>/<filename_pattern>_NNNN.png``,
    e.g. from daz_render_animation) as an .mp4 (H.264) or .gif with ffmpeg.

    Runs ffmpeg here on the frames when their folder is readable from this
    machine and writes the video next to them; otherwise downloads the frames
    of render ``request_id`` and writes the video to a temporary folder here.
    Needs ffmpeg on PATH or DAZ_MCP_FFMPEG.

    Args:
        output_dir: Folder holding the frames (as passed to daz_render_animation).
        filename_pattern: Frame filename prefix (default "frame").
        video: "mp4" (default) or "gif".
        fps: Frames per second (1-120, default 24).
        request_id: The animation render's id (rnd-...), used to fetch the
            frames when DAZ Studio runs on another machine.

    Returns:
        ``{format, path, frames, fps, encodedOn: "local" | "fetched"}``.
    """
    fetch = _artifact_fetcher(request_id) if request_id else None
    return await _video.encode(output_dir, filename_pattern, video, fps, fetch)



# ---------------------------------------------------------------------------
# Quick preview
# ---------------------------------------------------------------------------

_PREVIEW_FILE = "daz-mcp-preview.png"
_preview_folder_cache: dict[str, str] = {}

# The /render endpoint writes its engine, output path and size into Render
# Settings and leaves them there. A preview is a throwaway, so daz_preview reads
# these first and writes them back after; otherwise the next render without
# engine= runs as a viewport ScreenShot and fails (at7), and one without
# output_path overwrites the preview file.
_RENDER_SETTINGS_SAVE = """(function(){
  var mgr = App.getRenderMgr(); var opts = mgr.getRenderOptions();
  var r = mgr.getActiveRenderer(); var size = opts.imageSize;
  return {renderType: Number(opts.renderType), renderer: r ? String(r.className()) : null,
          path: opts.renderImgFilename, toId: Number(opts.renderImgToId),
          width: size.width, height: size.height};
})()"""

_RENDER_SETTINGS_RESTORE = """(function(st){
  var mgr = App.getRenderMgr(); var opts = mgr.getRenderOptions();
  if (st.renderer) {
    var r = mgr.findRenderer(st.renderer);
    if (r) mgr.setActiveRenderer(r);
  }
  opts.renderType = st.renderType;
  opts.renderImgFilename = st.path;
  opts.renderImgToId = st.toId;
  if (st.width > 0 && st.height > 0) opts.imageSize = new QSize(st.width, st.height);
  opts.applyChanges();
  var pane = MainWindow.getPaneMgr().findPane("DzRenderSettingsPane");
  if (pane) pane.refresh();
  return true;
})(getArguments()[0].state)"""


async def _preview_folder() -> str:
    """A folder on the DAZ machine that the server will serve artifacts from.

    The first of the server's allowed artifact folders (the system temp
    folder by default), else Studio's own temp folder.
    """
    if "folder" not in _preview_folder_cache:
        try:
            caps = await get_async_daz_client().capabilities()
        except daz_exc.DazError as exc:
            handle_dazpy_error(exc)
        roots = (caps.get("security") or {}).get("artifact_roots") or []
        folder = roots[0] if roots else await _execute("App.getTempPath()")
        _preview_folder_cache["folder"] = str(folder).rstrip("/\\")
    return _preview_folder_cache["folder"]


@mcp.tool(tags={"default"}, annotations=READ_ONLY)
async def daz_preview(
    camera: str | None = None,
    width: int = 640,
    height: int = 360,
) -> list[Any]:
    """See the scene: a fast viewport (OpenGL) render, returned as an image.

    Takes a second or two, unlike a full Iray render, so use it to check
    framing, poses and placement after changing the scene. Lighting and
    materials are the viewport's approximation; render for final quality.

    Args:
        camera: Camera label to look through (default: the active render
            camera). The viewport's own camera is restored afterwards.
        width: Image width in pixels, 16-2048 (default 640).
        height: Image height in pixels, 16-2048 (default 360).
    """
    for name, value in (("width", width), ("height", height)):
        if not 16 <= value <= 2048:
            raise ToolError(f"{name} must be 16-2048 pixels; got {value}")
    path = f"{await _preview_folder()}/{_PREVIEW_FILE}"
    params: dict[str, Any] = {"output_path": path, "width": width, "height": height,
                              "engine": "viewport"}
    if camera:
        params["camera"] = camera
    client = get_async_daz_client()
    try:
        saved = (await client.execute(_RENDER_SETTINGS_SAVE)).value
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)
    try:
        done = await _render_and_wait(params)
    finally:
        if isinstance(saved, dict):
            try:
                await client.execute(_RENDER_SETTINGS_RESTORE, {"state": saved})
            except daz_exc.DazError as exc:
                handle_dazpy_error(exc)
    try:
        listing = await client.list_artifacts(done["request_id"])
        artifacts = [a for a in listing.get("artifacts") or [] if a.get("available")]
        if not artifacts:
            raise ToolError(f"DAZ Studio rendered the preview but will not serve {path}")
        data = await client.download_artifact(done["request_id"], artifacts[0]["artifact_id"])
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)
    view = f"camera {camera!r}" if camera else "the active render camera"
    return [ImageContent(type="image", data=base64.b64encode(data).decode(),
                         mimeType="image/png"),
            TextContent(type="text", text=f"Viewport preview, {width}x{height}, from {view}.")]


# ---------------------------------------------------------------------------
# Async render tools
# ---------------------------------------------------------------------------

@mcp.tool(annotations=CREATE)
async def daz_render_async(
    output_path: str,
    width: int | None = None,
    height: int | None = None,
    camera: str | None = None,
    engine: str | None = None,
    iray_samples: int | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Deprecated, removed in 0.12.0: use daz_render(..., wait=False)."""
    return await daz_render(output_path, width, height, camera, engine, iray_samples,
                            False, idempotency_key)


@mcp.tool(annotations=CREATE)
async def daz_render_with_camera_async(
    camera_label: str,
    output_path: str,
    width: int | None = None,
    height: int | None = None,
    engine: str | None = None,
    iray_samples: int | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Deprecated, removed in 0.12.0: use daz_render_with_camera(..., wait=False)."""
    return await daz_render_with_camera(camera_label, output_path, width, height, engine,
                                        iray_samples, False, idempotency_key)


@mcp.tool(annotations=CREATE)
async def daz_batch_render_cameras_async(
    cameras: list[str],
    output_dir: str,
    base_filename: str = "render",
    engine: str | None = None,
    iray_samples: int | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Deprecated, removed in 0.12.0: use daz_batch_render_cameras(..., wait=False)."""
    return await daz_batch_render_cameras(cameras, output_dir, base_filename, engine,
                                          iray_samples, False, idempotency_key)


@mcp.tool(annotations=CREATE)
async def daz_render_batch(
    variants: list[dict[str, Any]],
    base: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Submit a batch of render variants — validated and queued atomically.

    All variants are validated before any render is enqueued (all-or-nothing).
    Renders execute serially but are each independently
    cancellable via daz_cancel_request().

    Args:
        variants: List of render specs. Each must include ``output_path``. Optional
                  per-variant overrides: ``width``, ``height``, ``camera``, ``engine``,
                  ``iray_samples``, ``figure``/``figures``, ``morphs``.
        base: Default settings shared by all variants. Same keys as variants. Overridden
              by any key present in the variant itself.
        idempotency_key: Optional key you choose (1-255 printable ASCII, no
            spaces). Resubmitting with the same key and the same arguments
            returns the original request instead of queuing a duplicate;
            reuse it when retrying a call that timed out.

    Returns:
        {
            "request_ids": ["rnd-XXXXXXXX", ...],
            "total": 5
        }
    """
    body: dict[str, Any] = {"variants": variants}
    if base is not None:
        body["base"] = base
    return await _execute_render_batch(body, idempotency_key)


@mcp.tool(annotations=CREATE)
async def daz_render_animation_async(
    output_dir: str,
    start_frame: int | None = None,
    end_frame: int | None = None,
    filename_pattern: str = "frame",
    camera: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Deprecated, removed in 0.12.0: use daz_render_animation(..., wait=False)."""
    return await daz_render_animation(output_dir, start_frame, end_frame, filename_pattern,
                                      camera, False, idempotency_key)


# ---------------------------------------------------------------------------
# Request management tools
# ---------------------------------------------------------------------------

@mcp.tool(annotations=READ_ONLY)
async def daz_get_request_status(request_id: str) -> dict[str, Any]:
    """Get the current status of an async request (non-blocking, always fast).

    Safe to call frequently — reads directly from the server's in-memory map
    without executing any DazScript.

    Args:
        request_id: Request ID returned by an async submission tool.

    Returns:
        {
            "request_id": "script-XXXXXXXX",
            "status": "running",   # queued | running | completed | failed | cancelled
            "progress": 0.0,       # 0.0 while running (DAZ single-frame renders have no
                                   # mid-frame progress), 1.0 when complete
            "observation": {       # populated when submit used report_file
                "progress": {"value": 0.5, "phase": "render"},
                "log_tail": [],
                "log_total": 0,
                "log_truncated": False,
                "output_manifest": {"count": 0, "outputs": []},
            },
            "elapsed_ms": 45000,   # present while running
            "queue_position": 2    # present while queued
        }
    """
    client = get_async_daz_client()
    try:
        data = await client.get_request_status(request_id)
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)
    if data.get("status") == "not_found":
        raise ToolError(f"Request not found: {request_id}")
    return data


@mcp.tool(annotations=READ_ONLY)
async def daz_get_request_result(
    request_id: str,
    wait: bool = True,
    timeout_seconds: int = OBSERVE_WAIT_SECONDS,
) -> dict[str, Any]:
    """Get the result of an async request, waiting a bounded time for it.

    Args:
        request_id: Request ID returned by an async submission tool.
        wait: If True (default), wait up to ``timeout_seconds`` for the request
              to finish. If False, return the current state at once.
        timeout_seconds: Max seconds to wait (default 25, so the call returns
              before typical MCP client timeouts). A request still queued or
              running when the wait ends is returned with ``done: false`` and a
              ``hint``; it keeps running, so call again to keep waiting.

    Returns when complete:
        {
            "request_id": "script-XXXXXXXX",
            "status": "completed",
            "success": true,
            "result": {...},        # same as sync tool result
            "output": [...],        # captured DazScript print() output
            "error": null,
            "duration_ms": 267000,
            "completed_at": "2026-04-08T..."
        }

    Raises ToolError if the request failed.
    """
    client = get_async_daz_client()
    reporter = _ProgressReporter() if wait else None
    deadline = time.monotonic() + max(0, timeout_seconds)
    while True:
        if reporter is not None and reporter.active:
            await reporter.report(await daz_get_request_status(request_id))
        chunk = max(1, min(_LONG_POLL_CHUNK_SECONDS, math.ceil(deadline - time.monotonic())))
        try:
            data = await client.get_request_result(request_id, wait=wait, wait_timeout=chunk)
        except daz_exc.DazError as exc:
            handle_dazpy_error(exc)

        status = data.get("status", "unknown")
        if status == "not_found":
            raise ToolError(f"Request not found: {request_id}")
        if status in _TERMINAL:
            await _restore_pending_cull(request_id)
        if status == "failed":
            raise ToolError(f"Async request failed: {data.get('error') or 'DAZ Studio gave no reason'}")
        if status in _TERMINAL:
            return data
        if reporter is None or time.monotonic() >= deadline:
            waited = f" after waiting {timeout_seconds}s" if wait else ""
            return {**data, "done": False,
                    "hint": f"Request is still {status}{waited}; it keeps running in DAZ "
                            "Studio. Call again to keep waiting, or cancel it."}


@mcp.tool(annotations=EDIT)
async def daz_cancel_request(request_id: str) -> dict[str, Any]:
    """Cancel a queued or running async request.

    For queued requests: cancellation is immediate.
    For running renders: sends a killRender() signal to DAZ Studio; may take a
    few seconds to take effect as the renderer finishes the current tile.

    Render requests (IDs starting with "rnd-") issue the server's render
    cancellation operation; script requests use ordinary request cancellation.

    Args:
        request_id: Request ID returned by an async submission tool
                    (e.g. "rnd-XXXXXXXX" from daz_render_async,
                     "script-XXXXXXXX" from _execute_by_id_async).

    Returns:
        {"request_id": "...", "status": "cancelled", "cancelled_at": "..."}

    Raises ToolError if the request is already finished (completed/failed/cancelled)
    or not found.
    """
    client = get_async_daz_client()
    try:
        return await client.cancel_request_detail(request_id)
    except daz_exc.ServerResponseError as exc:
        if exc.status_code == 404:
            raise ToolError(f"Request not found: {request_id}") from exc
        handle_dazpy_error(exc)
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)


@mcp.tool(annotations=READ_ONLY)
async def daz_list_requests(
    status_filter: str | None = None,
) -> dict[str, Any]:
    """List all tracked async requests and their current statuses.

    Args:
        status_filter: Optional filter — one of "queued", "running",
                       "completed", "failed", "cancelled". Returns all if omitted.

    Returns:
        {
            "requests": [
                {"request_id": "...", "status": "...", "progress": 0.0, "submitted_at": "..."},
                ...
            ],
            "total": 5,
            "queued": 2,
            "running": 1,
            "completed": 2,
            "failed": 0,
            "cancelled": 0
        }
    """
    client = get_async_daz_client()
    try:
        return await client.list_requests(status_filter)
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)


# ---------------------------------------------------------------------------
# Render quality preset
# ---------------------------------------------------------------------------

@mcp.tool(annotations=EDIT)
async def daz_set_render_quality(preset: str) -> dict[str, Any]:
    """Set the Iray render quality preset.

    Adjusts Max Samples and Render Quality on the active renderer, trading
    speed for quality. Use "draft" for quick composition checks and "final"
    for production renders.

    Presets:
        draft   - Very fast (seconds–2 min). Low quality. For quick checks.
        preview - Fast (2–5 min). Moderate quality. For composition review.
        good    - Slow (10–20 min). Good quality. For client review.
        final   - Very slow (30 min–2 hr). Maximum quality. For final output.

    Args:
        preset: One of "draft", "preview", "good", "final".

    Returns:
        {
            "preset": "draft",
            "propertiesSet": [
                {"property": "Max Samples", "value": 100},
                {"property": "Render Quality", "value": 0.5}
            ],
            "note": "..."    # present only if some properties were not found
        }
    """
    if preset not in ("draft", "preview", "good", "final"):
        raise ToolError(f"Unknown render quality preset: '{preset}'. "
                        'Valid presets: "draft", "preview", "good", "final"')

    def _run() -> dict[str, Any]:
        rs = DazRenderSettings(get_daz_client())
        rs.set_quality_preset(preset)
        return {"preset": preset, "propertiesSet": [
            {"property": "Max Samples", "value": rs.max_samples},
            {"property": "Max Time", "value": rs.max_time_secs},
            {"property": "Rendering Quality", "value": rs.quality}]}

    return await run_tool(_run)



# ---------------------------------------------------------------------------
# Poll helper (not an MCP tool — for use in Python scripts)
# ---------------------------------------------------------------------------

# First status check delay in daz_wait_for_request; doubles up to the interval.
# A viewport preview renders in ~0.3 s, but a flat 2 s interval made every
# daz_preview cost 2.3-4.3 s (live, G9 scene; daz-mcp-server-hd6).
_FIRST_POLL_SECONDS = 0.1


async def _failure_reason(request_id: str, status: dict[str, Any]) -> str:
    """Why a request failed: the status's error, else the result's.

    DazScriptServer 2.20.0 leaves ``error`` out of a failed request's status
    and sends it only with the result (at7).
    """
    if status.get("error"):
        return str(status["error"])
    try:
        result = await get_async_daz_client().get_request_result(request_id)
    except daz_exc.DazError:
        result = {}
    return str(result.get("error") or "DAZ Studio gave no reason")


async def daz_wait_for_request(
    request_id: str,
    poll_interval_seconds: float = 5.0,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """Poll an async request until it completes (or the wait runs out).

    Polls daz_get_request_status(), reporting each poll as MCP progress, until
    the request reaches a terminal state, then returns the full result. The
    first checks come quickly (0.1 s, doubling up to poll_interval_seconds), so
    a job that takes a fraction of a second, such as a viewport preview, is
    collected as soon as it ends instead of after a whole interval.

    Args:
        request_id: Request ID from an async submission tool.
        poll_interval_seconds: Longest wait between status checks (default 5).
        timeout_seconds: Maximum total wait time (default SYNC_WAIT_SECONDS,
            300 s unless DAZ_MCP_SYNC_WAIT_SECONDS is set).

    Returns:
        Full result dict from daz_get_request_result() on success.

    Raises:
        ToolError: If the request failed.
        StillRunningError: A ToolError naming the request id, when the wait
            runs out while the request is still queued or running.
    """
    waited = SYNC_WAIT_SECONDS if timeout_seconds is None else timeout_seconds
    deadline = time.monotonic() + waited
    reporter = _ProgressReporter()
    pause = min(_FIRST_POLL_SECONDS, poll_interval_seconds)

    while True:
        status = await daz_get_request_status(request_id)
        await reporter.report(status)
        state = status.get("status", "unknown")

        if state in _COMPLETED:
            return await daz_get_request_result(request_id, wait=False)
        if state in ("failed", "cancelled"):
            await _restore_pending_cull(request_id)
        if state == "failed":
            raise ToolError(f"Async request failed: {await _failure_reason(request_id, status)}")
        if state == "cancelled":
            return status

        if time.monotonic() >= deadline:
            raise StillRunningError(request_id, state, waited)

        await asyncio.sleep(pause)
        pause = min(pause * 2, poll_interval_seconds)


# ---------------------------------------------------------------------------
# Render output configuration
# ---------------------------------------------------------------------------

@mcp.tool(annotations=EDIT)
async def daz_set_render_output(
    output_path: str | None = None,
    width: int | None = None,
    height: int | None = None,
) -> dict[str, Any]:
    """Configure render output path and/or image dimensions.

    At least one of ``output_path``, ``width``, or ``height`` must be provided.
    Unspecified parameters are left unchanged.

    Args:
        output_path: Absolute path for the rendered image file, including
                     extension (e.g. ``"C:/renders/hero_shot.png"``). DAZ Studio
                     determines the format from the extension.
        width: Render image width in pixels.
        height: Render image height in pixels.

    Returns:
        Dict with changed (the settings that were modified) and current
        (the full current render output configuration after changes).

    Notes:
        - These settings persist in the DAZ Studio render options for the session.
        - Use daz_render or daz_render_async to trigger the render after setting up.
    """
    if output_path is None and width is None and height is None:
        raise ToolError(
            "At least one of output_path, width, or height must be provided."
        )

    def _run() -> dict[str, Any]:
        rs = DazRenderSettings(get_daz_client())
        changed: dict[str, Any] = {}
        if output_path:
            rs.output_path = output_path
            changed["output_path"] = output_path
        if width is not None or height is not None:
            cur = rs.resolution or {}
            rs.set_resolution(width if width is not None else cur.get("width"),
                              height if height is not None else cur.get("height"))
            changed.update({k: v for k, v in (("width", width), ("height", height))
                            if v is not None})
        size = rs.resolution or {}
        return {"changed": changed, "current": {"output_path": rs.output_path or None,
                                                "width": size.get("width"),
                                                "height": size.get("height")}}

    return await run_tool(_run)



@mcp.tool(annotations=EDIT)
async def daz_set_render_engine(engine: str) -> dict[str, Any]:
    """Set the DS6 Render Settings engine (Viewport / OpenGL / Iray).

    The UI dropdown is ``DzRenderOptions.renderType``, not a DzRenderer switch.
    ``getActiveRenderer()`` stays NVIDIA Iray for all three modes.

    Args:
        engine: ``iray``, ``multi_pass_opengl`` (aliases: ``opengl``), or
                ``viewport``. Viewport needs DirectToFile + output path or Studio
                opens a filename dialog.

    Returns:
        success, engine, renderType, renderTypeName, activeRenderer,
        activeRendererClass, and warning when engine is viewport.
    """
    aliases = {"opengl": "multi_pass_opengl"}
    name = aliases.get(engine.strip().lower(), engine.strip().lower())
    if name not in ("iray", "multi_pass_opengl", "viewport"):
        raise ToolError("engine must be iray, multi_pass_opengl (opengl) or viewport")

    def _run() -> dict[str, Any]:
        rs = DazRenderSettings(get_daz_client())
        rs.set_active_engine(name)
        state = rs.render_engine_state()
        out = {"success": True, "engine": rs.active_engine(),
               "renderTypeName": (state.get("render_type") or {}).get("name"),
               "activeRenderer": (state.get("active_renderer") or {}).get("name"),
               "activeRendererClass": (state.get("active_renderer") or {}).get("class_name")}
        if name == "viewport":
            out["warning"] = "Viewport renders need an output path (the render tools pass one)."
        return out

    return await run_tool(_run)
