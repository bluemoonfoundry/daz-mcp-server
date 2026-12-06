"""Cinematic performance tools: scenes from a description, conversations,
character paths and formations, choreography, timed expressions and
background crowds.

Split out of the former tools/cinematic.py; tool names are unchanged.
"""
from __future__ import annotations

from typing import Any

from fastmcp.exceptions import ToolError

from dazpy import shot_library as sl
from dazpy.exceptions import NodeNotFoundError
from dazpy.math3 import Vec3
from dazpy.shots import Shot

from .._annotations import CREATE, DESTRUCTIVE, EDIT
from .._mcp import mcp
from .._client import get_scene
from .._errors import run_tool
from .. import _cinematic_staging as _staging
from .. import _crowd
from .. import _shots
from .._emotions import AXIS_BY_PROPERTY, _EMOTION_DEFINITIONS, resolve_bone


@mcp.tool(annotations=CREATE)
async def daz_animate_conversation(
    char1_label: str,
    char2_label: str,
    dialogue_beats: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Choreograph an animated conversation between two characters.

    Automatically sets up keyframe animations for a dialogue sequence, including:
    - Look-at behavior (listener looks at speaker)
    - Emotion morphs timed to dialogue beats
    - Head/neck rotation for natural conversation dynamics

    Perfect for creating animated conversations without manually keyframing each movement.

    Args:
        char1_label: Label of first character
        char2_label: Label of second character
        dialogue_beats: List of dialogue beat dicts, each containing:
            - speaker: Label of who's speaking (must match char1_label or char2_label)
            - startFrame: Frame where beat starts (int)
            - endFrame: Frame where beat ends (int)
            - emotion: Emotion for speaker ("happy", "sad", "angry", "surprised", "neutral")
            - intensity: Optional emotion intensity 0.0-1.0 (default: 0.7)

    Returns:
        Dict with:
        - char1, char2: Character labels
        - beatsApplied: List of applied beats with actions performed
        - totalFrames: Total animation length
        - beatCount: Number of dialogue beats processed

    Notes:
        - Characters automatically look at whoever is speaking
        - Emotion morphs are applied at beat start and held until beat end
        - Head and neck bones rotate for natural look-at behavior
        - Missing morphs are silently skipped (different Genesis generations have different morphs)
        - Use daz_set_frame() to preview animation at specific frames
        - Combine with daz_create_shot_sequence("shot-reverse-shot", ...) for camera angles
    """
    # Validate characters
    if not char1_label or not char2_label:
        raise ToolError("Both char1_label and char2_label are required")

    if char1_label == char2_label:
        raise ToolError("char1_label and char2_label must be different characters")

    beats = dialogue_beats or []

    # Validate each beat
    for i, beat in enumerate(beats):
        if "speaker" not in beat:
            raise ToolError(f"Beat {i+1}: 'speaker' field required")
        if "startFrame" not in beat:
            raise ToolError(f"Beat {i+1}: 'startFrame' field required")
        if "endFrame" not in beat:
            raise ToolError(f"Beat {i+1}: 'endFrame' field required")

        speaker = beat["speaker"]
        if speaker not in [char1_label, char2_label]:
            raise ToolError(
                f"Beat {i+1}: speaker '{speaker}' must be either '{char1_label}' or '{char2_label}'"
            )

        start = beat["startFrame"]
        end = beat["endFrame"]
        if not isinstance(start, int) or not isinstance(end, int):
            raise ToolError(f"Beat {i+1}: startFrame and endFrame must be integers")
        if start < 0 or end < 0:
            raise ToolError(f"Beat {i+1}: startFrame and endFrame must be non-negative")
        if end <= start:
            raise ToolError(f"Beat {i+1}: endFrame ({end}) must be > startFrame ({start})")

        # Validate emotion if present
        if "emotion" in beat:
            valid_emotions = ["happy", "sad", "angry", "surprised", "neutral"]
            if beat["emotion"] not in valid_emotions:
                raise ToolError(
                    f"Beat {i+1}: emotion '{beat['emotion']}' invalid. "
                    f"Valid: {', '.join(valid_emotions)}"
                )

    return await run_tool(lambda: _staging.conversation(char1_label, char2_label, beats))


@mcp.tool(annotations=CREATE)
async def daz_create_scene(
    description: str,
    characters: list[str] | None = None,
) -> dict[str, Any]:
    """Set up lights, character placement and cameras from a short description.

    Keyword templates pick the scene type: dining (dinner, meal, eat),
    interview (meeting, business), portrait (headshot, photo), conversation
    (talking, chat), else generic. It adds spot lights for that type (and
    sets the environment to Scene Only), faces the first two characters at
    the type's distance, and builds cameras with ``dazpy.shot_library``
    labelled by shot id (``MST_Alice-Bob``, ``OTS_Bob_over_Alice``,
    ``CU_Alice``): dining master + OTS, interview master + medium single,
    conversation a shot/reverse-shot pair, portrait close-up + medium
    close-up, otherwise wide + medium. No characters: no cameras or placement.
    Existing nodes are kept; props, poses and emotions are not applied.

    Args:
        description: The scene, e.g. "romantic dinner for two", "job interview".
        characters: Labels of figures already in the scene (works best with 1-2).

    Returns:
        ``sceneType``, ``description``, ``charactersUsed``, ``actions``,
        ``cameras`` ({type, purpose, label, shotId, position, focalLength, ...}),
        ``continuity`` (180-degree-rule issues) and ``suggestions``.
    """
    # Validate description
    if not description or len(description.strip()) == 0:
        raise ToolError("Description cannot be empty")

    if len(description) > 500:
        raise ToolError("Description too long (max 500 characters)")

    # Validate characters
    chars = characters or []
    if len(chars) > 10:
        raise ToolError("Too many characters (max 10)")

    result = await run_tool(lambda: _staging.scene_template(description, chars))
    scene_type = result.get("sceneType", "generic")

    def _cameras() -> dict[str, Any]:
        scene = get_scene()
        positions: dict[str, Vec3] = {}
        facing: dict[str, float] = {}
        missing = []
        for label in chars[:2]:
            try:
                subj = _shots.subject(scene, label)
            except NodeNotFoundError:
                missing.append(label)
                continue
            positions[label], facing[label] = subj.root, subj.facing
        plan = _scene_camera_plan(scene_type, list(positions), positions,
                                  facing.get(next(iter(positions), ""), 0.0))
        shots = [s for s, _, _ in plan]
        cams = sl.apply_coverage(scene, shots, subjects=positions) if shots else {}
        continuity: list[dict[str, Any]] = []
        if len(positions) >= 2:
            keys = list(positions)
            line = sl.LineOfAction.between(positions, keys[0], keys[1])
            continuity = _shots.issues(sl.check_axis(shots, line, positions))
        return {
            "cameras": [{"type": kind, "purpose": purpose,
                         **_shots.shot_summary(s, label, positions)}
                        for (s, kind, purpose), label in zip(plan, cams)],
            "continuity": continuity,
            "missing": missing,
        }

    built = await _shots.run(_cameras)
    result["cameras"] = built["cameras"]
    result["continuity"] = built["continuity"]
    if built["missing"]:
        result.setdefault("suggestions", []).append(
            "Characters not found (no cameras for them): " + ", ".join(built["missing"]))
    return result


def _scene_camera_plan(scene_type: str, keys: list[str], positions: dict[str, Vec3],
                       facing: float = 0.0) -> list[tuple[Shot, str, str]]:
    """``(shot, type, purpose)`` cameras for a ``daz_create_scene`` template;
    single-subject shots are taken from the front of the first figure, which
    faces yaw *facing*."""
    if not keys:
        return []
    a = keys[0]
    line = sl.LineOfAction.between(positions, a, keys[1]) if len(keys) >= 2 else None
    wide = (_shots.size_shot("wide-shot", a, positions, facing=facing), "wide", "Establishing shot")
    medium = (_shots.size_shot("medium-shot", a, positions, facing=facing), "medium", "Medium framing")
    if scene_type == "portrait":
        return [(_shots.size_shot("close-up", a, positions, facing=facing), "close-up", "Face portrait"),
                (_shots.size_shot("medium-close-up", a, positions, azimuth=sl.SINGLE_OFFSET_DEG,
                                 facing=facing),
                 "medium-close-up", "Head and shoulders")]
    if line is None:
        return [wide, medium]
    if scene_type == "dining":
        return [(sl.master(line), "wide", "Establishing shot of the table"),
                (sl.over_the_shoulder(line, a, line.b), "over-shoulder", "Conversation angle")]
    if scene_type == "interview":
        return [(sl.master(line), "wide", "Establishing interview setup"),
                (sl.single(line, a, size="medium"), "medium", "Professional medium shot")]
    if scene_type == "conversation":
        ots = sl.shot_reverse_shot(line)
        return [(ots[0], "over-shoulder", f"Over {a}'s shoulder onto {line.b}"),
                (ots[1], "over-shoulder", f"Over {line.b}'s shoulder onto {a}")]
    return [(sl.master(line), "wide", "Establishing shot"), medium]


# ---------------------------------------------------------------------------
# Character Choreography Tools (Phase 4.6)
# ---------------------------------------------------------------------------


@mcp.tool(annotations=CREATE)
async def daz_create_character_path(
    character_label: str,
    waypoints: list[dict[str, Any]],
    path_type: str = "straight",
    walking_style: str = "casual",
) -> dict[str, Any]:
    """Animate character movement along a path with waypoints.

    Creates keyframe animation for character walking/moving through multiple positions.
    Character automatically rotates to face direction of travel.

    Args:
        character_label: Label of character to animate
        waypoints: List of waypoint dicts, each containing:
            - position: Dict with x, y, z coordinates (world space, cm)
            - frame: Frame number for this waypoint
            Minimum 2 waypoints required. Automatically sorted by frame.
        path_type: Type of path (currently visual only):
            - "straight": Straight line between waypoints
            - "curved": Curved path (future implementation)
            - "circular": Circular path (future implementation)
        walking_style: Walking animation style (informational):
            - "casual": Normal walking pace
            - "hurried": Fast walking
            - "sneaking": Slow, careful movement

    Returns:
        Dict with:
        - character: Character label
        - waypointCount: Number of waypoints
        - pathType: Path type used
        - walkingStyle: Walking style
        - keyframesSet: Number of keyframes created (position + rotation)
        - frameRange: {start, end} frame range
        - totalDistance: Total distance traveled (cm)
        - note: Reminder about walking cycle animation

    Notes:
        - Character automatically rotates to face direction of movement
        - Creates 3 position keyframes + 1 rotation keyframe per waypoint
        - Walking cycle animation must be applied separately
        - Use with animation poses for realistic walking motion
        - Y position can be animated for stairs/slopes
        - Total distance calculated for reference
        - For running: use shorter duration between waypoints
        - For sneaking: use longer duration between waypoints
    """
    # Validate character label
    if not character_label:
        raise ToolError("character_label is required")

    _shots.validate_waypoints(waypoints)

    # Validate path type
    valid_path_types = ["straight", "curved", "circular"]
    if path_type not in valid_path_types:
        raise ToolError(
            f"Invalid path_type '{path_type}'. "
            f"Valid options: {', '.join(valid_path_types)}"
        )

    # Validate walking style
    valid_styles = ["casual", "hurried", "sneaking"]
    if walking_style not in valid_styles:
        raise ToolError(
            f"Invalid walking_style '{walking_style}'. "
            f"Valid options: {', '.join(valid_styles)}"
        )

    result = await run_tool(lambda: _staging.character_path(character_label, waypoints))
    result.update({"pathType": path_type, "walkingStyle": walking_style,
                   "note": "Character will move along path. Walking cycle animation not "
                           "automatically applied."})
    return result


@mcp.tool(annotations=EDIT)
async def daz_arrange_characters(
    characters: list[str],
    arrangement: str,
    spacing: float = 80.0,
    facing: str = "forward",
    center_position: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Position multiple characters in formation.

    Arranges characters in standard formations (line, semicircle, triangle, circle)
    with automatic positioning and rotation. Perfect for group shots and scenes.

    Args:
        characters: List of character labels (minimum 2)
        arrangement: Formation type:
            - "line": Straight line along X axis
            - "semicircle": Arc formation facing forward
            - "triangle": Triangular formation (2-3 chars: triangle, 4+: rows)
            - "conversation-circle": Circle facing inward
        spacing: Distance between characters in cm (default: 80)
        facing: Direction characters face:
            - "forward": All face +Z direction (camera at origin)
            - "center": All face formation center (for circle)
            - "camera": All face toward camera (same as forward)
        center_position: Optional center point for formation.
            Dict with x, y, z keys. Default: {x: 0, y: 0, z: 0}

    Returns:
        Dict with:
        - characters: List of dicts with label, position {x, y, z}, rotation
        - arrangement: Formation type used
        - spacing: Spacing value
        - facing: Facing direction
        - count: Number of characters arranged

    Notes:
        - Formations centered at center_position (default: origin)
        - Line: Arranged left-to-right along X axis
        - Semicircle: Arc radius calculated from spacing and character count
        - Triangle: 2-3 chars form triangle, 4+ form two rows
        - Conversation-circle: All face inward at equal angles
        - Use larger spacing for formal arrangements
        - Use smaller spacing for intimate/crowded scenes
        - Spacing measured center-to-center between characters
        - Y position preserved from center_position (for platforms/stages)
    """
    # Validate characters
    if len(characters) > 20:
        raise ToolError("Too many characters (max 20)")

    if not characters:
        return {"characters": [], "arrangement": arrangement, "spacing": spacing,
                "facing": facing, "count": 0}

    # Validate arrangement — accept "circle" as alias for "conversation-circle"
    if arrangement == "circle":
        arrangement = "conversation-circle"
    valid_arrangements = ["line", "semicircle", "triangle", "conversation-circle"]
    if arrangement not in valid_arrangements:
        raise ToolError(
            f"Invalid arrangement '{arrangement}'. "
            f"Valid options: {', '.join(valid_arrangements)}"
        )

    # Validate spacing
    if spacing < 10 or spacing > 500:
        raise ToolError("spacing must be between 10 and 500 cm")

    # Validate facing
    valid_facing = ["forward", "center", "camera"]
    if facing not in valid_facing:
        raise ToolError(
            f"Invalid facing '{facing}'. "
            f"Valid options: {', '.join(valid_facing)}"
        )

    # Validate center_position
    center_pos = center_position or {"x": 0, "y": 0, "z": 0}
    if not isinstance(center_pos, dict):
        raise ToolError("center_position must be a dict")
    if "x" not in center_pos or "y" not in center_pos or "z" not in center_pos:
        raise ToolError("center_position must have x, y, z fields")

    return await run_tool(lambda: _staging.arrange(characters, arrangement, spacing, facing,
                                                   center_pos))


@mcp.tool(annotations=EDIT)
async def daz_choreograph_action(
    action_type: str,
    characters: list[str],
    start_frame: int = 0,
    duration: int = 90,
) -> dict[str, Any]:
    """Choreograph simple action between characters.

    Automatically positions characters for common interactions (handshake, hug,
    fight, dance) with appropriate spacing and facing. Provides suggestions for
    completing the choreography.

    Args:
        action_type: Type of action to choreograph:
            - "handshake": Business/friendly handshake (60cm apart)
            - "hug": Intimate embrace (30cm apart)
            - "fight": Combat stance (100cm apart)
            - "dance": Partner dance position (40cm apart)
        characters: List of character labels (requires 2 for all types)
        start_frame: Frame to start action (default: 0)
        duration: Length of action in frames (default: 90 = 3 seconds at 30fps)

    Returns:
        Dict with:
        - actionType: Type of action
        - characters: List of character labels
        - positions: List of dicts with character, position {x, y, z}, rotation
        - frameRange: {start, end} frame range
        - suggestions: List of recommended next steps

    Notes:
        - All actions require exactly 2 characters
        - Characters positioned facing each other
        - Spacing automatically determined by action type
        - Handshake: 60cm (arm's reach)
        - Hug: 30cm (intimate distance)
        - Fight: 100cm (combat distance)
        - Dance: 40cm (close dance position)
        - This is positioning only - use suggestions for complete choreography
        - Follow up with daz_reach_toward, daz_interactive_pose, or pose loading
        - Use daz_set_emotion for appropriate facial expressions
        - Use daz_create_character_path for dance movement
    """
    # Validate action type
    valid_actions = ["handshake", "hug", "fight", "dance"]
    if action_type not in valid_actions:
        raise ToolError(
            f"Invalid action_type '{action_type}'. "
            f"Valid options: {', '.join(valid_actions)}"
        )

    # Validate characters — require 2 for two-character actions, allow fewer as no-op
    if not characters:
        return {"actionType": action_type, "characters": [], "positions": [],
                "frameRange": {"start": start_frame, "end": start_frame + duration},
                "suggestions": ["Add 2 characters to the scene to use this tool"]}

    if len(characters) == 1:
        return {"actionType": action_type, "characters": characters, "positions": [],
                "frameRange": {"start": start_frame, "end": start_frame + duration},
                "suggestions": [
                    "Add a second character to the scene to choreograph a " + action_type
                ]}

    # Validate frame range
    if start_frame < 0:
        raise ToolError("start_frame must be >= 0")

    if duration < 10 or duration > 1000:
        raise ToolError("duration must be between 10 and 1000 frames")

    positions = await run_tool(lambda: _staging.choreograph(action_type, characters))
    return {"actionType": action_type, "characters": characters[:2], "positions": positions,
            "frameRange": {"start": start_frame, "end": start_frame + duration},
            "suggestions": list(_staging.ACTION_SUGGESTIONS[action_type])}


# ---------------------------------------------------------------------------
# Phase 4.13: Performance Timing tools
# ---------------------------------------------------------------------------


@mcp.tool(annotations=CREATE)
async def daz_time_expression(
    character_label: str,
    emotion: str,
    peak_frame: int,
    ease_in_frames: int = 10,
    hold_frames: int = 20,
    ease_out_frames: int = 15,
    intensity: float = 0.7,
    baseline_frame: int | None = None,
) -> dict:
    """Apply a timed emotional expression to a character using keyframed morphs.

    Unlike daz_set_emotion (which sets the current frame only), this tool creates
    a full keyframe arc: neutral → ease-in → peak hold → ease-out → neutral.
    The result is a performance beat — a moment of expression that rises, holds,
    and falls back over a specified number of frames.

    Args:
        character_label: Node label of the character to animate.
        emotion: Emotion name — one of:
            happy, sad, angry, surprised, fearful, disgusted, neutral,
            excited, bored, confident, shy, loving, contemptuous
        peak_frame: Frame number at which the expression reaches full intensity.
            The ease-in begins at (peak_frame - ease_in_frames).
        ease_in_frames: Frames to blend from neutral to peak (default 10).
            Set to 0 for an instant snap to the expression.
        hold_frames: Frames to hold the expression at peak before fading out
            (default 20). The expression stays at full intensity for this duration.
        ease_out_frames: Frames to return from peak to neutral (default 15).
            Set to 0 to hold the expression indefinitely (no return keyframe added).
        intensity: Peak expression intensity, 0.0–1.0 (default 0.7).
        baseline_frame: Optional frame before the ease-in to set a neutral (0)
            keyframe. Useful to prevent bleed from a previous expression.
            If None, no baseline keyframe is added.

    Returns:
        dict with keys: character, easeInStart, holdStart, holdEnd, easeOutEnd,
        intensity, appliedMorphs, bodyAdjustments, notFound, keyframesSet,
        durationFrames, holdFrames.

    Notes:
        - Uses the same morph candidate lists as daz_set_emotion; first match wins
        - notFound morphs are reported but do not raise errors
        - Frame layout: [baseline?] → [easeInStart=peak-ease_in] → [holdStart=peak]
                        → [holdEnd=peak+hold] → [easeOutEnd=holdEnd+ease_out]
        - ease_out_frames=0 means no ease-out keyframe — expression stays at peak
        - Combine multiple daz_time_expression calls on different characters for
          reaction sequences (see daz_sync_character_beats for automatic staggering)
    """
    if emotion not in _EMOTION_DEFINITIONS:
        valid = sorted(_EMOTION_DEFINITIONS.keys())
        raise ToolError(f"Unknown emotion '{emotion}'. Valid: {', '.join(valid)}")
    if not 0.0 <= intensity <= 1.0:
        raise ToolError("intensity must be between 0.0 and 1.0")
    if ease_in_frames < 0 or hold_frames < 0 or ease_out_frames < 0:
        raise ToolError("ease_in_frames, hold_frames, and ease_out_frames must be >= 0")
    if peak_frame < 0:
        raise ToolError("peak_frame must be >= 0")

    ease_in_start = max(0, peak_frame - ease_in_frames)
    hold_start    = peak_frame
    hold_end      = peak_frame + hold_frames
    ease_out_end  = hold_end + ease_out_frames

    if baseline_frame is not None and baseline_frame >= ease_in_start:
        raise ToolError(
            f"baseline_frame ({baseline_frame}) must be before ease_in_start ({ease_in_start})"
        )

    frames = (ease_in_start, hold_start, hold_end,
              ease_out_end if ease_out_frames > 0 else hold_end)
    return await run_tool(lambda: _time_expression(
        character_label, emotion, intensity, frames, baseline_frame))


@mcp.tool(annotations=CREATE)
async def daz_sync_character_beats(
    beat_frame: int,
    characters: list[dict],
    stagger_frames: int = 5,
    ease_in_frames: int = 8,
    hold_frames: int = 20,
    ease_out_frames: int = 12,
) -> dict:
    """Key timed expressions on several characters around one dramatic beat.

    Runs daz_time_expression per character; character ``i`` peaks at
    ``beat_frame + i * stagger_frames`` so reactions don't look simultaneous.
    A failure on one character doesn't stop the others (see ``results``).
    Baselines are not set; use daz_time_expression's ``baseline_frame`` to
    clear earlier expressions.

    Args:
        beat_frame: Frame where the first character peaks.
        characters: Dicts with ``label`` and ``emotion`` (as daz_time_expression),
            optionally ``intensity`` (default 0.7), ``stagger_offset`` (frames
            from beat_frame, replaces the automatic stagger),
            ``ease_in_frames``, ``hold_frames``, ``ease_out_frames``.
        stagger_frames: Frames between peaks (default 5; 0 = together).
        ease_in_frames: Default ease-in (8).
        hold_frames: Default hold (20).
        ease_out_frames: Default ease-out (12).

    Returns:
        ``beatFrame``, ``characterCount``, ``totalKeyframes``, ``results``
        (per character), ``schedule`` ({character, emotion, peakFrame}) and
        ``suggestions``.
    """
    if not characters:
        return {"beatFrame": beat_frame, "characterCount": 0, "totalKeyframes": 0,
                "results": [], "schedule": [], "suggestions": []}
    if len(characters) > 10:
        raise ToolError("Maximum 10 characters per sync beat")
    if beat_frame < 0:
        raise ToolError("beat_frame must be >= 0")
    if stagger_frames < 0:
        raise ToolError("stagger_frames must be >= 0")

    # Validate all characters up front
    valid_emotions = sorted(_EMOTION_DEFINITIONS.keys())
    for i, char in enumerate(characters):
        if "label" not in char:
            raise ToolError(f"Character {i + 1} is missing required 'label' key")
        emotion = char.get("emotion", "neutral")
        if emotion not in _EMOTION_DEFINITIONS:
            raise ToolError(
                f"Character '{char['label']}' has unknown emotion '{emotion}'. "
                f"Valid: {', '.join(valid_emotions)}"
            )

    results = []
    schedule = []
    total_keyframes = 0

    for idx, char in enumerate(characters):
        label   = char["label"]
        emotion = char.get("emotion", "neutral")

        # Resolve peak frame: explicit offset takes priority, then auto-stagger
        if "stagger_offset" in char:
            peak_frame = beat_frame + int(char["stagger_offset"])
        else:
            peak_frame = beat_frame + idx * stagger_frames

        char_intensity = float(char.get("intensity", 0.7))
        char_ease_in   = int(char.get("ease_in_frames", ease_in_frames))
        char_hold      = int(char.get("hold_frames", hold_frames))
        char_ease_out  = int(char.get("ease_out_frames", ease_out_frames))

        ease_in_start = max(0, peak_frame - char_ease_in)
        hold_start    = peak_frame
        hold_end      = peak_frame + char_hold
        ease_out_end  = hold_end + char_ease_out

        frames = (ease_in_start, hold_start, hold_end,
                  ease_out_end if char_ease_out > 0 else hold_end)
        try:
            char_result = await run_tool(lambda label=label, emotion=emotion,  # noqa: E731
                                         intensity=char_intensity, frames=frames:
                                         _time_expression(label, emotion, intensity, frames,
                                                          None))
            total_keyframes += char_result.get("keyframesSet", 0)
            results.append({"character": label, "status": "ok", "detail": char_result})
        except Exception as e:
            results.append({"character": label, "status": "error", "error": str(e)})

        schedule.append({
            "character": label,
            "emotion": emotion,
            "intensity": char_intensity,
            "peakFrame": peak_frame,
            "easeInStart": ease_in_start,
            "easeOutEnd": ease_out_end if char_ease_out > 0 else hold_end,
        })

    success_count = sum(1 for r in results if r["status"] == "ok")
    return {
        "beatFrame": beat_frame,
        "characterCount": len(characters),
        "totalKeyframes": total_keyframes,
        "results": results,
        "schedule": schedule,
        "suggestions": [
            f"{success_count}/{len(characters)} characters processed successfully",
            "Check 'notFound' in each result for missing morphs on the figure generation",
            "Use daz_animate_conversation for camera + emotion sync in dialogue scenes",
            "Call daz_set_frame_range to extend timeline to cover all beat frames",
        ],
    }


# --- timed expressions on dazpy frame-based keys -----------------------------

def _expression_keys(peak: float, frames: tuple[int, int, int, int],
                     baseline: int | None) -> list[tuple[int, float]]:
    """0 -> peak -> hold -> 0 keys; a later key at the same frame wins."""
    ease_in, hold_start, hold_end, ease_out = frames
    keys: dict[int, float] = {}
    if baseline is not None and baseline < ease_in:
        keys[baseline] = 0.0
    keys[ease_in] = 0.0
    keys[max(ease_in, hold_start)] = peak
    if hold_end > hold_start:
        keys[hold_end] = peak
    if ease_out > hold_end:
        keys[ease_out] = 0.0
    return sorted(keys.items())


def _key_expression_face(skel: Any, definition: dict, intensity: float,
                         frames: tuple[int, int, int, int],
                         baseline: int | None) -> tuple[list, list, int]:
    """Key the full-face controller, else the feature dials. Returns
    (applied, not_found, keys written)."""
    face = definition.get("face", [])
    if face:
        keys = _expression_keys(intensity, frames, baseline)
        r = skel.key_numeric_candidates([(face, keys)])[0]
        if r.found:
            return [{"morph": r.matched, "peakValue": intensity}], [], len(keys)
    applied, not_found, keyed = [], [], 0
    slots = [(m["names"], m["value"] * intensity) for m in definition["morphs"]]
    if not slots:
        return applied, not_found, keyed
    keyed_slots = [(names, _expression_keys(peak, frames, baseline)) for names, peak in slots]
    for (names, peak), r in zip(slots, skel.key_numeric_candidates(keyed_slots)):
        if r.found:
            applied.append({"morph": r.matched, "peakValue": peak})
            keyed += len(_expression_keys(peak, frames, baseline))
        else:
            not_found.append(names[0] if names else "unknown")
    return applied, not_found, keyed


def _key_expression_body(skel: Any, adjustments: list[dict], intensity: float,
                         frames: tuple[int, int, int, int],
                         baseline: int | None) -> tuple[list, list, int]:
    """Key body bones (roles resolved per generation). Returns
    (applied, missing roles, keys written)."""
    bones = set(skel.bone_names())
    body, missing, data = [], [], {}
    for adj in adjustments:
        bone = resolve_bone(adj["bone"], bones)
        if bone is None:
            missing.append(adj["bone"])
            continue
        peak = adj["value"] * intensity
        data.setdefault(bone, {})[AXIS_BY_PROPERTY[adj["property"]]] = _expression_keys(
            peak, frames, baseline)
        body.append({"bone": bone, "property": adj["property"], "peakValue": peak})
    if data:
        skel.key_bone_axes(data)
    return body, missing, sum(len(k) for axes in data.values() for k in axes.values())


def _time_expression(label: str, emotion: str, intensity: float,
                     frames: tuple[int, int, int, int], baseline: int | None) -> dict:
    """Key *emotion* on *label*: the stock full-face controller when the figure
    has one (else the feature dials), plus body bones resolved per generation.
    Frames are timeline frames (the old script used them as DzTime ticks)."""
    skel = get_scene().resolve_node(label)
    definition = _EMOTION_DEFINITIONS[emotion]
    applied, not_found, face_keys = _key_expression_face(skel, definition, intensity, frames,
                                                         baseline)
    body, body_missing, body_keys = _key_expression_body(skel, definition["body"], intensity,
                                                         frames, baseline)
    return {"character": skel.describe().label, "easeInStart": frames[0],
            "holdStart": frames[1], "holdEnd": frames[2], "easeOutEnd": frames[3],
            "intensity": intensity, "appliedMorphs": applied, "bodyAdjustments": body,
            "notFound": not_found, "bodyNotFound": body_missing,
            "keyframesSet": face_keys + body_keys,
            "durationFrames": frames[3] - frames[0], "holdFrames": frames[2] - frames[1]}


# ---------------------------------------------------------------------------
# Background crowds (dhu.11)
# ---------------------------------------------------------------------------

@mcp.tool(annotations=CREATE)
async def daz_populate_crowd(
    ground: str,
    camera: str,
    sources: list[str],
    count: int = 30,
    min_spacing: float = 80.0,
    keep_out: list[str] | None = None,
    sharp_figures: list[str] | None = None,
    max_figures: int = 4,
    label: str = "Crowd",
    seed: int = 0,
    scale_jitter: float = 0.05,
    allow_sharp_cards: bool = False,
) -> dict[str, Any]:
    """Fill the ground with a background crowd: flat cards where the camera's
    depth of field blurs them, real figures (optional) where it is sharp.

    Scatters ``count`` points over ``ground``'s footprint (``min_spacing`` cm
    apart, clear of ``keep_out`` nodes), splits them by the camera's focus range
    and places one instanced billboard per blurred point, turned to the camera
    around Y. A figure in ``sources`` is baked into a card first (Iray, front
    view) and removed; other sources are used as cards. Everything goes under a
    group node ``label``; daz_undo cannot remove it, daz_remove_crowd can.

    Args:
        ground: Node whose X/Z footprint is the crowd area (its top is the floor).
        camera: Camera label. Needs depth of field on (or allow_sharp_cards).
        sources: Billboard cards and/or figures to bake; members are spread
            evenly over them, so use 3+ to avoid visible repeats.
        count: Points to scatter (fewer if the area runs out of room).
        min_spacing: Minimum distance between members (cm).
        keep_out: Nodes (heroes, furniture) to keep the crowd away from.
        sharp_figures: .duf files loaded as real figures on sharp-zone points.
        max_figures: Most real figures to load (each takes seconds).
        label: Group node name for the crowd; must be new.
        seed: Same seed, same crowd.
        scale_jitter: Random size variation, as a fraction (0.05 = +/-5%).
        allow_sharp_cards: Place cards even with depth of field off.

    Returns:
        ``{label, cards, cardsBySource, figures, skippedSharpPoints,
        pointsBehindCamera, sharpRange, baked, buildMs, removeWith, reorientWith}``.
    """
    if count < 1 or min_spacing <= 0 or max_figures < 0 or not 0 <= scale_jitter < 1:
        raise ToolError("count must be >= 1, min_spacing > 0, max_figures >= 0, "
                        "scale_jitter in [0, 1)")
    if not sources:
        raise ToolError("sources needs at least one card or figure label")
    return await run_tool(lambda: _crowd.populate(
        ground, camera, sources, count=count, min_spacing=min_spacing,
        keep_out=keep_out or [], sharp_figures=sharp_figures or [], max_figures=max_figures,
        label=label, seed=seed, scale_jitter=scale_jitter,
        allow_sharp_cards=allow_sharp_cards, bake_height_px=384))


@mcp.tool(annotations=EDIT)
async def daz_orient_crowd(label: str, camera: str) -> dict[str, Any]:
    """Turn a crowd's cards to face ``camera`` again, around the vertical axis
    only; run after moving the camera. Real figures in the crowd stay put.

    Args:
        label: The crowd's group node (as passed to daz_populate_crowd).
        camera: Camera label.

    Returns:
        ``{label, camera, turned}`` (cards and instances turned).
    """
    return await run_tool(lambda: _crowd.orient(label, camera))


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_remove_crowd(label: str) -> dict[str, Any]:
    """Remove a crowd made by daz_populate_crowd: its group node and everything
    under it (cards, instances, figures). daz_undo cannot do this.

    Args:
        label: The crowd's group node.

    Returns:
        ``{label, removedNodes}``.
    """
    return await run_tool(lambda: _crowd.remove(label))
