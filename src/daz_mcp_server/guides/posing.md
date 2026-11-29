# Posing the upper body (`daz_pose_upper_body`)

`daz_pose_upper_body` places a **Genesis 9** figure's hands, elbows and head,
bending the shoulders, arms, wrists, spine and neck as needed and setting the
finger dials. Hips, legs and the figure itself never move, so a seated figure
stays on its chair. Each call is one undo step (`Pose: <goal>`).

It solves in Python on an exact model of the figure's joints and writes the
result once. Do not script rotations to search for a pose: every Genesis 9
bone-rotation change costs about 10 ms in DAZ Studio, so trial-and-error
solvers take 20 s or more and can freeze Studio. This tool reads once, writes
once (well under a second).

## Goals

| `goal` | Extra arguments | What it does |
|---|---|---|
| `fold_arms` | none | Each hand on the opposite upper arm, forearms crossed in front of the chest, fingers gripping |
| `cover_face` | none | Both palms over the face, fingers flat |
| `hand_behind_neck` | `side` | One palm behind the neck, elbow out and up, fingers relaxed |
| `chin_in_hands` | `surface` | Elbows on the table top, hands cupped under the chin; the spine and neck lean in |
| `hand_on_surface` | `side`, `surface` | One palm flat on the top of `surface`, near that shoulder |

`surface` is the label of the table or other object to rest on (the top of its
bounding box).

```json
{"figure": "Bob", "goal": "fold_arms"}
{"figure": "Bob", "goal": "hand_behind_neck", "side": "right"}
{"figure": "Bob", "goal": "chin_in_hands", "surface": "Table"}
{"figure": "Bob", "goal": "hand_on_surface", "side": "left", "surface": "Table"}
```

## Free-form `targets`

Pass `targets` instead of `goal` for anything else. Each entry:

- `effector`: `left_hand`, `right_hand` (the palm), `left_elbow`,
  `right_elbow`, or `head`.
- `at`: where it goes, one of
  - `[x, y, z]`: world point in cm (Y is up; Genesis 9 faces +Z);
  - `{"node": "Cup", "bone": "...", "offset": [x, y, z]}`: a node's (or one of
    its bones') position plus an optional offset;
  - `{"surface": "Table"}`: the top of that object, near the shoulder on that
    side.
- `palm` (hands): `down`, `up`, `forward`, `back`, `in`, `out`, `[x, y, z]`, or
  `toward_target` (the palm faces away from the body toward `at`). Directions
  are in the figure's frame (an array is `[left, up, forward]` for the
  figure, so it turns with the figure); `in` and `out` are relative to that
  hand's side.
- `elbow` (hands): a hint where the elbow points: `out`, `down`, `up` or
  `[x, y, z]`.
- `fingers` (hands): `grip`, `flat`, `relaxed` or `cupped`.

```json
{"figure": "Bob", "targets": [
  {"effector": "right_hand", "at": {"node": "Mug", "offset": [0, 5, 0]},
   "palm": "in", "fingers": "grip"},
  {"effector": "left_hand", "at": {"surface": "Table"}, "palm": "down", "fingers": "flat"}
]}
```

Only the arms that have a target move. `allow_spine: false` keeps the spine,
neck and head still.

## Reading the result

- `reached`: every target is within tolerance (1.5 cm, palm facing 15°),
  measured on the figure after the write (`readback`), not just predicted.
  Entries marked `hint` (elbow direction, keeping the face where it points)
  steer the pose but never count toward `reached`.
- `unreachable` names the targets that weren't; their `error_cm` /
  `error_deg` is the remaining gap. The best attempt within the joint limits
  is still applied, so move the figure or the object closer and call again.
- `changed_bones`, `warnings` (e.g. a figure missing hand dials) and
  `timings_ms` (`read`, `solve`, `write`, `total`).

Then check with `daz_preview`. The result is meant to be close enough to
refine by hand, not exact.

Other figures (Genesis 8, 3, non-Genesis rigs) get an error and nothing is
changed.
