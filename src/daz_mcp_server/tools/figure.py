"""Figure/character MCP tools for DAZ Studio.

Covers look-at helpers, reach-toward IK, interactive posing, pose reset,
pose file save/load via dazpy, and rigging (child bones, skin weights).
"""
from __future__ import annotations

import math
from typing import Any

from fastmcp.exceptions import ToolError

from dazpy import DazPose

from .._annotations import CREATE, DESTRUCTIVE, EDIT
from .._mcp import mcp, _execute_by_id
from .._client import get_scene, run_dazpy
from .._emotions import resolve_bone
from .._errors import handle_dazpy_error, run_tool
from .morph import _gaze_target

# Look-at chains, root to tip: (bone role, weight). Each bone turns `weight`
# of the way toward the target from where its parents left it; the eyes
# finish the aim. Roles resolve per figure generation via BONE_CANDIDATES.
_EYES = [("lEye", 1.0), ("rEye", 1.0)]
_LOOK_CHAINS: dict[str, list[tuple[str, float]]] = {
    "eyes": _EYES,
    "head": [("head", 0.6)] + _EYES,
    "neck": [("neckLower", 0.3), ("neckUpper", 0.3), ("head", 0.6)] + _EYES,
    "torso": [("chestLower", 0.15), ("chestUpper", 0.15), ("neckLower", 0.3),
              ("neckUpper", 0.3), ("head", 0.6)] + _EYES,
    "full": [("hip", 0.1), ("chestLower", 0.15), ("chestUpper", 0.15), ("neckLower", 0.3),
             ("neckUpper", 0.3), ("head", 0.6)] + _EYES,
}


def _body_share(chain: list[tuple[str, float]]) -> float:
    """Share of the turn the non-eye bones of *chain* take together (before limits)."""
    rest = 1.0
    for role, weight in chain:
        if (role, weight) not in _EYES:
            rest *= 1.0 - weight
    return 1.0 - rest


def _weighted_chain(chain: list[tuple[str, float]],
                    head_weight: float | None) -> list[tuple[str, float]]:
    """Rescale the non-eye weights so together they take *head_weight* of the turn.

    Each weight w becomes 1 - (1 - w)**k, with one k for the whole chain, so the
    bones keep their order of involvement; the eyes still finish the aim.
    """
    if head_weight is None:
        return chain
    default = _body_share(chain)
    target = min(head_weight, 0.999)
    k = math.log(1.0 - target) / math.log(1.0 - default) if default > 0 else 0.0
    return [(role, w if (role, w) in _EYES else 1.0 - (1.0 - w) ** k)
            for role, w in chain]


def _check_head_weight(head_weight: float | None, mode: str) -> None:
    if head_weight is None:
        return
    if not 0.0 <= head_weight <= 1.0:
        raise ToolError(f"head_weight must be between 0 and 1; got {head_weight}")
    if mode == "eyes":
        raise ToolError("head_weight needs a mode that turns the head (head, neck, "
                        "torso or full); mode 'eyes' turns only the eyes")


def _look(skel: Any, point: tuple[float, float, float], mode: str,
          head_weight: float | None = None) -> dict[str, Any]:
    """Aim *skel*'s look chain for *mode* at *point*; returns the common result keys."""
    names = set(skel.bone_names())
    roles = _weighted_chain(_LOOK_CHAINS[mode], head_weight)
    chain = [(bone, w) for bone, w in
             ((resolve_bone(role, names), w) for role, w in roles) if bone]
    result = skel.look_at(point, chain)
    return {
        "rotatedBones": [a.bone for a in result.applied],
        "rotations": [{"bone": a.bone, "x": a.x, "y": a.y} for a in result.applied],
    }


def _check_mode(mode: str) -> None:
    if mode not in _LOOK_CHAINS:
        raise ToolError(f"mode must be one of {', '.join(_LOOK_CHAINS)}; got {mode!r}")

# ---------------------------------------------------------------------------
# Bone-group filter map (mirrors server.py _POSE_BONE_GROUPS)
# ---------------------------------------------------------------------------

_POSE_BONE_GROUPS: dict[str, set[str]] = {
    "arms_only": {
        "lShldrBend", "rShldrBend", "lShldrTwist", "rShldrTwist",
        "lForearmBend", "rForearmBend", "lForearmTwist", "rForearmTwist",
        "lHand", "rHand",
        "l_upperarm", "r_upperarm", "l_forearm", "r_forearm",
        "l_hand", "r_hand",
    },
    "legs_only": {
        "lThighBend", "rThighBend", "lThighTwist", "rThighTwist",
        "lShin", "rShin", "lFoot", "rFoot", "lToe", "rToe",
        "l_thigh", "r_thigh", "l_shin", "r_shin", "l_foot", "r_foot",
    },
    "spine": {
        "hip", "pelvis",
        "abdomenLower", "abdomenUpper", "chestLower", "chestUpper",
        "neckLower", "neckUpper", "head",
        "spine1", "spine2", "spine3", "spine4",
        "neck1", "neck2",
    },
}


# ---------------------------------------------------------------------------
# Look-at / reach helpers
# ---------------------------------------------------------------------------

@mcp.tool(annotations=EDIT)
async def daz_look_at_point(
    character_label: str,
    target_x: float,
    target_y: float,
    target_z: float,
    mode: str = "head",
    head_weight: float | None = None,
) -> dict[str, Any]:
    """Make character look at a world-space point with configurable body involvement.

    Turns a bone chain (hip/chest/neck/head/eyes, depending on mode) toward
    the point, each bone a share of the way from where its parents left it;
    the eyes finish the aim. Works in each bone's own frame, so it is correct
    for turned figures (dazpy ``DazSkeleton.look_at``).

    Args:
        character_label: Display label or internal name of the character figure.
        target_x: World X coordinate (cm) to look at.
        target_y: World Y coordinate (cm) to look at.
        target_z: World Z coordinate (cm) to look at.
        mode: How much body to involve in the look. Options:
              - "eyes": Only rotate eyes
              - "head": Eyes + head rotation (default)
              - "neck": Eyes + head + neck
              - "torso": Eyes + head + neck + chest
              - "full": Complete body rotation including hip
        head_weight: Optional 0-1 share of the turn taken by head/neck/body,
              eyes doing the rest (0 = eyes only, 1 = head faces the target).

    Returns:
      - success: true on success
      - character: character label
      - mode: the mode used
      - rotatedBones: internal names of the bones that were turned
      - rotations: [{bone, x, y}] pitch/yaw (degrees) each bone kept after
        its joint limits
    """
    _check_mode(mode)
    _check_head_weight(head_weight, mode)

    def _run() -> dict[str, Any]:
        skel = get_scene().resolve_node(character_label)
        out = _look(skel, (target_x, target_y, target_z), mode, head_weight)
        return {"success": True, "character": skel.describe().label, "mode": mode, **out}

    return await run_tool(_run)


@mcp.tool(annotations=EDIT)
async def daz_look_at_character(
    source_label: str,
    target_label: str,
    mode: str = "head",
    head_weight: float | None = None,
) -> dict[str, Any]:
    """Make one character look at another character's face.

    Automatically finds the target character's head position and rotates
    the source character to look at it using cascading body rotations.

    Args:
        source_label: Display label of the character who will look.
        target_label: Display label of the character to look at.
        mode: How much body to involve. Options:
              - "eyes": Only rotate eyes
              - "head": Eyes + head rotation (default)
              - "neck": Eyes + head + neck
              - "torso": Eyes + head + neck + chest
              - "full": Complete body rotation including hip
        head_weight: Optional 0-1 share of the turn taken by head/neck/body,
              eyes doing the rest (0 = eyes only, 1 = head faces the target).

    Returns:
      - success: true on success
      - source: source character label
      - target: target character label
      - mode: the mode used
      - targetPosition: {x, y, z} world coordinates of target's head
      - rotatedBones: internal names of the bones that were turned
      - rotations: [{bone, x, y}] pitch/yaw (degrees) each bone kept after
        its joint limits
    """
    _check_mode(mode)
    _check_head_weight(head_weight, mode)

    def _run() -> dict[str, Any]:
        scene = get_scene()
        skel = scene.resolve_node(source_label)
        point = _gaze_target(scene, target_label)
        out = _look(skel, point, mode, head_weight)
        return {"success": True, "source": skel.describe().label, "target": target_label,
                "mode": mode, "targetPosition": dict(zip("xyz", point)), **out}

    return await run_tool(_run)


@mcp.tool(annotations=EDIT)
async def daz_reach_toward(
    character_label: str,
    side: str,
    target_x: float,
    target_y: float,
    target_z: float,
) -> dict[str, Any]:
    """Position character's arm to reach toward a world-space point.

    Iteratively rotates the arm chain to bring the hand to the point
    (dazpy ``DazSkeleton.hand_to_target``), within the joints' limits.

    Args:
        character_label: Display label or internal name of the character.
        side: Which arm to use: "left" or "right".
        target_x: World X coordinate (cm) to reach toward.
        target_y: World Y coordinate (cm) to reach toward.
        target_z: World Z coordinate (cm) to reach toward.

    Returns:
      - success: true on success
      - character: character label
      - side: which arm was posed
      - converged: whether the hand reached the point (within tolerance)
      - finalError: remaining hand-to-point distance in cm
      - iterations: solver iterations used
      - bones: the arm chain that was posed

    Note:
        This uses simplified IK approximation. For precise hand positioning
        or complex reaching, load an artist-created pose preset instead.
    """
    if side not in ("left", "right"):
        raise ToolError(f"side must be 'left' or 'right'; got {side!r}")

    def _run() -> dict[str, Any]:
        skel = get_scene().resolve_node(character_label)
        # 40 iterations: dazpy's default 12 leaves ordinary in-front reaches
        # 6-30 cm short; 40 converges them to ~0.1 cm (live, G9).
        r = skel.hand_to_target((target_x, target_y, target_z),
                                source_anchor="r_hand" if side == "right" else "l_hand",
                                max_iterations=40)
        return {"success": True, "character": skel.describe().label, "side": side,
                "converged": r.converged, "finalError": r.final_error,
                "iterations": r.iterations, "bones": list(r.chain)}

    return await run_tool(_run)


@mcp.tool(annotations=EDIT)
async def daz_interactive_pose(
    char1_label: str,
    char2_label: str,
    interaction_type: str = "face-each-other",
    distance: float | None = None,
) -> dict[str, Any]:
    """Coordinate two characters for interactive poses.

    Applies complementary poses to two characters for common interaction
    scenarios. Handles both positioning and pose application.

    Args:
        char1_label: Display label of first character.
        char2_label: Display label of second character.
        interaction_type: Type of interaction. Options:
            - "face-each-other": Position and rotate to face each other (default)
            - "hug": Both characters hug with arms around each other
            - "shoulder-arm": Char1 puts arm around char2's shoulders
            - "handshake": Both extend right hands for handshake
        distance: Optional spacing between characters in cm (default varies by type:
                  face=100, hug=40, shoulder-arm=30, handshake=60).

    Returns:
      - success: true on success
      - char1: first character label
      - char2: second character label
      - interactionType: the interaction type used
      - applied: list of staging steps that were applied
      - alignment: per hand/foot target {anchor, converged, finalError (cm)}
        from dazpy's interaction-recipe limb solver (works on Genesis 3/8/9)

    Note:
        These are simplified interaction poses. For natural-looking results,
        you may need to fine-tune positions and rotations using daz_set_property
        or load artist-created pose presets.
    """
    if interaction_type not in ("face-each-other", "hug", "shoulder-arm", "handshake"):
        raise ToolError("interaction_type must be face-each-other, hug, shoulder-arm or "
                        f"handshake; got {interaction_type!r}")
    from .. import _cinematic_staging  # pylint: disable=import-outside-toplevel
    return await run_tool(lambda: _cinematic_staging.interactive_pose(
        char1_label, char2_label, interaction_type, distance))


@mcp.tool(annotations=EDIT)
async def daz_sit_on(
    character_label: str,
    prop_label: str,
    footprint: list[float] | None = None,
    turn: bool = True,
    seat: int | None = None,
    near: list[float] | None = None,
    max_gap: float = 2.0,
    max_penetration: float = 1.0,
    include_clothing: bool = False,
    drape_dforce: bool = False,
) -> dict[str, Any]:
    """Seat a figure already in a sitting pose on a chair, sofa or bed prop.

    Finds the seat from the prop's geometry (a chair's backrest is not the
    seat), turns the figure away from the backrest, puts its pelvis on the
    surface and measures the fit. Moves and turns only: load a sitting pose
    first. Sofas, benches and bed sides split into seats at cushion seams (or
    every 55 cm); default is the seat nearest the middle.

    Args:
        character_label: Label of the figure.
        prop_label: Label or name of the chair, sofa, bed or other support.
        footprint: Optional [min_x, min_z, max_x, max_z] (world cm) to search.
        turn: False keeps the figure's facing (default True).
        seat: Seat index from the seated figure's left (0); -1 is its rightmost.
        near: [x, z] world cm: sit in the seat nearest this point. Not with seat.
        max_gap: Fit limit (cm) between buttocks and seat (default 2).
        max_penetration: Fit limit (cm) for sinking into the seat (default 1).
        include_clothing: Also check the visible clothing, shoes and hair the
            figure wears for sinking into the seat or the arm rests/backrest
            (default False; fitted clothes stay within the limit, a thick
            coat, skirt or gown may not). Slower on heavy outfits; long hair
            through a backrest counts as an obstacle.
        drape_dforce: Then simulate its dForce clothing so a skirt rests on
            the seat (lowered over frames 0-30, other figures' dForce items
            frozen) and check it as include_clothing. Slow; leaves the
            timeline on frame 30, which shows the drape.

    Returns: success, passed (fit within limits), seat_point [x,y,z],
    yaw_degrees, against_back, seat {index, count}, fit_check {pelvis_gap,
    penetration, ..., clothing_checked, penetrating_node and obstacle_node
    (the worst figure or item)}, surface, plans (facings tried, best first),
    interaction, drape ({simulated, items, held, frame} or null), warnings.
    """
    if seat is not None and near is not None:
        raise ToolError("pass seat or near, not both")
    if near is not None and len(near) != 2:
        raise ToolError(f"near must be [x, z]; got {len(near)} numbers")
    near_point = (float(near[0]), float(near[1])) if near is not None else None
    if footprint is not None:
        if len(footprint) != 4:
            raise ToolError("footprint must be [min_x, min_z, max_x, max_z]; "
                            f"got {len(footprint)} numbers")
        min_x, min_z, max_x, max_z = (float(v) for v in footprint)
        if min_x >= max_x or min_z >= max_z:
            raise ToolError("footprint must be [min_x, min_z, max_x, max_z] with min < max; "
                            f"got {footprint}")
        bounds: tuple[float, float, float, float] | None = (min_x, min_z, max_x, max_z)
    else:
        bounds = None

    def _run() -> dict[str, Any]:
        from dazpy import seat as dz_seat  # pylint: disable=import-outside-toplevel
        result = dz_seat.sit_on(get_scene(), character_label, prop_label, footprint=bounds,
                             turn=turn, seat=seat, near=near_point,
                             max_gap=max_gap, max_penetration=max_penetration,
                             include_clothing=include_clothing, drape_dforce=drape_dforce)
        return {"success": True, "passed": result.passed, **result.to_dict()}

    return await run_tool(_run)


# ---------------------------------------------------------------------------
# Pose reset / save / load
# ---------------------------------------------------------------------------

@mcp.tool(annotations=DESTRUCTIVE)
async def daz_reset_pose(
    node_label: str,
    zero_transforms: bool = False,
) -> dict[str, Any]:
    """Zero all bone rotations on a figure, returning it to its rest pose.

    Recursively walks the node's skeleton and sets XRotate, YRotate, and
    ZRotate to 0 on every bone. Optionally also zeroes the root node's
    translation and scale.

    Args:
        node_label: Display label of the figure whose pose should be cleared.
        zero_transforms: If True, also zero the root XYZ translation and reset
                         Scale to 1.0 (default False — only rotations are reset).

    Returns:
        Dict with node, bones_reset (count), and transforms_zeroed.

    Notes:
        - This does not affect morph values. Use daz_set_morph or daz_set_property
          to zero morphs individually.
        - Keyframes on bone properties are not removed; use daz_clear_animation
          if you also need to strip animation data.
    """
    def _run() -> dict[str, Any]:
        skel = get_scene().resolve_node(node_label)
        names = skel.bone_names() if hasattr(skel, "bone_names") else []
        if names:
            skel.set_bone_rotations({n: (0.0, 0.0, 0.0) for n in names})
        else:
            for axis in ("XRotate", "YRotate", "ZRotate"):
                skel.set_numeric_property(axis, 0.0)
        if zero_transforms:
            skel.set_position(0.0, 0.0, 0.0)
            skel.set_numeric_property("Scale", 1.0)
        return {"node": skel.describe().label, "bones_reset": len(names),
                "transforms_zeroed": zero_transforms}

    return await run_tool(_run)


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_save_pose(
    figure_label: str,
    pose_name: str,
    output_path: str,
) -> dict[str, Any]:
    """Capture all bone rotations and translations from a figure and save to a JSON pose file.

    Walks the entire bone hierarchy of the named figure, reads XRotate/YRotate/ZRotate
    and XTranslate/YTranslate/ZTranslate for each bone, and writes the result as a JSON
    file at ``output_path``.  The file can later be loaded with ``daz_load_pose``.

    Args:
        figure_label: Display label of the source figure (e.g. ``"Genesis 9"``).
        pose_name: Human-readable name stored inside the pose file (e.g. ``"T-Pose"``).
        output_path: Absolute path where the ``.json`` pose file will be written
            (e.g. ``"C:/poses/hero_idle.json"``).

    Returns:
        Dict with keys:
        - success: true on success
        - figure: confirmed figure label
        - pose_name: name stored in the file
        - bone_count: number of bones captured
        - file: absolute path written
    """
    def _run() -> dict[str, Any]:
        scene = get_scene()
        skel = scene.find_skeleton_by_label(figure_label)
        pose = DazPose.capture(skel)
        pose.save(output_path)
        return {
            "success": True,
            "figure": figure_label,
            "pose_name": pose_name,
            "bone_count": len(pose.bones),
            "file": output_path,
        }

    try:
        return await run_dazpy(_run)
    except ToolError:
        raise
    except Exception as e:
        handle_dazpy_error(e)


@mcp.tool(annotations=EDIT)
async def daz_load_pose(
    figure_label: str,
    pose_path: str,
    bone_group: str = "full",
) -> dict[str, Any]:
    """Load a saved pose JSON file and apply it to a figure.

    Reads a pose file created by ``daz_save_pose`` and applies bone rotations
    and translations to the named figure.  The optional ``bone_group`` filter
    limits which bones are updated.

    Args:
        figure_label: Display label of the target figure (e.g. ``"Genesis 9"``).
        pose_path: Absolute path to the ``.json`` pose file created by
            ``daz_save_pose`` (e.g. ``"C:/poses/hero_idle.json"``).
        bone_group: Which bones to apply.  Options:
            - ``"full"`` (default) — all bones in the file
            - ``"arms_only"`` — shoulders, forearms, hands
            - ``"legs_only"`` — thighs, shins, feet
            - ``"spine"`` — hip, pelvis, spine chain, neck, head

    Returns:
        Dict with keys:
        - success: true on success
        - figure: confirmed figure label
        - pose_name: name from the pose file
        - bones_applied: number of bones whose values were written
        - bones_skipped: number of bones not found on the figure
    """
    if bone_group != "full" and bone_group not in _POSE_BONE_GROUPS:
        raise ToolError(
            f"Unknown bone_group {bone_group!r}. "
            "Valid values: full, arms_only, legs_only, spine"
        )

    def _run() -> dict[str, Any]:
        scene = get_scene()
        skel = scene.find_skeleton_by_label(figure_label)
        pose = DazPose.load(pose_path)

        if bone_group != "full":
            allowed = _POSE_BONE_GROUPS[bone_group]
            skipped = len([k for k in pose.bones if k not in allowed])
            filtered_bones = {k: v for k, v in pose.bones.items() if k in allowed}
            filtered_pose = DazPose(
                figure=pose.figure,
                bones=filtered_bones,
                morphs={},
                props={},
            )
            filtered_pose.apply(skel)
            return {
                "success": True,
                "figure": figure_label,
                "pose_name": pose.figure,
                "bones_applied": len(filtered_bones),
                "bones_skipped": skipped,
            }

        pose.apply(skel)
        return {
            "success": True,
            "figure": figure_label,
            "pose_name": pose.figure,
            "bones_applied": len(pose.bones),
            "bones_skipped": 0,
        }

    try:
        return await run_dazpy(_run)
    except ToolError:
        raise
    except Exception as e:
        handle_dazpy_error(e)


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_erc_freeze(
    controller_node: str,
    controller_property: str,
    freeze_nodes: list[str] | None = None,
    restore_figure: bool = True,
    restore_rigging: bool = True,
    apply_controller: bool = True,
    keyed: bool = False,
) -> dict[str, Any]:
    """Headless ERC Freeze — link current non-default numeric values to a controller.

    Uses ``new DzERCFreeze()`` from the Property Hierarchy plugin, not the
    ``DzERCFreezeAction`` menu item (which opens a dialog and will time out).
    ``MainWindow.menuBar()`` is not needed and is not scriptable.

    The controller property must already exist. Properties to freeze are
    whatever currently differs from raw/default on each freeze node
    (``addPropertiesToFreeze``). If everything is at default, the call errors.

    Args:
        controller_node: Figure or bone that owns the controlling dial
            (label, name, elementID, or ``Parent/Label``).
        controller_property: Label or internal name of the controlling
            numeric property (e.g. a custom morph).
        freeze_nodes: Nodes whose non-default numeric properties are linked.
            Defaults to ``controller_node`` itself.
        restore_figure: Restore figure shape after freeze (default True).
        restore_rigging: Restore rigging after freeze (default True).
        apply_controller: Apply the controller as part of the freeze (default True).
        keyed: Use keyed ERC instead of delta-add (default False).

    Returns:
        Dict with success, controllerNode, controllerProperty, freezeNodes,
        propertiesFrozen.
    """
    payload: dict[str, Any] = {
        "controllerNode": controller_node,
        "controllerProperty": controller_property,
        "restoreFigure": restore_figure,
        "restoreRigging": restore_rigging,
        "applyController": apply_controller,
        "keyed": keyed,
    }
    if freeze_nodes:
        payload["freezeNodes"] = freeze_nodes
    # Stays a registered script: dazpy has no ERC (DzERCLink) editing API.
    return await _execute_by_id("vangard-erc-freeze", payload)


# ---------------------------------------------------------------------------
# Rigging: child bones and skin weights (Bug-Katalog #30)
# ---------------------------------------------------------------------------
# Registered scripts: dazpy has no skin-binding or bone-creation API. Both
# scripts end with DzSkinBinding.checkAndNormalize(): without it the deformer
# silently ignores a runtime-added bone binding's weights (found live; not in
# the SDK docs). Weight maps use the BASE (un-subdivided) vertex count.


def _vec3(name: str, value: list[float] | None) -> None:
    if value is not None and len(value) != 3:
        raise ToolError(f"{name} must have exactly 3 values [x, y, z], got {value!r}")


@mcp.tool(annotations=CREATE)
async def daz_create_child_bone(
    parent_label: str,
    name: str,
    origin: list[float],
    endpoint: list[float] | None = None,
) -> dict[str, Any]:
    """Add a new bone under an existing bone of a figure, ready for skin weights.

    The bone gets an empty skin binding, so rotating it does nothing until
    ``daz_set_skin_weights`` assigns vertices to it. The bind-pose origin is
    not memorized (Joint Editor > Memorize Rigging does that).

    Args:
        parent_label: The existing bone (label, name, elementID or
            ``Figure/bone`` path, e.g. ``"Genesis 9/head"``). It must belong to
            a figure, not a prop.
        name: Name and label of the new bone, e.g. ``"hairTail1"``.
        origin: ``[x, y, z]`` bind-pose origin in figure space, cm.
        endpoint: ``[x, y, z]`` bind-pose end point (default: 5 cm above origin).

    Returns:
        success, figure, parent, bone, elementID, vertexCount (the base-mesh
        vertex count to size dense weights to), origin and endpoint.
    """
    _vec3("origin", origin)
    _vec3("endpoint", endpoint)
    payload: dict[str, Any] = {"parentLabel": parent_label, "name": name, "origin": origin}
    if endpoint is not None:
        payload["endpoint"] = endpoint
    return await _execute_by_id("vangard-create-child-bone", payload)


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_set_skin_weights(
    figure_label: str,
    bone_weights: dict[str, Any],
) -> dict[str, Any]:
    """Write per-vertex skin weights for one or more bones of a figure.

    At each vertex you set, the given bones get exactly those weights (scaled
    down only if they sum above 1) and every other bone's weight there is
    scaled so the total is 1: no need to zero the parent bone first, but the
    change to the other bones' weights is permanent. Missing bone bindings
    are created.

    Args:
        figure_label: The figure (label, name, elementID or path); not a prop.
        bone_weights: Bone name to either a dense list with one weight per
            base-mesh vertex (``vertexCount`` from ``daz_create_child_bone`` or
            ``daz_get_figure_info``) or a sparse ``{"<vertex index>": weight}``
            map. Indices are base (un-subdivided) mesh vertices.

    Returns:
        success, figure, vertexCount, updated (``[{bone, weightsSet}]``) and
        errors: unknown bones, out-of-range indices or wrong-length lists,
        which are skipped without failing the call, so check it.
    """
    return await _execute_by_id("vangard-set-skin-weights", {
        "figureLabel": figure_label,
        "boneWeights": bone_weights,
    })
