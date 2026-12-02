"""Export and import node configurations (transforms, light and camera
settings, skeleton poses) as JSON.

Split out of the former tools/cinematic.py; tool names are unchanged.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastmcp.exceptions import ToolError

from dazpy.exceptions import NodeNotFoundError

from .._annotations import DESTRUCTIVE
from .._mcp import mcp
from .._client import get_scene
from .._errors import run_tool


# ---------------------------------------------------------------------------
# Phase 4.12: Multi-Scene Management tools
# ---------------------------------------------------------------------------


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_export_node_config(
    output_path: str,
    node_labels: list[str] | None = None,
    include_types: list[str] | None = None,
) -> dict:
    """Export scene node properties to a JSON file for reuse across scenes.

    Reads transforms, morphs, lights, and camera settings from the current scene
    and writes them to a JSON file on disk. The file can be loaded back into any
    scene with daz_import_node_config — even after a server restart or in a
    completely different DAZ Studio scene.

    This complements the in-memory daz_save_scene_state / daz_restore_scene_state
    system by providing persistent, portable, file-based storage.

    Args:
        output_path: Absolute path for the output JSON file (e.g.
            "C:/shots/hero_pose.json"). The file is created or overwritten.
        node_labels: List of node labels to capture. If omitted or empty, captures
            all skeletons, cameras, and lights in the scene.
        include_types: List of property categories to capture. Defaults to all:
            - "transforms": XTranslate/YTranslate/ZTranslate/XRotate/YRotate/ZRotate/Scale
            - "morphs": All non-zero numeric morph properties
            - "lights": Flux, Shadow Softness, Spread Angle, Photometric Mode
            - "cameras": FocalLength, Focal Distance, F/Stop, DOF properties

    Returns:
        dict with keys: outputPath, nodeCount, propertyCount, morphCount,
        nodeLabels (list of captured nodes), fileSizeBytes, suggestions.

    Notes:
        - Morphs are only captured if their value is non-zero (active morphs only)
        - Output file is human-readable JSON — you can inspect and hand-edit it
        - Use daz_import_node_config to restore in any scene
        - For in-session (non-persistent) checkpoints, use daz_save_scene_state
        - Node matching on import uses exact label matching
    """
    if not output_path:
        raise ToolError("output_path must not be empty")

    valid_include_types = {"transforms", "morphs", "lights", "cameras"}
    if include_types is None:
        include_types = list(valid_include_types)
    else:
        invalid = set(include_types) - valid_include_types
        if invalid:
            raise ToolError(
                f"Invalid include_types: {sorted(invalid)}. "
                f"Valid: {sorted(valid_include_types)}"
            )

    # Read from DAZ Studio
    result = await run_tool(lambda: _read_node_config(node_labels or [], include_types))

    # Write to disk (Python side handles file I/O)
    config_data = result.get("config", {})
    summary = result.get("summary", {})

    output_file = Path(output_path)
    try:
        output_file.parent.mkdir(parents=True, exist_ok=True)
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump({
                "vangard_config_version": "1.0",
                "include_types": include_types,
                "node_count": summary.get("nodes", 0),
                "nodes": config_data,
            }, f, indent=2)
    except OSError as e:
        raise ToolError(f"Failed to write config file: {e}") from e

    file_size = output_file.stat().st_size

    return {
        "outputPath": str(output_file),
        "nodeCount": summary.get("nodes", 0),
        "propertyCount": summary.get("properties", 0),
        "morphCount": summary.get("morphs", 0),
        "nodeLabels": list(config_data.keys()),
        "fileSizeBytes": file_size,
        "suggestions": [
            "Use daz_import_node_config to restore this setup in any scene",
            "Edit the JSON file to adjust specific values before importing",
            "Keep pose files, lighting files, and camera files separate for modular reuse",
        ],
    }


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_import_node_config(
    input_path: str,
    node_labels: list[str] | None = None,
    skip_missing: bool = True,
    scale_transforms: float = 1.0,
) -> dict:
    """Apply a previously exported node configuration file to the current scene.

    Reads a JSON config file created by daz_export_node_config and applies the
    stored property values to matching nodes in the current scene. Nodes are
    matched by exact label. Missing nodes are skipped by default.

    Args:
        input_path: Absolute path to the JSON config file to import.
        node_labels: Subset of node labels to import from the file. If omitted,
            all nodes in the file are imported. Use this to import just Alice's
            pose from a file that contains multiple characters.
        skip_missing: If True (default), silently skip nodes in the file that
            don't exist in the current scene. If False, report them as errors.
        scale_transforms: Scale factor applied to XTranslate/YTranslate/ZTranslate
            values before applying (default 1.0 = no scaling). Use 0.01 to convert
            cm→m if the source scene used different units.

    Returns:
        dict with keys: inputPath, totalNodes, successCount, failureCount,
        skippedCount, results (per-node detail), suggestions.

    Notes:
        - Node matching is exact label matching — rename nodes in the scene if needed
        - Only properties that exist on the target node are set; others are skipped
        - Morph properties that don't exist on a different figure generation are silently skipped
        - Use scale_transforms=1.0 for scenes in the same unit system
        - For in-session restoration (faster), use daz_restore_scene_state instead
    """
    if not input_path:
        raise ToolError("input_path must not be empty")
    if not 0.0001 <= scale_transforms <= 1000.0:
        raise ToolError("scale_transforms must be between 0.0001 and 1000.0")

    input_file = Path(input_path)
    if not input_file.exists():
        raise ToolError(f"Config file not found: {input_path}")

    try:
        with open(input_file, encoding="utf-8") as f:
            file_data = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise ToolError(f"Failed to read config file: {e}") from e

    # Support both raw dict and the versioned wrapper written by export
    if "nodes" in file_data:
        config = file_data["nodes"]
    else:
        config = file_data

    # Filter to requested node labels
    if node_labels:
        config = {k: v for k, v in config.items() if k in node_labels}
        missing_labels = [lbl for lbl in node_labels if lbl not in config]
        if missing_labels:
            raise ToolError(
                f"These node labels were not found in the config file: {missing_labels}"
            )

    if not config:
        raise ToolError("No nodes to import (config is empty after filtering)")

    # Apply to DAZ Studio
    result = await run_tool(lambda: _write_node_config(config, skip_missing, scale_transforms))

    return {
        "inputPath": str(input_file),
        "totalNodes": result.get("totalNodes", 0),
        "successCount": result.get("successCount", 0),
        "failureCount": result.get("failureCount", 0),
        "skippedCount": result.get("skippedCount", 0),
        "results": result.get("results", []),
        "suggestions": [
            "Check 'skipped' nodes — they weren't found in the current scene",
            "Check 'partial' nodes — some properties didn't exist on the figure generation",
            "Use node_labels filter to import only specific characters from a multi-node file",
        ],
    }


# --- node config (export/import) on dazpy ----------------------------------

_CFG_TRANSFORMS = ("XTranslate", "YTranslate", "ZTranslate", "XRotate", "YRotate", "ZRotate",
                   "XScale", "YScale", "ZScale", "Scale")
_CFG_LIGHT = ("Flux", "Shadow Softness", "Spread Angle", "Photometric Mode")
_CFG_CAMERA = ("FocalLength", "Focal Distance", "Focus Distance", "F/Stop", "Depth of Field",
               "DOF Active")


def _skeleton_nodes(scene: Any) -> list:
    return scene.skeletons()


def _read_node_config(node_labels: list[str], include_types: list[str]) -> dict:
    """Capture name-keyed numeric properties per node (one call per node)."""
    scene = get_scene()
    if node_labels:
        nodes = []
        for label in node_labels:
            try:
                nodes.append(scene.resolve_node(label))
            except NodeNotFoundError:
                continue
    else:
        nodes = list(_skeleton_nodes(scene))
        nodes += [scene.resolve_node(str(c.element_id)) for c in scene.camera_info()]
        nodes += [scene.resolve_node(str(li.element_id)) for li in scene.light_info()]
    wanted = set()
    if "transforms" in include_types:
        wanted |= set(_CFG_TRANSFORMS)
    if "lights" in include_types:
        wanted |= set(_CFG_LIGHT)
    if "cameras" in include_types:
        wanted |= set(_CFG_CAMERA)
    config: dict[str, dict] = {}
    summary = {"nodes": 0, "properties": 0, "morphs": 0}
    for node in nodes:
        info = node.describe()
        data: dict[str, Any] = {"_type": info.type}
        others = {}
        for d in node.property_details("numeric"):
            if d.name in wanted:
                data[d.name] = d.value
            elif d.name not in _CFG_TRANSFORMS + _CFG_LIGHT + _CFG_CAMERA and d.value:
                others[d.name] = d.value
        if "morphs" in include_types:
            data.update(others)
            summary["morphs"] += len(others)
        config[info.label] = data
        summary["nodes"] += 1
        summary["properties"] += len(data) - 1
    return {"config": config, "summary": summary}


def _write_node_config(config: dict, skip_missing: bool, scale: float) -> dict:
    """Apply a node config in one dazpy batch; per-node ok/partial/skipped/error."""
    ops, owners = [], []
    for label, data in config.items():
        for name, value in data.items():
            if name == "_type":
                continue
            if scale != 1.0 and name in ("XTranslate", "YTranslate", "ZTranslate"):
                value = value * scale
            ops.append((label, name, value))
            owners.append(label)
    results = get_scene().set_numeric_properties(ops) if ops else []
    per_node: dict[str, dict] = {label: {"node": label, "applied": [], "failed": [],
                                         "missing": False} for label in config}
    for (label, name, _value), r in zip(ops, results):
        entry = per_node[label]
        if r.ok:
            entry["applied"].append(name)
        elif (r.error or "").startswith("Node not found"):
            entry["missing"] = True
        else:
            entry["failed"].append({"property": name, "error": r.error})
    return _summarize_node_writes(per_node, skip_missing)


def _summarize_node_writes(per_node: dict[str, dict], skip_missing: bool) -> dict:
    out, counts = [], {"ok": 0, "bad": 0, "skipped": 0}
    for label, e in per_node.items():
        if e["missing"]:
            key = "skipped" if skip_missing else "bad"
            counts[key] += 1
            out.append({"node": label, "status": "skipped" if skip_missing else "error",
                        "reason": "not found in scene"})
            continue
        status = "ok" if not e["failed"] else ("partial" if e["applied"] else "error")
        counts["bad" if status == "error" else "ok"] += 1
        out.append({"node": label, "status": status, "applied": e["applied"],
                    "failed": e["failed"]})
    return {"results": out, "successCount": counts["ok"], "failureCount": counts["bad"],
            "skippedCount": counts["skipped"], "totalNodes": len(per_node)}
