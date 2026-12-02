# Tool Examples

Worked examples for the expert-profile tools, moved out of the tool
descriptions to keep the tool list small. Calls are written in Python
style; pass the same arguments to the MCP tool.

## animation

### `daz_set_keyframe`

```
# Animate character moving right (0 to 100cm over 30 frames)
daz_set_keyframe("Genesis 9", "XTranslate", frame=0, value=0)
daz_set_keyframe("Genesis 9", "XTranslate", frame=30, value=100)

# Animate rotation (0 to 90 degrees over 60 frames)
daz_set_keyframe("Genesis 9", "YRotate", frame=0, value=0)
daz_set_keyframe("Genesis 9", "YRotate", frame=60, value=90)

# Animate morph (fade in smile)
daz_set_keyframe("Genesis 9", "PHMSmile", frame=0, value=0)
daz_set_keyframe("Genesis 9", "PHMSmile", frame=15, value=0.8)
```

### `daz_get_keyframes`

```
# Get keyframes for a property
result = daz_get_keyframes("Genesis 9", "XTranslate")
print(f"Found {result['count']} keyframes:")
for kf in result['keyframes']:
    print(f"  Frame {kf['frame']}: {kf['value']}")

# Copy keyframes to another property
keyframes = daz_get_keyframes("Genesis 9", "XTranslate")
for kf in keyframes['keyframes']:
    daz_set_keyframe("Genesis 8", "XTranslate", kf['frame'], kf['value'])

# Check if property is animated
result = daz_get_keyframes("Genesis 9", "YRotate")
if result['count'] > 0:
    print("Property is animated")
```

### `daz_remove_keyframe`

```
# Remove specific keyframe
daz_remove_keyframe("Genesis 9", "XTranslate", frame=15)

# Remove all keyframes one by one
keyframes = daz_get_keyframes("Genesis 9", "XTranslate")
for kf in keyframes['keyframes']:
    daz_remove_keyframe("Genesis 9", "XTranslate", kf['frame'])
```

### `daz_clear_animation`

```
# Clear animation from a property
result = daz_clear_animation("Genesis 9", "XTranslate")
print(f"Removed {result['removed']} keyframes")

# Clear all transform animations
transforms = ["XTranslate", "YTranslate", "ZTranslate",
              "XRotate", "YRotate", "ZRotate"]
for prop in transforms:
    daz_clear_animation("Genesis 9", prop)
```

### `daz_set_frame`

```
# Jump to specific frame
daz_set_frame(30)

# Render each frame of animation
info = daz_get_animation_info()
for frame in range(info['startFrame'], info['endFrame'] + 1):
    daz_set_frame(frame)
    daz_render(output_path=f"frame_{frame:04d}.png")

# Preview keyframes
keyframes = daz_get_keyframes("Genesis 9", "XTranslate")
for kf in keyframes['keyframes']:
    daz_set_frame(kf['frame'])
    # ... preview or inspect ...
```

### `daz_set_frame_range`

```
# Set 120-frame animation (4 seconds at 30fps)
daz_set_frame_range(0, 119)

# Set 300-frame animation (10 seconds at 30fps)
daz_set_frame_range(0, 299)

# Set custom range starting from frame 10
daz_set_frame_range(10, 100)
```

### `daz_get_animation_info`

```
# Get timeline info
info = daz_get_animation_info()
print(f"Current frame: {info['currentFrame']}")
print(f"Range: {info['startFrame']}-{info['endFrame']}")
print(f"Duration: {info['durationSeconds']} seconds")
print(f"FPS: {info['fps']}")

# Render entire animation
info = daz_get_animation_info()
for frame in range(info['startFrame'], info['endFrame'] + 1):
    daz_set_frame(frame)
    daz_render(output_path=f"output/frame_{frame:04d}.png")

# Check if at end of animation
info = daz_get_animation_info()
if info['currentFrame'] >= info['endFrame']:
    print("At end of animation")
```

## camera_light

### `daz_set_active_camera`

```
# Switch to a specific camera
daz_set_active_camera("Camera 1")

# Switch to a custom camera
daz_set_active_camera("Close Up Camera")

# Switch back to default camera
daz_set_active_camera("Perspective View")
```

### `daz_orbit_camera_around`

```
# Position camera at 45° to the right, slightly above, 200cm away
daz_orbit_camera_around("Camera 1", "Genesis 9", distance=200,
                        angle_horizontal=45, angle_vertical=15)

# Side view from the left
daz_orbit_camera_around("Camera 1", "Genesis 9", distance=150,
                        angle_horizontal=-90, angle_vertical=0)

# Bird's eye view
daz_orbit_camera_around("Camera 1", "Genesis 9", distance=300,
                        angle_horizontal=0, angle_vertical=60)

# Dramatic low angle
daz_orbit_camera_around("Camera 1", "Genesis 9", distance=180,
                        angle_horizontal=25, angle_vertical=-20)
```

### `daz_frame_camera_to_node`

```
# Frame a character (auto distance)
daz_frame_camera_to_node("Camera 1", "Genesis 9")

# Frame a prop with specific distance
daz_frame_camera_to_node("Camera 1", "Sword", distance=50)

# Frame entire scene
daz_frame_camera_to_node("Camera 1", "Scene", distance=500)

# Close-up on head
daz_frame_camera_to_node("Camera 1", "head", distance=30)
```

### `daz_save_camera_preset`

```
# Save camera position
preset = daz_save_camera_preset("Camera 1")

# Client can store preset data (e.g., in a file or database)
import json
with open("my_camera_preset.json", "w") as f:
    json.dump(preset, f)

# Later, restore the camera
with open("my_camera_preset.json") as f:
    preset = json.load(f)
daz_load_camera_preset("Camera 1", preset["preset"])
```

### `daz_load_camera_preset`

```
# Load previously saved preset
with open("my_camera_preset.json") as f:
    preset = json.load(f)

result = daz_load_camera_preset("Camera 1", preset["preset"])
print(f"Applied properties: {result['applied']}")

# Apply same preset to multiple cameras
cameras = ["Camera 1", "Camera 2", "Camera 3"]
for cam in cameras:
    daz_load_camera_preset(cam, preset["preset"])
```

### `daz_list_lights`

```
daz_list_lights()
# → {"light_count": 3, "lights": [{"label": "Key Light", ...}]}
```

### `daz_create_light`

```
daz_create_light("spot", "Key Light", x=150, y=250, z=200, flux=10000,
                 aim_at_label="Genesis 9")
daz_create_light("distant", "Sun", x=0, y=500, z=0, flux=5000)
daz_create_light("point", "Candle", x=0, y=80, z=50, flux=2000)
```

### `daz_list_cameras`

```
daz_list_cameras()
# → {"camera_count": 2, "cameras": [{"label": "Camera 1", ...}]}
```

### `daz_create_camera`

```
daz_create_camera("Close-up Cam", x=0, y=160, z=120,
                  aim_at_label="Genesis 9", focal_length=85)
daz_create_camera("Wide Shot", x=-200, y=180, z=350,
                  aim_at_label="Genesis 9")
```

## cinematic

### `daz_create_shot_sequence`

```
daz_create_shot_sequence("shot-reverse-shot", ["Alice", "Bob"], duration=240)
# OTS_Bob_over_Alice (0-119), OTS_Alice_over_Bob (120-239)
```

### `daz_animate_conversation`

```
# Create a 3-beat conversation
result = daz_animate_conversation(
    "Alice",
    "Bob",
    [
        {
            "speaker": "Alice",
            "startFrame": 0,
            "endFrame": 60,
            "emotion": "happy",
            "intensity": 0.8
        },
        {
            "speaker": "Bob",
            "startFrame": 60,
            "endFrame": 120,
            "emotion": "surprised",
            "intensity": 0.9
        },
        {
            "speaker": "Alice",
            "startFrame": 120,
            "endFrame": 180,
            "emotion": "neutral"
        }
    ]
)
# Result shows 3 beats applied with emotion morphs and look-at animations
```

### `daz_create_scene`

```

```

```
# Romantic dinner scene
result = daz_create_scene(
    "romantic dinner for two",
    ["Alice", "Bob"]
)
# Creates:
# - Positions Alice and Bob facing each other
# - Warm romantic lighting (2 spot lights)
# - Wide shot camera
# - Over-shoulder camera (for conversation)
# - Suggestions: add table, plates, candles

# Portrait setup
result = daz_create_scene(
    "professional portrait",
    ["Genesis 9"]
)
# Creates:
# - Three-point portrait lighting
# - Close-up camera (50cm)
# - Medium close-up camera (90cm)
# - Suggestions: adjust expression, add backdrop

# Job interview
result = daz_create_scene(
    "job interview",
    ["Interviewer", "Candidate"]
)
# Creates:
# - Characters positioned facing each other
# - Professional three-point lighting
# - Wide and medium shot cameras
# - Suggestions: add desk, chairs, office props
```

### `daz_animate_camera_movement`

```
daz_animate_camera_movement("Camera 1", "dolly-in", 0, 180, intensity=1.0)
daz_animate_camera_movement("Camera 1", "handheld-shake", 0, 300, intensity=0.3)
```

### `daz_create_camera_path`

```
# Simple 3-waypoint path
daz_create_camera_path(
    "Camera 1",
    [
        {"position": {"x": 0, "y": 160, "z": 500}, "frame": 0},
        {"position": {"x": 200, "y": 180, "z": 300}, "frame": 90},
        {"position": {"x": 0, "y": 200, "z": 100}, "frame": 180}
    ],
    easing="smooth"
)

# Tracking shot following character
daz_create_camera_path(
    "Camera 1",
    [
        {"position": {"x": -100, "y": 160, "z": 300}, "frame": 0},
        {"position": {"x": 100, "y": 160, "z": 300}, "frame": 120}
    ],
    aim_at_target="Genesis 9"
)

# Circular reveal
import math
radius = 300
center_x, center_z = 0, 0
waypoints = []
for i in range(8):
    angle = (i / 8) * 2 * math.pi
    x = center_x + radius * math.sin(angle)
    z = center_z + radius * math.cos(angle)
    waypoints.append({
        "position": {"x": x, "y": 160, "z": z},
        "frame": i * 30
    })
daz_create_camera_path("Camera 1", waypoints, easing="linear")
```

### `daz_create_character_path`

```
# Simple straight path
daz_create_character_path(
    "Genesis 9",
    [
        {"position": {"x": -200, "y": 0, "z": 0}, "frame": 0},
        {"position": {"x": 0, "y": 0, "z": 0}, "frame": 60},
        {"position": {"x": 200, "y": 0, "z": 0}, "frame": 120}
    ],
    walking_style="casual"
)

# Character walks across room
daz_create_character_path(
    "Alice",
    [
        {"position": {"x": -300, "y": 0, "z": 100}, "frame": 0},
        {"position": {"x": 300, "y": 0, "z": 100}, "frame": 180}
    ],
    walking_style="hurried"
)
```

### `daz_arrange_characters`

```
# Line up 5 characters
daz_arrange_characters(
    ["Alice", "Bob", "Charlie", "Diana", "Eve"],
    arrangement="line",
    spacing=100,
    facing="forward"
)

# Semicircle for group portrait
daz_arrange_characters(
    ["Person1", "Person2", "Person3", "Person4"],
    arrangement="semicircle",
    spacing=120,
    facing="forward"
)

# Conversation circle
daz_arrange_characters(
    ["Alice", "Bob", "Charlie"],
    arrangement="conversation-circle",
    spacing=100,
    facing="center",
    center_position={"x": 0, "y": 0, "z": 200}
)

# Triangle formation
daz_arrange_characters(
    ["Leader", "Left", "Right"],
    arrangement="triangle",
    spacing=90
)
```

### `daz_choreograph_action`

```
# Handshake between two business people
result = daz_choreograph_action(
    "handshake",
    ["Alice", "Bob"],
    start_frame=0,
    duration=60
)
# Positions characters facing each other
# Suggestions include using daz_reach_toward for hands

# Emotional hug
result = daz_choreograph_action(
    "hug",
    ["Mother", "Child"],
    start_frame=30,
    duration=120
)
# Positions very close, facing each other
# Suggests using daz_interactive_pose for arms

# Action fight scene
result = daz_choreograph_action(
    "fight",
    ["Hero", "Villain"],
    start_frame=0,
    duration=180
)
# Positions at fighting distance
# Suggests combat poses and angry emotions

# Romantic dance
result = daz_choreograph_action(
    "dance",
    ["Dancer1", "Dancer2"],
    start_frame=0,
    duration=240
)
# Positions for partner dance
# Suggests dance poses and path animation
```

### `daz_setup_shot_coverage`

```
daz_setup_shot_coverage("Alice", coverage_type="interview")
```

### `daz_cover_conversation`

```
daz_cover_conversation("Alice", "Bob", beats=[
    {"speaker": "Alice", "start": 0, "end": 59, "line": "You came back."},
    {"speaker": "Bob", "start": 60, "end": 119, "line": "I had to."},
], establish_frames=24)
# 000_MST_Alice-Bob (0-23), 001_OTS_Alice_over_Bob (24-59),
# 002_OTS_Bob_over_Alice (60-119)

daz_cover_conversation("Alice", "Bob")   # master, two-shot, OTS pair, singles
```

### `daz_create_camera_rig`

```
# 3-camera rig for product visualization
result = daz_create_camera_rig(
    rig_name="ProductRig",
    center_position={"x": 0, "y": 100, "z": 0},
    camera_count=3,
    radius=200,
    focal_lengths=[50, 50, 50]
)
# Creates 3 cameras at 120° intervals, all 200cm from center

# 8-camera bullet-time rig
result = daz_create_camera_rig(
    rig_name="BulletTime",
    center_position={"x": 0, "y": 150, "z": 0},
    camera_count=8,
    radius=300,
    height_variation=20,
    focal_lengths=[85, 85, 85, 85, 85, 85, 85, 85]
)
# Creates 8 cameras at 45° intervals for smooth frozen-time effect

# 4-camera interview rig with varied focal lengths
result = daz_create_camera_rig(
    rig_name="InterviewRig",
    camera_count=4,
    radius=250,
    focal_lengths=[35, 50, 85, 85]
)
# Wide, medium, two closeups at different angles
```

### `daz_animate_light`

```
# Candle flicker over 5 seconds
result = daz_animate_light(
    "Point Light 1", movement_type="flicker",
    start_frame=0, end_frame=149, intensity=800, flicker_amount=0.4
)

# Dramatic fade-in (lights come up over 2 seconds)
result = daz_animate_light(
    "Spot Light 1", movement_type="fade-in",
    start_frame=0, end_frame=59, intensity=5000
)

# Police strobe effect
result = daz_animate_light(
    "Spot Light 2", movement_type="strobe",
    start_frame=0, end_frame=90, intensity=10000, strobe_interval=3
)

# Breathing heartbeat pulse (3 pulses over 4 seconds)
result = daz_animate_light(
    "Rim Light", movement_type="pulse",
    start_frame=0, end_frame=119, intensity=2000, pulse_count=3
)
```

### `daz_create_light_sequence`

```
# Full day-to-night transition over 10 seconds
result = daz_create_light_sequence(
    sequence_type="day-to-night",
    start_frame=0, end_frame=299
)
# Creates/animates: Sun_Key (8000→0 lux), Sky_Fill (2000→100)

# Romantic candlelight scene
result = daz_create_light_sequence(
    sequence_type="romantic",
    subject_label="Genesis 9",
    start_frame=0, end_frame=180
)
# Creates: Candle_Key (flickering 800 lux), Soft_Fill (400 lux constant)

# Action scene climax with flash
result = daz_create_light_sequence(
    sequence_type="action-tension",
    start_frame=0, end_frame=90
)
# Creates: Action_Key, Action_Rim, Flash_Light (10,000+ lux at climax)

# Interrogation with growing tension
result = daz_create_light_sequence(
    sequence_type="interrogation",
    subject_label="Suspect",
    start_frame=0, end_frame=150
)
# Creates: Overhead_Key (2000→5000 lux), Reveal_Spot (0→3000 at 75%)
```

### `daz_plan_shot`

```
# Plan a dramatic close-up
plan = daz_plan_shot(
    shot_type="close-up",
    subject_label="Genesis 9",
    camera_label="Camera 1",
    mood="dramatic"
)
# Returns exact camera position, 85mm focal length, rembrandt lighting config

# Plan a wide establishing shot
plan = daz_plan_shot(
    shot_type="wide-shot",
    subject_label="Alice",
    mood="happy",
    composition_rule="rule-of-thirds"
)

# Plan a tense over-shoulder
plan = daz_plan_shot(
    shot_type="over-shoulder",
    subject_label="Bob",
    mood="tense"
)
```

### `daz_create_storyboard`

```
# 3-shot dialogue scene
result = daz_create_storyboard(
    title="Cafe Scene",
    shots=[
        {
            "label": "Establishing",
            "shotType": "wide-shot",
            "subjectLabel": "Alice",
            "durationFrames": 60,
            "description": "Cafe interior, Alice enters"
        },
        {
            "label": "Alice CU",
            "shotType": "close-up",
            "subjectLabel": "Alice",
            "durationFrames": 90,
            "dialogue": "I can't believe you're here."
        },
        {
            "label": "Bob Reaction",
            "shotType": "medium-close-up",
            "subjectLabel": "Bob",
            "durationFrames": 75,
            "action": "Bob turns, surprised"
        }
    ]
)
# Creates 3 cameras: Cafe Scene_Cam1/2/3
# Timeline: frames 0-224 (7.5 seconds)

# Action sequence with mixed shot sizes
result = daz_create_storyboard(
    title="Fight",
    shots=[
        {"label": "Wide", "shotType": "wide-shot", "durationFrames": 30},
        {"label": "Impact", "shotType": "extreme-close-up",
         "subjectLabel": "Hero", "angle": 45, "durationFrames": 15},
        {"label": "Recovery", "shotType": "medium-shot",
         "subjectLabel": "Hero", "durationFrames": 60}
    ],
    frames_per_shot=30
)
```

### `daz_set_focus_point`

```
daz_set_focus_point("Camera 1", target_label="Genesis 9", f_stop=1.8)
daz_set_focus_point("Camera 1", focal_distance=150, f_stop=4.0)
```

### `daz_animate_focus_pull`

```
daz_animate_focus_pull("Camera 1", from_target="Alice", to_target="Bob",
                       start_frame=0, end_frame=119,
                       hold_from_frames=30, hold_to_frames=30, f_stop=1.8)
```

### `daz_set_scene_atmosphere`

```
# Set to scene-lights-only mode (required before lighting presets)
result = daz_set_scene_atmosphere(environment_mode=3)

# HDRI dome at reduced intensity so scene lights dominate
result = daz_set_scene_atmosphere(
    environment_mode=1,
    environment_intensity=0.2,
    draw_dome=True
)

# Rotate dome to match key light direction
result = daz_set_scene_atmosphere(dome_rotation=135)

# Outdoor scene with visible sky but dimmed ambient
result = daz_set_scene_atmosphere(
    environment_mode=2,
    environment_intensity=0.4,
    sun_light_intensity=0.6,
    draw_dome=True
)
```

### `daz_apply_visual_style`

```
# Classic film look on Genesis 9
result = daz_apply_visual_style("cinematic", subject_label="Genesis 9")

# Darker noir at 80% intensity
result = daz_apply_visual_style("noir", subject_label="Alice", intensity=0.8)

# High-key commercial look, then fine-tune
result = daz_apply_visual_style("high-key", subject_label="Product")
daz_set_property("Style_Fill", "Flux", 6000)  # boost fill further

# Fantasy glow style for group scene
result = daz_apply_visual_style("fantasy", subject_label="Hero", intensity=1.2)
```

### `daz_export_node_config`

```
# Export entire scene setup (all figures, cameras, lights)
result = daz_export_node_config("C:/projects/scene01_hero.json")

# Export only characters (poses + morphs)
result = daz_export_node_config(
    "C:/shots/pose_library/alice_surprised.json",
    node_labels=["Alice", "Bob"],
    include_types=["transforms", "morphs"]
)

# Export camera rig only
result = daz_export_node_config(
    "C:/presets/interview_cameras.json",
    node_labels=["Camera A", "Camera B", "Camera C"],
    include_types=["transforms", "cameras"]
)

# Export lighting setup
result = daz_export_node_config(
    "C:/presets/rembrandt_lights.json",
    include_types=["transforms", "lights"]
)
```

### `daz_import_node_config`

```
# Restore a full scene setup
result = daz_import_node_config("C:/projects/scene01_hero.json")

# Import only Alice's pose from a multi-character file
result = daz_import_node_config(
    "C:/shots/pose_library/crowd_setup.json",
    node_labels=["Alice"]
)

# Apply a camera preset, ignoring if cameras don't exist
result = daz_import_node_config(
    "C:/presets/interview_cameras.json",
    skip_missing=True
)

# Import lighting config from a different scene's export
result = daz_import_node_config("C:/presets/rembrandt_lights.json")
# Check which lights were found
for r in result["results"]:
    print(r["node"], r["status"], r.get("applied", []))
```

### `daz_time_expression`

```
# Alice looks surprised at frame 60, holds 20 frames, fades over 15
result = daz_time_expression(
    "Alice", "surprised", peak_frame=60,
    ease_in_frames=8, hold_frames=20, ease_out_frames=15
)
# Keyframes: neutral@52 → peak@60 → peak@80 → neutral@95

# Instant happy snap at frame 30 (no ease-in), 2-second hold at 30fps
result = daz_time_expression(
    "Bob", "happy", peak_frame=30,
    ease_in_frames=0, hold_frames=60, ease_out_frames=20,
    intensity=0.9
)

# Sad expression with neutral baseline to clear previous state
result = daz_time_expression(
    "Alice", "sad", peak_frame=120,
    ease_in_frames=20, hold_frames=40, ease_out_frames=30,
    baseline_frame=90
)

# Subtle confident look that doesn't fade (holds to end of scene)
result = daz_time_expression(
    "Hero", "confident", peak_frame=45,
    ease_in_frames=15, hold_frames=200, ease_out_frames=0,
    intensity=0.5
)
```

### `daz_sync_character_beats`

```
# Two characters react to shocking news — Alice first, Bob 5 frames later
result = daz_sync_character_beats(
    beat_frame=90,
    characters=[
        {"label": "Alice", "emotion": "surprised"},
        {"label": "Bob",   "emotion": "fearful", "intensity": 0.6},
    ]
)
# Alice peaks at 90, Bob peaks at 95

# Four-character group reaction with custom stagger
result = daz_sync_character_beats(
    beat_frame=60,
    characters=[
        {"label": "Hero",    "emotion": "confident", "intensity": 0.9},
        {"label": "Villain", "emotion": "angry",     "intensity": 0.8},
        {"label": "Ally",    "emotion": "fearful"},
        {"label": "Bystander", "emotion": "surprised", "intensity": 0.4},
    ],
    stagger_frames=3,
    hold_frames=30
)
# Hero@60, Villain@63, Ally@66, Bystander@69

# Simultaneous reaction (no stagger) — all peak at same frame
result = daz_sync_character_beats(
    beat_frame=45,
    characters=[
        {"label": "A", "emotion": "happy"},
        {"label": "B", "emotion": "happy"},
    ],
    stagger_frames=0
)

# Mix of automatic and manual offsets
result = daz_sync_character_beats(
    beat_frame=120,
    characters=[
        {"label": "Lead",    "emotion": "angry"},
        {"label": "Support", "emotion": "sad", "stagger_offset": 15},
    ]
)
# Lead@120, Support@135 (manual offset overrides stagger_frames)
```

## content

### `daz_list_categories`

```
daz_list_categories()                      # top-level: People, Props, Environments...
daz_list_categories("People/Genesis 9")    # sub-folders: Characters, Clothing, Hair...
```

### `daz_browse_category`

```
daz_browse_category("People/Genesis 9/Hair")
daz_browse_category("Props/Furniture")
```

### `daz_save_prop_asset`

```
daz_save_prop_asset(
    "Long Wavy Hair",
    "C:/Users/me/Documents/DAZ 3D/Studio/My Library/Props/MyHair/My Hair.duf",
    vendor_name="MyStudio", product_name="Custom Hair", item_name="Long Wavy Hair",
)
```

### `daz_save_wearable_preset`

```
daz_save_wearable_preset(
    "Genesis 8 Female",
    "C:/Users/me/Documents/DAZ 3D/Studio/My Library/Presets/Wearables/My Hair.duf",
)
# Just the shoes, with the heel pose they need, replacing an earlier save
daz_save_wearable_preset(
    "Genesis 9", "D:/Library/Presets/Wearables/Heels.duf",
    items=["Stiletto Heels"], include_pose=True, overwrite=True,
)
```

## figure

### `daz_look_at_point`

```
# Character looks at point in front of them at eye level
daz_look_at_point("Genesis 9", 0, 160, 200, mode="head")

# Full body turn to look behind
daz_look_at_point("Genesis 9", 0, 140, -150, mode="full")
```

### `daz_look_at_character`

```
# Alice looks at Bob with head turn
daz_look_at_character("Alice", "Bob", mode="head")

# Bob turns his whole body to face Alice
daz_look_at_character("Bob", "Alice", mode="full")
```

### `daz_reach_toward`

```
# Reach right hand toward point in front at chest height
daz_reach_toward("Genesis 9", "right", 50, 130, 80)

# Reach left hand toward object on left side
daz_reach_toward("Genesis 9", "left", -60, 100, 50)
```

### `daz_interactive_pose`

```
# Position characters facing each other at conversation distance
daz_interactive_pose("Alice", "Bob", "face-each-other", distance=120)

# Create tight hug
daz_interactive_pose("Alice", "Bob", "hug", distance=30)

# Bob puts arm around Alice's shoulders
daz_interactive_pose("Bob", "Alice", "shoulder-arm")
```

### `daz_reset_pose`

```
daz_reset_pose("Genesis 9")
daz_reset_pose("Genesis 9", zero_transforms=True)  # also move to origin
```

### `daz_save_pose`

```
daz_save_pose("Genesis 9", "Hero Idle", "C:/poses/hero_idle.json")
daz_save_pose("Victoria 9", "Sitting Pose", "D:/assets/sitting.json")
```

### `daz_load_pose`

```
daz_load_pose("Genesis 9", "C:/poses/hero_idle.json")
daz_load_pose("Genesis 9", "C:/poses/hero_idle.json", bone_group="arms_only")
daz_load_pose("Clone 1", "C:/poses/sitting.json", bone_group="spine")
```

### `daz_erc_freeze`

```
daz_erc_freeze("Genesis 8 Female", "MyShape", freeze_nodes=["Genesis 8 Female"])
```

## hair

### `daz_create_strand_hair`

```
daz_create_strand_hair("Genesis 8 Female")
```

### `daz_list_strand_hair_nodes`

```
daz_list_strand_hair_nodes()
# → {"count": 1, "nodes": [{"label": "Strand-Based Hair",
#     "target": "Genesis 8 Female", "has_geometry": true,
#     "materials": [""]}]}
```

## material

### `daz_list_materials`

```
daz_list_materials("Genesis 9")
# → {"material_count": 18, "materials": [{"label": "Skin", ...}, ...]}

daz_list_materials("My Dress Prop")
```

### `daz_get_material`

```
daz_get_material("Genesis 9", "Skin")
daz_get_material("Genesis 9", "Cornea")
```

### `daz_set_material_property`

```
# Adjust skin roughness
daz_set_material_property("Genesis 9", "Skin", "Glossy Roughness", 0.4)

# Change eye colour
daz_set_material_property("Genesis 9", "Irises", "Diffuse Color", "#3A6EA5")

# Make a surface transparent
daz_set_material_property("My Prop", "Glass", "Cutout Opacity", 0.1)
```

### `daz_apply_material_preset`

```
daz_apply_material_preset("Genesis 9", "C:/Library/Materials/Skin/Hero Skin.duf")
daz_apply_material_preset("Genesis 9", "D:/assets/Mats/Sci-Fi Suit.duf")
```

### `daz_convert_to_iray_uber`

```
daz_convert_to_iray_uber("Genesis 9")
daz_convert_to_iray_uber("MyImportedProp", "C:/Library/Shader Presets/Custom.duf")
```

### `daz_copy_material`

```
daz_copy_material("Genesis 9", "Skin", "Clone 1", "Skin")
daz_copy_material("Hero Suit", "Metal", "Villain Suit", "Metal")
```

## morph

### `daz_list_morphs`

```
# List only active morphs on Genesis 9
result = daz_list_morphs("Genesis 9", include_zero=False)
# result["morphs"] = [
#   {"label": "Height", "name": "Height", "value": 1.05, "path": "Morphs/Body"},
#   {"label": "Head Size", "name": "HeadSize", "value": 0.9, "path": "Morphs/Head"}
# ]

# List all available morphs (including zero values)
result = daz_list_morphs("Genesis 9", include_zero=True)
# result["count"] might be 500+ morphs
```

### `daz_search_morphs`

```
# Find all smile-related morphs
result = daz_search_morphs("Genesis 9", "smile", include_zero=True)
# result["morphs"] might include: "Smile", "Smile Open", "Smile Closed", etc.

# Find active head morphs
result = daz_search_morphs("Genesis 9", "head", include_zero=False)
# Only returns head morphs with non-zero values

# Find all facial expression morphs
result = daz_search_morphs("Genesis 9", "express", include_zero=True)
```

### `daz_set_morph`

```
daz_set_morph("Genesis 9", "Mouth Smile", 0.8)
daz_set_morph("Genesis 9", "smile", 0.8)          # substring match
daz_set_morph("Genesis 9", "Head Size", 1.15)
daz_set_morph("Genesis 9", "Breast Size", 0.0)    # zero out a morph
```

### `daz_load_morph_pro`

```
daz_load_morph_pro("Genesis 9", "C:/morphs/bicep_flex.obj")
daz_load_morph_pro(
    "Genesis 9", "C:/morphs/bicep_flex.obj",
    morph_name="BicepFlex",
    create_control_property=True,
    control_property_name="Bicep Flex",
)
```

## render

### `daz_render_with_camera`

```
# Render from specific camera
daz_render_with_camera("Camera 1", output_path="/path/to/render.png")

# Render from multiple cameras without changing viewport
cameras = ["Front", "Side", "Top", "Perspective"]
for cam in cameras:
    daz_render_with_camera(cam, output_path=f"renders/{cam}.png")

# Test render from camera (to viewport, no file)
daz_render_with_camera("Camera 1")
```

### `daz_get_render_settings`

```
# Check render settings
settings = daz_get_render_settings()
print(f"Render camera: {settings['currentCamera']}")
print(f"Output: {settings['outputPath']}")
print(f"Size: {settings['width']}x{settings['height']}")

# Verify render is configured correctly before batch render
settings = daz_get_render_settings()
if not settings['renderToFile']:
    print("Warning: Render is configured for viewport, not file output")
```

### `daz_batch_render_cameras`

```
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
```

### `daz_render_animation`

```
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
```

### `daz_batch_render_cameras`

```
batch = await daz_batch_render_cameras(
    cameras=["Cam_0", "Cam_45", "Cam_90"],
    output_dir="C:/renders/turntable",
    wait=False,
)
for req_id in batch["request_ids"]:
    result = await daz_get_request_result(req_id, wait=True)
```

### `daz_render_batch`

Example — product photography with expression variants:

```
daz_render_batch(
    base={"figure": "Genesis 9", "width": 1920, "height": 1080},
    variants=[
        {"output_path": "C:/out/neutral.png", "morphs": {"Smile": 0.0}},
        {"output_path": "C:/out/smile.png",   "morphs": {"Smile": 1.0}},
        {"output_path": "C:/out/serious.png", "morphs": {"Brow Down": 0.5}},
    ]
)
```

### `daz_set_render_quality`

```
# Quick test render
daz_set_render_quality("draft")
daz_render("/test.png")

# Final quality async render
daz_set_render_quality("final")
req = await daz_render("/final.png", wait=False)
result = await daz_get_request_result(req["request_id"], wait=True)
```

### `daz_set_render_output`

```
daz_set_render_output(output_path="C:/renders/scene01.png")
daz_set_render_output(width=3840, height=2160)           # 4K
daz_set_render_output("C:/out/final.png", 1920, 1080)   # 1080p with path
```

## scene

### `daz_save_scene`

```
daz_save_scene()                              # overwrite current file
daz_save_scene("C:/projects/scene_v02.duf")  # save as new file
```

### `daz_save_scene_copy`

```
daz_save_scene_copy("C:/backups/hero_v02.duf")
daz_save_scene_copy("D:/archive/shot_001_backup.duf")
```

### `daz_get_node_hierarchy`

```
# Get skeleton hierarchy with depth limit
result = daz_get_node_hierarchy("Genesis 9", max_depth=3)
# Returns nested structure: hip -> abdomen -> chest -> ...

# Get full hierarchy (warning: can be large)
result = daz_get_node_hierarchy("Genesis 9", max_depth=0)
# Returns complete skeleton with all 100+ bones

# Get prop hierarchy
result = daz_get_node_hierarchy("Sword", max_depth=5)
```

### `daz_list_children`

```
# List children of Genesis 9 root
result = daz_list_children("Genesis 9")
# Returns: [{"label": "hip", "name": "hip"}]

# Check if node has children
result = daz_list_children("Camera 1")
# result["count"] == 0 means no children

# List bones under hip
result = daz_list_children("hip")
# Returns: pelvis, lThighBend, rThighBend
```

### `daz_get_parent`

```
# Get parent of a bone
result = daz_get_parent("lHand")
# Returns: {"parent": {"label": "lForearmBend", "name": "lForearmBend"}}

# Check if node is root (has no parent)
result = daz_get_parent("Genesis 9")
# result["parent"] == null

# Traverse hierarchy upward
node = "lIndex3"
while True:
    result = daz_get_parent(node)
    if not result["parent"]:
        break
    print(f"Parent of {node}: {result['parent']['label']}")
    node = result["parent"]["label"]
```

### `daz_get_selected_nodes`

```
daz_get_selected_nodes()
# → {"count": 2, "nodes": [{"label": "Genesis 9", "name": "Genesis9"}, ...]}
```

## spatial

### `daz_get_scene_layout`

```
daz_get_scene_layout()                              # everything
daz_get_scene_layout(["figures", "cameras"])        # characters + cameras only
daz_get_scene_layout(["lights"])                    # just lights
```

### `daz_find_nearby_nodes`

```
daz_find_nearby_nodes("Genesis 9", radius=150)           # everything within 1.5 m
daz_find_nearby_nodes("Chair", radius=80, include_types=["figures"])  # people near chair
```

## transform

### `daz_delete_node`

```
daz_delete_node("Key Light")
daz_delete_node("Fill Light")
daz_delete_node("Camera 2")
```

### `daz_set_parent`

```
# Attach sword to right hand (maintain position)
result = daz_set_parent("Sword", "rHand", maintain_world_transform=True)
# Sword stays in place, now follows hand movements

# Parent camera to figure (follows figure)
result = daz_set_parent("Camera 1", "Genesis 9", maintain_world_transform=True)

# Unparent node (make it root) - parent to Scene root
result = daz_set_parent("Prop", "Scene", maintain_world_transform=True)
```

### `daz_batch_transform`

```
# Move multiple props to the right
daz_batch_transform(
    ["Prop1", "Prop2", "Prop3"],
    {"XTranslate": 100}
)

# Rotate and scale multiple objects
daz_batch_transform(
    ["Chair", "Table", "Lamp"],
    {"YRotate": 45, "Scale": 1.2}
)

# Reset rotation for all cameras
daz_batch_transform(
    ["Camera 1", "Camera 2", "Camera 3"],
    {"XRotate": 0, "YRotate": 0, "ZRotate": 0}
)
```

### `daz_batch_visibility`

```
# Hide all cameras
daz_batch_visibility(["Camera 1", "Camera 2", "Camera 3"], visible=False)

# Show multiple props
daz_batch_visibility(["Sword", "Shield", "Helmet"], visible=True)

# Hide environment elements for character close-up
daz_batch_visibility(["Ground", "Sky Dome", "Background"], visible=False)
```

### `daz_batch_select`

```
# Select multiple characters
daz_batch_select(["Genesis 9", "Genesis 8 Female"])

# Add props to current selection
daz_batch_select(["Sword", "Shield"], add_to_selection=True)

# Select all lights in scene
daz_batch_select(["Spot Light 1", "Distant Light 1", "Point Light 1"])
```

## utility

### `daz_find_actions`

```
daz_find_actions("ERC Freeze")
daz_find_actions("DzStrandHairCreateNodeAction")
```

### `daz_batch_set_properties`

```
# Set multiple properties on different nodes
daz_batch_set_properties([
    {"nodeLabel": "Genesis 9", "propertyName": "XTranslate", "value": 100},
    {"nodeLabel": "Genesis 9", "propertyName": "YRotate", "value": 45},
    {"nodeLabel": "Camera 1", "propertyName": "ZTranslate", "value": 300}
])

# Apply multiple morphs to a character
daz_batch_set_properties([
    {"nodeLabel": "Genesis 9", "propertyName": "PHMSmile", "value": 0.5},
    {"nodeLabel": "Genesis 9", "propertyName": "PHMEyesWide", "value": 0.3},
    {"nodeLabel": "Genesis 9", "propertyName": "PHMBrowsUp", "value": 0.4}
])
```

## wardrobe

### `daz_list_fitted_items`

```
daz_list_fitted_items("Genesis 9")
daz_list_fitted_items("Victoria 9")
```

### `daz_fit_clothing`

```
daz_fit_clothing("Sci-Fi Bodysuit", "Genesis 9")
daz_fit_clothing("Leather Jacket", "Genesis 8 Female")
```

### `daz_unfit_item`

```
daz_unfit_item("Sci-Fi Bodysuit")
daz_unfit_item("Hat Prop")
```

### `daz_run_transfer_utility`

```
daz_run_transfer_utility("Genesis 8 Female", "Custom Hair Prop")
daz_run_transfer_utility(
    "Genesis 9", "Bracelet", fit_to_figure=True, parent_to_figure=False
)
daz_run_transfer_utility(
    "Genesis 8 Female", "Cape", transfer_binding=True, transfer_morphs=False
)
```

### `daz_add_dforce_dynamic_surface`

```
daz_add_dforce_dynamic_surface("Tablecloth")
daz_add_dforce_dynamic_surface("Custom Cape")
```

### `daz_set_dforce_influence_weights`

```
daz_set_dforce_influence_weights("Hair Strand", {0: 0.0, 1: 0.0})
daz_set_dforce_influence_weights("Cape", default_weight=0.0)
```

### `daz_get_dforce_influence_weights`

```
daz_get_dforce_influence_weights("Hair Strand")
```

### `daz_run_dforce_simulation`

```
daz_run_dforce_simulation("Outfit")
daz_run_dforce_simulation()
```

### `daz_bake_simulation`

```
daz_bake_simulation("Outfit")
daz_bake_simulation()
```

### `daz_set_dforce_property`

```
daz_set_dforce_property("Outfit", "Freeze Simulation", 1.0)
daz_set_dforce_property("Hair", "Simulation Object Type", 0)
```

### `daz_get_dforce_surface_properties`

```
daz_get_dforce_surface_properties("Outfit", "Fabric")
daz_get_dforce_surface_properties("Genesis 8 Female")
```

### `daz_set_dforce_surface_property`

```
daz_set_dforce_surface_property("Outfit", "Collision Offset", 0.5)
daz_set_dforce_surface_property("Outfit", "Self Collide", 1, material_name="Fabric")
daz_set_dforce_surface_property("Hair", "Dynamics Strength", 0.8)
```

### `daz_get_figure_info`

```
daz_get_figure_info("Genesis 9")
daz_get_figure_info("Victoria 9")
daz_get_figure_info("Michael 8")
```

### `daz_set_subdivision`

```
daz_set_subdivision("Genesis 9", 2)
daz_set_subdivision("Car Prop", 0)
daz_set_subdivision("Hair", 1)
```

### `daz_export_fbx`

```
daz_export_fbx("C:/exports/hero.fbx")
daz_export_fbx("C:/exports/hero.fbx", node_labels=["Genesis 9", "Sci-Fi Suit"])
daz_export_fbx("C:/exports/hero.fbx", scale_factor=0.01, include_morphs=False)
```

### `daz_export_obj`

```
daz_export_obj("C:/exports/hero_base.obj")
daz_export_obj("C:/exports/suit.obj", node_labels=["Sci-Fi Suit"])
daz_export_obj("C:/exports/hero_base.obj", scale_factor=0.01)
```
