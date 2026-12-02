"""Scene-level MCP tools for DAZ Studio.

Covers scene I/O, node hierarchy traversal, viewport selection, and
in-memory scene state checkpoints.
"""
from __future__ import annotations

import datetime as _dt
import os
from typing import Any

from dazpy import DazSceneState
from fastmcp.exceptions import ToolError

from .. import _ui_automation
from .._annotations import CREATE, DESTRUCTIVE, READ_ONLY
from .._mcp import mcp, _execute, _execute_by_id
from .._client import get_daz_client, get_scene, run_dazpy
from .._errors import handle_dazpy_error, run_tool

# ---------------------------------------------------------------------------
# In-memory checkpoint store (cleared on server restart)
# ---------------------------------------------------------------------------

_CHECKPOINTS: dict[str, dict[str, Any]] = {}


# ---------------------------------------------------------------------------
# Scene info / load / save
# ---------------------------------------------------------------------------

@mcp.tool(annotations=READ_ONLY)
async def daz_scene_info() -> dict[str, Any]:
    """Return a snapshot of the current DAZ Studio scene.

    Returns figures (characters + clothing), cameras, lights, and the
    primary selection. Does not enumerate every scene node — use
    daz_execute for finer-grained queries.

    Returns a dict with:
      - sceneFile: path to the open .duf file, or empty string if unsaved
      - selectedNode: label of the primary selection, or null
      - figures: list of {name, label, type} for all DzSkeleton objects
      - cameras: list of {name, label} for all cameras
      - lights: list of {name, label, type} for all lights
      - totalNodes: total node count in the scene
    """
    def _run() -> dict[str, Any]:
        o = get_scene().overview()
        return {
            "sceneFile": o.get("scene_file", ""),
            "selectedNode": o.get("selected_node"),
            "figures": o.get("figures", []),
            "cameras": o.get("cameras", []),
            "lights": o.get("lights", []),
            "totalNodes": o.get("total_nodes", 0),
        }

    return await run_tool(_run)


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_load_file(
    file_path: str,
    merge: bool = True,
    dismiss_missing_files: bool = False,
) -> dict[str, Any]:
    """Load a DAZ Studio file into the current scene.

    Args:
        file_path: Absolute path to the file on the DAZ Studio machine
                   (.duf, .daz, .obj, .fbx, etc.).
        merge: If True (default), merge the file into the existing scene.
               If False, replace the current scene entirely.
               Ignored for ``.obj`` — OBJ import always merges via the silent
               importer at scale 1 (1 unit = 1 cm).
        dismiss_missing_files: Skip the files Studio can't find (textures,
               assets) by dismissing its Missing Files prompts, which otherwise
               block the call. Windows only, DAZ Studio on this machine.

    Returns:
      - success: true on success
      - file: the path that was loaded
      - with dismiss_missing_files: dialogs_dismissed and missing_files (the
        paths Studio logged as unresolved)

    Do not pass ``.bvh`` files. The native BVH importer always opens a modal
    Studio dialog (Bug 11); this call blocks until a human clicks it, and
    leaving the dialog open can hang or crash Studio. Parse the BVH and set
    keys with ``setValue(time, value)`` instead.
    """
    if file_path.lower().endswith(".bvh"):
        raise ToolError(
            "BVH cannot be loaded via daz_load_file: DzBvhImporter always "
            "opens a modal dialog that blocks the script server until a human "
            "confirms it (Bug 11). Do not wait on this call. Parse the BVH and "
            "apply keys with setValue(time, value), or use a dedicated pipeline "
            "script."
        )
    if file_path.lower().endswith(".obj"):
        # Stays a registered script: it drives DzObjImporter with RunSilent and
        # unit scale (no import-options dialog); dazpy has no OBJ importer.
        return await _execute_by_id(
            "vangard-import-obj",
            {"filePath": file_path, "scaleFactor": 1.0},
        )
    # Clear-then-merge for merge=False: never DzScene.OpenNew, whose "save
    # changes?" prompt would block the script server.
    load = run_tool(lambda: get_scene().load(file_path) if merge
                    else get_scene().load(file_path, replace=True))
    if not dismiss_missing_files:
        await load
        return {"success": True, "file": file_path}
    log_file = str(await run_tool(lambda: get_daz_client().execute("App.getLogFilename()").value))
    offset = os.path.getsize(log_file) if os.path.isfile(log_file) else 0
    try:
        _, dismissed = await _ui_automation.run_with_missing_files_driver(load)
    finally:
        load.close()  # no-op once awaited; avoids "never awaited" if the driver failed first
    return {"success": True, "file": file_path, "dialogs_dismissed": dismissed,
            "missing_files": _ui_automation.missing_paths_logged_since(log_file, offset)}


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_save_scene(file_path: str | None = None) -> dict[str, Any]:
    """Save the current DAZ Studio scene to disk.

    Without ``file_path`` this is equivalent to File → Save (Ctrl+S) — it
    overwrites the scene's existing file. With ``file_path`` it performs a
    Save As to a new location.

    Args:
        file_path: Absolute path for Save As (e.g. ``"C:/scenes/hero_v02.duf"``).
                   If omitted, saves to the scene's current filename.

    Returns:
        Dict with saved (True) and file_path used.

    Notes:
        - If the scene has never been saved and no file_path is given, DAZ may
          open a Save dialog; provide an explicit path to avoid this.
        - Call before daz_delete_node or major scene changes as a safety checkpoint.
    """
    def _run() -> dict[str, Any]:
        scene = get_scene()
        target = file_path
        if target is None:
            target = scene.filename()
            if not target:
                raise ToolError(
                    "Scene has not been saved yet; provide a file_path."
                )
        scene.save(target)
        return {"saved": True, "file_path": target}

    try:
        return await run_dazpy(_run)
    except ToolError:
        raise
    except Exception as e:
        handle_dazpy_error(e)


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_save_scene_copy(path: str) -> dict[str, Any]:
    """Save a copy of the current scene to a new path without changing the scene's filename.

    Unlike ``daz_save_scene`` with a new path (which performs a Save As and updates
    the scene's internal filename pointer), this tool preserves the original filename.
    For clean scenes it does a pure file copy; for dirty scenes it saves to the
    destination then restores the original filename.

    Args:
        path: Absolute destination path for the copy
              (e.g. ``"C:/backups/scene_backup.duf"``).

    Returns:
        Dict with:
        - ok: True on success
        - path: destination path written
        - source: original scene path that was copied
        - method: ``"file-copy"`` (clean scene) or ``"save-restore"`` (dirty scene)

    Notes:
        - The scene's active filename remains unchanged after this call.
        - Use ``daz_save_scene`` when you actually want to switch to a new file.
        - If the destination directory does not exist the server will raise an error.
    """
    try:
        return await run_dazpy(lambda: get_scene().save_copy(path))
    except ToolError:
        raise
    except Exception as e:
        handle_dazpy_error(e)


# ---------------------------------------------------------------------------
# Node hierarchy
# ---------------------------------------------------------------------------

@mcp.tool(annotations=READ_ONLY)
async def daz_get_node_hierarchy(
    node_label: str | None = None,
    max_depth: int | None = None,
) -> dict[str, Any]:
    """Get complete hierarchy tree for a node with all descendants.

    Returns the full hierarchical structure of a node, including all children,
    grandchildren, etc. Useful for understanding skeleton structure, bone
    relationships, and complex scene hierarchies.

    Args:
        node_label: Display label or internal name of the root node.
        max_depth: Maximum recursion depth (default 10, 0 = unlimited).
                   Use to limit deep hierarchies (e.g., Genesis 9 skeleton has 100+ bones).

    Returns:
      - node: Root node label
      - hierarchy: Nested structure with:
        - label: Node display label
        - name: Internal name
        - type: DazScript class name
        - children: List of child hierarchies (recursive)
      - totalDescendants: Total number of descendants
    """
    if not node_label:
        raise ToolError("node_label is required")
    depth = 10 if max_depth is None else max_depth

    def _camel(entry: dict) -> dict:
        out = {k: entry[k] for k in ("label", "name", "type")}
        out["elementID"] = entry.get("element_id")
        if entry.get("children"):
            out["children"] = [_camel(c) for c in entry["children"]]
        return out

    def _run() -> dict[str, Any]:
        r = get_scene().resolve_node(node_label).hierarchy(max_depth=depth)
        return {"node": r["node"], "hierarchy": _camel(r["hierarchy"]),
                "totalDescendants": r["total_descendants"]}

    return await run_tool(_run)


@mcp.tool(annotations=READ_ONLY)
async def daz_list_children(node_label: str) -> dict[str, Any]:
    """List direct children of a node.

    Returns only the immediate children (not grandchildren). Useful for
    exploring hierarchy one level at a time or checking if a node has children.

    Args:
        node_label: Display label or internal name of the parent node.

    Returns:
      - node: Parent node label
      - children: List of child objects with:
        - label: Child display label
        - name: Child internal name
      - count: Number of children
    """
    def _run() -> dict[str, Any]:
        scene = get_scene()
        node = scene.find_node_by_label(node_label)
        children = node.children
        items = [
            {"name": child._identifier.value, "label": child.label}  # pylint: disable=protected-access
            for child in children
        ]
        return {"node": node_label, "children": items, "count": len(items)}

    try:
        return await run_dazpy(_run)
    except ToolError:
        raise
    except Exception as e:
        handle_dazpy_error(e)


@mcp.tool(annotations=READ_ONLY)
async def daz_get_parent(node_label: str) -> dict[str, Any]:
    """Get parent node of a node.

    Returns the immediate parent of a node, or null if the node is a root node
    (no parent). Useful for traversing hierarchy upward.

    Args:
        node_label: Display label or internal name of the child node.

    Returns:
      - node: Child node label
      - parent: Parent node object with label and name, or null if no parent
    """
    def _run() -> dict[str, Any]:
        scene = get_scene()
        node = scene.find_node_by_label(node_label)
        parent = node.parent
        if parent is None:
            return {"node": node_label, "parent": None}
        return {
            "node": node_label,
            "parent": {
                "name": parent._identifier.value,  # pylint: disable=no-member,protected-access
                # astroid can't narrow `parent`'s type past the None-check above;
                # ._identifier.value is dazpy's documented way to read a node's
                # internal name (see daz-script-server's own README examples) —
                # used identically elsewhere in this file and camera_light.py.
                "label": parent.label,
            },
        }

    try:
        return await run_dazpy(_run)
    except ToolError:
        raise
    except Exception as e:
        handle_dazpy_error(e)


# ---------------------------------------------------------------------------
# Viewport selection
# ---------------------------------------------------------------------------

@mcp.tool(tags={"desktop"}, annotations=READ_ONLY)
async def daz_get_selected_nodes() -> dict[str, Any]:
    """Return the nodes currently selected in the DAZ Studio viewport.

    Useful when the user has manually selected items in DAZ Studio and wants
    the AI to act on that selection. The primary selection (last clicked) is
    flagged separately from any additional multi-selected nodes.

    Returns:
        Dict with:
        - count: total number of selected nodes
        - nodes: list of {label, name}
    """
    def _run() -> dict[str, Any]:
        scene = get_scene()
        nodes = scene.selected_nodes()
        items = [
            {"name": n._identifier.value, "label": n.label}  # pylint: disable=protected-access
            for n in nodes
        ]
        return {"count": len(items), "nodes": items}

    try:
        return await run_dazpy(_run)
    except ToolError:
        raise
    except Exception as e:
        handle_dazpy_error(e)


# ---------------------------------------------------------------------------
# In-memory scene state checkpoints
# ---------------------------------------------------------------------------

@mcp.tool(annotations=CREATE)
async def daz_save_scene_state(checkpoint_name: str) -> dict[str, Any]:
    """Save current scene state as a named in-memory checkpoint.

    Captures every figure's pose (bone rotations, morphs and node properties,
    as raw pre-ERC values) and fit-to target, plus camera and light transforms
    and light Flux / Shadow Softness / Spread Angle (dazpy DazSceneState).
    Use this before experimental changes so you can restore with
    daz_restore_scene_state.

    Args:
        checkpoint_name: Unique name for this checkpoint (e.g. "before_lighting_test").
                         Overwrites any existing checkpoint with the same name.

    Returns:
        Dict with checkpoint_name, node_count, and saved_at (ISO timestamp).

    Notes:
        Checkpoints are stored in the MCP server process memory and are lost if
        the server is restarted. They do not save materials, geometry, or HDR domes.
    """
    state = await run_tool(lambda: DazSceneState.capture(get_scene()))
    node_count = (len(state.skeleton_poses) + len(state.camera_transforms)
                  + len(state.light_transforms))
    now = _dt.datetime.now(_dt.timezone.utc).isoformat().replace("+00:00", "Z")
    _CHECKPOINTS[checkpoint_name] = {"state": state, "saved_at": now, "node_count": node_count}
    return {"checkpoint_name": checkpoint_name, "node_count": node_count, "saved_at": now}


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_restore_scene_state(checkpoint_name: str) -> dict[str, Any]:
    """Restore scene state from a previously saved checkpoint.

    Applies the transforms, morphs, and light properties captured by
    daz_save_scene_state back to the scene. Nodes that no longer exist
    are skipped and reported in the errors list.

    Args:
        checkpoint_name: Name of the checkpoint to restore.

    Returns:
        Dict with checkpoint_name, restored (internal node names, figures
        verified by read-back), skipped (nodes gone since the checkpoint),
        errors, and complete (True only if nothing was skipped or failed).

    Raises:
        ToolError: If no checkpoint with the given name exists.
    """
    if checkpoint_name not in _CHECKPOINTS:
        available = sorted(_CHECKPOINTS.keys())
        avail_str = (
            ", ".join(f'"{n}"' for n in available) if available else "(none saved)"
        )
        raise ToolError(
            f"Checkpoint '{checkpoint_name}' not found. Available: {avail_str}"
        )

    state = _CHECKPOINTS[checkpoint_name]["state"]
    report = await run_tool(lambda: state.apply(get_scene()))
    return {
        "checkpoint_name": checkpoint_name,
        "restored": report.get("restored", []),
        "skipped": report.get("skipped", []),
        "errors": report.get("errors", []),
        "complete": report.get("complete", not report.get("errors")),
    }


@mcp.tool(annotations=READ_ONLY)
async def daz_list_checkpoints() -> dict[str, Any]:
    """List all saved scene state checkpoints in the current session.

    Returns:
        Dict with checkpoints (list of {name, node_count, saved_at}) and count.

    Notes:
        Checkpoints are in-process memory; they are cleared when the server restarts.
    """
    items = [
        {
            "name": name,
            "node_count": data["node_count"],
            "saved_at": data["saved_at"],
        }
        for name, data in sorted(_CHECKPOINTS.items())
    ]
    return {"checkpoints": items, "count": len(items)}


# ---------------------------------------------------------------------------
# Undo / redo (DzUndoStack)
# ---------------------------------------------------------------------------

_MAX_UNDO_STEPS = 50

# Steps the global undo stack and reports what it stepped over. Stops early
# when the stack runs out. ``undo()``/``redo()`` return false on failure in
# current builds; older builds return nothing, so only an explicit false stops.
_UNDO_SCRIPT = """(function(){
    var a = getArguments()[0] || {};
    var st = UndoStack;
    function count(fn) { return typeof st[fn] === "function" ? st[fn]() : null; }
    var done = [];
    for (var i = 0; i < a.steps; i++) {
        if (a.redo ? !st.canRedo() : !st.canUndo()) break;
        var caption = String(a.redo ? st.getRedoCaption() : st.getUndoCaption());
        if ((a.redo ? st.redo() : st.undo()) === false) break;
        done.push(caption);
    }
    return {
        done: done,
        can_undo: st.canUndo(), can_redo: st.canRedo(),
        undo_caption: String(st.getUndoCaption()), redo_caption: String(st.getRedoCaption()),
        undo_steps: count("getNumUndoItems"), redo_steps: count("getNumRedoItems")
    };
})()"""


@mcp.tool(tags={"desktop"}, annotations=CREATE)
async def daz_undo(steps: int = 1, redo: bool = False) -> dict[str, Any]:
    """Undo (``redo=True``: redo) the last ``steps`` changes, as Edit > Undo does.

    Stops early when the stack runs out; ``steps=0`` only reports the stack.
    A tool call can leave several undo steps or none (renders, saves), so read
    the captions. For a rollback over many changes use
    daz_save_scene_state / daz_restore_scene_state.

    Args:
        steps: Steps to undo or redo, 0-50 (default 1).
        redo: Redo instead of undo.

    Returns:
        ``undone`` / ``redone`` (captions, most recent first), ``next_undo``,
        ``next_redo``, ``can_undo``, ``can_redo``, ``undo_steps``, ``redo_steps``.
    """
    if not 0 <= steps <= _MAX_UNDO_STEPS:
        raise ToolError(f"steps must be 0-{_MAX_UNDO_STEPS}; got {steps}")
    data = await _execute(_UNDO_SCRIPT, {"steps": steps, "redo": redo})
    return {
        ("redone" if redo else "undone"): data.get("done", []),
        "next_undo": data.get("undo_caption") or None,
        "next_redo": data.get("redo_caption") or None,
        "can_undo": data.get("can_undo"),
        "can_redo": data.get("can_redo"),
        "undo_steps": data.get("undo_steps"),
        "redo_steps": data.get("redo_steps"),
    }
