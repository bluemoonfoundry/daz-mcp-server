# Scene recipes

A scene recipe is a JSON document describing a scene declaratively: assets,
actors, props, lighting, cameras, shots and render settings. Apply is
idempotent (re-applying an unchanged recipe changes nothing, even after you
moved actors in the recipe) and only touches nodes the recipe created, so you
can iterate: edit the recipe, apply again. The schema is the
`daz://recipe/schema` resource. Assets must load a single root node (a figure,
a prop); multi-root assets such as some scene subsets are rejected.

## The loop

1. `daz_recipe_validate(recipe)` — fix every `errors` entry (`path`, `code`,
   `message`, `suggestion`) until `ok` is true. Also checks that referenced files exist.
2. `daz_recipe_plan(recipe)` — optional dry run: steps, conflicts, warnings.
3. `daz_recipe_apply(recipe)` — writes the scene. Returns `applied`.
4. `daz_recipe_render(recipe, shots=[...])` — renders the shots.
5. `daz_recipe_observe(recipe)` — any time: `in_sync`, `drift`, `pending`, `conflicts`.

Invalid recipes are returned as data (`{"ok": false, "errors": [...]}`), not as
tool errors: read them, fix the recipe, retry. A bad `on_conflict`, resolution
or shot id comes back as `{"ok": false, "error": "..."}`. Render refuses with
`{"ok": false, "reason": ..., "observe": {...}}` when the scene does not match
the recipe; apply first, or pass `force=true`.

## Finding assets

You don't need to know a file's path to use it. In a v2 recipe
(`"recipe_version": 2`) give an asset reference with `find` (free text) and
validate:

```json
"assets": { "hair": { "find": "Toulouse Hair", "type": "hair" } }
```

- One match (or one product whose name matches exactly): validate passes and
  apply uses that file.
- Several matches: an `ambiguous_asset` error whose `allowed` lists up to 10
  candidates as `product (sku): path`. Pick one and put its `path` (or `sku`)
  in the reference, or make `find` more specific.
- No match: `asset_not_found`. Try other words: product names work better than
  descriptions.
- Matches made for another figure are dropped; if nothing else is left the
  error is `incompatible_asset`, listing what was found and which figure it
  fits.

So the compact profile discovers assets through validate: write the
reference, read the candidates, pin the one you want. `find` searches the
content browser when `DAZ_BROWSER_URL` is set and reachable, otherwise DAZ
Studio's own content search. To browse the library without a query (list
categories, search by figure or type), add the content tools:
`DAZ_MCP_PROFILE=compact,content`.

## Conflicts (hand edits)

The user may move things in Studio between applies. For each channel the tool
compares recipe, last-applied base, and live scene:

- Only the live scene changed: a hand tweak, kept (warning `hand_tweak_kept`).
- Only the recipe changed: applied.
- Both changed: a **conflict**. Each has `path` (`<entity>.<channel>`, e.g.
  `cameras.close_up.transform`, `actors.model.pose`,
  `lighting.rigs.main.key.transform`), `kind`, and `desired` / `base` / `live`.
  Kinds include `removed_from_recipe`, `deleted_in_scene`, `has_foreign_children`,
  `duplicate_record`.

Channels: actors `transform`/`pose`; props `transform`; cameras
`transform`/`optics`; lights and rig lights `transform`/`output`; environment
`environment`.

`on_conflict` policy:

| Value | Meaning |
|---|---|
| `ask` (default) | Any conflict writes nothing; conflicts are returned |
| `recipe_wins` | Overwrite hand edits |
| `scene_wins` | Keep hand edits (adopted as the new base) |

Follow the user's remembered preference: "always override" -> `recipe_wins`,
"always defer" -> `scene_wins`. Otherwise use `ask`, show the user each
conflict (what the recipe wants vs what is in the scene), and re-call apply with
`resolutions`, mapping each conflict path to `"recipe"` or `"scene"`:

```json
{"resolutions": {"lighting.rigs.main.key.transform": "recipe",
                 "actors.model.pose": "scene"}}
```

A `resolutions` key matching no conflict gives an `unknown_resolution` warning.
Resolving `deleted_in_scene` with `scene` records a tombstone; later applies
warn `hand_deleted_kept` until you resolve that path with `recipe`, and observe
still counts the scene as in sync.

Keeping a removed or replaced entity's node (`scene` on `removed_from_recipe` or
`has_foreign_children`) **releases** it: the node stays in the scene but the
recipe no longer owns it, so later applies ignore it (warning
`removed_entity_kept` once). For a replaced asset the new asset is still
created next to it.

`duplicate_record` means two nodes carry the same recipe entity (usually the
user duplicated a recipe node in Studio). No policy or resolution can resolve
it: apply never touches either node. Tell the user to delete the extra node
(the conflict lists both node names).

## Worked example

```json
{
  "recipe_version": 1,
  "id": "g9-portrait",
  "assets": { "g9": { "path": "/People/Genesis 9/Genesis 9.duf" } },
  "actors": {
    "model": {
      "asset": "g9",
      "position": [0, 0, 0],
      "pose": "/People/Genesis 9/Poses/Daz Originals/Base Poses/Base/G9 Base Pose 12 Standing G9B.duf"
    }
  },
  "lighting": {
    "rigs": { "main": { "type": "three_point", "target": "model", "light_type": "spot" } }
  },
  "cameras": {
    "full_body": { "frame": "model", "shot_type": "full_body", "focal_length": 50 },
    "close_up":  { "frame": "model", "shot_type": "close_up", "azimuth_deg": 20, "focal_length": 85 }
  },
  "shots": [
    { "id": "full_body", "camera": "full_body", "output": "C:/temp/recipe_example/full_body.png" },
    { "id": "close_up",  "camera": "close_up",  "output": "C:/temp/recipe_example/close_up.png" }
  ],
  "render": { "engine": "iray", "resolution": [640, 480], "iray_samples": 50 }
}
```

Validate, apply, render. Later the user nudges the key light by hand and you
change the recipe's close-up `azimuth_deg` to 35: observe reports the drift;
apply keeps the hand-moved light (hand tweak) and applies the camera change.
If you changed that light in the recipe too, apply under `ask` returns a
conflict at `lighting.rigs.main.key.transform`: ask the user, then send
`resolutions`.
