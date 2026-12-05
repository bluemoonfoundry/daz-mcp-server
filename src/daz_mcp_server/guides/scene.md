# Skill: Scene Architect
Tools for scene layout, hierarchy, and library management. The tools named
here are in the `expert` profile (`DAZ_MCP_PROFILE=expert`); in the compact
profile start with `daz_inspect_scene`.

## Scene & Hierarchy
- `daz_scene_info`: Snapshot of the scene.
- `daz_get_node_hierarchy`: Skeleton/tree mapping.
- `daz_set_parent`: Attaching props or organizing the tree.
- `daz_get_scene_layout`: Spatial map of every node with a `type` (`figures`, `wearables`, `bones`, `cameras`, `lights`, `props`). Bones dominate an unfiltered layout; pass `include_types` (e.g. `["figures", "cameras", "lights", "props"]`).

## Batch Operations (Performance)
Use these for 5-10x speedup when changing 3+ items:
- `daz_batch_set_properties`, `daz_batch_transform`, `daz_batch_visibility`, `daz_batch_select` (replaces the selection unless `add_to_selection=True`).

## Spatial Analysis
- `daz_get_world_position`, `daz_get_bounding_box`.
- `daz_check_overlap`: Collision/penetration detection.
- `daz_find_nearby_nodes`: Nodes within a radius, nearest first, filterable by the same `include_types`.

## Content Library
- `daz_list_categories`, `daz_browse_category`: Navigating `.duf` files.
- `daz_search_content`: Keyword search across the library.
- `daz_load_file`, `daz_load_product`: Load by path or product name.
  `daz_load_file(dismiss_missing_files=True)` skips textures/assets Studio can't find instead
  of blocking on its Missing Files prompt (Windows, Studio on this machine) and lists them.
  Material presets with missing maps are refused by `daz_apply_material_preset` instead.
- `daz_check_compatibility`: Verify an asset works with a given figure.
- `daz_save_prop_asset`: Save a node as a reusable Prop/Figure Support Asset (`.duf` +
  geometry) into a configured content directory — headless equivalent of
  File > Save As > Support Asset > Prop Asset. `output_path` must resolve inside a
  configured content directory (see daz://guide/dazscript's "Content-Library asset export"
  section for the BaseDataPath/errCode 98 gotcha).
- `daz_render_asset_thumbnail`: Render the Content Library thumbnails (`.duf.png`, `.tip.png`)
  for a saved asset; no asset save writes them. Fast Viewport render; the scene is restored.
- `daz_save_wearable_preset`: Save items fitted to a figure as a Wearable(s) Preset, headless
  (any OS, Studio 4.24 or 6) — File > Save As > Wearable(s) Preset. `items=[...]` picks the
  items (default: all fitted); `overwrite=True` for re-saves; `include_pose=True` (with the
  default `pose_selection="modified"`) keeps only the pose values that differ from default, such
  as a heel pose that belongs with shoes. Writes the thumbnails too. `use_ui_automation=True`
  drives Studio 6's dialogs instead.
- `daz_save_modifier_asset`: Save named morphs of a node (e.g. one made with
  `daz_load_morph_pro` on clothing) as Modifier Assets (`Morphs/<vendor>/<product>/*.dsf`)
  so they load with the item everywhere. Headless (any OS, Studio 4.24 or 6); the node must be
  backed by a saved asset (`daz_save_prop_asset`). `use_ui_automation=True` drives Studio 6's
  dialog instead.
- `daz_save_pose_preset`: Save a figure's pose as a Pose Preset (`.duf`), headless — File >
  Save As > Pose Preset. Default: the scene's animated range; `current_frame_only=True` for a
  static pose; `start_frame`/`end_frame`, `overwrite`, `thumbnail`. Load it with
  `daz_load_file` on a selected figure. (`daz_save_pose` writes JSON for `daz_load_pose`.)

## Hiding Geometry
- `daz_set_hidden_facets` / `daz_get_hidden_facets`: Hide or show whole face groups or surfaces
  of a mesh, like the Geometry Editor (e.g. thighs under boots). Not saved in the `.duf`.
  `daz_export_obj` drops hidden polygons unless `include_hidden=True`.
- For a hide that is saved with the scene: a Geometry Shell (`daz_create_geometry_shell`,
  then `daz_set_shell_visibility`).

## Materials
- `daz_list_materials`, `daz_get_material`: Inspect surfaces on a node.
- `daz_set_material_property`: Set a surface property (color, reflectivity, etc.).
- `daz_apply_material_preset`, `daz_copy_material`: Apply presets or clone surfaces.
- `daz_convert_to_iray_uber`: Fix content that lands as legacy `DzDefaultMaterial` instead of
  `DzUberIrayMaterial` (common after merging raw/hand-authored `.duf` content) — see
  daz://guide/dazscript's "Materials — DzDefaultMaterial vs DzUberIrayMaterial" for why this happens
  and why the fix goes through shader-preset application rather than editing channel data.

## Scene Utilities
- `daz_save_scene`, `daz_save_scene_copy`: Save current or copy scene.
- `daz_get_selected_nodes`: Query current DAZ Studio selection.
- `daz_delete_node`: Remove a node from the scene.
- `daz_undo(steps, redo)`: Step DAZ Studio's undo stack back (or forward) and report the captions it stepped over; `steps=0` only reads the stack. One tool call may leave several undo steps or none, so check `undone` and `next_undo`. For rollback over many changes, use `daz_save_scene_state` / `daz_restore_scene_state`.
- `daz_get_dialog` / `daz_respond_to_dialog(button, title)`: When tools fail with "waiting on a dialog", Studio is blocked on a modal prompt and answers nothing else. Read its title and buttons, then click one by exact label, passing `title` so a different dialog is never answered. Answer only when the right choice is clear; ask the user before buttons that can lose work ("Don't Save", "Replace"). Native file pickers can't be answered.
- `daz_respond_to_dialog(..., remember=True)` / `daz_dialog_rules(action, title, button)`: Save "when a dialog titled X opens, click Y" for a prompt that keeps interrupting and always has the same safe answer. Matching is exact. Rules do nothing until the user ticks "Auto-dismiss known dialogs using rules" in the DazScriptServer pane; if `enabled` is false, tell them. Dialogs about overwriting, missing files or saving are refused. DS4 and DS6 keep separate lists.

## Strand-Based Hair
- `daz_create_strand_hair(target_node_label)`: Creates a native Strand-Based Hair node
  fit to a figure via `DzStrandHairCreateNodeAction` — the only DazScript path that
  produces hair with real geometry. **Blocks on a DAZ Studio confirmation dialog a human
  must click**, so this tool only exists as an async wrapper — it submits via the async
  endpoint and returns a `request_id` immediately; poll with `daz_get_request_status` /
  `daz_get_request_result`. See daz://guide/dazscript's "Do NOT use UI Actions/Menus" note —
  this is the one confirmed exception, and it's only safe because it's async-only.
- `daz_list_strand_hair_nodes`: Enumerate `DzStrandHairNode`s with target figure,
  `has_geometry`, and material zone labels. Hair color/shader/thickness go through the
  existing `daz_get_material` / `daz_set_material_property` tools against those zones —
  no dedicated hair-material tool exists or is needed. Guide density/scraggle styling is
  not scriptable at all (DAZ Studio Surfaces pane only).
