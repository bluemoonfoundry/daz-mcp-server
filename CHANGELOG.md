# Changelog

All notable changes to daz-mcp-server are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.11.0] - 2026-12-06

Requires dazpy 2.20.0 or later, for the new primitives these tools use
(node references, property search, material, keyframe and pose helpers),
2.18.0's dForce fix, 2.19.0's undo stack and material map helpers, and
2.20.0's dialog recovery, crowds, seating and result timings.

186 tools are registered: 11 in the default `compact` profile, 25 in
`desktop`, all of them in `expert`.

### Added

- `queue_wait_ms` and `exec_ms` per tool in `daz_get_performance_stats`
  (total, average and max, plus each call in the `timeline`): how long a
  call's DAZ requests waited for Studio's main thread versus how long their
  scripts ran, so a slow call reads as contention or as a slow script. Taken
  from every script result, job result and scene call. (dhu.25)

- `drape_dforce` on `daz_sit_on`: after seating, simulate the figure's dForce
  clothing with an animated lift (lowered from 25 cm above over frames 0-30,
  other figures' dForce items frozen) so a skirt rests on the cushion instead
  of going through it, then check it as `include_clothing`. Leaves the
  timeline on frame 30, which shows the drape; `drape` in the result lists
  what was simulated. Live: skirt 6.8 cm into a sofa -> 0.22 cm. Needs
  dazpy's `seat.drape_seated`. (dhu.31)
- `cull_offscreen` / `cull_margin` on `daz_render`, `daz_render_with_camera`
  and `daz_batch_render_cameras` (wait=True): hide, for the render only, every
  mesh whose bounding box lies entirely outside the camera's view widened by
  the margin (default 20% of the half-frame), so Iray loads less of a
  prop-heavy scene, and show it again afterwards, also when the render fails
  or is cancelled. A render still running when the wait ends is restored once
  daz_get_request_result / daz_observe_job sees it finish, or at the next
  culled render. Lights, emissive meshes (Iray Emission or legacy Ambient
  Color), instance targets and groups, and anything partly behind the camera
  are kept; frustum only, so an off-frame mesh's shadow, bounce light and
  reflections go with it. Live, park scene (173 meshes): 41 hidden, Iray
  geometry 67 M -> 62 M triangles, peak VRAM about 0.5 GB lower, frame edges
  unchanged. `culled` in the result lists what was hidden. Needs dazpy's
  `DazScene.cull_offscreen` / `restore_culled`. (dhu.16)
- `daz_populate_crowd`, `daz_orient_crowd` and `daz_remove_crowd` (expert,
  cinematic): fill a ground node with a background crowd in one call. Points
  are scattered clear of `keep_out` nodes and split by the camera's focus
  range: flat billboard cards (instanced, turned to the camera around Y) go
  only where depth of field blurs them, optional real figures
  (`sharp_figures`) where it is sharp. Figure `sources` are baked into cards
  with Iray first. The crowd sits under one group node; `daz_remove_crowd`
  takes it out (daz_undo can't). Live: 3 figures baked and 30 cards placed
  in 37 s. Needs the dazpy `crowd`, `impostor` and `crowd_scene` modules.
  (daz-mcp-server-dhu.11)
- `daz_sit_on(character_label, prop_label, footprint, turn, max_gap,
  max_penetration)` (expert, figure): seat a figure that is already in a
  sitting pose on a chair, sofa or bed. The seat comes from the prop's
  geometry (not its bounding box, which is the backrest on most chairs); the
  figure is turned away from the backrest, placed on the surface and the fit
  measured (`passed`, `fit_check` with pelvis gap and penetration in cm).
  Needs the dazpy `seat` module. (daz-mcp-server-dhu.23)
  `seat` (index from the seated figure's left, -1 its rightmost) and `near`
  ([x, z]) pick the seat on a sofa, bench or bed side: the surface splits at
  cushion seams, or every 55 cm, and by default the figure takes the seat
  nearest the middle, so a two-seat sofa seats on a cushion, not its seam.
  The result reports `seat {index, count}`, and penetration is measured down
  to the seat's own thickness (a mattress side, not a fixed 12 cm).
  `include_clothing=True` also checks the visible clothing, shoes and hair
  the figure wears against the seat and the arm rests/backrest, so a thick
  coat, skirt or gown sinking into the cushion fails the fit;
  `fit_check.penetrating_node` / `obstacle_node` name the worst item.
  (daz-mcp-server-dhu.30)
  (daz-mcp-server-dhu.24)

- `daz_get_dialog` and `daz_respond_to_dialog(button, title)` (scripting
  domain, expert profile): read the Qt modal dialog DAZ Studio is blocked on
  and click one of its buttons, so a session stuck on a prompt can continue.
  Needs DazScriptServer and dazpy with `GET /dialog` / `POST /dialog/respond`.
  A tool that hits a dialog (HTTP 423) now names its title, message and
  buttons and the next step, instead of only the title.
  (daz-mcp-server-dhu.1)
- Dialog auto-dismiss rules: `daz_respond_to_dialog(..., remember=True)`
  saves "when a dialog with this exact title opens, click this button", and
  `daz_dialog_rules(action="list"|"add"|"remove", title, button)` manages the
  list (scripting domain, expert profile). Rules fire only after the user
  ticks "Auto-dismiss known dialogs using rules" in the DazScriptServer pane;
  results say whether that's on. Dialogs that can lose work are refused. If a
  remembered rule can't be saved, the click still stands, `rule.reason`
  says why and `rule.enabled` still reports the switch when it can be read.
  Title and button are trimmed before a rule is saved. Needs DazScriptServer and dazpy with `/dialog/rules`.
  (daz-mcp-server-dhu.2)
- `daz_render(canvases=["depth", "normal", ...], depth_png=8|16)`: extra Iray
  passes written as EXR to `<name>_canvases/` next to the image, and the depth
  pass as a normalized grayscale PNG (near = white, background black, with
  `near_cm` / `far_cm`). Render Settings are restored after the render, even
  when it fails. A Beauty canvas is made active for the render: without it
  Studio saves the last canvas touched (e.g. Depth, clipped to 8 bits) as the
  main image. Needs `wait=True` and Iray. (daz-mcp-server-dhu.17) When
  DAZ Studio runs on another machine, `depth_png` downloads the Depth EXR
  through `/artifacts` (a DazScriptServer that lists canvases as artifacts)
  and writes the PNG to a temp folder on the MCP host; `depthPng.fetchedFrom`
  names the EXR on Studio's disk. (daz-mcp-server-dhu.22)
- `daz_encode_frames` (render domain) and `daz_render_animation(video="mp4" |
  "gif", fps=24)`: package a rendered PNG sequence with ffmpeg (H.264 yuv420p,
  or a palette GIF). ffmpeg runs where the frames are readable; when DAZ Studio
  is on another machine, the frames are fetched through the render's artifacts
  (`request_id`) and encoded here. Needs ffmpeg on PATH or `DAZ_MCP_FFMPEG`.
  (daz-mcp-server-dhu.15)
- Lighting presets: moods `noir` and `sepia-flashback`
  (`daz_set_mood_lighting`) and the visual style `horror-underlight`
  (`daz_apply_visual_style`, key from below the face). Both tools accept `_`
  for `-` in names. (daz-mcp-server-dhu.18)
- `head_weight` (0-1) on `daz_look_at_point` / `daz_look_at_character`: the
  share of the turn the head, neck and body take, the eyes doing the rest.
  (daz-mcp-server-dhu.19)
- `daz_get_performance_stats` reports `response_bytes` and `gap_before_ms`
  per tool (the gap is approximate: it includes client overhead and human
  time), and `response_bytes` per timeline entry. (daz-mcp-server-dhu.4)

- `daz_load_file(dismiss_missing_files=True)`: opt-in, Windows-only. Skips
  the files Studio can't find by dismissing its Missing Files prompts, which
  otherwise block the call, and returns `dialogs_dismissed` and
  `missing_files` (read from Studio's log). Works on Studio 4.24, whose Qt 4
  prompts expose no widgets (a posted Enter accepts the summary), and on
  Studio 6, where the per-file prompt gets Skip, never Enter. Material
  presets with missing maps are still refused up front. From the BlackByteDE
  fork (bacb15f), where it was on by default. (daz-mcp-server-949.10)
- `daz_get_rigidity_weights` / `daz_set_rigidity_weights`: read and write the
  rigidity weight map (Node Weight Map Brush "Rigid") per vertex, sparse or
  dense, or per face/material group, creating the map if missing. Harvested
  from the BlackByteDE fork (dcd32ca). (daz-mcp-server-949.8)
- `daz_get_hidden_facets` / `daz_set_hidden_facets`: read, hide or show whole
  face groups or surfaces of a mesh the Geometry Editor way, rebuilding the
  cached mesh so the viewport and exporters see it at once (pairs with
  `daz_export_obj(include_hidden=...)`). Not saved in the `.duf`. Harvested
  from the BlackByteDE fork (bacb15f): Bug-Katalog #35 ("no hide state for
  scripts") was a misdiagnosis. (daz-mcp-server-949.7)
- `daz_set_morph_projection`: report, switch off (removing the morphs
  already projected) or back on the auto-follow morph projection of fitted
  items, for rigid items such as head-weighted hair. `daz_fit_clothing` takes
  `morph_projection=False` to switch it off before fitting, and then removes
  morphs left over from an earlier fit. Harvested from the BlackByteDE fork
  (4a1604e); its check never matched on Studio 4.24 (property wrappers are
  not `===`) and now compares owners by elementID. (daz-mcp-server-949.6)
- `daz_save_pose_preset`: save a figure's pose as a Content Library Pose
  Preset, headless through `DzPoseAssetFilter.doSave()`. By default the
  scene's animated range; `current_frame_only`, `start_frame` / `end_frame`,
  `include_morphs`, `bypass_filter`, `overwrite`, `compress` and `thumbnail`.
  Reports the channels written. Harvested from the BlackByteDE fork
  (46ea3c7), with an overwrite guard added. (daz-mcp-server-949.5)
- `daz_render_asset_thumbnail` writes the Content Library thumbnails for an
  asset `.duf` (`<name>.duf.png` 91 px and `<name>.tip.png` 256 px, transparent
  background) with a Viewport-engine render from a temporary camera, then
  restores visibility, render settings, viewport camera and selection. No asset
  save writes them. Harvested from the BlackByteDE fork (8be53bb); its node
  comparison hid the subject on Studio 4.24 (script wrappers of one node are
  not `===` there), so the script compares elementIDs. (daz-mcp-server-949.2)

- `daz_get_performance_stats` is now in the compact profile and reports where a
  session's time went: a `session` block with `span_s`, `tool_busy_s`,
  `between_calls_s`, `tool_share_pct` and a per-call `timeline` (with the gap
  before each call). `reset=true` returns the stats and clears them, so one
  task can be timed on its own.

- `daz_save_wearable_preset` can re-save a preset repeatedly, as a product
  workflow needs: `overwrite=True` answers Studio's "File Already Exists"
  prompt (an existing file is refused without it, before any dialog opens);
  `include_pose=True` ticks the Pose tab's "Include Pose Settings in Preset"
  with `pose_selection="modified"` (Check Only > Check All Modified Only:
  only what differs from default, e.g. a heel pose) or `"all"`; and
  `include_simulation_data` / `compress` are set on every save. It refuses on
  DAZ Studio 4 and cancels the dialog on any failure. Verified live on DS 6.26
  with a figure in posed high heels: 16 pose entries saved (4,412 with
  `"all"`), three overwrite re-saves in a row, and loading the preset onto
  the reset figure restores the heels and the foot pose.
- `daz_save_modifier_asset` (`content` domain, Windows only): saves named
  morphs of a node as Content-Library Modifier Assets (`.dsf`), so they load
  with the item in every scene. Studio's script API writes nothing for this
  (Bug-Katalog #37), so it drives the Modifier Asset(s) dialog by UI
  Automation and keyboard, checks the morph names first, cancels the dialog
  on any failure and verifies the written files. Harvested from the
  BlackByteDE fork (6728ebb) and fixed for DS 6.26, where the dialog's tree
  reports only the rows on screen (rows are now reached by walking the tree
  with the keyboard) and the Asset Directory field ignores arrow keys (now
  picked from its menu button). DAZ Studio 6 only: refuses on DS4, whose
  Qt 4 dialogs UI Automation cannot drive. Verified live on DS 6.26 with a
  100-morph outfit.
- MCP prompts, in every profile: `daz_portrait`, `daz_conversation_coverage`,
  `daz_product_turnaround` and `daz_author_recipe`. Each gives the steps,
  the tools to use and a scene recipe skeleton built from its arguments
  (validated against the recipe schema in the tests). Restricted profiles now
  re-enable prompts along with resources.
- `daz_sample_figure_frames(frames, figure, bones, surfaces)` (`animation`
  domain): evaluates a figure at up to 200 frames in one native call
  (`/geometry/frames`) and returns per frame the world bounding box, the
  lowest point and any requested bone positions, so an agent can check an
  animation (feet through the floor, a hand reaching a target) without
  rendering.
- `daz_status` adds `capabilities`: a summary of the server's
  `GET /capabilities` (Studio version, enabled features, limits, render
  engines, companion plugins, artifact folders, route counts). `null` with a
  note on plugins that predate the route.
- `daz_undo(steps=1, redo=False)` (desktop profile and up, `scene` domain):
  steps DAZ Studio's undo stack back or forward up to 50 steps and returns
  the captions it stepped over plus what Edit > Undo / Redo would show next;
  `steps=0` only reports the stack.
- **`desktop` tool profile** (`DAZ_MCP_PROFILE=desktop`) for Claude Desktop and
  other clients that cannot write files on the DAZ Studio machine. The compact
  job tools need a `.dsa` file that already exists there, so in Claude Desktop
  (whose scripts live in its own sandbox) `daz_run_script_job` failed with a
  path DAZ Studio could not see. `desktop` keeps every compact tool and adds
  `daz_execute`, two new tools, `daz_submit_script` (queue inline DazScript as
  a job) and `daz_write_script` (DAZ Studio saves a `.dsa` under its temp
  folder and returns the path for `daz_run_script_job`), plus
  `daz_script_help`, `daz_validate_script`, `daz_explain_last_error`,
  `daz_status` and read-only scene tools. `compact` is unchanged. The
  README's Claude Desktop config uses `desktop`.
- Scene recipe v2 in the recipe tools: asset references (`path`, `product`,
  `sku`, `find`, `file`, `type`, `resolved`), actor `node` take-over,
  `presets` and `wearing`. `daz://recipe/schema` now serves the v2 schema
  (`daz://recipe/schema/1` still serves v1). `find` uses the content browser
  when `DAZ_BROWSER_URL` is set and reachable, otherwise Studio's search.

- Optional `idempotency_key` on the job and render submission tools
  (`daz_run_script_job`, `daz_submit_script`, `daz_execute_file_async`,
  `daz_render_async`, `daz_render_with_camera_async`,
  `daz_batch_render_cameras_async`, `daz_render_batch`,
  `daz_render_animation_async`). MCP clients retry tool calls that time out;
  resubmitting with the same key and arguments returns the original request
  instead of queuing a second render or job. A key still being processed or
  reused with different arguments gives a clear error.

- `daz_preview` (compact profile and up): a fast viewport (OpenGL) render
  of the scene, from the active render camera or a named one, returned as an
  image in about two seconds, so the model can see what it built. It renders
  into the server's first allowed artifact folder and downloads through
  `/artifacts`, so it also works when the MCP server runs on another machine.

- MCP tool annotations on every tool (`readOnlyHint`, `destructiveHint`,
  `idempotentHint`, `openWorldHint`), so clients can auto-approve reads and
  warn before destructive calls. Four categories (`_annotations.py`): 55
  read-only, 43 edit, 36 create and 28 destructive tools (deleting, replacing
  the scene, overwriting files, irreversible conversions, arbitrary
  DazScript).

- Tool domains for the restricted profiles: `DAZ_MCP_PROFILE=desktop,render`
  adds just the render tools. Domains: `scene`, `figure`, `camera`, `render`,
  `animation`, `cinematic`, `materials`, `wardrobe`, `content`, `scripting`.
  `compact,render` costs about 10k tokens of tool descriptions; `expert`
  about 65k.
- `scripts/profile_budget.py` prints each profile's tool-list size, and
  `tests/test_profile_budget.py` holds the context budgets CI enforces.

- Rigging tools (Bug-Katalog #30, from fork commit 31475bb):
  `daz_create_child_bone` adds a bone under an existing bone of a figure, and
  `daz_set_skin_weights` writes dense or sparse per-vertex weights for one or
  more bones. Both re-normalize the skin binding, without which Studio ignores
  weights added at runtime.
- Geometry shell tools (Bug-Katalog #31/#35, from fork commits e8767d2 and
  b275241), in the new `tools/shell.py`: `daz_create_geometry_shell` (clicks
  Studio's confirmation dialog through Windows UI Automation by default),
  `daz_list_geometry_shells`, and `daz_get_shell_visibility` /
  `daz_set_shell_visibility` to show or hide a shell's face groups, the only
  per-face-group visibility scripts can reach.

### Changed

- `width`/`height` on the render tools now set the size even when the render
  camera has "Use Local Dimensions" on; Studio used to render at the camera's
  own Pixel Size (694x800 asked, 1042x1231 written). Fixed in the plugin's
  `/render` (daz-script-server, same release as dazpy's `cull_offscreen`), so
  older plugins still show the old behaviour. `cull_offscreen` and the
  pre-render framing check also read such a camera's own aspect. (dhu.35)
- A timeout or "Studio is busy" answer now checks `GET /dialog` at once: if
  a dialog is open (often one the call itself opened, such as Character Load
  Options), the error names it with its buttons and points to
  `daz_respond_to_dialog`, instead of only saying Studio may still be busy.
  `daz_status` reads `GET /health`, so it reports `main_thread_state` and
  `modal` too (falls back to `/status` on plugins without it).

- `daz_undo` runs on dazpy's `undo_last(steps)` / `redo_last(steps)` and
  `undo_status()` instead of its own inline `DzUndoStack` script. Output is
  unchanged. (daz-script-server-8pwm)
- `daz_get_material` reports `map` per property: the texture bound to a color
  or numeric channel (Diffuse Color, Glossy Roughness, ...), or null. Before,
  a textured channel looked flat. `daz_copy_material` copies those maps too,
  as one "Copy Material" undo step that `daz_undo` reverts, and reports
  `maps_copied` and `maps_not_cleared` (destination channels that kept a map
  the source lacks; maps are never cleared). (daz-script-server-dzfe)

- `daz_save_modifier_asset` saves headless by default through
  `DzModifierSupportAssetFilter.doSave()`: no dialog, no unlocked desktop, any
  OS, Studio 4.24 or 6 (the dialog path refused 4.24). It saves into the
  content directory the node's asset is in unless `base_data_path` says
  otherwise; new `compress` and `force_unique_ids`. The preflight now refuses
  a node that isn't from a saved `.dsf` asset before anything opens. The
  dialog path stays as `use_ui_automation=True`. Harvested from the
  BlackByteDE fork (8be53bb), which found the `NodeNames` layout.
  (daz-mcp-server-949.4)
- `daz_save_wearable_preset` saves headless by default through
  `DzWearablesAssetFilter.doSave()`: no dialogs, any OS, Studio 4.24 or 6 (the
  dialog path refused 4.24). New `items=[...]` saves only those items,
  `smart_parent` sets Smart Parent, and `thumbnail` (default on) writes the
  Content Library icons with `daz_render_asset_thumbnail`. `overwrite`,
  `include_pose` / `pose_selection`, `include_simulation_data` and `compress`
  work on both paths; pose goes in as per-bone `NodeNames` entries (found live:
  `PoseTarget` alone saves no pose). The dialog path stays as
  `use_ui_automation=True`. Harvested from the BlackByteDE fork (8be53bb),
  which found the `NodeNames` layout behind errCode 98. (daz-mcp-server-949.3)
- `daz_load_morph_pro` defaults to `load_mode="Auto"`: it probes which of
  `SingleSkinFigure`, `EntireFigure` and `PrimaryNode` Morph Loader Pro accepts
  for the node and loads with that one, returning it as `loadMode`. The old
  `EntireFigure` default failed on Genesis 3/8/9 and on props. Harvested from
  the BlackByteDE fork (bacb15f). (daz-mcp-server-949.1)
- `daz_search_morphs` defaults to `include_zero=True`, so a search finds a morph
  that exists but is set to 0; `daz_list_morphs` keeps `False`. Fork Bug 42.
  (daz-mcp-server-949.1)
- `daz_export_obj` takes `include_hidden`: True clears the exporter's
  `IgnoreInvisible`, which otherwise drops faces hidden in the Geometry Editor
  (live: 483 hidden base faces on Genesis 8 Female cost 1,932 faces at SubD 1).
  Fork Bug 39. (daz-mcp-server-949.1)

- `DAZ_TIMEOUT` now defaults to 45 s, above the plugin's 30 s main-thread queue
  timeout, so a call stuck behind a running script gets the plugin's
  `STUDIO_BUSY` answer instead of a bare timeout. The timeout error now says
  the script may still be running in DAZ Studio (or waiting on a dialog) and
  to wait rather than retry with other tools; the busy error says other tools
  will get the same answer. In a live session a model lost 220 s retrying
  other tools behind one stuck script. (daz-mcp-server-zpb)
- `daz_preview` (and every tool that waits for a render or job through
  `daz_wait_for_request`) checks after 0.1 s, doubling up to the old interval,
  instead of a flat 2-5 s. A 0.3 s viewport preview took 2.3-4.3 s; ten
  previews in one posing session wasted about 32 s. (daz-mcp-server-hd6)
- `daz_execute` gotcha 6 and a `daz_studio` guide section: on Genesis figures
  every bone-rotation `setValue()` costs about 10 ms (corrective morphs), so
  trial-and-error pose solvers freeze Studio for 20 s to minutes; compute the
  angles in JS and set each rotation once.

- The per-tool reference moved out of the README (which drops from about
  3,750 to 715 lines) into `docs/tools.md`, generated from the registered
  tools by `scripts/gen_tool_docs.py`: parameters with types and defaults,
  annotations, profiles and the full description. `tests/test_tool_docs.py`
  fails when it is stale.
- The sync and async render tools are merged: `daz_render`,
  `daz_render_with_camera`, `daz_batch_render_cameras` and
  `daz_render_animation` take `wait` (default `true`, the old behavior;
  `false` returns the request id at once, as the `*_async` tools did) and the
  async tools' options (`width`/`height`, `engine`, `iray_samples`,
  `idempotency_key`, and `camera` on `daz_render`). `daz_execute` takes
  `script_file` to run a file instead of inline `script`. Batch renders name
  files `<base>_<camera>.png` with non-alphanumeric characters replaced by
  `_` in both modes (the async batch used the raw label). The four
  cinematic descriptions over 3k characters (`daz_create_scene`,
  `daz_create_storyboard`, `daz_plan_shot`, `daz_sync_character_beats`)
  are shorter; the expert tool list drops by about 10k characters.
- `daz_run_dforce_simulation` and `daz_recipe_render` no longer block inside
  one long dazpy call. They submit async jobs and wait for them with MCP
  progress notifications, up to `DAZ_MCP_SYNC_WAIT_SECONDS` (default 300 s).
  A simulation still running after that returns an error naming its request
  id (as the render tools do); the result now also carries `request_id`.
  `daz_recipe_render` returns each shot with a `status`; shots still
  rendering come back with `done: false`, `pending` request ids and a hint
  to collect them with `daz_observe_job`, and a failed shot is reported on
  that shot instead of failing the whole call.
- `tools/cinematic.py` (23 tools, 2.7k lines) is split into
  `tools/cinematic_camera.py`, `cinematic_performance.py`, `cinematic_look.py`
  and `node_config.py`. Tool names and the `cinematic` domain are unchanged;
  code importing `daz_mcp_server.tools.cinematic` should import from the new
  modules or from `daz_mcp_server.server`, which re-exports every tool
  (it now includes the workflow and recipe tools too).
- The recipe guide and the recipe tools' v2 help explain how the compact
  profile finds assets: a `find` reference plus `daz_recipe_validate`, whose
  `ambiguous_asset` error lists the candidates to pin.
- `daz://profiles` lists the compact and desktop tools from their registered
  tags instead of a hand-kept count.
- The original implementation plan and async design doc moved to
  `docs/archive/`; the DazScript type definitions moved to
  `docs/reference/daz_script_spec.d.ts`.
- The `Example:` sections of the expert tools' descriptions moved to the
  new `daz://guide/tool_examples` guide, and `daz_load_morph_pro`'s
  description is shorter. The expert tool list drops from about 77k to
  65k tokens.

- `daz_fetch_artifact` downloads through the server's `/artifacts` route
  instead of reading the path from the MCP host's disk, so it works when the
  MCP server runs on another machine, and it honours the server's allowed
  artifact folders. It also accepts an `artifact_id`, fetches render outputs,
  takes `thumbnail=<px>` for a scaled PNG preview, and refuses files over
  20 MB (suggesting a thumbnail). With a plugin that has no `/artifacts`
  route it still reads the file locally.
- `daz_set_emotion`, `daz_set_body_language` and `daz_direct_gaze` are built
  on dazpy primitives and send no DazScript of their own. The registered
  `vangard-set-emotion` script is removed.
- `daz_set_emotion` uses the figure's stock full-face expression controller
  (Genesis 9 `facs_ctrl_Happy`, Genesis 8 `eCTRLHappy_HD`, ...) when it has
  one, otherwise the per-feature dials, and resets the other emotions' face
  controllers first so expressions don't stack. `neutral` clears them. The
  result adds `body_not_found`.
- `daz_direct_gaze` with `direction="character"` aims at the target figure's
  head instead of its root (feet). The result adds `requested`, and
  `applied` now reports the rotation the head kept after its joint limits.
- Node tools use dazpy and accept an elementID or `Parent/Label` path
  anywhere a node label is taken. An ambiguous label is an error that lists
  the candidates' elementIDs. Covered: `daz_get_node`, `daz_find_nodes`,
  `daz_set_property`, `daz_delete_node`, `daz_set_parent`, `daz_set_morph`,
  `daz_list_morphs`, `daz_search_morphs`, `daz_get_node_hierarchy` and the
  material and keyframe tools.
  - `daz_get_node` also returns modifier-stack properties (morph dials). The
    old script meant to, but its dedupe kept only one, because every morph
    channel is named `Value`.
  - Property and morph names match case-insensitively.
  - `daz_set_parent(node, "Scene")` un-parents the node. It used to fail with
    "Node not found: Scene".
- `daz_scene_info`, `daz_load_file(merge=False)` and the checkpoint tools use
  dazpy.
  - Replace-mode load clears the scene and then merges, so Studio's "save
    changes?" prompt can't block the server.
  - `daz_save_scene_state`/`daz_restore_scene_state` use `DazSceneState`.
    They now restore bone rotations and fit-to targets too, check each
    figure after restoring, and report `skipped` and `complete`. `restored`
    lists internal node names.
- The material tools use dazpy. A missing-zone error lists the available
  zones, and `daz_set_material_property` reports the value Studio kept.
- `daz_batch_set_properties`, `daz_inspect_properties`,
  `daz_get_property_metadata`, `daz_validate_scene` and
  `daz_auto_improve_scene` use dazpy. Batch set is still one Studio call.
  `is_animatable` is now right (it was always `false`: the old scripts
  called a non-existent `isAnimatable()`).
- `daz_validate_scene` takes lighting and framing from dazpy's
  `DazScene.check`. Changes:
  - It no longer reports collisions between a figure and its own eyelashes,
    tear or mouth (it now checks top-level figures only).
  - It no longer misreads the environment from `Scene.getNode(1)`.
  - Issue types for lighting/framing are dazpy check codes (`no_light`,
    `subject_out_of_frame`, ...) and the raw findings are in `findings`.
  - `summary.environment_lighting` is replaced by `summary.lit`.
  - `daz_auto_improve_scene` now adds the missing light. It looked for an
    issue type validate never emitted.
- `daz_look_at_point`, `daz_look_at_character`, `daz_reach_toward` and
  `daz_reset_pose` use dazpy (`DazSkeleton.look_at`, `hand_to_target`,
  `set_bone_rotations`).
  - Look-at aims in each bone's own frame. It used to turn heads down when
    the target was up, ignore the figure's facing, and push Genesis 8/9
    eyes (oriented 180° about Z) the wrong way. Genesis 9's upper chest is
    `spine4`, not `spine3`.
  - Results add `rotations` (the angles each bone kept). `rotatedBones`
    lists internal bone names.
  - `daz_reach_toward` reports `converged`, `finalError` and `iterations`
    instead of `targetDistance`.
- The camera and light tools use dazpy: set active camera, orbit, frame,
  camera presets, list/create lights and cameras, lighting presets, mood
  and time of day.
  - `daz_set_active_camera` also accepts Studio's built-in view cameras
    ("Perspective View", ...).
  - `daz_set_mood_lighting` and `daz_apply_time_of_day` now set the light
    color. They wrote to a "Diffuse Color" property that Studio lights
    don't have.
  - `daz_apply_lighting_preset` sets Scene Only on the real environment
    node (on Studio 4 and 6) instead of on whatever node was second in the
    scene. When no environment node exists yet, it says so.
- The sync render tools (`daz_render`, `daz_render_with_camera`,
  `daz_batch_render_cameras`, `daz_render_animation`) submit through
  dazpy's `/render` and `/render/animation` endpoints, wait for the
  request, and return `request_id` and `result`. A camera render switches
  the viewport back to its previous camera afterwards.
  `daz_render_animation_async` moves to `/render/animation` too. Settings
  tools use `DazRenderSettings`.
  - `daz_set_render_quality` applies dazpy's quality presets (for example,
    "good" is 1500 samples, not 2000). It also sets Max Time and the
    Rendering Quality toggle. The old script wrote a "Render Quality"
    property that doesn't exist.
  - `daz_get_render_settings` returns `engineState` (dazpy's verified
    engine readback) and drops `aspectRatio`/`aspectWidth`/`aspectHeight`/
    `renderType`.
- The animation render tools default to the scene's animation range in
  frames. The old script read DzTime ticks as frame numbers, so a default
  range meant thousands of renders.
- Wardrobe tools on dazpy: `daz_list_fitted_items`, `daz_fit_clothing`,
  `daz_unfit_item`, `daz_get_figure_info`, `daz_set_subdivision`,
  `daz_run_dforce_simulation`, `daz_export_fbx` and `daz_export_obj`.
  - `daz_set_subdivision` sets the mesh's View SubD Level. It always failed
    on Genesis 8/9: it searched the figure for a "SubDivision Level"
    property, but the level lives on the mesh shape. The result adds
    `render_level`.
  - `daz_run_dforce_simulation(node_label)` simulates only that node. It
    used to just select the node and simulate the whole scene.
  - Export errors (missing exporter, write failure) are now reported.
    `exported_nodes` is `["(whole scene)"]` when no nodes are named.
- The dForce and Transfer Utility tools use dazpy:
  `daz_add_dforce_dynamic_surface`, `daz_get/set_dforce_influence_weights`,
  `daz_set_dforce_property`, `daz_get/set_dforce_surface_property(ies)`,
  `daz_bake_simulation` and `daz_run_transfer_utility`.
  - `daz_bake_simulation` now works: it freezes the node's dForce modifiers,
    or every one in the scene. It always failed before, because it called
    bake methods `DzSimulationMgr` doesn't have. The result reports
    `method: "freeze"` and `modifiers_frozen`.
- `daz_export_node_config` / `daz_import_node_config` use dazpy. Import
  applies the whole file in one Studio call.
- `daz_time_expression` and `daz_sync_character_beats` key the stock
  full-face controller (or the feature dials) and the body bones on dazpy.
  This fixes three bugs: frames were used as DzTime ticks, body bones were
  never found (they were looked up only among the figure's direct
  children; daz-mcp-server-onf), and expression names missed stock
  Genesis 8/9 controls. Results add `bodyNotFound`.
- `daz_animate_light`, `daz_create_light_sequence`,
  `daz_set_scene_atmosphere` and `daz_apply_visual_style` use dazpy (new
  module `_cinematic_lighting.py`). Fixes:
  - Light keys land on real frames; they used DzTime ticks.
  - `color-cycle` now animates the light's Color. It keyed "Color/Red"
    etc., which don't exist, and silently fell back to flux.
  - Atmosphere and visual style set the real environment node instead of
    `Scene.getNode(1)`. Without an environment node they say so instead
    of failing silently.
  - The environment mode names are corrected: 0 Dome and Scene, 1 Dome
    Only, 2 Sun-Sky Only, 3 Scene Only.
  - Visual-style lights are aimed with `aimAt`.
- `daz_arrange_characters` and `daz_create_character_path` use dazpy (new
  module `_cinematic_staging.py`).
  - Arranging places every character in one batched call.
  - `facing="camera"` now turns characters toward the active viewport
    camera; it used to just set rotation 0.
  - Paths key real frames; they used DzTime ticks.
- `daz_animate_conversation` uses dazpy.
  - The speaker's emotion uses the shared emotion definitions, so stock
    Genesis 8/9 face controllers resolve.
  - The listener's neck and head turn toward the speaker's head through
    `DazSkeleton.look_at`, keyed at the beat's start and end frames. The
    old script keyed DzTime ticks and aimed with world angles.
- `daz_interactive_pose` stages pairs with dazpy interaction recipes:
  face-each-other, hug, handshake, and shoulder-arm (a touch recipe). The
  hand/foot targets are solved per figure generation. The old script
  hard-coded Genesis 8 arm bones (`rShldrBend`, ...), so its arm poses did
  nothing on Genesis 9. The result adds `alignment` (each limb target's
  convergence).
- `daz_choreograph_action` places the pair facing each other at the
  action's spacing through dazpy's batched staging.
- `daz_create_scene` builds its blocking and lights with dazpy, so no
  cinematic tool sends DazScript any more.
  - Template lights are reused by label instead of duplicated each run.
  - A missing character is skipped and reported; it used to stop the
    template.
  - The first `actions` entry is now `Scene type: <type>`.
- `daz_list_categories`, `daz_browse_category`, `daz_save_prop_asset`,
  `daz_load_morph_pro` and `daz_list_strand_hair_nodes` use dazpy.
- `daz_create_strand_hair(auto_confirm=True)` clicks Studio's "Create New
  Strand-Based Hair" dialog through Windows UI Automation, waits, and
  returns the finished result. It needs `pywinauto` on the DAZ Studio
  machine. The default (`auto_confirm=False`) still returns a `request_id`
  for a human to confirm. The dialog driver is ported from the blackbyte
  fork, commit 2ba9a37.
- Five tools stay on registered scripts on purpose, with a code comment
  saying why:
  - `daz_save_wearable_preset` and `daz_create_strand_hair` open Studio
    dialogs.
  - `daz_erc_freeze` needs an ERC editing API dazpy doesn't have.
  - `daz_find_actions` searches DzActionMgr, which dazpy doesn't cover.
  - `daz_load_file` for OBJ uses the silent unit-scale importer.
  `daz_execute`, `daz_execute_file(_async)` and `daz_validate_script` run
  your own script by design.
- `daz_get_animation_info` and the spatial tools (`daz_get_scene_layout`,
  `daz_find_nearby`) no longer send inline DazScript; they use dazpy's
  `time_step()` and typed `all_node_transforms()`.
- 102 registered scripts are removed (107 to 5), and a unit test fails if any
  registered script is no longer called by a tool.

### Deprecated

- `daz_render_async`, `daz_render_with_camera_async`,
  `daz_batch_render_cameras_async` and `daz_render_animation_async`: use the
  tool without `_async` with `wait=False`. `daz_execute_file`: use
  `daz_execute(script_file=...)`. `daz_execute_file_async`: use
  `daz_run_script_job`. They still work, with one-line descriptions, and will
  be removed in 0.12.0.

### Removed

- The macro tools `daz_start_recording`, `daz_stop_recording`,
  `daz_list_macros` and `daz_replay_macro`. They never recorded anything:
  every macro was empty, and replay returned `success: true` without doing
  anything. Also `daz_suggest_next_action`, which only checked for a figure,
  a light and a camera; `daz_validate_scene` checks more.
- **BREAKING:** `daz_submit_job`. It ran the same file job as
  `daz_run_script_job`, which is now the only file-job tool in the compact
  profile. Use `daz_run_script_job(script_file, parameters,
  report_file)`, or `daz_execute_file_async` in the expert profile.

### Fixed

- Cameras and lights follow the way a subject faces instead of assuming
  world +Z: `daz_frame_shot`, `daz_apply_camera_angle`,
  `daz_apply_composition_rule`, `daz_orbit_camera_around` (angle 0 = the
  target's front), `daz_frame_camera_to_node`, `daz_setup_shot_coverage`,
  `daz_plan_shot` (`horizontalAngle` now from the subject's front),
  `daz_create_storyboard`, `daz_create_shot_sequence`, `daz_create_scene`
  and `daz_apply_lighting_preset` read the subject's world yaw. A figure
  turned 180 degrees was framed and lit from behind. (9ca)
- `daz_apply_visual_style` put key and fill behind the subject (angle 0 was
  its back). They now light the front, with the rim behind. A style hides a
  `daz_apply_lighting_preset` rig and a preset hides the Style_* lights, so
  looks no longer pile up (`hiddenLights` in both results).
  `daz_set_mood_lighting("noir")` returns a `hint` pointing at the visual
  style, since it only tints. (xdc)
- `daz_render` without `engine` failed after `daz_preview` with "Async
  request failed: unknown error": the preview left Render Settings on the
  viewport engine, with its own output path and size. `daz_preview` now
  restores them, and a failed request reports DAZ Studio's reason (taken
  from the result when the status has none). (at7)
- `daz_render(canvases=...)` could crash DAZ Studio 6 on a later render. Canvas
  definitions have no Qt parent, so the script engine's garbage collector
  freed the ones a script had touched while Render Settings still listed them;
  the next lookup crashed in `QV4::QObjectWrapper::wrap`. The setup and
  restore scripts now keep every canvas they touch referenced, find canvases
  by walking the list instead of `findCanvasDefinition`, and refuse with a
  "restart DAZ Studio" error when the list already holds a freed entry.
- `daz_apply_material_preset` refused stock presets that load fine: the
  missing-maps preflight did not decode DSON's percent-encoded paths (`%20`)
  and treated `image_library` ids (`"X.jpg"`) as file paths. Fork Bug 23.
  (daz-mcp-server-949.1)
- `daz_run_transfer_utility` reported an error after a successful transfer:
  Studio rebuilds the target as a new `DzFigure` with a new elementID and stays
  busy for a moment, so reading the target back failed. It now looks the nodes
  up again by label once Studio answers, and returns `target_class` and
  `follow_target`. Fork Bug 43. (daz-mcp-server-949.1)

- `daz_create_geometry_shell` and `daz_create_strand_hair` (with
  `auto_confirm`) failed on DAZ Studio 4 and left Studio's modal "Create
  New ..." dialog open, blocking Studio until someone cancelled it: DS4's
  Qt 4 exposes no buttons to UI Automation. They now post Enter to the
  dialog on DS4 (the Accept button is still invoked directly on DS6), wait
  for Studio to finish building the node, and close the dialog (Cancel) on
  any failure instead of leaving it open. Verified live on DS4 4.24.
- `daz_set_skin_weights` wrote weights that did not stick: Studio's
  `checkAndNormalize()` diluted them (a weight of 1.0 read back as 0.03-0.29
  on DS4 4.24, so the mesh barely followed the bone). The script now keeps
  the requested weights at each touched vertex and scales the other bones'
  weights to fill the remainder, applying all bones of a call together.
  Verified live on DS4 4.24 and DS6 6.26: weights read back exactly, totals
  are 1 and the vertices follow a rotated bone.
- Server errors keep the server's `detail`: a bad request now reads
  "A field in the request has an invalid value: bone not found: rHand"
  instead of only the generic first half.
- `daz_run_dforce_simulation` reported every simulation as "dForce
  simulation failed: [object Object]", including successful ones (dazpy 2.17
  reads the `DzError` that `simulate()` returns as an error whenever it is
  set). Fixed in dazpy 2.18.0, which this release requires: success is
  reported as success, a failure carries Studio's message and code, and a
  whole-scene run with no dForce-enabled node says so.
- A tool that fails with an exception that isn't from dazpy (a `KeyError` or
  `ValueError` in the tool body, say) now returns a tool error naming the
  exception type and message, with the traceback on stderr, instead of a
  generic internal error.
- `daz://recipe/schema/{version}` with a non-numeric or unknown version
  returns a resource error naming the supported versions instead of an
  unhandled `ValueError`.
- `daz_browse_category` applies `sort_by`: `name` (case-insensitive, the
  default) or `path`. It used to accept the parameter and ignore it.
- `daz_create_camera_path` applies `easing` (linear, smooth, ease-in,
  ease-out) to the camera's position and rotation keys. It used to validate
  the value and then ignore it.
- One dazpy configuration and lifecycle. The sync client (scene tools) and
  the async client (jobs, renders) now take the same host, port, timeout and
  token handling; the sync client is closed when the server shuts down; and
  sync dazpy calls run one at a time, since its `requests.Session` is not
  thread-safe (concurrent scene tools previously shared it across worker
  threads).
- Camera renders (`daz_render_with_camera`, `daz_batch_render_cameras`,
  `daz_preview`) reject an unknown camera, listing the scene's cameras.
  `/render` silently rendered from the current camera instead.
- `daz_observe_job(action="result")` and `daz_get_request_result` waited up
  to an hour by default, longer than most MCP clients let a tool call run, so
  the client killed the call while the job kept going. They now wait 25 s by
  default and return a job that is still running with `done: false` and a
  `hint` to call again. The synchronous render tools wait up to
  `DAZ_MCP_SYNC_WAIT_SECONDS` (default 300) and then raise an error that names
  the still-running request, instead of a bare timeout. After such a timeout,
  a camera render no longer switches the viewport camera while the render is
  still running.
- Tools that wait for a job (`daz_observe_job`, `daz_get_request_result`, the
  synchronous render tools, `daz_create_strand_hair`) send MCP progress
  notifications: a percentage for animation renders and Studio 6 report-file
  jobs, otherwise the seconds waited, with the job's state, phase and queue
  position in the message.
- Live integration tests are opt-in. They ran whenever DAZ Studio answered
  on port 18811, so a plain `pytest tests/` changed or cleared the open scene.
  They now run only with `DAZ_LIVE_TESTS=1`, connect to `DAZ_HOST:DAZ_PORT`
  instead of a hard-coded `localhost:18811`, and `integration_test.py`
  requires the same opt-in. `test_compat.py` no longer fails when `DAZ_PORT`
  is set.
- `daz_get_performance_stats` always returned `{}`, because nothing counted
  calls. A middleware now records every tool call, and the tool returns
  per-tool `calls`, `errors`, `total_ms`, `avg_ms` and `max_ms`.
- `daz_explain_last_error` returned the same fixed list every time. It now
  returns the session's most recent tool error (`tool`, `error_type`,
  `message`, `arguments`, `at`) and the fixes for that kind of error.
- **`daz_execute`'s `args` did not exist in the script.** The tool documented
  its `args` as an `args` variable, but the plugin passes arguments only through
  `getArguments()[0]`, so any script reading `args` failed with
  `ReferenceError: Can't find variable: args`. `daz_execute` (and the new
  `daz_submit_script`) now define `args` on the script's first line, so error
  line numbers are unchanged. The descriptions also say that a top-level
  `return` is a syntax error (wrap the script in an IIFE or end with an
  expression), and `daz_execute_file` says a file reads `getArguments()[0]`.

- `daz_set_emotion` did almost nothing on stock Genesis 8 and 9: its morph
  names matched no dial on either figure, and its body adjustment never found
  `chestUpper`, which only looked at the figure's direct children
  (daz-mcp-server-3oq).
- `daz_set_body_language` posture bones (`lShldr`, `chestUpper`, ...) are
  matched per figure generation, so postures apply on Genesis 8 and 9
  (daz-mcp-server-7w8).
- `daz_direct_gaze` with `direction="camera"` always failed:
  `Scene.getActiveCamera` doesn't exist. It now uses the active viewport
  camera, including Studio's built-in Perspective View. The neck fallback
  also finds Genesis 9's `neck2` (daz-mcp-server-w88).
- The keyframe tools (`daz_set_keyframe`, `daz_get_keyframes`,
  `daz_remove_keyframe`, `daz_clear_animation`) used the frame number as a
  DzTime tick count, so "frame 30" was keyed at frame 0.19 (Studio runs at
  160 ticks per frame). Frames are now converted, and `daz_get_keyframes`
  reports real frames.

## [0.10.0] - 2026-11-24

Requires dazpy 2.16.0 or later.

### Changed

- `daz_plan_shot`, `daz_create_storyboard`, `daz_create_camera_rig` and
  `daz_create_camera_path` are built on `dazpy.shot_library`, and their
  four DazScript programs are removed. `daz_create_scene` keeps its script
  for lights and blocking but builds its cameras with dazpy. Behaviour
  changes:
  - `daz_plan_shot` returns the planned `shot` (`Shot.to_dict()`); its camera
    stands on the subject's front (it used to be behind it), fits the shot
    type's lens, and two-shot / over-shoulder pair with the nearest figure.
  - `daz_create_storyboard` cameras face the subject's front (`angle` 0 =
    `+Z`), a reused camera is re-aimed, `partnerLabel` picks the second
    figure for two-shot / over-shoulder, snake_case shot keys are accepted,
    and the result adds `sequence` (`Sequence.to_dict()`) and `cameras`.
    A missing `subjectLabel` is an error instead of framing the origin.
  - `daz_create_camera_rig` aims every camera exactly at the centre and reuses
    the rig and its cameras when run again with the same `rig_name`. Its
    `<name>_Rig` group is made with `DazScene.create_group`, so the
    cinematic tools send no inline DazScript of their own.
  - `daz_create_camera_path` with `aim_at_target` aims at the target on every
    waypoint (it used to aim once); it clears the camera's existing position
    keys first and rejects duplicate waypoint frames. `easing` is still not
    applied (Studio's default interpolation).
  - `daz_create_scene` cameras are labelled with shot ids, conversation
    cameras keep the 180-degree rule (`continuity` in the result), and no
    cameras are made without a character. Dining characters now face each
    other (they faced away) and "dining" is recognised as a keyword.
- Shot framing uses dazpy 2.16.0's frame geometry: Studio's Frame Width
  spans the frame height, not the width. Shot sizes used to stand 1/aspect
  too far back (33% too loose at 4:3), and `daz_apply_composition_rule`'s
  thirds and golden-section placements were off by the same factor.

## [0.9.0] - 2026-11-22

Requires dazpy 2.15.0 or later.

### Added

- `daz_cover_conversation`: cut a two-person conversation from dialogue beats
  (`{speaker, start, end, line}`), one over-the-shoulder or single shot per
  beat with an optional opening master, or set up master / two-shot / OTS /
  singles coverage when no beats are given. Built on
  `dazpy.shot_library.conversation` / `dialogue_coverage` / `check_plan`;
  returns the cameras, the cut list and any continuity issues.

### Changed

- The camera and shot tools now build their shots with `dazpy.shot_library`
  instead of carrying their own DazScript: `daz_create_shot_sequence`,
  `daz_setup_shot_coverage`, `daz_animate_camera_movement`,
  `daz_set_focus_point`, `daz_animate_focus_pull`, `daz_frame_shot`,
  `daz_apply_camera_angle` and `daz_apply_composition_rule`. Requires dazpy
  2.15.0 or later. Behaviour changes:
  - Shot/reverse-shot cameras stay on one side of the line between the two
    characters (180-degree rule) and frame the speaker on a third over the
    listener's shoulder; new `side` argument picks the side, and the result
    reports any `continuity` issue.
  - Shots fit their size to the camera's lens; cameras are labelled with
    consistent shot ids (`WS_Alice`, `OTS_Bob_over_Alice`, ...). Coverage
    cameras face the subject's front (they used to stand behind it).
  - `pan-right` / `tilt-up` turn the way their names say (they were
    reversed), moves start from the camera's true world pose, and
    handheld shake is repeatable.
  - `daz_apply_camera_angle("dutch-angle")` rolls about the lens axis and
    keeps the aim; `daz_set_focus_point`'s `dofPreview` uses the hyperfocal
    formula (`nearSharp` / `farSharp`).
  - `daz_setup_shot_coverage(camera_height=...)` is now optional: the aim
    height for every shot; by default each size uses its own.

### Fixed

- `daz_batch_select(add_to_selection=False)` replaces the current selection
  as documented; it used to add to it.
- `daz_get_scene_layout` and `daz_find_nearby_nodes` apply `include_types`
  (it was accepted and ignored). Each entry now has a `type`: `figures`,
  `wearables` (follower figures such as clothing), `bones`, `cameras`,
  `lights` or `props`; an unknown type is an error.
- The bundled guides (`daz://guide/<name>`) match the tools again: corrected
  option lists (body-language postures, gaze directions, interaction and
  formation types, mood lighting, camera angles and moves), dropped
  limitations that no longer apply (`daz_look_at_point` direction,
  `daz_render_with_camera_async`), pointed portrait work at `daz_frame_shot` /
  `daz_set_focus_point`, noted which tools need the `expert` profile, and
  removed a personal project path. A test now checks that every tool and
  example argument a guide names exists.

## [0.8.0] - 2026-11-16

First release on PyPI. Run it with `uvx daz-mcp-server`.

### Changed

- **Renamed** from `vangard-daz-mcp` to `daz-mcp-server`: the PyPI package,
  the `daz-mcp-server` command, the `daz_mcp_server` import package and the
  MCP server name. Update your MCP client config (see "Migrating from
  vangard-daz-mcp" in the README); the old command no longer exists.
- Requires dazpy 2.13.0 or later.

### Added

- Agent guides ship in the package and are served as the `daz://guides` and
  `daz://guide/<name>` resources (`actors`, `cinema`, `daz_studio`,
  `dazscript`, `recipe`, `scene`), and through `daz_script_help("guides")` /
  `daz_script_help("guide:<name>")`. Tool descriptions point at them by URI.
- Plugin compatibility reporting: when the Daz Studio plugin at
  `DAZ_HOST:DAZ_PORT` is older than dazpy needs, `daz_status` and
  `daz_inspect_scene` report `plugin_compatibility` with upgrade advice, tool
  errors from missing plugin routes add the same advice, and the MCP client log
  gets one warning. A plugin upgrade is noticed without restarting the server.
- CI runs the unit tests, pylint and a built-wheel smoke test on every push and
  pull request; pushing a `vX.Y.Z` tag publishes to PyPI and creates the
  GitHub release.

### Removed

- A personal file path from the BVH `daz_load_file` error message.

## [0.7.0]

See "Changes in 0.7.0" in the README.
