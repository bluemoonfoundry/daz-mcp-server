"""Animation timeline and keyframe tools for DAZ Studio."""
from __future__ import annotations

from typing import Any

from dazpy.exceptions import DazError, PropertyNotFoundError
from fastmcp.exceptions import ToolError

from .._annotations import DESTRUCTIVE, EDIT, READ_ONLY
from .._mcp import mcp
from .._client import get_async_daz_client, get_scene, run_dazpy
from .._errors import handle_dazpy_error, run_tool


def _keyed_property(node_label: str, property_name: str) -> tuple[str, Any]:
    """Resolve (node label, DazProperty) for a keyframe tool."""
    node = get_scene().resolve_node(node_label)
    try:
        prop = node.find_numeric_property(property_name)
    except PropertyNotFoundError as e:
        raise ToolError(f"Property not found: {property_name} on {node_label}") from e
    return node.describe().label, prop


def _frame_out(frame: float) -> float | int:
    return int(frame) if float(frame).is_integer() else frame


# ---------------------------------------------------------------------------
# Tools — keyframe management. Frames are timeline frames, converted to
# DzTime ticks by dazpy (the old scripts used the frame number as ticks).
# ---------------------------------------------------------------------------


@mcp.tool(annotations=EDIT)
async def daz_set_keyframe(
    node_label: str,
    property_name: str,
    frame: int,
    value: float,
) -> dict[str, Any]:
    """Set a keyframe on a property at specified frame.

    Creates or updates a keyframe for a numeric property at the given frame number.
    This is the fundamental operation for creating property animations.

    Args:
        node_label: Display label of the node.
        property_name: Property label or internal name.
        frame: Frame number (integer, typically 0-based).
        value: Value to set at this frame.

    Returns:
      - success: true on success
      - node: node label
      - property: property label
      - frame: frame number
      - value: value set at the keyframe

    Note:
        - DAZ Studio interpolates between keyframes automatically
        - Setting a keyframe at an existing frame updates the value
        - Frames are typically 0-based integers
        - Use daz_set_frame_range() to define the animation length first
    """
    def _run() -> dict[str, Any]:
        label, prop = _keyed_property(node_label, property_name)
        kept = prop.set_key_at_frame(frame, value)
        return {"success": True, "node": label, "property": prop.label, "frame": frame,
                "value": value if kept is None else kept}

    return await run_tool(_run)


@mcp.tool(annotations=READ_ONLY)
async def daz_get_keyframes(
    node_label: str,
    property_name: str,
) -> dict[str, Any]:
    """Get all keyframes for a property.

    Returns all keyframes currently set on a property, including frame numbers
    and values. Useful for inspecting existing animations or copying keyframes.

    Args:
        node_label: Display label of the node.
        property_name: Property label or internal name.

    Returns:
      - keyframes: Array of {frame, value} objects
      - count: Number of keyframes

    Note:
        - Returns empty array if property has no keyframes
        - Keyframes are returned in frame order
        - Frame numbers are integers (fractional if a key sits between
          frames), values are floats
    """
    def _run() -> dict[str, Any]:
        _label, prop = _keyed_property(node_label, property_name)
        keys = [{"frame": _frame_out(f), "value": v} for f, v in prop.keys_by_frame()]
        return {"keyframes": keys, "count": len(keys)}

    return await run_tool(_run)


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_remove_keyframe(
    node_label: str,
    property_name: str,
    frame: int,
) -> dict[str, Any]:
    """Remove a keyframe at specified frame.

    Deletes a single keyframe from a property at the given frame number.
    Other keyframes on the property remain unchanged.

    Args:
        node_label: Display label of the node.
        property_name: Property label or internal name.
        frame: Frame number of keyframe to remove.

    Returns:
      - success: true
      - node: node label
      - property: property label
      - frame: frame number
      - removed: true if keyframe existed and was removed, false if no keyframe at that frame

    Note:
        - If no keyframe exists at the frame, removed=false (not an error)
        - Other keyframes remain unchanged
        - Use daz_clear_animation() to remove all keyframes at once
    """
    def _run() -> dict[str, Any]:
        label, prop = _keyed_property(node_label, property_name)
        removed = prop.remove_key_at_frame(frame)
        return {"success": True, "node": label, "property": prop.label, "frame": frame,
                "removed": removed}

    return await run_tool(_run)


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_clear_animation(
    node_label: str,
    property_name: str,
) -> dict[str, Any]:
    """Remove all keyframes from a property.

    Clears all animation data from a property, returning it to a static (non-animated)
    state. More efficient than removing keyframes individually.

    Args:
        node_label: Display label of the node.
        property_name: Property label or internal name.

    Returns:
      - success: true
      - node: node label
      - property: property label
      - removed: number of keyframes removed

    Note:
        - Removes all keyframes in a single operation
        - More efficient than calling daz_remove_keyframe() repeatedly
        - Property retains its current value after clearing
        - Returns count of keyframes that were removed
    """
    def _run() -> dict[str, Any]:
        label, prop = _keyed_property(node_label, property_name)
        return {"success": True, "node": label, "property": prop.label,
                "removed": prop.clear_keys()}

    return await run_tool(_run)


# ---------------------------------------------------------------------------
# Tools — timeline navigation (dazpy migration)
# ---------------------------------------------------------------------------


@mcp.tool(annotations=EDIT)
async def daz_set_frame(frame: int) -> dict[str, Any]:
    """Set current animation frame.

    Moves the timeline to the specified frame. This updates the scene to show
    the state at that frame, evaluating all animated properties.

    Args:
        frame: Frame number to move to (integer).

    Returns:
      - success: true
      - frame: new current frame
      - previousFrame: frame number before the change

    Note:
        - Scene updates to show animated state at the frame
        - All animated properties evaluate at the new frame
        - Frame numbers are typically 0-based integers
        - Use with daz_render() to export animation frames
    """
    def _run() -> dict:
        scene = get_scene()
        prev = scene.frame()
        scene.set_frame(int(frame))
        return {"success": True, "frame": frame, "previousFrame": prev}

    try:
        return await run_dazpy(_run)
    except Exception as e:
        handle_dazpy_error(e)


@mcp.tool(annotations=EDIT)
async def daz_set_frame_range(start_frame: int, end_frame: int) -> dict[str, Any]:
    """Set animation frame range (start and end).

    Defines the playback range for the animation timeline. This determines
    which frames are included when playing or exporting animation.

    Args:
        start_frame: First frame of animation (typically 0).
        end_frame: Last frame of animation.

    Returns:
      - success: true
      - startFrame: new start frame
      - endFrame: new end frame
      - previousStart: previous start frame
      - previousEnd: previous end frame

    Note:
        - Frame range is inclusive (both start and end frames are included)
        - Default FPS in DAZ Studio is typically 30
        - Duration in seconds = (end - start + 1) / fps
        - Example: frames 0-29 at 30fps = 1 second (30 frames)
    """
    if end_frame < start_frame:
        raise ToolError(
            f"end_frame ({end_frame}) must be >= start_frame ({start_frame})"
        )

    def _run() -> dict:
        scene = get_scene()
        prev = scene.anim_range()
        scene.set_play_range(int(start_frame), int(end_frame))
        scene.set_anim_range(int(start_frame), int(end_frame))
        return {
            "success": True,
            "startFrame": start_frame,
            "endFrame": end_frame,
            "previousStart": prev["start"],
            "previousEnd": prev["end"],
        }

    try:
        return await run_dazpy(_run)
    except Exception as e:
        handle_dazpy_error(e)


@mcp.tool(annotations=READ_ONLY)
async def daz_get_animation_info() -> dict[str, Any]:
    """Get animation timeline info (current frame, range, fps).

    Returns information about the current animation timeline state, including
    the current frame, frame range, and frames per second.

    Returns:
      - currentFrame: current timeline position
      - startFrame: first frame of animation range
      - endFrame: last frame of animation range
      - fps: frames per second
      - totalFrames: total number of frames (endFrame - startFrame + 1)
      - durationSeconds: animation duration in seconds

    Note:
        - FPS is typically 30 in DAZ Studio
        - Frame range is inclusive (both start and end are included)
        - totalFrames includes both start and end frames
        - Use before rendering animation to know frame count
    """
    def _run() -> dict:
        scene = get_scene()
        current = scene.frame()
        anim = scene.anim_range()
        # DAZ Studio uses 4800 ticks/second; time_step = ticks per frame
        # (dazpy falls back to 160, i.e. 30 fps, on a non-numeric reply).
        step = scene.time_step()
        fps = round(4800 / step)
        start = anim["start"]
        end = anim["end"]
        total = max(0, end - start + 1)
        return {
            "currentFrame": current,
            "startFrame": start,
            "endFrame": end,
            "fps": fps,
            "totalFrames": total,
            "durationSeconds": round(total / fps, 3) if fps > 0 else 0.0,
        }

    try:
        return await run_dazpy(_run)
    except Exception as e:
        handle_dazpy_error(e)


_MAX_SAMPLE_FRAMES = 200


def _r(point: Any) -> list[float]:
    return [round(float(c), 3) for c in point]


@mcp.tool(annotations=READ_ONLY)
async def daz_sample_figure_frames(
    frames: list[int],
    figure: str | None = None,
    bones: list[str] | None = None,
    surfaces: list[str] | None = None,
) -> dict[str, Any]:
    """Sample a figure's deformed mesh across animation frames, summarized per frame.

    One native call evaluates the figure at each frame (the current frame is
    restored). Use it to check an animation without rendering: feet sinking
    through or floating above the floor (``lowest_y``), a hand reaching a
    target (``bones``), or where part of the body goes (``surfaces``).

    Args:
        frames: Frame numbers, 1-200.
        figure: Figure label or name (default: the first figure).
        bones: Bone names whose world positions to return per frame.
        surfaces: Limit the bounding box to these surfaces' vertices
            (e.g. ["Hands"]); default: the whole figure (base cage).

    Returns:
        ``figure``, ``vertex_count``, ``frames`` ([{frame, bbox: {min, max},
        lowest_y, bones?}], world cm) and ``range`` ({lowest_y, lowest_frame}).
    """
    if not 1 <= len(frames) <= _MAX_SAMPLE_FRAMES:
        raise ToolError(f"frames must list 1-{_MAX_SAMPLE_FRAMES} frame numbers; "
                        f"got {len(frames)}")
    try:
        geo = await get_async_daz_client().export_geometry_frames(
            frames, node=figure, bones=bones or None, surfaces=surfaces or None)
    except DazError as exc:
        handle_dazpy_error(exc)
    out_frames = []
    for i, frame in enumerate(geo.frames):
        verts = geo.vertices[i]
        lo = [min(v[k] for v in verts) for k in range(3)] if verts else [0.0] * 3
        hi = [max(v[k] for v in verts) for k in range(3)] if verts else [0.0] * 3
        entry: dict[str, Any] = {"frame": frame, "bbox": {"min": _r(lo), "max": _r(hi)},
                                 "lowest_y": round(lo[1], 3)}
        if geo.bone_names:
            entry["bones"] = {name: _r(geo.bones[i][b])
                              for b, name in enumerate(geo.bone_names)}
        out_frames.append(entry)
    lowest = min(out_frames, key=lambda f: f["lowest_y"])
    return {"figure": figure or "first figure", "vertex_count": geo.num_vertices,
            "frames": out_frames,
            "range": {"lowest_y": lowest["lowest_y"], "lowest_frame": lowest["frame"]}}
