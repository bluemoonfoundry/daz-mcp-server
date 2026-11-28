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


# One waiting tool call returns before most MCP clients' tool-call timeouts
# (often 60 s to 5 min), which would otherwise kill the call while the DAZ job
# keeps running. A wait that runs out returns the current status and a hint
# to call again.
OBSERVE_WAIT_SECONDS = 25
# How long the synchronous render tools wait before handing back the
# request id of a render that is still running.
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
            "make the synchronous render tools wait longer."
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


async def _render_and_wait(params: dict[str, Any]) -> dict[str, Any]:
    """Submit a render through dazpy and wait for it; returns request_id and result.

    With a camera, the viewport is switched back to its previous camera
    afterwards (the /render endpoint leaves it on the render camera).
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
    still_running = False
    try:
        sub = await _execute_render(params)
        result = await daz_wait_for_request(sub["request_id"], poll_interval_seconds=2.0)
    except StillRunningError:
        still_running = True  # the scene stays locked until the render ends
        raise
    finally:
        if previous and previous != params.get("camera") and not still_running:
            await run_tool(lambda: get_scene().set_viewport_camera(previous))
    return {"request_id": sub["request_id"], "result": result}


# ---------------------------------------------------------------------------
# Synchronous render tools
# ---------------------------------------------------------------------------

@mcp.tool(annotations=CREATE)
async def daz_render(
    output_path: str | None = None,
) -> dict[str, Any]:
    """Trigger a render in DAZ Studio using the current render settings.

    Render dimensions, format, and other options are whatever is currently
    configured in DAZ Studio's Render Settings panel.

    Args:
        output_path: Absolute path for the output image
                     (e.g. "C:/renders/scene.png"). Required unless
                     daz_set_render_output already set a file path — otherwise
                     Studio opens a filename dialog instead of rendering.

    Returns:
      - success: true when the render was launched without error
    """
    path = output_path or await run_tool(_stored_output_path)
    done = await _render_and_wait({"output_path": path})
    return {"success": True, "outputPath": path, **done}



@mcp.tool(annotations=CREATE)
async def daz_render_with_camera(
    camera_label: str,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Render from specific camera without changing active viewport camera.

    Renders the scene from the specified camera's viewpoint. The viewport camera
    remains unchanged, making this ideal for multi-camera renders without
    disrupting the user's viewport.

    Args:
        camera_label: Display label of the camera to render from.
        output_path: Optional output file path. If not specified, renders to viewport.

    Returns:
      - success: true on success
      - camera: camera label used for render
      - outputPath: output file path (or null if rendered to viewport)

    Example:
        # Render from specific camera
        daz_render_with_camera("Camera 1", output_path="/path/to/render.png")

        # Render from multiple cameras without changing viewport
        cameras = ["Front", "Side", "Top", "Perspective"]
        for cam in cameras:
            daz_render_with_camera(cam, output_path=f"renders/{cam}.png")

        # Test render from camera (to viewport, no file)
        daz_render_with_camera("Camera 1")

    Note:
        - Viewport camera remains unchanged after render
        - Previous render camera is restored automatically
        - Use for multi-camera batch renders
        - Combine with daz_orbit_camera_around() to set up camera first
    """
    path = output_path or await run_tool(_stored_output_path)
    done = await _render_and_wait({"output_path": path, "camera": camera_label})
    return {"success": True, "camera": camera_label, "renderedFromCamera": camera_label,
            "outputPath": path, **done}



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

    Example:
        # Check render settings
        settings = daz_get_render_settings()
        print(f"Render camera: {settings['currentCamera']}")
        print(f"Output: {settings['outputPath']}")
        print(f"Size: {settings['width']}x{settings['height']}")

        # Verify render is configured correctly before batch render
        settings = daz_get_render_settings()
        if not settings['renderToFile']:
            print("Warning: Render is configured for viewport, not file output")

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
) -> dict[str, Any]:
    """Render from multiple cameras in sequence.

    Renders the same scene from multiple camera angles in a single operation.
    Each camera generates a separate output file with the camera name appended.

    Args:
        cameras: List of camera labels to render from.
        output_dir: Output directory for rendered images.
        base_filename: Base filename (default: "render"). Camera name is appended automatically.

    Returns:
      - success: true on success
      - rendered: Array of {camera, outputPath} objects
      - total: Total number of cameras attempted

    Example:
        # Render from multiple preset cameras
        daz_batch_render_cameras(
            cameras=["Front", "Side", "Top", "Perspective"],
            output_dir="/path/to/renders",
            base_filename="character"
        )
        # Generates: character_Front.png, character_Side.png, etc.

        # Render turntable (8 cameras around character)
        cameras = [f"Cam_{angle}" for angle in [0, 45, 90, 135, 180, 225, 270, 315]]
        daz_batch_render_cameras(cameras, "/path/to/turntable", "frame")

        # Render all cameras in scene
        scene_info = daz_scene_info()
        all_cameras = [cam['label'] for cam in scene_info['cameras']]
        daz_batch_render_cameras(all_cameras, "/path/to/renders")

    Note:
        - Camera names in filenames have non-alphanumeric chars replaced with underscores
        - All renders use current scene state (same lighting, poses, etc.)
        - Previous render camera is restored after batch completes
        - Cameras that don't exist are skipped
    """
    def _known() -> set[str]:
        return {c.label for c in get_scene().camera_info()}

    known = await run_tool(_known)
    rendered = []
    for cam in cameras:
        if cam not in known:
            continue  # unknown cameras are skipped, as before
        path = os.path.join(output_dir, f"{base_filename}_{re.sub(r'[^a-zA-Z0-9]', '_', cam)}.png")
        await _render_and_wait({"output_path": path, "camera": cam})
        rendered.append({"camera": cam, "renderedFromCamera": cam, "outputPath": path})
    return {"success": True, "rendered": rendered, "total": len(cameras)}



@mcp.tool(annotations=CREATE)
async def daz_render_animation(
    output_dir: str,
    start_frame: int | None = None,
    end_frame: int | None = None,
    filename_pattern: str = "frame",
    camera: str | None = None,
) -> dict[str, Any]:
    """Render animation frame range as image sequence.

    Renders each frame of an animation to separate image files. Automatically
    advances through frames and generates zero-padded filenames for proper
    sorting. This is the recommended way to export animations.

    Args:
        output_dir: Output directory for rendered frames.
        start_frame: First frame to render (default: animation range start).
        end_frame: Last frame to render (default: animation range end).
        filename_pattern: Filename pattern (default: "frame"). Frame number is appended.
        camera: Optional camera label to render from (default: current render camera).

    Returns:
      - success: true on success
      - rendered: Array of {frame, outputPath} objects
      - total: Total number of frames rendered
      - frames: {start, end} frame range rendered

    Example:
        # Render entire animation
        daz_render_animation(output_dir="/path/to/animation")
        # Generates: frame_0000.png, frame_0001.png, ..., frame_0119.png

        # Render specific frame range
        daz_render_animation(
            output_dir="/path/to/animation",
            start_frame=30,
            end_frame=60,
            filename_pattern="clip"
        )

        # Render animation from specific camera
        daz_render_animation(
            output_dir="/path/to/animation",
            camera="Camera 1"
        )

        # Render preview (every 5th frame)
        info = daz_get_animation_info()
        for frame in range(info['startFrame'], info['endFrame'] + 1, 5):
            daz_render_animation(
                output_dir="/path/to/preview",
                start_frame=frame,
                end_frame=frame,
                filename_pattern=f"preview_frame"
            )

    Note:
        - Frame numbers are zero-padded to 4 digits (0000, 0001, etc.)
        - Current timeline frame is restored after render completes
        - If camera is specified, render camera is restored after completion
        - Use daz_get_animation_info() to get default frame range
        - Convert to video: ffmpeg -framerate 30 -i frame_%04d.png output.mp4
    """
    sub = await _submit_animation(output_dir, start_frame, end_frame, filename_pattern, camera)
    result = await daz_wait_for_request(sub["request_id"], poll_interval_seconds=2.0)
    rendered = [{"frame": f, "outputPath": sub["pattern"].replace("{frame}", f"{f:04d}")}
                for f in range(sub["frames"]["start"], sub["frames"]["end"] + 1)]
    return {"success": True, "rendered": rendered, "total": len(rendered),
            "renderedFromCamera": camera, "frames": sub["frames"],
            "request_id": sub["request_id"], "result": result}



# ---------------------------------------------------------------------------
# Quick preview
# ---------------------------------------------------------------------------

_PREVIEW_FILE = "daz-mcp-preview.png"
_preview_folder_cache: dict[str, str] = {}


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
    done = await _render_and_wait(params)
    client = get_async_daz_client()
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
    """Start a native render asynchronously and return immediately.

    Supports native render parameters and cancellation via daz_cancel_request().
    Render request IDs have the prefix "rnd-" so the protocol client selects
    the correct cancellation operation automatically.

    Use daz_get_request_status() to poll and daz_get_request_result() for the result.

    IMPORTANT: The scene is locked while the render runs. Do not modify the
    scene until the request status is "completed", "failed", or "cancelled".

    Args:
        output_path: Absolute file path for the rendered image (required).
        width: Render width in pixels. Must be paired with height.
        height: Render height in pixels. Must be paired with width.
        camera: Camera label to render from (default: active render camera).
        engine: Render engine — "iray", "3delight", or "filament".
        iray_samples: Iray max samples (overrides current quality settings).
        idempotency_key: Optional key you choose (1-255 printable ASCII, no
            spaces). Resubmitting with the same key and the same arguments
            returns the original request instead of queuing a duplicate;
            reuse it when retrying a call that timed out.

    Returns:
        {"request_id": "rnd-XXXXXXXX", "status": "queued", "submitted_at": "..."}
    """
    params: dict[str, Any] = {"output_path": output_path}
    if width is not None:
        params["width"] = width
    if height is not None:
        params["height"] = height
    if camera is not None:
        params["camera"] = camera
    if engine is not None:
        params["engine"] = engine
    if iray_samples is not None:
        params["iray_samples"] = iray_samples
    return await _execute_render(params, idempotency_key)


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
    """Start a camera-specific render asynchronously — returns immediately with a request_id.

    Convenience wrapper over daz_render_async that pins the camera. Renders from
    the specified camera without changing the active viewport camera.

    Args:
        camera_label: Display label of the camera to render from.
        output_path: Absolute file path for the rendered image.
        width: Render width in pixels (must pair with height).
        height: Render height in pixels (must pair with width).
        engine: Render engine — "iray", "3delight", or "filament".
        iray_samples: Iray max samples override.
        idempotency_key: Optional key you choose (1-255 printable ASCII, no
            spaces). Resubmitting with the same key and the same arguments
            returns the original request instead of queuing a duplicate;
            reuse it when retrying a call that timed out.

    Returns:
        {"request_id": "rnd-XXXXXXXX", "status": "queued", "submitted_at": "..."}
    """
    params: dict[str, Any] = {"output_path": output_path, "camera": camera_label}
    if width is not None:
        params["width"] = width
    if height is not None:
        params["height"] = height
    if engine is not None:
        params["engine"] = engine
    if iray_samples is not None:
        params["iray_samples"] = iray_samples
    return await _execute_render(params, idempotency_key)


@mcp.tool(annotations=CREATE)
async def daz_batch_render_cameras_async(
    cameras: list[str],
    output_dir: str,
    base_filename: str = "render",
    engine: str | None = None,
    iray_samples: int | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Queue renders from multiple cameras as a validated batch.

    The server validates ALL cameras before enqueuing any render.
    This is all-or-nothing: if any camera name is invalid the entire batch is rejected.

    Args:
        cameras: List of camera display labels.
        output_dir: Directory where rendered images are saved.
        base_filename: Filename prefix. Output is <base_filename>_<camera>.png.
        engine: Render engine for all variants — "iray", "3delight", or "filament".
        iray_samples: Iray max samples override for all variants.
        idempotency_key: Optional key you choose (1-255 printable ASCII, no
            spaces). Resubmitting with the same key and the same arguments
            returns the original request instead of queuing a duplicate;
            reuse it when retrying a call that timed out.

    Returns:
        {
            "request_ids": ["rnd-XXXXXXXX", ...],
            "total": 3,
            "cameras": ["Cam_0", "Cam_45", "Cam_90"]
        }

    Example:
        batch = await daz_batch_render_cameras_async(
            cameras=["Cam_0", "Cam_45", "Cam_90"],
            output_dir="C:/renders/turntable"
        )
        for req_id in batch["request_ids"]:
            result = await daz_get_request_result(req_id, wait=True)
    """
    base: dict[str, Any] = {}
    if engine is not None:
        base["engine"] = engine
    if iray_samples is not None:
        base["iray_samples"] = iray_samples

    variants = [
        {"output_path": os.path.join(output_dir, f"{base_filename}_{cam}.png"), "camera": cam}
        for cam in cameras
    ]
    body: dict[str, Any] = {"variants": variants}
    if base:
        body["base"] = base

    data = await _execute_render_batch(body, idempotency_key)
    return {
        "request_ids": data.get("request_ids", []),
        "total": data.get("total", len(cameras)),
        "cameras": cameras,
    }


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

    Example — product photography with expression variants:
        daz_render_batch(
            base={"figure": "Genesis 9", "width": 1920, "height": 1080},
            variants=[
                {"output_path": "C:/out/neutral.png", "morphs": {"Smile": 0.0}},
                {"output_path": "C:/out/smile.png",   "morphs": {"Smile": 1.0}},
                {"output_path": "C:/out/serious.png", "morphs": {"Brow Down": 0.5}},
            ]
        )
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
    """Start an animation render asynchronously — returns immediately with a request_id.

    Queues a full animation render (all frames as an image sequence). This can
    take hours; use daz_get_request_status() to monitor progress and
    daz_get_request_result() to confirm completion.

    Args:
        output_dir: Directory where frame images are saved.
        start_frame: First frame (default: animation range start).
        end_frame: Last frame (default: animation range end).
        filename_pattern: Filename prefix (default: "frame"). Frame number appended.
        camera: Optional camera label (default: current render camera).
        idempotency_key: Optional key you choose (1-255 printable ASCII, no
            spaces). Resubmitting with the same key and the same arguments
            returns the original request instead of queuing a duplicate;
            reuse it when retrying a call that timed out.

    Returns:
        {"request_id": "script-XXXXXXXX", "status": "queued", "submitted_at": "..."}
    """
    return await _submit_animation(output_dir, start_frame, end_frame, filename_pattern, camera,
                                   idempotency_key)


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
        if status == "failed":
            raise ToolError(f"Async request failed: {data.get('error', 'unknown error')}")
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

    Example:
        # Quick test render
        daz_set_render_quality("draft")
        daz_render("/test.png")

        # Final quality async render
        daz_set_render_quality("final")
        req = await daz_render_async("/final.png")
        result = await daz_get_request_result(req["request_id"], wait=True)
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

async def daz_wait_for_request(
    request_id: str,
    poll_interval_seconds: float = 5.0,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """Poll an async request until it completes (or the wait runs out).

    Polls daz_get_request_status() every poll_interval_seconds, reporting each
    poll as MCP progress, until the request reaches a terminal state, then
    returns the full result.

    Args:
        request_id: Request ID from an async submission tool.
        poll_interval_seconds: Seconds between status checks (default 5).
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

    while True:
        status = await daz_get_request_status(request_id)
        await reporter.report(status)
        state = status.get("status", "unknown")

        if state in _COMPLETED:
            return await daz_get_request_result(request_id, wait=False)
        if state == "failed":
            raise ToolError(f"Async request failed: {status.get('error', 'unknown error')}")
        if state == "cancelled":
            return status

        if time.monotonic() >= deadline:
            raise StillRunningError(request_id, state, waited)

        await asyncio.sleep(poll_interval_seconds)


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

    Examples:
        daz_set_render_output(output_path="C:/renders/scene01.png")
        daz_set_render_output(width=3840, height=2160)           # 4K
        daz_set_render_output("C:/out/final.png", 1920, 1080)   # 1080p with path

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
