"""Cinematic camera tools: shot sequences, camera moves and paths, coverage,
rigs, shot planning, storyboards, and focus.

Split out of the former tools/cinematic.py; tool names are unchanged.
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

from fastmcp.exceptions import ToolError

from dazpy import shot_library as sl
from dazpy.math3 import Vec3
from dazpy.shots import (CameraKeyframe, Keyframed, Lens, Placement, Sequence, Shot, Storyboard,
                         apply_shot)

from .._annotations import CREATE, EDIT, READ_ONLY
from .._mcp import mcp
from .._client import get_scene
from .. import _shots

_VALID_SHOT_TYPES = frozenset({
    "extreme-close-up", "close-up", "medium-close-up", "medium-shot",
    "medium-full", "full-shot", "wide-shot", "extreme-wide",
    "two-shot", "over-shoulder",
})

_VALID_MOODS = frozenset({
    "neutral", "dramatic", "happy", "sad", "tense", "romantic", "horror", "action",
})

_VALID_COMPOSITION_RULES = frozenset({
    "rule-of-thirds", "center-frame", "golden-ratio", "leading-lines",
})

#: plan_shot composition rule -> (subject screen x, camera elevation deg or None, note).
_PLAN_COMPOSITION: dict[str, tuple[float, float | None, str]] = {
    "rule-of-thirds": (sl.THIRD_X, None, "Subject on the right vertical third"),
    "center-frame": (0.0, None, "Subject centred: symmetric composition"),
    "golden-ratio": (sl.GOLDEN_X, None,
                     "Subject on the right golden section (0.382 / 0.618 split)"),
    "leading-lines": (-sl.THIRD_X, -10.0,
                      "Low angle, subject on the left third: the frame leads in"),
}

_PLAN_DESCRIPTIONS: dict[str, str] = {
    **{t: _shots.FRAMING_NOTES[s].capitalize() for t, s in _shots.SHOT_TYPES.items()},
    "two-shot": "Two characters framed together",
    "over-shoulder": "OTS: foreground shoulder, background face",
}

#: plan_shot mood -> lighting recommendation.
_PLAN_MOODS: dict[str, dict[str, Any]] = {
    "neutral": {"preset": "three-point", "keyAngle": 45, "keyFlux": 4000, "fillRatio": 0.5,
                "rimRatio": 0.3, "notes": "Balanced, versatile lighting"},
    "dramatic": {"preset": "rembrandt", "keyAngle": 45, "keyFlux": 6000, "fillRatio": 0.15,
                 "rimRatio": 0.5, "notes": "High contrast, shadowed fill side"},
    "happy": {"preset": "butterfly", "keyAngle": 0, "keyFlux": 5000, "fillRatio": 0.6,
              "rimRatio": 0.4, "notes": "Bright front light, even fill"},
    "sad": {"preset": "split", "keyAngle": 90, "keyFlux": 2500, "fillRatio": 0.1,
            "rimRatio": 0.2, "notes": "Low key, deep shadows"},
    "tense": {"preset": "loop", "keyAngle": 35, "keyFlux": 5500, "fillRatio": 0.2,
              "rimRatio": 0.6, "notes": "Hard key, strong rim separation"},
    "romantic": {"preset": "butterfly", "keyAngle": 10, "keyFlux": 1800, "fillRatio": 0.7,
                 "rimRatio": 0.3, "notes": "Soft, warm, flattering"},
    "horror": {"preset": "split", "keyAngle": 180, "keyFlux": 1500, "fillRatio": 0.05,
               "rimRatio": 0.1, "notes": "Under-lit or side-lit, minimal fill"},
    "action": {"preset": "three-point", "keyAngle": 30, "keyFlux": 7000, "fillRatio": 0.3,
               "rimRatio": 0.8, "notes": "High energy, strong rim for separation"},
}

#: Snake-case / short keys accepted in daz_create_storyboard shot dicts.
_STORYBOARD_ALIASES = {
    "shot_type": "shotType", "subject": "subjectLabel", "subject_label": "subjectLabel",
    "partner": "partnerLabel", "partner_label": "partnerLabel", "camera": "cameraLabel",
    "camera_label": "cameraLabel", "duration": "durationFrames",
    "duration_frames": "durationFrames",
    "focal_length": "focalLength",
}


# ---------------------------------------------------------------------------
# Phase 4.4: Shot Sequence tools
# ---------------------------------------------------------------------------


@mcp.tool(annotations=CREATE)
async def daz_create_shot_sequence(
    sequence_type: str,
    characters: list[str],
    duration: int = 120,
    side: int = 1,
) -> dict[str, Any]:
    """Create a multi-camera shot sequence for cinematic storytelling.

    Builds the shots with ``dazpy.shot_library`` and creates one camera per
    shot, labelled with its shot id (e.g. ``WS_Alice``, ``OTS_Bob_over_Alice``).

    Args:
        sequence_type: Type of sequence to create. Options:
            - "establishing-medium-closeup": Wide (35mm) -> medium (50mm) ->
              close-up (85mm) of the first character, frames split in thirds.
            - "shot-reverse-shot": Over-the-shoulder pair for a conversation.
              Requires 2 characters. Both cameras stay on one side of the line
              between them (the 180-degree rule), so eyelines match across the
              cut; frames split 50/50.
            - "orbit": One camera circling the subject 360 degrees, keyed every 15.
            - "push-in": One camera dollying from a wide shot to a close-up.
        characters: Character labels (1-2 depending on sequence). The first is
            the primary subject. With none, cameras frame the scene origin.
        duration: Total duration in frames (default: 120 = 4 seconds at 30fps).
        side: Which side of the line of action the shot-reverse-shot cameras
            stand on: 1 (default) = the first character's right as they face
            the second, -1 = the other side.

    Returns:
        Dict with:
        - cameras: list of {label, shotId, position, focalLength, frameRange, animated}
        - totalFrames, sequenceType, subject
        - continuity: 180-degree-rule issues (empty when every camera is on one side)

    Notes:
        - Multi-shot sequences use frame ranges: render each camera for its range
        - Use daz_set_active_camera() to preview each camera angle
    """
    valid_types = ["establishing-medium-closeup", "shot-reverse-shot", "orbit", "push-in"]
    if sequence_type not in valid_types:
        raise ToolError(
            f"Invalid sequence_type '{sequence_type}'. Valid options: {', '.join(valid_types)}"
        )
    if sequence_type == "shot-reverse-shot" and len(characters) < 2:
        raise ToolError("shot-reverse-shot requires 2 characters")
    if duration < 10 or duration > 10000:
        raise ToolError("Duration must be between 10 and 10000 frames")
    if side not in (1, -1):
        raise ToolError("side must be 1 or -1")

    def _run() -> dict[str, Any]:
        scene = get_scene()
        if characters:
            names = characters[:2] if sequence_type == "shot-reverse-shot" else characters[:1]
            positions = {n: _shots.subject(scene, n).root for n in names}
            key = characters[0]
        else:
            key, positions = "origin", {"origin": Vec3(0.0, 0.0, 0.0)}
        end = duration - 1
        continuity: list[dict[str, Any]] = []
        if sequence_type == "establishing-medium-closeup":
            third = duration // 3
            ranges = [(0, third - 1), (third, 2 * third - 1), (2 * third, end)]
            shots = [replace(s, frame_range=r) for s, r in
                     zip(sl.subject_coverage(key, preset="standard").all_shots(), ranges)]
        elif sequence_type == "shot-reverse-shot":
            line = sl.LineOfAction.between(positions, characters[0], characters[1], side)
            half = duration // 2
            shots = list(sl.shot_reverse_shot(line, frame_ranges=((0, half - 1), (half, end))))
            continuity = _shots.issues(sl.check_axis(shots, line, positions))
        elif sequence_type == "orbit":
            shots = [sl.arc(key, start=0, end=end, radius=250.0, step_deg=15.0, positions=positions)]
        else:
            shots = [sl.push_in(positions, key, start=0, end=end, from_size="wide", to_size="close_up")]
        cams = sl.apply_coverage(scene, shots, subjects=positions)
        return {
            "cameras": [_shots.shot_summary(s, label, positions) for s, label in zip(shots, cams)],
            "totalFrames": duration,
            "sequenceType": sequence_type,
            "subject": characters[0] if characters else None,
            "continuity": continuity,
        }

    return await _shots.run(_run)


# ---------------------------------------------------------------------------
# Camera Movement & Animation Tools (Phase 4.5)
# ---------------------------------------------------------------------------


#: MCP movement type -> (dazpy.shot_library.camera_move kind, amount at intensity 1).
_CAMERA_MOVES: dict[str, tuple[str, float]] = {
    "dolly-in": ("dolly_in", 200.0), "dolly-out": ("dolly_out", 200.0),
    "pan-left": ("pan_left", 45.0), "pan-right": ("pan_right", 45.0),
    "tilt-up": ("tilt_up", 30.0), "tilt-down": ("tilt_down", 30.0),
    "crane-up": ("crane_up", 100.0), "crane-down": ("crane_down", 100.0),
    "handheld-shake": ("handheld", 5.0),
}


@mcp.tool(annotations=CREATE)
async def daz_animate_camera_movement(
    camera_label: str,
    movement_type: str,
    start_frame: int = 0,
    end_frame: int = 120,
    intensity: float = 1.0,
) -> dict[str, Any]:
    """Animate common camera movements with keyframes.

    Starts from the camera's current position and rotation and keys the move
    at *start_frame* and *end_frame* (``dazpy.shot_library.camera_move``).
    Existing keys outside the move are kept, so moves on one camera chain.

    Args:
        camera_label: Label of camera to animate
        movement_type: Type of camera movement. Options:
            - "dolly-in": Move camera forward along its horizontal view direction
            - "dolly-out": Move camera backward
            - "pan-left": Turn camera left (horizontal)
            - "pan-right": Turn camera right (horizontal)
            - "tilt-up": Tilt camera up (vertical)
            - "tilt-down": Tilt camera down (vertical)
            - "crane-up": Move camera vertically upward
            - "crane-down": Move camera vertically downward
            - "handheld-shake": Repeatable procedural shake, keyed every 3 frames
        start_frame: Animation start frame (default: 0)
        end_frame: Animation end frame (default: 120)
        intensity: Movement amount multiplier 0.0-10.0 (default: 1.0)
            - dolly: 200cm * intensity; crane: 100cm * intensity
            - pan: 45 deg * intensity; tilt: 30 deg * intensity
            - shake: 5cm * intensity (rotation jitter half that, in degrees)

    Returns:
        Dict with:
        - camera: Camera label
        - movementType: Type of movement applied
        - keyframesSet: Number of camera keyframes created
        - frameRange: {start, end} frame range
        - description: Human-readable description of movement
        - intensity: Applied intensity value
        - endPosition: Camera position at end_frame
    """
    if not camera_label:
        raise ToolError("camera_label is required")
    if movement_type not in _CAMERA_MOVES:
        raise ToolError(
            f"Invalid movement_type '{movement_type}'. Valid options: {', '.join(_CAMERA_MOVES)}"
        )
    if start_frame < 0:
        raise ToolError("start_frame must be >= 0")
    if end_frame <= start_frame:
        raise ToolError(f"end_frame ({end_frame}) must be > start_frame ({start_frame})")
    if end_frame - start_frame > 10000:
        raise ToolError("Frame range too large (max 10000 frames)")
    if intensity < 0 or intensity > 10:
        raise ToolError("intensity must be between 0 and 10")
    kind, base = _CAMERA_MOVES[movement_type]
    amount = base * intensity

    def _run() -> dict[str, Any]:
        scene = get_scene()
        cam = _shots.camera(scene, camera_label)
        position, rotation = _shots.camera_pose(cam)
        shot = sl.camera_move(kind, position, rotation, start=start_frame, end=end_frame,
                              amount=amount, lens=Lens(focal_length=cam.focal_length or 50.0))
        apply_shot(scene, shot, camera=cam, clear_keys=False)
        keys = shot.movement.keyframes
        unit = " deg" if kind.startswith(("pan", "tilt")) else "cm"
        what = "amplitude " if kind == "handheld" else ""
        return {
            "camera": camera_label,
            "movementType": movement_type,
            "keyframesSet": len(keys),
            "frameRange": {"start": start_frame, "end": end_frame},
            "description": f"{movement_type.replace('-', ' ').capitalize()} ({what}{amount:.0f}{unit})",
            "intensity": intensity,
            "endPosition": _shots.vec(keys[-1].position),
        }

    return await _shots.run(_run)


@mcp.tool(annotations=CREATE)
async def daz_create_camera_path(
    camera_label: str,
    waypoints: list[dict[str, Any]],
    easing: str = "smooth",
    aim_at_target: str | None = None,
) -> dict[str, Any]:
    """Create smooth camera path through multiple waypoints.

    Keys the camera at each waypoint as a ``dazpy.shots.Keyframed`` move;
    Studio interpolates between the keys. Existing position keys on the
    camera are cleared first (rotation keys too when aiming at a target).
    Perfect for tracking shots, reveals, and complex camera moves.

    Args:
        camera_label: Label of camera to animate
        waypoints: List of waypoint dicts, each containing:
            - position: Dict with x, y, z coordinates (world space, cm)
            - frame: Frame number for this waypoint
            Minimum 2 waypoints required. Automatically sorted by frame.
        easing: How the camera moves between waypoints, on position and
            rotation: "smooth" (default; Studio's curve: starts and stops
            gently, no speed jump at interior waypoints), "linear" (constant
            speed, sharp turns at waypoints), "ease-in" (starts gently, arrives
            at speed) or "ease-out" (leaves at speed, stops gently).
        aim_at_target: Optional node label to track: the camera is aimed at
            it (a figure's eyes, a prop's centre) on every waypoint.

    Returns:
        Dict with:
        - camera: Camera label
        - waypointCount: Number of waypoints
        - easing: Easing type used
        - keyframesSet: Number of property keys set (3 per waypoint, 6 when aimed)
        - frameRange: {start, end} frame range
        - aimAtTarget: Target node label if specified; aimPoint: the point aimed at
        - shot: the applied shot (``dazpy.shots.Shot.to_dict()``)

    Notes:
        - Waypoints are automatically sorted by frame; frames must be unique
        - Without aim_at_target the camera's rotation is left as it is
        - Use more waypoints for tighter curves
        - World space coordinates (same as daz_set_property)
        - Good for: dolly shots, crane shots, tracking shots, reveals
    """
    # Validate camera label
    if not camera_label:
        raise ToolError("camera_label is required")

    _shots.validate_waypoints(waypoints)

    # Validate easing
    valid_easing = ["linear", "smooth", "ease-in", "ease-out"]
    if easing not in valid_easing:
        raise ToolError(
            f"Invalid easing '{easing}'. "
            f"Valid options: {', '.join(valid_easing)}"
        )

    ordered = sorted(waypoints, key=lambda wp: wp["frame"])
    frames = [wp["frame"] for wp in ordered]
    if len(set(frames)) != len(frames):
        raise ToolError("Waypoint frames must be unique")

    def _run() -> dict[str, Any]:
        scene = get_scene()
        cam = _shots.camera(scene, camera_label)
        target = _shots.subject(scene, aim_at_target).focus_point if aim_at_target else None
        keys = tuple(
            CameraKeyframe(frame=wp["frame"], look_at=target,
                           position=Vec3(float(wp["position"]["x"]), float(wp["position"]["y"]),
                                         float(wp["position"]["z"])))
            for wp in ordered)
        first = keys[0]
        shot = Shot(id=sl.shot_name("move", aim_at_target, tag="path"),
                    camera=Placement(position=first.position, look_at=target),
                    lens=Lens(focal_length=cam.focal_length or 50.0),
                    movement=Keyframed(keyframes=keys, easing=easing.replace("-", "_")),
                    frame_range=(first.frame, keys[-1].frame))
        apply_shot(scene, shot, camera=cam)
        return {
            "camera": camera_label,
            "waypointCount": len(keys),
            "easing": easing,
            "keyframesSet": len(keys) * (6 if target is not None else 3),
            "frameRange": {"start": first.frame, "end": keys[-1].frame},
            "aimAtTarget": aim_at_target,
            "aimPoint": _shots.vec(target) if target is not None else None,
            "shot": shot.to_dict(),
        }

    return await _shots.run(_run)


# ---------------------------------------------------------------------------
# Phase 4.7: Cinematic Coverage Tools
# ---------------------------------------------------------------------------


@mcp.tool(annotations=CREATE)
async def daz_setup_shot_coverage(
    subject_label: str,
    coverage_type: str = "standard",
    camera_height: float | None = None,
    auto_aim: bool = True,
) -> dict[str, Any]:
    """Create multiple camera angles for cinematic coverage of a subject.

    Builds the coverage with ``dazpy.shot_library.subject_coverage``: each
    camera frames the subject at its shot size, fitted to its lens, from the
    front (Genesis figures face +Z). Cameras are labelled with their shot ids.

    Args:
        subject_label: Label of subject node (character, prop, etc.)
        coverage_type: Type of coverage to set up:
            - "standard": Wide (35mm), Medium (50mm), Close-up (85mm)
            - "interview": Medium (50mm) + medium close-ups at -30 / +30 deg (85mm)
            - "dramatic": Wide, Low-angle medium, High-angle medium, Profile MCU
            - "action": Wide (28mm), Medium, Three-quarter medium-wide, Hero low
        camera_height: Optional aim height in cm above the subject's base for
            every shot. Default: each shot size's own aim height (eyes for a
            close-up, chest for a medium, mid-body for a wide).
        auto_aim: Kept for compatibility; cameras are always aimed at the subject.

    Returns:
        Dict with:
        - coverageType, subject, subjectPosition
        - cameras: list of {name, label, shotId, position, focalLength, size}
        - cameraCount
        - suggestions: recommended next steps
    """
    del auto_aim  # always aimed
    valid_types = list(sl.COVERAGE_PRESETS)
    if coverage_type not in valid_types:
        raise ToolError(
            f"Invalid coverage_type '{coverage_type}'. Valid options: {', '.join(valid_types)}"
        )
    if camera_height is not None and (camera_height < 0 or camera_height > 500):
        raise ToolError("camera_height must be between 0 and 500 cm")

    def _run() -> dict[str, Any]:
        scene = get_scene()
        subj = _shots.subject(scene, subject_label)
        positions = {subject_label: subj.root}
        shots = list(sl.subject_coverage(subject_label, preset=coverage_type).all_shots())
        if camera_height is not None:
            shots = [replace(s, camera=replace(s.camera, anchor_cm=camera_height)) for s in shots]
        cams = sl.apply_coverage(scene, shots, subjects=positions)
        cameras = [{"name": label, **_shots.shot_summary(s, label, positions)}
                   for s, label in zip(shots, cams)]
        return {
            "coverageType": coverage_type,
            "subject": subject_label,
            "subjectPosition": _shots.vec(subj.root),
            "cameras": cameras,
            "cameraCount": len(cameras),
            "suggestions": [
                "Switch between cameras to render different angles",
                "Use daz_animate_camera_movement for dynamic shots",
                "Use daz_create_shot_sequence('shot-reverse-shot', ...) to cover a two-person scene",
            ],
        }

    return await _shots.run(_run)


_COVERAGE_PARTS = ("master", "two_shot", "ots", "singles")


def _conversation_beats(beats: list[dict[str, Any]],
                        speakers: tuple[str, str]) -> list[sl.DialogueBeat]:
    """Validate MCP beat dicts and turn them into ``DialogueBeat`` objects."""
    out: list[sl.DialogueBeat] = []
    for i, beat in enumerate(beats, start=1):
        missing = [k for k in ("speaker", "start", "end") if k not in beat]
        if missing:
            raise ToolError(f"Beat {i}: missing field(s) {missing}")
        start, end = beat["start"], beat["end"]
        if not isinstance(start, int) or not isinstance(end, int) or start < 0 or end < start:
            raise ToolError(f"Beat {i}: start/end must be integers with 0 <= start <= end")
        if beat["speaker"] not in speakers:
            raise ToolError(f"Beat {i}: speaker {beat['speaker']!r} must be "
                            f"{speakers[0]!r} or {speakers[1]!r}")
        if out and start <= out[-1].end:
            raise ToolError(f"Beat {i} starts at frame {start}, "
                            f"before beat {i - 1} ends ({out[-1].end})")
        out.append(sl.DialogueBeat(beat["speaker"], start, end, beat.get("line")))
    return out


@mcp.tool(annotations=CREATE)
async def daz_cover_conversation(
    char_a: str,
    char_b: str,
    beats: list[dict[str, Any]] | None = None,
    style: str = "ots",
    side: int = 1,
    establish_frames: int = 0,
    single_size: str = "medium-close-up",
    focal_length: float | None = None,
    include: list[str] | None = None,
) -> dict[str, Any]:
    """Cover or cut a two-person conversation, keeping every camera on one side of the line.

    Built on ``dazpy.shot_library``. Every camera stands on the same side of
    the line of action between the two characters (the 180-degree rule), so
    eyelines match across cuts. One camera is created per shot, labelled with
    its shot id.

    With ``beats``, the conversation is cut: one shot per beat on the speaker,
    over the listener's shoulder (``style="ots"``) or in a clean single
    (``style="singles"``), timed to the beat's frames, optionally opening on
    a master. Without ``beats``, standard coverage is set up instead: master,
    two-shot, the OTS pair and both clean singles (pick parts with ``include``).

    Args:
        char_a: Label of the first character.
        char_b: Label of the second character.
        beats: Dialogue beats in cut order, each
            ``{"speaker": char_a|char_b, "start": int, "end": int, "line": str?}``
            (frames inclusive; a beat must start after the previous one ends).
        style: "ots" (default) or "singles" -- how each beat frames the speaker.
        side: Which side of the line the cameras stand on: 1 (default) =
            char_a's right as they face char_b, -1 = the other side.
        establish_frames: With beats, open on a master for this many frames
            at the start of the first beat (0 = no master).
        single_size: Shot size of the clean singles: "extreme-close-up",
            "close-up", "medium-close-up" (default), "medium-shot",
            "medium-full", "full-shot", "wide-shot", "extreme-wide".
        focal_length: Lens in mm for the beat shots (default: each shot's own).
        include: Without beats, the coverage parts to create, from
            "master", "two_shot", "ots", "singles" (default: all).

    Returns:
        Dict with:
        - mode: "conversation" (beats given) or "coverage"
        - planId, characters, side
        - cameras: list of {label, shotId, position, focalLength, frameRange?, size?}
        - cutList: with beats, the edit in order -- {shot, camera, start, end,
          speaker?, line?} (speaker is absent on the establishing master)
        - continuity: line-crossing issues, plus jump cuts (< 30 degrees at a
          similar size) between consecutive beats of a conversation
    """
    if not char_a or not char_b or char_a == char_b:
        raise ToolError("char_a and char_b must be two different character labels")
    if style not in ("ots", "singles"):
        raise ToolError("style must be 'ots' or 'singles'")
    if side not in (1, -1):
        raise ToolError("side must be 1 or -1")
    if establish_frames < 0:
        raise ToolError("establish_frames must be >= 0")
    if single_size not in _shots.SHOT_TYPES:
        raise ToolError(f"single_size must be one of: {', '.join(_shots.SHOT_TYPES)}")
    if focal_length is not None and not 10.0 <= focal_length <= 500.0:
        raise ToolError("focal_length must be between 10 and 500 mm")
    parts = tuple(include) if include else _COVERAGE_PARTS
    bad_parts = sorted(set(parts) - set(_COVERAGE_PARTS))
    if bad_parts:
        raise ToolError(f"Unknown include part(s) {bad_parts}; valid: {', '.join(_COVERAGE_PARTS)}")
    dialogue = _conversation_beats(beats, (char_a, char_b)) if beats else None
    size = _shots.SHOT_TYPES[single_size]

    def _run() -> dict[str, Any]:
        scene = get_scene()
        positions = {n: _shots.subject(scene, n).root for n in (char_a, char_b)}
        line = sl.LineOfAction.between(positions, char_a, char_b, side)
        if dialogue:
            plan = sl.conversation(line, dialogue, plan_id=f"{char_a}_{char_b}_conversation",
                                   style=style, establish_frames=establish_frames,
                                   single_size=size, lens=focal_length)
            # Shots are in cut order: check the axis and jump cuts between beats.
            continuity = sl.check_plan(plan, positions)
        else:
            plan = sl.dialogue_coverage(line, include=parts, single_size=size)
            # Coverage setups are alternatives, not a cut: only the axis applies.
            continuity = sl.check_axis(plan.all_shots(), sl.plan_line(plan, positions), positions)
        shots = list(plan.all_shots())
        cams = sl.apply_coverage(scene, plan, subjects=positions)
        result: dict[str, Any] = {
            "mode": "conversation" if dialogue else "coverage",
            "planId": plan.id,
            "characters": [char_a, char_b],
            "side": side,
            "cameras": [_shots.shot_summary(s, label, positions) for s, label in zip(shots, cams)],
            "continuity": _shots.issues(continuity),
        }
        if dialogue:
            cut_list = []
            for s, label in zip(shots, cams):
                entry: dict[str, Any] = {"shot": s.id, "camera": label,
                                         "start": s.frame_range[0], "end": s.frame_range[1]}
                if s.gaze:
                    entry["speaker"] = s.gaze[0].actor
                if s.storyboard is not None and s.storyboard.dialogue:
                    entry["line"] = s.storyboard.dialogue
                cut_list.append(entry)
            result["cutList"] = cut_list
        return result

    return await _shots.run(_run)


@mcp.tool(annotations=CREATE)
async def daz_create_camera_rig(
    rig_name: str = "CameraRig",
    center_position: dict[str, float] | None = None,
    camera_count: int = 3,
    radius: float = 250.0,
    height_variation: float = 40.0,
    focal_lengths: list[int] | None = None,
) -> dict[str, Any]:
    """Set up multi-camera rig for bullet-time or simultaneous multi-angle shots.

    Creates multiple cameras arranged in a circle around a center point, each
    aimed at the centre (``dazpy.shots.Placement`` shots applied with
    ``dazpy.shot_library.apply_coverage``), all parented to a rig controller
    group node. Rotate the rig to orbit all cameras around the subject, or
    switch between cameras for instant angle changes. Running it again with
    the same rig_name re-aims the existing cameras and rig instead of
    duplicating them.

    Args:
        rig_name: Base name for rig (default: "CameraRig")
        center_position: Center point {x, y, z} in cm (default: {x:0, y:150, z:0})
        camera_count: Number of cameras in rig, 2-8 (default: 3)
        radius: Distance from center to cameras in cm (default: 250)
        height_variation: Variation in camera heights in cm (default: 40)
        focal_lengths: List of focal lengths in mm (default: [35, 50, 85])

    Returns:
        Dict with:
        - rigName: Name of rig
        - rigLabel: Label of rig parent node
        - centerPosition: {x, y, z} center point
        - radius: Distance from center
        - cameraCount: Number of cameras
        - cameras: List of dicts with name, label, angle, focalLength,
          heightOffset, position (world), reused
        - suggestions: List of recommended next steps

    Notes:
        - All cameras parented to rig controller node
        - Rotate rig YRotate to orbit all cameras around subject
        - Animate rig position to move entire camera array
        - Switch between cameras for instant angle changes (bullet-time)
        - Height variation adds subtle vertical offsets for visual interest
          (camera i is raised by sin(0.7 * i) * height_variation)
        - Cameras point at center; angle 0 is the centre's +Z side
        - If focal_lengths list too short, remaining cameras use 50mm
        - Cameras named RigName_Cam1, RigName_Cam2, etc.
        - Evenly spaced around circle (360° / camera_count)
        - Perfect for:
          * Bullet-time effects (8+ cameras)
          * Product turntables (3-4 cameras)
          * Multi-angle coverage (4-6 cameras)
          * 360° video (6-8 cameras)
    """
    # Validate camera count
    if camera_count < 2 or camera_count > 8:
        raise ToolError("camera_count must be between 2 and 8")

    # Validate radius
    if radius < 50 or radius > 2000:
        raise ToolError("radius must be between 50 and 2000 cm")

    # Validate height variation
    if height_variation < 0 or height_variation > 200:
        raise ToolError("height_variation must be between 0 and 200 cm")

    # Default center position
    if center_position is None:
        center_position = {"x": 0.0, "y": 150.0, "z": 0.0}

    # Default focal lengths
    if focal_lengths is None:
        focal_lengths = [35, 50, 85]

    # Validate focal lengths
    if focal_lengths:
        for fl in focal_lengths:
            if fl < 10 or fl > 200:
                raise ToolError("All focal lengths must be between 10 and 200 mm")

    for key in ("x", "y", "z"):
        if key not in center_position:
            raise ToolError("center_position must have x, y, z fields")
    lenses = [float(f) for f in focal_lengths] + [50.0] * max(0, camera_count - len(focal_lengths))
    center = Vec3(float(center_position["x"]), float(center_position["y"]),
                  float(center_position["z"]))

    def _run() -> dict[str, Any]:
        scene = get_scene()
        shots, info = [], []
        for i in range(camera_count):
            azimuth = i * 360.0 / camera_count
            height = math.sin(i * 0.7) * height_variation
            elevation = math.degrees(math.atan2(height, radius))
            position = _shots.orbit_position(center, azimuth, elevation, math.hypot(radius, height))
            shots.append(Shot(id=f"{rig_name}_Cam{i + 1}", lens=Lens(focal_length=lenses[i]),
                              camera=Placement(position=position, look_at=center)))
            info.append((azimuth, height))
        existing = {s.id: c for s in shots if (c := _shots.find_camera(scene, s.id)) is not None}
        cams = sl.apply_coverage(scene, shots, cameras=existing)
        rig = _shots.group_node(scene, f"{rig_name}_Rig", center)
        for cam in cams.values():
            cam.reparent(rig, preserve_world_transform=True)
        return {
            "rigName": rig_name,
            "rigLabel": f"{rig_name}_Rig",
            "centerPosition": _shots.vec(center),
            "radius": radius,
            "cameraCount": camera_count,
            "cameras": [{"name": s.id, "label": s.id, "angle": round(az, 1),
                         "focalLength": s.lens.focal_length, "heightOffset": round(h, 1),
                         "position": _shots.vec(s.camera.position),
                         "reused": s.id in existing}
                        for s, (az, h) in zip(shots, info)],
            "suggestions": [
                f"Rotate {rig_name}_Rig's YRotate to orbit every camera around the centre",
                "Animate the rig's translation to move the whole array",
                "Switch cameras with daz_set_active_camera for instant angle changes",
            ],
        }

    return await _shots.run(_run)


# ---------------------------------------------------------------------------
# Phase 4.9: Shot Planning tools
# ---------------------------------------------------------------------------


@mcp.tool(annotations=READ_ONLY)
async def daz_plan_shot(
    shot_type: str = "medium-shot",
    subject_label: str | None = None,
    camera_label: str | None = None,
    mood: str = "neutral",
    composition_rule: str = "rule-of-thirds",
) -> dict:
    """Analyse the current scene and return a concrete shot plan with camera, lighting,
    and character placement recommendations.

    No changes are made to the scene — this is a pure planning / advisory tool.
    It reads scene state (figure positions, existing cameras/lights), builds the
    shot with ``dazpy.shot_library`` and returns it (``shot``: a
    ``dazpy.shots.Shot`` dict, ready for ``apply_shot`` or a scene recipe)
    with a step-by-step action plan and recommended tool calls.

    Args:
        shot_type: Cinematic shot size — one of:
            "extreme-close-up", "close-up", "medium-close-up", "medium-shot",
            "medium-full", "full-shot", "wide-shot", "extreme-wide",
            "two-shot", "over-shoulder"
        subject_label: Scene node label for the primary subject (figure or prop).
            Framed as a standing figure at its root. If omitted, a figure
            standing at the scene origin is assumed. "two-shot" and
            "over-shoulder" pair the subject with the nearest other figure
            (the OTS looks over that figure's shoulder onto the subject).
        camera_label: Existing camera to use for recommendation context. If provided,
            tool call suggestions reference this camera by name.
        mood: Emotional tone that drives the lighting recommendation — one of:
            "neutral", "dramatic", "happy", "sad", "tense", "romantic",
            "horror", "action"
        composition_rule: Where the subject sits in frame — one of:
            "rule-of-thirds" (right third), "center-frame", "golden-ratio"
            (right golden section), "leading-lines" (left third, low angle).
            The camera turns; it does not move.

    Returns:
        dict with keys:
        - shotType, shotDescription, mood, compositionRule
        - subject, camera
        - sceneState: {numCameras, numLights, numSkeletons, figures[]}
        - recommendations:
            - camera: {position, aim, focalLength, distanceFromSubject (to the aim
                       point), horizontalAngle (0 = subject's +Z front),
                       verticalAngle (degrees above the aim), steps[]}
            - lighting: {preset, keyFlux, fillFlux, rimFlux, keyAngle, notes, steps[]}
            - character: {steps[]}
            - toolSequence: ordered list of suggested tool calls to execute
        - shot: the planned shot (``dazpy.shots.Shot.to_dict()``)

    Notes:
        - No scene changes are made; this is a read-only advisory call
        - Sizes fit the shot type's default lens (24mm wide ... 100mm extreme
          close-up); the camera stands on the subject's front (+Z) side
        - Lighting flux values assume Iray renderer; adjust for other renderers
        - toolSequence contains copy-pasteable tool call strings with real values
        - Follow up with daz_apply_lighting_preset, daz_orbit_camera_around, etc.
    """
    if shot_type not in _VALID_SHOT_TYPES:
        raise ToolError(
            f"Invalid shot_type '{shot_type}'. "
            f"Valid: {', '.join(sorted(_VALID_SHOT_TYPES))}"
        )
    if mood not in _VALID_MOODS:
        raise ToolError(
            f"Invalid mood '{mood}'. "
            f"Valid: {', '.join(sorted(_VALID_MOODS))}"
        )
    if composition_rule not in _VALID_COMPOSITION_RULES:
        raise ToolError(
            f"Invalid composition_rule '{composition_rule}'. "
            f"Valid: {', '.join(sorted(_VALID_COMPOSITION_RULES))}"
        )

    def _run() -> dict[str, Any]:
        scene = get_scene()
        overview = scene.overview()
        positions = _shots.figure_positions(scene)
        if subject_label:
            subj = _shots.subject(scene, subject_label)
            key = subject_label
            positions[key] = subj.root
        else:
            key = "origin"
            positions[key] = Vec3(0.0, 0.0, 0.0)
        partner = _shots.nearest(positions, key) if shot_type in _shots.PAIR_TYPES else None
        screen_x, elevation, comp_note = _PLAN_COMPOSITION[composition_rule]
        composition = {sl.THIRD_X: "right_third", -sl.THIRD_X: "left_third"}.get(screen_x, "center")
        shot = _shots.size_shot(shot_type, key, positions, partner=partner, elevation=elevation,
                                composition=composition)
        position, aim = _shots.pose(shot, positions)
        if screen_x == sl.GOLDEN_X and shot_type not in _shots.PAIR_TYPES:
            aim = sl.compose_aim(position, aim, screen_x, shot.lens.focal_length)
            shot = Shot(id=shot.id, lens=shot.lens,
                        camera=Placement(position=position, look_at=aim))
        root = positions[key]
        azimuth, horizontal = _shots.horizontal_view(position, root, minimum=1.0)
        vertical = math.degrees(math.atan2(position.y - aim.y, max(horizontal, 1e-6)))
        light = _PLAN_MOODS[mood]
        key_flux = light["keyFlux"]
        fill_flux = round(key_flux * light["fillRatio"])
        rim_flux = round(key_flux * light["rimRatio"])
        focal = shot.lens.focal_length
        p = _shots.vec(position, 0)
        cam_name = camera_label or "<camera>"
        camera_steps = [
            f"Position camera at X={p['x']:.0f} Y={p['y']:.0f} Z={p['z']:.0f}",
            f"Set focal length to {focal:g}mm",
            f"Aim camera at X={aim.x:.0f} Y={aim.y:.0f} Z={aim.z:.0f}",
            comp_note,
        ]
        if partner:
            camera_steps.append(f"Partner for the {shot_type}: {partner}")
        if shot_type == "two-shot":
            char_steps = ["Place characters 60-80 cm apart facing each other or 3/4 to camera",
                          "Ensure both figures share equal frame space"]
            if partner is None:
                char_steps.insert(
                    0, "No second figure in the scene: planned as a medium-wide single")
        elif shot_type == "over-shoulder":
            char_steps = [f"Foreground: {partner}'s shoulder frames the near edge" if partner
                          else "No second figure: planned over the subject's own shoulder",
                          "Offset subjects horizontally so the background face is clear"]
        else:
            char_steps = ["Position subject at the desired world position",
                          "Genesis figures face +Z; the camera stands on that side at angle 0"]
        tools: list[str] = []
        if subject_label and shot_type in _shots.SHOT_TYPES:
            tools.append(f'daz_frame_shot("{cam_name}", "{subject_label}", "{shot_type}")')
            if composition_rule != "center-frame":
                tools.append(f'daz_apply_composition_rule("{cam_name}", "{subject_label}", '
                             f'"{composition_rule}")')
        elif subject_label and partner:
            tools.append(f'daz_create_shot_sequence("shot-reverse-shot", ["{subject_label}", '
                         f'"{partner}"])')
        else:
            tools.append(f'daz_set_property("{cam_name}", "XTranslate", {p["x"]:.0f})  # etc.')
        tools.append(f'daz_apply_lighting_preset("{light["preset"]}"'
                     + (f', "{subject_label}"' if subject_label else "") + ")")
        return {
            "shotType": shot_type,
            "shotDescription": _PLAN_DESCRIPTIONS[shot_type],
            "mood": mood,
            "compositionRule": composition_rule,
            "subject": subject_label,
            "camera": camera_label,
            "sceneState": {
                "numCameras": len(overview.get("cameras", [])),
                "numLights": len(overview.get("lights", [])),
                "numSkeletons": len(overview.get("figures", [])),
                "figures": [{"label": k, "position": _shots.vec(v)} for k, v in positions.items()
                            if k != "origin" or subject_label == "origin"],
            },
            "recommendations": {
                "camera": {
                    "position": p,
                    "aim": _shots.vec(aim, 0),
                    "focalLength": focal,
                    "distanceFromSubject": round(position.distance(aim), 1),
                    "horizontalAngle": round(azimuth, 1),
                    "verticalAngle": round(vertical, 1),
                    "steps": camera_steps,
                },
                "lighting": {
                    "preset": light["preset"], "keyFlux": key_flux, "fillFlux": fill_flux,
                    "rimFlux": rim_flux, "keyAngle": light["keyAngle"], "notes": light["notes"],
                    "steps": [
                        "Set environment mode to Scene Only (daz_set_property on Environment node)",
                        f"Key light: {light['keyAngle']} deg from the camera axis, "
                        f"Flux={key_flux} lm",
                        f"Fill light: opposite side, Flux={fill_flux} lm",
                        f"Rim light: behind the subject, Flux={rim_flux} lm",
                    ],
                },
                "character": {"steps": char_steps},
                "toolSequence": tools,
            },
            "shot": shot.to_dict(),
        }

    return await _shots.run(_run)


@mcp.tool(annotations=CREATE)
async def daz_create_storyboard(
    title: str,
    shots: list[dict],
    start_frame: int = 0,
    frames_per_shot: int = 90,
    save_presets: bool = True,
) -> dict:
    """Generate a multi-shot storyboard: creates a named camera for each shot,
    positions it according to shot type, and returns a complete shot list with
    frame ranges and metadata.

    Each shot is built with ``dazpy.shot_library`` and, when save_presets=True,
    applied to its own camera node. The returned data includes frame ranges
    for the full timeline, per-shot details, and the whole board as a
    ``dazpy.shots.Sequence`` dict (``sequence``) whose shots carry their frame
    range and storyboard text.

    Args:
        title: Name for this storyboard (used as camera name prefix).
        shots: List of shot definition dicts. Each dict may contain:
            - shotType (str): One of the standard shot sizes (default "medium-shot").
                Valid: "extreme-close-up", "close-up", "medium-close-up",
                "medium-shot", "medium-full", "full-shot", "wide-shot",
                "extreme-wide", "two-shot", "over-shoulder"
            - label (str): Human-readable shot name (e.g. "Scene 1 - Establishing").
            - subjectLabel (str): Scene node to frame (default: a figure at the origin).
            - partnerLabel (str): Second figure for "two-shot" / "over-shoulder"
              (the OTS looks over the partner's shoulder onto the subject).
              Default: the figure nearest the subject.
            - cameraLabel (str): Override camera node name (default: title_Cam1, etc.).
            - durationFrames (int): Shot length in frames (default: frames_per_shot).
            - focalLength (int): Override focal length in mm.
            - distance (int): Override camera-to-subject distance in cm.
            - angle (int): Camera azimuth in degrees around the subject
              (0 = the subject's +Z front, 90 = its +X side).
            - description (str): Scene description / visual note.
            - action (str): Character action description.
            - dialogue (str): Spoken dialogue for this shot.
            - notes (str): Free-form notes.
            snake_case keys (shot_type, subject, partner, camera, duration,
            focal_length) are accepted too.
        start_frame: First frame of the storyboard timeline (default 0).
        frames_per_shot: Default frame count when durationFrames is not specified
            per shot (default 90 = 3 seconds at 30fps).
        save_presets: If True (default), create a camera node in the scene for
            each shot. If False, return planning data only without scene changes.

    Returns:
        dict with keys: title, totalShots, totalFrames, totalSeconds,
        startFrame, endFrame, shots[], cameras[] (labels of applied cameras),
        sequence (``Sequence.to_dict()``), suggestions[].
        Each shot entry contains: shotNumber, shotId, label, shotType, subject,
        camera, cameraCreated, applied, position, focalLength, distance (to the
        aim point), angle, startFrame, endFrame, durationFrames,
        durationSeconds, description, action, dialogue.

    Notes:
        - Maximum 20 shots per storyboard
        - Camera nodes are named <title>_Cam1, _Cam2, etc. unless overridden
        - If a camera with the same label already exists, it is reused and re-aimed
        - Frame ranges are contiguous: shot N+1 starts at shot N's endFrame + 1
        - Use the suggestions[3] string to set the timeline range before rendering
        - Combine with daz_create_shot_sequence for automatic multi-camera coverage
    """
    if not shots:
        raise ToolError("shots list must not be empty")
    if len(shots) > 20:
        raise ToolError("Maximum 20 shots per storyboard")
    if start_frame < 0:
        raise ToolError("start_frame must be >= 0")
    if frames_per_shot < 1:
        raise ToolError("frames_per_shot must be at least 1")

    specs = []
    for i, raw in enumerate(shots):
        spec = {_STORYBOARD_ALIASES.get(k, k): v for k, v in raw.items()}
        st = spec.get("shotType", "medium-shot")
        if st not in _VALID_SHOT_TYPES:
            raise ToolError(
                f"Shot {i + 1} has invalid shotType '{st}'. "
                f"Valid: {', '.join(sorted(_VALID_SHOT_TYPES))}"
            )
        duration = spec.get("durationFrames") or frames_per_shot
        if not isinstance(duration, int) or duration < 1:
            raise ToolError(f"Shot {i + 1}: durationFrames must be a positive integer")
        specs.append({**spec, "shotType": st, "durationFrames": duration})

    def _run() -> dict[str, Any]:
        scene = get_scene()
        figures: dict[str, Vec3] | None = None
        positions: dict[str, Vec3] = {}
        built: list[tuple[Shot, str, dict[str, Any]]] = []
        frame = start_frame
        for i, spec in enumerate(specs, start=1):
            st, subj_label = spec["shotType"], spec.get("subjectLabel")
            if subj_label:
                positions.setdefault(subj_label, _shots.subject(scene, subj_label).root)
                key = subj_label
            else:
                key = "origin"
                positions.setdefault(key, Vec3(0.0, 0.0, 0.0))
            partner = spec.get("partnerLabel")
            if partner:
                positions.setdefault(partner, _shots.subject(scene, partner).root)
            elif st in _shots.PAIR_TYPES and subj_label:
                if figures is None:
                    figures = _shots.figure_positions(scene)
                partner = _shots.nearest({**figures, key: positions[key]}, key)
                if partner:
                    positions.setdefault(partner, figures[partner])
            end = frame + spec["durationFrames"] - 1
            board = Storyboard(description=spec.get("description") or None,
                               dialogue=spec.get("dialogue") or None,
                               beat=spec.get("action") or None, notes=spec.get("notes") or None)
            size = _shots.SHOT_TYPES.get(st, "two_shot" if st == "two-shot" else "ots")
            shot = _shots.size_shot(
                st, key, positions, partner=partner, focal_length=spec.get("focalLength"),
                distance=spec.get("distance"), azimuth=float(spec.get("angle") or 0.0),
                shot_id=sl.shot_name(
                    size, f"{subj_label}-{partner}" if st == "two-shot" and partner else subj_label,
                    over=partner if st == "over-shoulder" else None, index=i),
                frame_range=(frame, end), storyboard=board)
            built.append((shot, spec.get("cameraLabel") or f"{title}_Cam{i}", spec))
            frame = end + 1

        entries = []
        for n, (shot, cam_label, spec) in enumerate(built, start=1):
            created = False
            if save_presets:
                cam = _shots.find_camera(scene, cam_label)
                if cam is None:
                    cam = scene.create_camera(cam_label)
                    cam.label = cam_label  # a scripted camera's label is empty on Studio 4
                    created = True
                apply_shot(scene, shot, camera=cam, subjects=positions)
            position, aim = _shots.pose(shot, positions)
            start, end = shot.frame_range
            duration = end - start + 1
            entries.append({
                "shotNumber": n,
                "shotId": shot.id,
                "label": spec.get("label") or f"Shot {n}",
                "shotType": spec["shotType"],
                "subject": spec.get("subjectLabel"),
                "camera": cam_label,
                "cameraCreated": created,
                "applied": save_presets,
                "position": _shots.vec(position),
                "focalLength": shot.lens.focal_length,
                "distance": round(position.distance(aim), 1),
                "angle": spec.get("angle", 0),
                "startFrame": start,
                "endFrame": end,
                "durationFrames": duration,
                "durationSeconds": round(duration / 30, 1),
                "description": spec.get("description", ""),
                "action": spec.get("action", ""),
                "dialogue": spec.get("dialogue", ""),
            })
        total = frame - start_frame
        sequence = Sequence(id=sl.shot_name("storyboard", tag=title),
                            shots=tuple(s for s, _, _ in built),
                            storyboard=Storyboard(description=title))
        return {
            "title": title,
            "totalShots": len(entries),
            "totalFrames": total,
            "totalSeconds": round(total / 30, 1),
            "startFrame": start_frame,
            "endFrame": frame - 1,
            "shots": entries,
            "cameras": [e["camera"] for e in entries] if save_presets else [],
            "sequence": sequence.to_dict(),
            "suggestions": [
                "Use daz_set_active_camera to preview each shot's camera",
                "Use daz_render_with_camera to render individual shots",
                "Animate between shots with daz_animate_camera_movement",
                f"Set scene timeline: daz_set_frame_range({start_frame}, {frame - 1})",
            ],
        }

    return await _shots.run(_run)


# ---------------------------------------------------------------------------
# Phase 4.10: Focus & DOF tools
# ---------------------------------------------------------------------------


@mcp.tool(annotations=EDIT)
async def daz_set_focus_point(
    camera_label: str,
    target_label: str | None = None,
    focal_distance: float | None = None,
    f_stop: float | None = None,
    enable_dof: bool = True,
) -> dict:
    """Set depth-of-field focus distance and aperture on a camera.

    Either focuses on a named scene node (distance measured from the camera)
    or sets an explicit focal distance in centimetres. Optionally enables DOF
    rendering and sets the F/Stop.

    Args:
        camera_label: Label of the camera node to configure (e.g. "Camera 1").
        target_label: Scene node to focus on: a figure's eyes, or another
            node's bounding-box centre. Takes precedence over focal_distance.
        focal_distance: Explicit focus distance in centimetres from the camera.
            Required if target_label is not provided.
        f_stop: Lens aperture (F/Stop value). Controls depth-of-field blur:
            - 1.4-2.8 -> very shallow DOF (cinematic portrait blur)
            - 4-5.6   -> moderate blur (standard portrait)
            - 8-11    -> deep DOF (landscape / group shots)
            If None, F/Stop is left unchanged.
        enable_dof: Whether to enable depth-of-field rendering on the camera
            (default True). Set False to only update distance without enabling DOF.

    Returns:
        dict with keys: camera, target, focalDistance, fStop, dofEnabled,
        propertiesSet, dofPreview (near/far limits of sharpness in cm from
        the thin-lens hyperfocal formula; far is null for infinity), suggestions.

    Notes:
        - DOF effect is only visible in Iray/3Delight renders, not the viewport
        - Use daz_animate_focus_pull to animate a rack focus between subjects
    """
    if target_label is None and focal_distance is None:
        raise ToolError("Either target_label or focal_distance must be provided")
    if focal_distance is not None and focal_distance <= 0:
        raise ToolError("focal_distance must be greater than 0")
    if f_stop is not None and (f_stop < 0.7 or f_stop > 64):
        raise ToolError("f_stop must be between 0.7 and 64")

    def _run() -> dict[str, Any]:
        scene = get_scene()
        cam = _shots.camera(scene, camera_label)
        distance = focal_distance
        if target_label is not None:
            cam_pos = Vec3.from_dict(cam.position)
            point = _shots.subject(scene, target_label).focus_point
            distance = round(max(1.0, cam_pos.distance(point)), 1)
        props: dict[str, Any] = {}
        if enable_dof:
            cam.depth_of_field = True
            props["dofEnabled"] = True
        cam.focal_distance = distance
        props["focalDistance"] = distance
        if f_stop is not None:
            cam.f_stop = f_stop
            props["fStop"] = f_stop
        aperture = f_stop if f_stop is not None else cam.f_stop
        preview: dict[str, Any] = {"focalDistance": distance, "fStop": aperture,
                                   "nearSharp": None, "farSharp": None}
        if aperture:
            near, far = sl.depth_of_field_limits(cam.focal_length or 50.0, aperture, distance)
            preview.update(nearSharp=round(near, 1),
                           farSharp=None if far is None else round(far, 1))
        return {
            "camera": camera_label,
            "target": target_label,
            "focalDistance": distance,
            "fStop": f_stop,
            "dofEnabled": enable_dof,
            "propertiesSet": props,
            "dofPreview": preview,
            "suggestions": [
                "Use daz_animate_focus_pull to rack focus between subjects",
                "Lower F/Stop (e.g. 1.4) = shallower depth of field (more blur)",
                "Higher F/Stop (e.g. 11) = deeper depth of field (more in focus)",
                "Render with daz_render to see DOF effect",
            ],
        }

    return await _shots.run(_run)


@mcp.tool(annotations=CREATE)
async def daz_animate_focus_pull(
    camera_label: str,
    from_target: str | None = None,
    to_target: str | None = None,
    from_distance: float | None = None,
    to_distance: float | None = None,
    start_frame: int = 0,
    end_frame: int = 60,
    hold_from_frames: int = 0,
    hold_to_frames: int = 0,
    f_stop: float | None = None,
) -> dict:
    """Animate a rack focus (focus pull) between two subjects or distances.

    Keys the camera's focal distance (``dazpy.shot_library.rack_focus``):
    hold sharp on subject A, pull to subject B, hold there. A figure is
    focused at its eyes, another node at its bounding-box centre, measured
    from the camera's current position. Existing focal-distance keys outside
    the pull are kept.

    Args:
        camera_label: Label of the camera node to animate (e.g. "Camera 1").
        from_target: Scene node label to focus at the start of the pull.
        to_target: Scene node label to focus at the end of the pull.
        from_distance: Explicit start focal distance in cm (when no from_target).
        to_distance: Explicit end focal distance in cm (when no to_target).
        start_frame: First frame of the animation range (default 0).
        end_frame: Last frame of the animation range (default 60 = 2 sec at 30fps).
        hold_from_frames: Frames to hold on the from-subject before pulling (default 0).
        hold_to_frames: Frames to hold on the to-subject after the pull (default 0).
            Holds that leave no time to pull are dropped.
        f_stop: Aperture to set. Low values (1.4-2.8) make the pull more visible.

    Returns:
        dict with keys: camera, fromTarget, fromDistance, toTarget, toDistance,
        fStop, focalDistanceProperty, startFrame, endFrame, pullStartFrame,
        pullEndFrame, keyframes[], pullDurationFrames, pullDurationSeconds
        (at 30 fps), suggestions.

    Notes:
        - DOF is enabled on the camera automatically
        - Frame layout: [start] --hold-from-- [pull-start] -> [pull-end] --hold-to-- [end]
    """
    if from_target is None and from_distance is None:
        raise ToolError("Either from_target or from_distance must be provided")
    if to_target is None and to_distance is None:
        raise ToolError("Either to_target or to_distance must be provided")
    if start_frame < 0 or end_frame <= start_frame:
        raise ToolError("start_frame must be >= 0 and end_frame must be > start_frame")
    if hold_from_frames < 0 or hold_to_frames < 0:
        raise ToolError("hold_from_frames and hold_to_frames must be >= 0")
    if f_stop is not None and (f_stop < 0.7 or f_stop > 64):
        raise ToolError("f_stop must be between 0.7 and 64")
    for name, value in (("from_distance", from_distance), ("to_distance", to_distance)):
        if value is not None and value <= 0:
            raise ToolError(f"{name} must be greater than 0")
    pull_start, pull_end = start_frame + hold_from_frames, end_frame - hold_to_frames
    if pull_start >= pull_end:  # same rule as rack_focus: holds that leave no pull are dropped
        pull_start, pull_end = start_frame, end_frame

    def _run() -> dict[str, Any]:
        scene = get_scene()
        cam = _shots.camera(scene, camera_label)
        cam_pos = Vec3.from_dict(cam.position)
        frm = _shots.subject(scene, from_target).focus_point if from_target else from_distance
        to = _shots.subject(scene, to_target).focus_point if to_target else to_distance
        pull = sl.rack_focus(cam_pos, frm, to, start=start_frame, end=end_frame,
                             hold_from=hold_from_frames, hold_to=hold_to_frames)
        cam.depth_of_field = True
        for k in pull.keys:
            cam.set_focal_distance_at_frame(k.frame, k.focal_distance)
        if f_stop is not None:
            cam.f_stop = f_stop
        # Later entries win: without holds the start/end keys are the pull's own.
        phase = {start_frame: "hold-from", end_frame: "hold-to",
                 pull_start: "pull-start", pull_end: "pull-end"}
        return {
            "camera": camera_label,
            "fromTarget": from_target,
            "fromDistance": round(pull.keys[0].focal_distance, 1),
            "toTarget": to_target,
            "toDistance": round(pull.keys[-1].focal_distance, 1),
            "fStop": f_stop,
            "focalDistanceProperty": "Focal Distance",
            "startFrame": start_frame,
            "endFrame": end_frame,
            "pullStartFrame": pull_start,
            "pullEndFrame": pull_end,
            "keyframes": [{"frame": k.frame, "focalDistance": round(k.focal_distance, 1),
                           "phase": phase[k.frame]} for k in pull.keys],
            "pullDurationFrames": pull_end - pull_start,
            "pullDurationSeconds": round((pull_end - pull_start) / 30, 1),
            "suggestions": [
                "Render with daz_render_animation to see the focus pull in motion",
                "Adjust hold_from_frames / hold_to_frames to pause before and after the pull",
                "Combine with daz_animate_camera_movement for a dolly + focus pull",
                "Use F/Stop 1.4-2.8 for shallow DOF, 8-16 for deep DOF",
            ],
        }

    return await _shots.run(_run)
