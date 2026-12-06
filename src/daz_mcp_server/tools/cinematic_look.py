"""Cinematic look tools: light animation and sequences, scene atmosphere,
and visual styles.

Split out of the former tools/cinematic.py; tool names are unchanged.
"""
from __future__ import annotations

from fastmcp.exceptions import ToolError

from .._annotations import CREATE, EDIT
from .._mcp import mcp
from .._errors import run_tool
from .. import _cinematic_lighting as _lighting

_VALID_ENV_MODES = {0, 1, 2, 3}

_VALID_VISUAL_STYLES = frozenset({
    "cinematic", "noir", "golden-hour", "blue-hour",
    "high-key", "low-key", "documentary", "fantasy", "horror-underlight",
})


# ---------------------------------------------------------------------------
# Phase 4.8: Lighting Animation tools
# ---------------------------------------------------------------------------


@mcp.tool(annotations=CREATE)
async def daz_animate_light(
    light_label: str,
    movement_type: str = "flicker",
    start_frame: int = 0,
    end_frame: int = 90,
    intensity: float = 1500.0,
    flicker_amount: float = 0.3,
    strobe_interval: int = 5,
    pulse_count: int = 3,
) -> dict:
    """Animate a light's intensity over a frame range with a named effect pattern.

    Adds keyframes to a light's Flux (intensity) property to create dynamic
    lighting effects. The light must already exist in the scene.

    Args:
        light_label: Label of the light node in the scene (e.g. "Spot Light 1").
        movement_type: Effect pattern — one of:
            - "flicker": Random intensity variation (fire, candle, bad wiring)
            - "pulse": Smooth sine-wave pulsing (breathing light, heartbeat)
            - "fade-in": Ramp from 0 to target intensity over the frame range
            - "fade-out": Ramp from target intensity to 0 over the frame range
            - "strobe": Hard on/off alternation at regular intervals
            - "color-cycle": Animate color temperature warm→cool→warm
        start_frame: First frame of the animation range (default 0).
        end_frame: Last frame of the animation range (default 90 = 3 sec at 30fps).
        intensity: Target flux (lumens) for full brightness (default 1500).
        flicker_amount: Fraction of intensity to vary (0.0–1.0, default 0.3 = ±30%).
            Used by "flicker" and "pulse" modes.
        strobe_interval: Frames between each on/off switch for "strobe" mode (default 5).
        pulse_count: Number of full pulse cycles for "pulse" mode (default 3).

    Returns:
        dict with keys: light, movementType, startFrame, endFrame, targetIntensity,
        keyframesCreated (count), keyframes (list of {frame, value}), suggestions.

    Notes:
        - All keyframes are added to the light's Flux property
        - "color-cycle" attempts Color/Red, Color/Green, Color/Blue properties;
          falls back to constant flux if color channels not found
        - Existing keyframes on the Flux property are NOT cleared first —
          use daz_clear_animation beforehand if needed
        - Use daz_set_frame_range to ensure timeline covers start_frame to end_frame
        - Combine with daz_animate_camera_movement for cinematic lighting + camera animation
    """
    if movement_type not in ("flicker", "pulse", "fade-in", "fade-out", "strobe", "color-cycle"):
        raise ToolError(
            f"Invalid movement_type '{movement_type}'. "
            "Valid: flicker, pulse, fade-in, fade-out, strobe, color-cycle"
        )
    if start_frame < 0 or end_frame <= start_frame:
        raise ToolError("start_frame must be >= 0 and end_frame must be > start_frame")
    if intensity < 0 or intensity > 100000:
        raise ToolError("intensity must be between 0 and 100000 lumens")
    if not 0.0 <= flicker_amount <= 1.0:
        raise ToolError("flicker_amount must be between 0.0 and 1.0")
    if strobe_interval < 1:
        raise ToolError("strobe_interval must be at least 1 frame")
    if pulse_count < 1:
        raise ToolError("pulse_count must be at least 1")

    result = await run_tool(lambda: _lighting.animate_light(
        light_label, movement_type, start_frame, end_frame, intensity, flicker_amount,
        strobe_interval, pulse_count))
    result["suggestions"] = [
        "Use daz_render_animation to render the lighting animation",
        "Combine with daz_animate_camera_movement for cinematic effect",
        "Layer multiple lights with offset timing for rich atmosphere",
    ]
    return result


@mcp.tool(annotations=CREATE)
async def daz_create_light_sequence(
    sequence_type: str = "day-to-night",
    subject_label: str | None = None,
    start_frame: int = 0,
    end_frame: int = 120,
    create_lights: bool = True,
) -> dict:
    """Create an animated multi-light sequence for a cinematic mood or time-of-day.

    Sets up named lights with keyframed Flux values to simulate a complete
    lighting environment that evolves over time. If the named lights already
    exist in the scene they are reused; otherwise new lights are created
    (when create_lights=True).

    Args:
        sequence_type: Lighting scenario — one of:
            - "day-to-night": Bright daylight → warm sunset → dark night (3 lights)
            - "night-to-dawn": Dark night → pre-dawn glow → sunrise (2 lights)
            - "interrogation": Harsh overhead build with reveal spot (2 lights)
            - "romantic": Warm candlelight flicker + soft fill (2 lights)
            - "action-tension": Key + rim + climax flash (3 lights)
        subject_label: Optional scene node label to aim lights at. If provided,
            lights created by this tool will be aimed at the subject.
        start_frame: First frame of the sequence (default 0).
        end_frame: Last frame of the sequence (default 120 = 4 sec at 30fps).
        create_lights: If True (default), create lights that don't exist yet.
            If False, only animate lights that are already in the scene.

    Returns:
        dict with keys: sequenceType, startFrame, endFrame, lightsCreated (list),
        totalKeyframes, keyframes (list), suggestions.

    Notes:
        - Light names are fixed per sequence (e.g. "Sun_Key", "Candle_Key") so
          calling this tool twice will animate the same lights
        - Lights are created at default positions — position them manually or
          with daz_orbit_camera_around / daz_apply_lighting_preset afterward
        - Combine with daz_animate_camera_movement for full cinematic sequences
        - Use daz_render_animation to export the animated sequence
        - "romantic" candle uses random flicker — values will differ each call
    """
    if sequence_type not in (
        "day-to-night", "night-to-dawn", "interrogation", "romantic", "action-tension"
    ):
        raise ToolError(
            f"Invalid sequence_type '{sequence_type}'. "
            "Valid: day-to-night, night-to-dawn, interrogation, romantic, action-tension"
        )
    if start_frame < 0 or end_frame <= start_frame:
        raise ToolError("start_frame must be >= 0 and end_frame must be > start_frame")

    result = await run_tool(lambda: _lighting.light_sequence(
        sequence_type, start_frame, end_frame, create_lights))
    result["suggestions"] = [
        "Position lights in scene before rendering",
        "Use daz_render_animation to render the full sequence",
        "Adjust Flux values with daz_set_keyframe to fine-tune timing",
    ]
    return result


# ---------------------------------------------------------------------------
# Phase 4.11: Visual Composition tools
# ---------------------------------------------------------------------------


@mcp.tool(annotations=EDIT)
async def daz_set_scene_atmosphere(
    environment_mode: int | None = None,
    environment_intensity: float | None = None,
    draw_dome: bool | None = None,
    dome_scale: float | None = None,
    dome_rotation: float | None = None,
    sun_light_intensity: float | None = None,
) -> dict:
    """Configure the DAZ Studio environment node for scene atmosphere and mood.

    Controls the Environment node (always `Scene.getNode(1)`) which governs the
    HDRI dome, Sun-Sky system, and ambient lighting. Call with only the parameters
    you want to change — others are left untouched.

    Args:
        environment_mode: Sets the overall lighting environment:
            - 0 = Dome and Scene (HDRI dome plus scene lights; Studio's default)
            - 1 = Dome Only      (HDRI dome image, scene lights ignored)
            - 2 = Sun-Sky Only   (procedural sun and sky)
            - 3 = Scene Only     (use only scene lights — disables dome/sun entirely)
            Mode 3 is required when using lighting presets or the daz_apply_visual_style
            tool so that scene lights are not washed out by ambient dome light.
        environment_intensity: Brightness of the HDRI dome/sun-sky (0.0–10.0).
            1.0 = default. Lower to 0.1–0.3 to blend HDRI with scene lights.
            Only has effect in modes 0, 1, 2.
        draw_dome: Whether the HDRI dome image is visible as the render background
            (True) or only contributes lighting (False).
        dome_scale: Scale of the dome geometry (default 1.0). Larger values push
            the horizon further away.
        dome_rotation: Horizontal rotation of the HDRI dome in degrees (0–360).
            Rotate to align HDRI sun direction with key lights.
        sun_light_intensity: Brightness of the Sun-Sky sun component (0.0–10.0).
            Only applies when environment_mode is 0 or 2.

    Returns:
        dict with keys: environmentNodeLabel, changesApplied (list of strings),
        changeCount, currentEnvironmentMode, results, environmentModeReference,
        suggestions.

    Notes:
        - The Environment node is always at Scene.getNode(1) in DAZ Studio
        - Property names vary across DAZ Studio versions; the tool tries multiple names
        - Mode 3 is automatically set by daz_apply_lighting_preset and daz_apply_visual_style
        - Changes are immediate but only visible in rendered output (not realtime viewport)
    """
    if environment_mode is not None and environment_mode not in _VALID_ENV_MODES:
        raise ToolError(
            f"Invalid environment_mode {environment_mode}. "
            "Valid: 0 (Dome and Scene), 1 (Dome Only), 2 (Sun-Sky Only), 3 (Scene Only)"
        )
    if environment_intensity is not None and not 0.0 <= environment_intensity <= 10.0:
        raise ToolError("environment_intensity must be between 0.0 and 10.0")
    if dome_scale is not None and not 0.01 <= dome_scale <= 100.0:
        raise ToolError("dome_scale must be between 0.01 and 100.0")
    if dome_rotation is not None and not 0.0 <= dome_rotation <= 360.0:
        raise ToolError("dome_rotation must be between 0.0 and 360.0")
    if sun_light_intensity is not None and not 0.0 <= sun_light_intensity <= 10.0:
        raise ToolError("sun_light_intensity must be between 0.0 and 10.0")

    result = await run_tool(lambda: _lighting.scene_atmosphere(
        environment_mode, environment_intensity, draw_dome, dome_scale, dome_rotation,
        sun_light_intensity))
    result["suggestions"] = [
        "Mode 3 (Scene Only) works best with daz_apply_lighting_preset presets",
        "Mode 1 (Dome Only) requires loading an HDRI map first",
        "Rotate dome to match light direction with key lights",
        "Lower environmentIntensity (0.1-0.5) to blend HDRI with scene lights",
    ]
    return result


@mcp.tool(annotations=EDIT)
async def daz_apply_visual_style(
    style_name: str,
    subject_label: str | None = None,
    intensity: float = 1.0,
) -> dict:
    """Apply a holistic cinematic visual style to the scene's lighting and environment.

    Creates or reconfigures three named lights (Style_Key, Style_Fill, Style_Rim)
    with ratios, angles, and shadow softness tuned for the chosen style. Sets the
    environment to Scene Only mode so dome lighting does not interfere.

    Args:
        style_name: Named cinematic look — one of:
            - "cinematic"    High contrast, strong rim, compressed fill. Film look.
            - "noir"         Extreme contrast, deep shadows, minimal fill. Classic noir.
            - "golden-hour"  Warm raking key, blazing backlit rim. Magic hour.
            - "blue-hour"    Low intensity, even fill, cool tones. Dusk/dawn.
            - "high-key"     Bright, low contrast, minimal shadows. Commercial/fashion.
            - "low-key"      Dark, moody, shadows dominate. Thriller/horror.
            - "documentary"  Natural-feeling, moderate contrast. Interview/realistic.
            - "fantasy"      Ethereal, glowing rim, soft key. Magical/otherworldly.
            - "horror-underlight"  Key from below the face, no fill. Campfire/horror.
            ``_`` works for ``-`` in every name.
        subject_label: Scene node to aim lights at and position lights around.
            If omitted, lights are positioned relative to scene origin.
        intensity: Scale factor for all light flux values (default 1.0).
            Use 0.5 for a subtler look, 2.0 for a punchier/brighter version.

    Returns:
        dict with keys: styleName, description, intensity, subject,
        environmentMode, lights (list of {role, label, flux, angle}),
        lightingRatios ({key, fill, rim, keyToFill, keyToRim}), suggestions,
        hiddenLights.

    Notes:
        - Creates lights named Style_Key, Style_Fill, Style_Rim (reuses if existing)
        - Hides a daz_apply_lighting_preset rig so looks don't pile up
        - Sets environment to mode 3 (Scene Only) automatically
        - keyToFill ratio indicates contrast level: >6 = high contrast, <3 = low contrast
        - Lights use DAZ SpotLight nodes positioned 250 cm from subject
        - After applying, fine-tune individual lights with daz_set_property
        - Combine with daz_set_scene_atmosphere for additional environment control
        - For time-based mood changes use daz_animate_light on the Style_* lights
    """
    style_name = style_name.strip().lower().replace("_", "-")
    if style_name not in _VALID_VISUAL_STYLES:
        raise ToolError(
            f"Invalid style_name '{style_name}'. "
            f"Valid: {', '.join(sorted(_VALID_VISUAL_STYLES))}"
        )
    if not 0.1 <= intensity <= 5.0:
        raise ToolError("intensity must be between 0.1 and 5.0")

    result = await run_tool(lambda: _lighting.visual_style(style_name, subject_label, intensity))
    result["suggestions"] = [
        "Adjust intensity (0.5–2.0) to scale the whole look brighter or darker",
        "Fine-tune individual lights with daz_set_property on Style_Key/Fill/Rim",
        "Combine with daz_set_scene_atmosphere to control the environment dome",
        "Use daz_animate_light on Style_Key for dynamic lighting within the style",
    ]
    return result
