"""Morph, expression, and body-language tools for DAZ Studio figures."""
from __future__ import annotations

import math
from typing import Any

from dazpy.exceptions import DazError, NodeNotFoundError, PropertyNotFoundError
from fastmcp.exceptions import ToolError

from .._annotations import DESTRUCTIVE, EDIT, READ_ONLY
from .._mcp import mcp
from .._client import get_daz_client, get_scene
from .._emotions import (
    AXIS_BY_PROPERTY,
    POSTURES,
    _EMOTION_DEFINITIONS,
    resolve_bone,
)
from .._errors import run_tool as _run_tool


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@mcp.tool(annotations=READ_ONLY)
async def daz_list_morphs(
    node_label: str,
    include_zero: bool = False,
) -> dict[str, Any]:
    """List all morphs (numeric properties) on a node.

    Returns all numeric properties on a node, which includes morphs (body shapes,
    facial expressions), transforms, and other numeric dials. Useful for discovering
    what morphs are available on a figure.

    Args:
        node_label: Display label or internal name of the node (e.g., "Genesis 9").
        include_zero: If True, return all morphs including those set to 0.
                      If False (default), only return morphs with non-zero values
                      (currently active morphs). To find a morph by name, use
                      ``daz_search_morphs``, which includes zero values by default.

    Returns:
      - morphs: List of morph objects with:
        - label: Display label (e.g., "Head Size")
        - name: Internal name (e.g., "HeadSize")
        - value: Current numeric value
        - path: Property path for organization (e.g., "Morphs/Head")
      - count: Number of morphs returned
      - nodeLabel: Confirmed node label
    """
    def _run() -> list[dict]:
        node = get_scene().resolve_node(node_label)
        return [m.__dict__.copy() for m in node.morph_info(include_zero=include_zero)]

    morphs = await _run_tool(_run)
    return {"morphs": morphs, "count": len(morphs), "nodeLabel": node_label}


@mcp.tool(annotations=READ_ONLY)
async def daz_search_morphs(
    node_label: str,
    pattern: str,
    include_zero: bool = True,
) -> dict[str, Any]:
    """Search for morphs matching a name pattern.

    Search through all numeric properties (morphs) on a node for those matching
    a substring pattern. Useful for finding specific morphs like all facial
    expressions, body morphs, or morphs for a specific body part.

    Args:
        node_label: Display label or internal name of the node (e.g., "Genesis 9").
        pattern: Substring to search for in morph label or name (case-insensitive).
                 Examples: "smile", "head", "muscle", "express"
        include_zero: If True (default), return every matching morph, including
                      those at 0, so a search finds a morph whether or not it
                      is dialled. If False, only matching morphs that are
                      active (non-zero).

    Returns:
      - morphs: List of matching morph objects with:
        - label: Display label
        - name: Internal name
        - value: Current value
        - path: Property path
      - count: Number of matching morphs
      - pattern: The search pattern used
      - nodeLabel: Confirmed node label
    """
    def _run() -> list[dict]:
        node = get_scene().resolve_node(node_label)
        return [m.__dict__.copy()
                for m in node.morph_info(pattern=pattern, include_zero=include_zero)]

    morphs = await _run_tool(_run)
    return {
        "morphs": morphs,
        "count": len(morphs),
        "pattern": pattern,
        "nodeLabel": node_label,
    }


@mcp.tool(annotations=EDIT)
async def daz_set_morph(
    node_label: str,
    morph_name: str,
    value: float,
) -> dict[str, Any]:
    """Set a morph dial on a node by display label.

    Matches by exact label first, then exact internal name, then substring of
    label — so ``"smile"`` will match ``"Mouth Smile"`` if no exact match
    exists. Returns the matched label and internal name so you can confirm
    which morph was applied.

    For most morphs the useful range is 0.0–1.0 (fully off to fully on).
    Negative values and values above 1.0 are accepted for special morphs that
    support them.

    Args:
        node_label: Display label of the figure or prop.
        morph_name: Full or partial label of the morph dial.
        value: Target value for the morph.

    Returns:
        Dict with node, morph (display label), internal_name, and value read back.

    Notes:
        - Use daz_search_morphs to browse available morph names before setting.
        - daz_set_property also works but requires the exact internal property name.
    """
    def _run() -> dict[str, Any]:
        node = get_scene().resolve_node(node_label)
        label = node.describe().label
        try:
            written = node.set_numeric_property(morph_name, value, substring_fallback=True)
        except PropertyNotFoundError as e:
            raise ToolError(f"Morph not found: {morph_name}") from e
        except TypeError as e:
            raise ToolError(str(e)) from e
        return {"node": label, "morph": written.label,
                "internal_name": written.name, "value": written.value}

    return await _run_tool(_run)


def _resolve_body(skel: Any, adjustments: list[dict], intensity: float) -> tuple[list, list]:
    """Write *adjustments* (Genesis 8 bone roles) onto *skel*, one axis each.

    Returns ``(applied, not_found)``: applied entries name the bone actually
    written; not_found lists roles with no matching bone on this figure.
    """
    if not adjustments:
        return [], []
    bone_names = set(skel.bone_names())
    data: dict[str, dict[str, float]] = {}
    applied: list[dict] = []
    not_found: list[str] = []
    for adj in adjustments:
        bone = resolve_bone(adj["bone"], bone_names)
        if bone is None:
            not_found.append(adj["bone"])
            continue
        value = adj["value"] * intensity
        data.setdefault(bone, {})[AXIS_BY_PROPERTY[adj["property"]]] = value
        applied.append({"bone": bone, "property": adj["property"], "value": value})
    missing = set(skel.set_bone_axes(data)) if data else set()
    if missing:  # bone vanished between the two calls
        not_found += sorted(missing)
        applied = [a for a in applied if a["bone"] not in missing]
    return applied, not_found


@mcp.tool(annotations=EDIT)
async def daz_set_emotion(
    character_label: str,
    emotion: str,
    intensity: float = 0.7,
) -> dict[str, Any]:
    """Apply an emotional expression to a character: face controls + body adjustment.

    Uses the figure's stock full-face expression controller when it has one
    (Genesis 9 ``facs_ctrl_Happy``, Genesis 8 ``eCTRLHappy_HD``, ...) and
    otherwise falls back to individual feature dials (smile, brows, eyes).
    Other emotions' full-face controllers are reset to 0 first, so switching
    emotion doesn't stack expressions; ``neutral`` just clears them.

    Args:
        character_label: Node label of the character to affect.
        emotion: One of: happy, sad, angry, surprised, fearful, disgusted, neutral,
                 excited, bored, confident, shy, loving, contemptuous.
        intensity: Scale factor 0.0–1.0 applied to all morph and body values (default 0.7).

    Returns:
        Dict with character, emotion, intensity, applied_morphs ({morph, value}
        read back), body_adjustments ({bone, property, value}), not_found
        (feature slots with no matching dial) and body_not_found (bone roles
        missing on this figure).

    Notes:
        Not-found dials and bones are reported but do not raise errors —
        figures vary in available morphs.
    """
    valid = sorted(_EMOTION_DEFINITIONS.keys())
    if emotion not in _EMOTION_DEFINITIONS:
        raise ToolError(
            f"Unknown emotion: '{emotion}'. Valid emotions: {', '.join(valid)}"
        )
    if not 0.0 <= intensity <= 1.0:
        raise ToolError(f"intensity must be between 0.0 and 1.0, got {intensity}")

    definition = _EMOTION_DEFINITIONS[emotion]

    def _run() -> dict[str, Any]:
        skel = get_scene().find_skeleton_by_label(character_label)
        face = definition.get("face", [])
        # Slot 0 is this emotion's face controller (if any); the rest zero
        # every other emotion's face controller.
        slots: list[tuple[list[str], float]] = [(face, intensity)] if face else []
        slots += [
            (d["face"], 0.0)
            for name, d in _EMOTION_DEFINITIONS.items()
            if name != emotion and d.get("face")
        ]
        results = skel.set_numeric_candidates(slots) if slots else []
        applied: list[dict] = []
        not_found: list[str] = []
        if face and results[0].found:
            applied.append({"morph": results[0].matched, "value": results[0].value})
        elif definition["morphs"]:
            features = skel.set_numeric_candidates(
                [(m["names"], m["value"] * intensity) for m in definition["morphs"]]
            )
            for r in features:
                if r.found:
                    applied.append({"morph": r.matched, "value": r.value})
                else:
                    not_found.append(r.candidates[0] if r.candidates else "unknown")
        body_applied, body_missing = _resolve_body(skel, definition["body"], intensity)
        return {
            "character": character_label,
            "emotion": emotion,
            "intensity": intensity,
            "applied_morphs": applied,
            "body_adjustments": body_applied,
            "not_found": not_found,
            "body_not_found": body_missing,
        }

    return await _run_tool(_run)


@mcp.tool(annotations=EDIT)
async def daz_set_body_language(
    figure_label: str,
    posture: str,
    intensity: float = 1.0,
) -> dict[str, Any]:
    """Apply a body-language posture to a figure via bone rotation adjustments.

    Adjusts key skeleton bones (chest, shoulders, neck) to convey a physical
    attitude. Bones are matched per figure generation (Genesis 8
    ``chestUpper``/``lShldrBend``, Genesis 9 ``spine4``/``l_upperarm``, ...),
    and only the one axis each adjustment names is written.

    Args:
        figure_label: Display label of the skeleton/figure (e.g., "Genesis 9").
        posture: One of: confident, defensive, relaxed, tense.
        intensity: Scale factor 0.0–1.0 applied to all bone rotations (default 1.0).

    Returns:
        Dict with success, figure, posture, intensity, applied (list of bone
        adjustments that were set, naming the figure's own bone), and not_found
        (bone roles not present on this figure).

    Notes:
        - Bones missing on non-Genesis figures are skipped and reported in not_found.
        - Combine with daz_set_emotion for full expressive character poses.
    """
    valid_postures = tuple(POSTURES)
    if posture not in valid_postures:
        raise ToolError(
            f"Unknown posture: '{posture}'. Valid postures: {', '.join(valid_postures)}"
        )
    if not 0.0 <= intensity <= 1.0:
        raise ToolError(f"intensity must be between 0.0 and 1.0, got {intensity}")

    def _run() -> dict[str, Any]:
        skel = get_scene().find_skeleton_by_label(figure_label)
        applied, not_found = _resolve_body(skel, POSTURES[posture], intensity)
        return {
            "success": True,
            "figure": figure_label,
            "posture": posture,
            "intensity": intensity,
            "applied": applied,
            "not_found": not_found,
        }

    return await _run_tool(_run)


_GAZE_FIXED: dict[str, tuple[float, float]] = {
    "up": (-25.0, 0.0),
    "down": (20.0, 0.0),
    "left": (0.0, -35.0),
    "right": (0.0, 35.0),
    "away": (0.0, 180.0),
}


def _aim_angles(head: dict, target: tuple[float, float, float]) -> tuple[float, float]:
    """Rough (pitch, yaw) degrees to turn a head at *head* toward *target*.

    World-space and approximate, as before: yaw ignores the figure's own
    facing and pitch is halved so the head doesn't over-tilt.
    """
    dx, dy, dz = target[0] - head["x"], target[1] - head["y"], target[2] - head["z"]
    yaw = math.degrees(math.atan2(dx, dz))
    pitch = -math.degrees(math.atan2(dy, math.hypot(dx, dz))) * 0.5
    return pitch, yaw


def _gaze_target(scene: Any, label: str) -> tuple[float, float, float]:
    """World point to look at for *label*: a figure's head, else the node's origin."""
    try:
        figure = scene.find_skeleton_by_label(label)
    except NodeNotFoundError:
        figure = None
    if figure is not None:
        head = resolve_bone("head", figure.bone_names())
        if head is not None:
            pos = figure.find_bone(head).position
            return (pos["x"], pos["y"], pos["z"])
    pos = scene.find_node_by_label(label).position
    return (pos["x"], pos["y"], pos["z"])


@mcp.tool(annotations=EDIT)
async def daz_direct_gaze(
    figure_label: str,
    direction: str,
    target_label: str | None = None,
) -> dict[str, Any]:
    """Point a figure's head/gaze toward a direction or scene object.

    Rotates the head bone to face a named direction or a target node.  For the
    "camera" direction the active viewport camera is used (including Studio's
    built-in Perspective View); for "character" a ``target_label`` must be
    supplied.

    Args:
        figure_label: Display label of the skeleton/figure (e.g., "Genesis 9").
        direction: One of: camera, away, up, down, left, right, character.
        target_label: Required when direction is "character" — the display label
                      of the node or skeleton to look toward.

    Returns:
        Dict with success, figure, direction, applied (list of bone/property
        adjustments), and not_found (bones/properties missing on this figure).

    Notes:
        - "camera" computes a rough angle toward the active viewport camera.
        - "character" aims at the target figure's head bone, or at the target
          node's origin when it is not a figure.
        - ``requested`` holds the computed angles; ``applied`` holds what the
          head kept after its joint limits.
        - Head bone search falls back to the upper neck bone if "head" is not found.
        - Angle computation is approximate (good for typical scene proportions).
    """
    valid_directions = ("camera", "away", "up", "down", "left", "right", "character")
    if direction not in valid_directions:
        raise ToolError(
            f"Unknown direction: '{direction}'. "
            f"Valid directions: {', '.join(valid_directions)}"
        )
    if direction == "character" and not target_label:
        raise ToolError("target_label is required when direction is 'character'")

    def _run() -> dict[str, Any]:
        scene = get_scene()
        skel = scene.find_skeleton_by_label(figure_label)
        names = set(skel.bone_names())
        head_bone = resolve_bone("head", names) or resolve_bone("neckUpper", names)
        if head_bone is None:
            raise ToolError(f"Head/upper neck bone not found on {figure_label!r}")

        if direction in _GAZE_FIXED:
            rot_x, rot_y = _GAZE_FIXED[direction]
        else:
            if direction == "camera":
                cam = scene.viewport_camera()
                if cam is None:
                    raise ToolError("No active viewport camera to look at")
                target = cam.position
            else:
                target = _gaze_target(scene, target_label)
            rot_x, rot_y = _aim_angles(skel.find_bone(head_bone).position, target)

        missing = skel.set_bone_axes({head_bone: {"x": rot_x, "y": rot_y}})
        applied: list[dict] = []
        if not missing:
            # Report what Studio kept: the head's joint limits can clamp it.
            euler = skel.find_bone(head_bone).local_euler or (rot_x, rot_y, 0.0)
            applied = [
                {"bone": head_bone, "property": "XRotate", "value": euler[0]},
                {"bone": head_bone, "property": "YRotate", "value": euler[1]},
            ]
        return {
            "success": True,
            "figure": figure_label,
            "direction": direction,
            "requested": {"x": rot_x, "y": rot_y},
            "applied": applied,
            "not_found": [f"{head_bone}.XRotate", f"{head_bone}.YRotate"] if missing else [],
        }

    return await _run_tool(_run)


# ---------------------------------------------------------------------------
# Phase 6.12: Morph Loader Pro
# ---------------------------------------------------------------------------

# Load modes for "Auto", in the order tried. setLoadMode() accepts only the
# modes that fit the node: SingleSkinFigure for Genesis 3/8/9, EntireFigure for
# legacy figures, PrimaryNode for props (fork commit bacb15f).
_AUTO_LOAD_MODES = (("SingleSkinFigure", 3), ("EntireFigure", 0), ("PrimaryNode", 2))

_PROBE_LOAD_MODE_JS = """(function(){
    var a = getArguments()[0];
    if (typeof DzMorphLoader !== "function")
        throw new Error("DzMorphLoader is not available (enable the Morph Loader Pro plugin)");
    var node = Scene.findNodeByElementID(a.elementId);
    if (!node) return null;
    for (var i = 0; i < a.modes.length; i++) {
        var ok = false;
        try { ok = new DzMorphLoader().setLoadMode(a.modes[i][1], node); } catch (e) { ok = false; }
        if (ok) return a.modes[i][0];
    }
    return "";
})()"""


def _pick_load_mode(node: Any) -> str:
    """The first ``_AUTO_LOAD_MODES`` entry Morph Loader Pro accepts for *node*.

    Probes ``setLoadMode()`` on a throwaway loader, which builds nothing.
    """
    mode = get_daz_client().execute(_PROBE_LOAD_MODE_JS, {
        "elementId": node.describe().element_id,
        "modes": [list(m) for m in _AUTO_LOAD_MODES]}).value
    if mode is None:
        raise ToolError(f"Node not found: {node.describe().label!r}")
    if not mode:
        names = ", ".join(m for m, _ in _AUTO_LOAD_MODES)
        raise ToolError(f"Morph Loader Pro accepts none of {names} for "
                        f"{node.describe().label!r}; pass load_mode explicitly")
    return str(mode)


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_load_morph_pro(
    node_label: str,
    obj_path: str,
    morph_name: str | None = None,
    load_mode: str = "Auto",
    overwrite_mode: str = "MakeUnique",
    mirroring: str = "DoNotMirror",
    scale: float = 1.0,
    preserve_existing_deltas: bool | None = None,
    clean_up_orphans: bool | None = None,
    delta_tolerance: float | None = None,
    reverse_deformations: bool = False,
    reverse_deformations_pose_path: str | None = None,
    subdivision: bool | None = None,
    subdivision_mapping: str | None = None,
    subdivision_min_resolution: int | None = None,
    subdivision_max_resolution: int | None = None,
    subdivision_built_resolution: int | None = None,
    subdivision_smooth_cage: bool | None = None,
    attenuate_strength: float | None = None,
    attenuate_edge_strength: float | None = None,
    attenuate_map_path: str | None = None,
    property_group_path: str | None = None,
    hide_secondary_properties: bool | None = None,
    create_control_property: bool = False,
    control_node_label: str | None = None,
    control_property_name: str | None = None,
    control_property_custom_label: str | None = None,
    control_property_erc_type: str | None = None,
    control_property_erc_custom_value: float | None = None,
    only_errors_or_warnings: bool = True,
) -> dict[str, Any]:
    """Load an OBJ morph target onto a figure via Morph Loader Pro (``DzMorphLoader``).

    Headless File > Import > Morph Loader Pro. The OBJ must share the node's
    vertex order and count. Needs the Morph Loader Pro plugin. To link an
    existing posed shape to a controller, use ``daz_erc_freeze`` instead.

    Args:
        node_label: Label, name, elementID or ``Parent/Label`` of the node.
        obj_path: Absolute path to the ``.obj`` morph target.
        morph_name: New dial name (default: from the file name). Must not exist
            yet: a name collision opens a blocking rename dialog in Studio
            whatever ``overwrite_mode`` says, so check ``daz_search_morphs``.
        load_mode: ``Auto`` (default: the first of ``SingleSkinFigure``,
            ``EntireFigure``, ``PrimaryNode`` the node accepts, so Genesis 8/9,
            legacy figures and props all work), ``EntireFigure`` (legacy
            figures only), ``SelectedNodes``, ``PrimaryNode`` (the only mode for
            props), ``SingleSkinFigure`` or ``SingleSkinFigureFromGraft``
            (single-skin figures only).
        overwrite_mode: ``MakeUnique`` (default), ``DeltasAndERCLinks`` or
            ``DeltasOnly``.
        mirroring: ``DoNotMirror`` (default), or ``{X,Y,Z}Swap``,
            ``{X,Y,Z}PosToNeg``, ``{X,Y,Z}NegToPos`` (e.g. ``XSwap``).
        scale: Scale applied to the OBJ on load.
        preserve_existing_deltas: Keep an existing same-named morph's deltas.
        clean_up_orphans: Remove same-named morphs left without deltas.
        delta_tolerance: Minimum vertex deviation recorded as a delta.
        reverse_deformations: The OBJ was exported posed; capture the morph in
            rest pose. ``reverse_deformations_pose_path`` names that pose's file
            (applied first) when the scene is not already in it.
        subdivision: SubD-aware morph; ``subdivision_mapping`` is ``Catmark``
            (default), ``FacetOrder``, ``ZBrushCage`` or ``MudboxCage``;
            ``subdivision_min/max/built_resolution`` are SubD levels;
            ``subdivision_smooth_cage`` smooths the cage before diffing.
        attenuate_strength: 0-1 falloff at the edge of the geometry selection;
            ``attenuate_edge_strength`` per edge; ``attenuate_map_path`` a weight
            map image.
        property_group_path: Property group for the dial, e.g. ``Morphs/Custom``.
        hide_secondary_properties: Hide the ERC secondary properties created.
        create_control_property: ERC-link the morph to the existing numeric
            property ``control_property_name`` on ``control_node_label``
            (default: the same node), shown as ``control_property_custom_label``.
            ``control_property_erc_type`` is ``ERCDeltaAdd`` (default),
            ``ERCDivideInto``, ``ERCDivideBy``, ``ERCMultiply``, ``ERCSubtract``,
            ``ERCAdd`` or ``ERCKeyed``; ``control_property_erc_custom_value``
            overrides the control's live value.
        only_errors_or_warnings: Log only errors and warnings (default True).

    Returns:
        success, node, file, morphName (the name used), loadMode (the mode
        used; with ``Auto``, the one it picked),
        overwriteMode, mirroring, controlProperty (or null) and log.
    """
    if create_control_property and not control_property_name:
        raise ToolError(
            "control_property_name is required when create_control_property=True"
        )
    options = {k: v for k, v in {
        "morph_name": morph_name, "load_mode": load_mode, "overwrite_mode": overwrite_mode,
        "mirroring": mirroring, "scale": scale, "only_errors_or_warnings": only_errors_or_warnings,
        "preserve_existing_deltas": preserve_existing_deltas,
        "clean_up_orphans": clean_up_orphans, "delta_tolerance": delta_tolerance,
        "reverse_deformations": reverse_deformations,
        "reverse_deformations_pose_path": reverse_deformations_pose_path,
        "subdivision": subdivision, "subdivision_mapping": subdivision_mapping,
        "subdivision_min_resolution": subdivision_min_resolution,
        "subdivision_max_resolution": subdivision_max_resolution,
        "subdivision_built_resolution": subdivision_built_resolution,
        "subdivision_smooth_cage": subdivision_smooth_cage,
        "attenuate_strength": attenuate_strength,
        "attenuate_edge_strength": attenuate_edge_strength,
        "attenuate_map_path": attenuate_map_path, "property_group_path": property_group_path,
        "hide_secondary_properties": hide_secondary_properties,
    }.items() if v is not None}
    if create_control_property:
        options.update({k: v for k, v in {
            "control_property_name": control_property_name,
            "control_property_custom_label": control_property_custom_label,
            "control_property_erc_type": control_property_erc_type,
            "control_property_erc_custom_value": control_property_erc_custom_value,
        }.items() if v is not None})

    def _run() -> dict[str, Any]:
        scene = get_scene()
        node = scene.resolve_node(node_label)
        control = (scene.resolve_node(control_node_label)
                   if create_control_property and control_node_label else None)
        if options["load_mode"] == "Auto":
            options["load_mode"] = _pick_load_mode(node)
        try:
            r = node.load_morph(obj_path, control_node=control, **options)
        except DazError as e:
            raise ToolError(str(e)) from e
        return {"success": True, "node": node.describe().label, "file": obj_path,
                "morphName": r.morph_name, "loadMode": options["load_mode"],
                "overwriteMode": overwrite_mode, "mirroring": mirroring,
                "controlProperty": r.control_property, "log": r.log}

    return await _run_tool(_run)
