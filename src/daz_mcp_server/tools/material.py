"""Material and surface tools for DAZ Studio scene nodes."""
from __future__ import annotations

import gzip
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from fastmcp.exceptions import ToolError

from dazpy.exceptions import MaterialError

from .._annotations import DESTRUCTIVE, EDIT, READ_ONLY
from .._mcp import mcp
from .._client import get_scene
from .._errors import run_tool

_STOCK_UBER_PRESET = "Shader Presets/Iray/DAZ Uber/!Iray Uber Base.duf"


async def _material_tool(fn: Any) -> dict[str, Any]:
    """run_tool, plus MaterialError/ValueError -> ToolError with dazpy's message."""
    def _wrapped() -> dict[str, Any]:
        try:
            return fn()
        except (MaterialError, ValueError) as e:
            raise ToolError(str(e)) from e
    return await run_tool(_wrapped)

_MAP_EXT = re.compile(r"\.(?:jpe?g|png|tiff?|gif|bmp|exr|hdr|dsf)$", re.I)


def extract_preset_map_paths(preset_path: str) -> list[str]:
    """Return every texture-map path referenced anywhere in a .duf/.dsf preset."""
    path = Path(preset_path)
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    data = json.loads(raw.decode("utf-8"))
    found: list[str] = []
    seen: set[str] = set()

    def walk(obj: Any) -> None:
        if isinstance(obj, str):
            # DSON stores paths URL-encoded ("%20" for a space): decode, or a map
            # that exists on disk is reported missing. A bare file name is an
            # image_library id/name/label, not a path; checking it made every
            # stock preset with an image library look broken (fork Bug 23).
            base = unquote(obj.split("#", 1)[0]).replace("\\", "/")
            if "/" in base and _MAP_EXT.search(base) and base not in seen:
                seen.add(base)
                found.append(base)
        elif isinstance(obj, dict):
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for value in obj:
                walk(value)

    walk(data)
    return found


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@mcp.tool(annotations=READ_ONLY)
async def daz_list_materials(node_label: str) -> dict[str, Any]:
    """List all material zones on a scene node.

    Returns the index, internal name, display label, and DAZ shader class for
    every surface zone on the node's geometry. Use the returned ``label`` value
    as the ``material_name`` argument in ``daz_get_material`` and
    ``daz_set_material_property``.

    Args:
        node_label: Display label or internal name of the target node.

    Returns:
        Dict with keys:
        - node: confirmed node label
        - material_count: number of surface zones
        - materials: list of {index, name, label, shader}
    """
    def _run() -> dict[str, Any]:
        mats = get_scene().resolve_node(node_label).material_info()
        return {
            "node": node_label,
            "material_count": len(mats),
            "materials": [{"index": m.index, "name": m.name, "label": m.label,
                           "shader": m.shader} for m in mats],
        }

    return await _material_tool(_run)


@mcp.tool(annotations=READ_ONLY)
async def daz_get_material(node_label: str, material_name: str) -> dict[str, Any]:
    """Get all properties of a named material zone on a node.

    Returns every property on the surface with its type (numeric, color, image)
    and current value. Use this to discover settable property names before
    calling ``daz_set_material_property``.

    Color values are returned as ``"#RRGGBB"`` hex strings.
    Image values are returned as file paths (or null if no map is loaded).
    Color and numeric channels also carry ``map``: the file path of a texture
    bound to that channel, or null. A map overrides the value in the render,
    so check ``map`` before treating a channel as untextured.

    Args:
        node_label: Display label or internal name of the target node.
        material_name: Label or name of the material zone (from daz_list_materials).

    Returns:
        Dict with keys:
        - node, material, shader: confirmed identifiers
        - property_count: total number of properties
        - properties: list of {name, label, type, value, map}
    """
    def _run() -> dict[str, Any]:
        node = get_scene().resolve_node(node_label)
        mat = node.resolve_material(material_name)
        info = mat.describe()
        props = [{"name": p.name, "label": p.label, "type": p.type, "value": p.value,
                  "map": p.map} for p in mat.property_values()]
        return {"node": node.describe().label, "material": info.label, "shader": info.shader,
                "property_count": len(props), "properties": props}

    return await _material_tool(_run)


@mcp.tool(annotations=EDIT)
async def daz_set_material_property(
    node_label: str,
    material_name: str,
    property_name: str,
    value: Any,
) -> dict[str, Any]:
    """Set a property on a named material zone.

    For **numeric** properties (e.g. "Metallic Weight", "Glossy Roughness",
    "Cutout Opacity") pass a float in the property's native range (usually 0–1).

    For **color** properties (e.g. "Diffuse Color", "Emission Color") pass a
    hex string: ``"#RRGGBB"`` (e.g. ``"#FF8040"``).

    Use ``daz_list_materials`` to find zone names and ``daz_get_material`` to
    discover property names and their types.

    Args:
        node_label: Display label of the target node.
        material_name: Label of the material zone to modify.
        property_name: Display label or internal name of the property.
        value: Float for numeric properties; ``"#RRGGBB"`` string for color properties.

    Returns:
        Dict confirming node, material, property, type, and the value applied.
    """
    def _run() -> dict[str, Any]:
        node = get_scene().resolve_node(node_label)
        mat = node.resolve_material(material_name)
        written = mat.set_property_value(property_name, value)
        return {"node": node.describe().label, "material": mat.describe().label,
                "property": written.label, "type": written.type, "value": written.value}

    return await _material_tool(_run)


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_apply_material_preset(
    node_label: str,
    preset_path: str,
    allow_missing: bool = False,
) -> dict[str, Any]:
    """Apply a DAZ material preset (.duf) file to a scene node.

    Selects the named node and calls ``App.getContentMgr().openFile()`` with the
    preset path so DAZ Studio applies the material channels defined in the file.
    This is the same operation as dragging a material preset from Smart Content
    onto a figure in the DAZ Studio UI.

    The node must already be present in the scene.  The preset must be a material
    preset ``.duf`` file — not a full scene or prop file.

    Texture paths referenced by the preset are resolved before ``openFile``.
    Missing maps abort with an error instead of opening Studio's Missing Files
    dialog (which blocks the script server and can crash DAZ if left open).

    Args:
        node_label: Display label of the node to apply the material to
            (e.g. ``"Genesis 9"``).
        preset_path: Absolute path to the ``.duf`` material preset file
            (e.g. ``"C:/DAZ/My Library/Materials/Skin/Hero Skin.duf"``).
        allow_missing: If True, apply anyway when maps are missing (dialog risk).

    Returns:
        Dict with keys:
        - success: true on success
        - node: confirmed node label
        - preset: path used
        - materials: list of material slot labels on the node after application
        - material_count: number of material slots
    """
    try:
        map_paths = extract_preset_map_paths(preset_path)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError, gzip.BadGzipFile) as exc:
        raise ToolError(f"Failed to read material preset {preset_path!r}: {exc}") from exc
    def _run() -> dict[str, Any]:
        node = get_scene().resolve_node(node_label)
        mats = node.apply_surface_preset(preset_path, map_paths=map_paths,
                                         allow_missing=allow_missing)
        return {"success": True, "node": node.describe().label, "preset": preset_path,
                "materials": [m.label for m in mats], "material_count": len(mats)}

    return await _material_tool(_run)


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_convert_to_iray_uber(
    node_label: str, preset_path: str | None = None
) -> dict[str, Any]:
    """Upgrade every material zone on a node from DzDefaultMaterial to DzUberIrayMaterial.

    Content merged into a scene as raw DSON (a hand-authored .duf, or output from a
    from-scratch scene-merge exporter) reliably instantiates materials as the legacy
    ``DzDefaultMaterial`` ("DAZ Studio Default (RSL)" in Daz's UI) instead of the real
    Iray Uber shader class, no matter how complete the material's channel data is.
    That legacy shader does not read modern channel fields like ``image_file`` at all,
    so textures silently fail to display regardless of how correct the underlying data is.

    This tool fixes it by going through Daz's own shader-preset **application** codepath
    instead — the same thing that runs when a user drags a Shader Preset from Smart
    Content onto a figure (``App.getContentMgr().openFile()`` on the selected node).
    That path builds a genuine native shader object rather than parsing one from JSON,
    and reliably promotes every material zone on the node to ``DzUberIrayMaterial``.

    **This resets every channel on every zone to shader defaults.** Follow up with
    ``daz_get_material`` / ``daz_set_material_property`` per zone to restore actual
    diffuse/PBR values and texture maps (color values you set afterward should already
    be in Daz's expected space — see the color-property gotcha in daz://guide/dazscript if
    you're feeding in already-linear values from another DCC rather than a UI hex color).

    Args:
        node_label: Display label of the node whose materials should be upgraded.
        preset_path: Absolute path to a "preset_shader"-type .duf file. If omitted,
            resolves Daz Studio's own stock "!Iray Uber Base" preset (ships with every
            installation) via the content manager — no need to know where the user's
            library lives.

    Returns:
        Dict with keys:
        - success: true on success
        - node: confirmed node label
        - preset: the preset path that was applied
        - before: list of {label, shader} for every zone before conversion
        - after: list of {label, shader} for every zone after conversion
    """
    def _run() -> dict[str, Any]:
        scene = get_scene()
        node = scene.resolve_node(node_label)
        path = preset_path or scene.content_path(_STOCK_UBER_PRESET)
        if not path:
            raise ToolError(
                "No presetPath given and the stock 'Iray Uber Base' preset could not be "
                "located in any configured content directory. Pass an explicit presetPath."
            )
        before = [{"label": m.label, "shader": m.shader} for m in node.material_info()]
        after = [{"label": m.label, "shader": m.shader}
                 for m in node.apply_surface_preset(path)]
        return {"success": True, "node": node.describe().label, "preset": path,
                "before": before, "after": after}

    return await _material_tool(_run)


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_copy_material(
    source_node: str,
    source_material_name: str,
    dest_node: str,
    dest_material_name: str,
) -> dict[str, Any]:
    """Copy all property values from one material slot to another within the scene.

    Iterates every property on the source material and sets the matching property
    on the destination material, including texture maps on color and numeric
    channels.  Properties that exist on the source but not the destination are
    silently skipped.  Both nodes must already be loaded in the scene.  The copy
    is one undo step ("Copy Material"), so ``daz_undo`` reverts all of it.

    A destination channel that has a map where the source has none keeps its
    map (maps are never cleared); those channels are listed in
    ``maps_not_cleared``.

    Useful for duplicating a skin material from one character to another, or
    copying a surface finish between props of the same type.

    Args:
        source_node: Display label of the node that owns the source material.
        source_material_name: Label or name of the source material slot
            (e.g. ``"Skin"`` or ``"1_SkinFace"``).
        dest_node: Display label of the node that owns the destination material.
        dest_material_name: Label or name of the destination material slot.

    Returns:
        Dict with keys:
        - success: true on success
        - source: "NodeLabel/MaterialLabel" for the source
        - destination: "NodeLabel/MaterialLabel" for the destination
        - properties_copied: number of properties successfully copied
        - properties_skipped: number of properties not found on the destination
        - maps_copied: number of texture maps copied onto color/numeric channels
        - maps_not_cleared: destination channels that kept a map the source lacks
    """
    def _run() -> dict[str, Any]:
        scene = get_scene()
        src = scene.resolve_node(source_node).resolve_material(source_material_name)
        dst = scene.resolve_node(dest_node).resolve_material(dest_material_name)
        result = dst.copy_from(src)
        return {"success": True,
                "source": f"{source_node}/{src.describe().label}",
                "destination": f"{dest_node}/{dst.describe().label}",
                "properties_copied": result.copied, "properties_skipped": result.skipped,
                "maps_copied": result.maps_copied,
                "maps_not_cleared": result.maps_not_cleared}

    return await _material_tool(_run)
