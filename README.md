# daz-mcp-server

**Version 0.11.0** | MCP Server for DAZ Studio

A [Model Context Protocol (MCP)](https://modelcontextprotocol.io) server that exposes DAZ Studio operations to Claude and other MCP clients. Built on [FastMCP](https://github.com/jlowin/fastmcp) and wraps the [DazScriptServer](https://github.com/bluemoonfoundry/daz-script-server) HTTP plugin.

---

## What Is This?

This MCP server allows Claude (via Claude Desktop or other MCP clients) to control DAZ Studio directly (at least these are the aspirational goals, not all of them are working just yet!):
- Query scene information (figures, cameras, lights, spatial positions)
- Read and modify node properties (transforms, morphs)
- Discover and apply morphs, including searching by name pattern
- Traverse and manipulate scene hierarchies (parent/child, skeleton)
- Apply emotional expressions to characters
- Coordinate multi-character interactions (look-at, reach-toward, hug, handshake)
- Execute batch operations (set multiple properties in one call, 5-10x faster)
- Control cameras and viewport (orbit, frame, presets)
- Create keyframe animations and export as image sequences
- Trigger synchronous or asynchronous renders with cancellation support
- Apply professional lighting presets and cinematography composition rules
- Browse and query the DAZ content library
- Save and restore named scene checkpoints
- **Generate complete scenes from natural language descriptions**
- **Create multi-camera shot sequences (orbit, push-in, shot-reverse-shot)**
- **Choreograph animated conversations with dialogue beats**
- Execute arbitrary DazScript code
- Access comprehensive DazScript documentation and examples

The server acts as a bridge: **MCP Client** ↔ **daz-mcp-server** ↔ **DazScriptServer plugin** ↔ **DAZ Studio 4.5+ or 6.25+**

---

## Prerequisites

Before using this server, you need:

1. **DAZ Studio** installed and running — compatible with:
   - **DAZ Studio 4.5+** (legacy/classic versions)
   - **DAZ Studio 6.25+** (current versions)
2. **DazScriptServer plugin** — must match your DAZ Studio version:
   - Download from: https://github.com/bluemoonfoundry/daz-script-server
   - Install the **DS4 build** for DAZ Studio 4.x, or the **DS6 build** for DAZ Studio 6.x
   - Plugin must be running on port 18811 (default)
   - Authentication must be configured (API token auto-generated on first run)
3. **Python 3.11+** for running the MCP server
4. **uv** package manager (recommended) or pip

---

## Installation

### 1. Install uv (if you don't have it)

**macOS / Linux:**
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**Windows (PowerShell):**
```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

See [uv installation docs](https://docs.astral.sh/uv/getting-started/installation/) for other options.

### 2. Run it with uvx

daz-mcp-server is published on PyPI. `uvx` downloads it (and its dependencies,
including dazpy) into a cached environment and runs it; there is nothing to
clone or install by hand. Point your MCP client at it (see
[MCP Client Configuration](#mcp-client-configuration)):

```bash
uvx daz-mcp-server   # starts the stdio MCP server; your MCP client normally runs this
```

`uvx` picks up new releases automatically; pin one with `uvx daz-mcp-server@0.11.0`.

### Using pip (alternative)

```bash
pip install daz-mcp-server
daz-mcp-server
```

### Developer setup (clone)

```bash
git clone https://github.com/bluemoonfoundry/daz-mcp-server.git
cd daz-mcp-server
uv sync                 # creates .venv
uv run daz-mcp-server   # starts the stdio server; Ctrl+C to stop
```

For an MCP client, use `"command": "uv", "args": ["run", "--project", "/absolute/path/to/daz-mcp-server", "daz-mcp-server"]`
(`--project`, not `--directory`, so `uv run` uses the project's `.venv`).

---

## Compatibility

daz-mcp-server talks to the DazScriptServer plugin inside Daz Studio through
[dazpy](https://pypi.org/project/dazpy/). Installing daz-mcp-server installs a
matching dazpy; the plugin is installed separately in Daz Studio
([plugin releases](https://github.com/bluemoonfoundry/daz-script-server/releases)).

| daz-mcp-server | dazpy | Daz Studio plugin |
|---|---|---|
| 0.11.0 | >= 2.20.0 | >= 2.12 |
| 0.10.0 | >= 2.16.0 | >= 2.12 |
| 0.9.0 | >= 2.15.0 | >= 2.12 |
| 0.8.0 | >= 2.13.0 | >= 2.12 |

If the plugin at `DAZ_HOST:DAZ_PORT` is older than required, the server still
starts and says so: `daz_status` and `daz_inspect_scene` report
`plugin_compatibility` with upgrade advice, tool errors caused by a missing
plugin feature add the same advice, and your MCP client's log gets one warning.
It notices a plugin upgrade (Studio restart) without restarting the MCP server.

---

## Configuration

### Environment Variables

Configure the server via environment variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `DAZ_HOST` | `localhost` | DazScriptServer hostname |
| `DAZ_PORT` | `18811` | DazScriptServer port |
| `DAZ_TIMEOUT` | `45.0` | Request timeout in seconds; keep it above the plugin's main-thread queue timeout (30 s by default) so a busy Studio answers `STUDIO_BUSY` before the client gives up |
| `DAZ_API_TOKEN` | *(from file)* | API token for authentication |
| `DAZ_CONTENT_BROWSER_URL` | `http://localhost:8080` | Content browser API URL (if using a separate content service) |
| `DAZ_MCP_PROFILE` | `compact` | Model-facing surface: `compact` (11 workflow tools), `desktop` (compact plus 14 direct scripting, read-only scene and undo tools, for Claude Desktop) or `expert` (all 186 registered tools); add tool domains after a comma, e.g. `desktop,render` (see [Tool profiles](#tool-profiles)) |
| `DAZ_MCP_SYNC_WAIT_SECONDS` | `300` | How long the synchronous tools (`daz_render`, `daz_render_animation`, `daz_run_dforce_simulation`, `daz_recipe_render`, ...) wait before returning an error that names the still-running request |
| `DAZ_MCP_FFMPEG` | `ffmpeg` on PATH | ffmpeg executable for `daz_encode_frames` / `daz_render_animation(video=...)` |
| `DAZ_MCP_FFMPEG_TIMEOUT` | `600` | Seconds one ffmpeg encode may take before it is stopped |

### Tool profiles

The default `compact` profile is the normal model-facing API. It keeps tool
selection predictable by exposing eleven task tools (four job tools, a quick preview, five scene-recipe tools and session timing):

- `daz_inspect_scene` — inspect the scene before acting
- `daz_observe_job` — poll, collect, or cancel a queued job
- `daz_run_script_job` — queue a `.dsa`/`.ds` script file on the DAZ Studio machine as an async job
- `daz_preview` — a fast viewport render of the scene, returned as an image (check framing and poses in a second or two)
- `daz_fetch_artifact` — fetch an output declared by that job's manifest (render jobs declare their images), downloaded through the DAZ server so it works from another machine; `thumbnail=` for a cheap preview
- `daz_get_performance_stats` — where this session's time went: per-tool timings, time inside tools versus between calls, and a call timeline; `reset=true` starts a fresh measurement
- `daz_recipe_validate`, `daz_recipe_plan`, `daz_recipe_apply`, `daz_recipe_observe`, `daz_recipe_render` — declarative scene recipes: validate → plan → apply → render, with hand-edit conflict handling (`ask` / `recipe_wins` / `scene_wins` / per-path `resolutions`). Schema: `daz://recipe/schema` resource; guide: [`src/daz_mcp_server/guides/recipe.md`](src/daz_mcp_server/guides/recipe.md)

Static DazScript guidance is available as the `daz://help/{topic}` resource,
so its large catalogue and examples do not consume the always-visible tool
surface.

The compact job tools run `.dsa` files that already exist on the DAZ Studio
machine, which suits clients that can write files there (Claude Code, an IDE
agent). **Claude Desktop cannot**: a script it writes lives in its own sandbox,
so the path it passes does not exist on your PC. Use the `desktop` profile
there (`DAZ_MCP_PROFILE=desktop`). It keeps all eleven compact tools and adds:

- `daz_execute` — run inline DazScript and get its result back
- `daz_submit_script` — queue inline DazScript as a background job (observe it with `daz_observe_job`)
- `daz_write_script` — have DAZ Studio save a `.dsa` file and return its path, for `daz_run_script_job` (keeps `getScriptFileName()` and relative `include()` working)
- `daz_script_help`, `daz_validate_script`, `daz_explain_last_error`, `daz_status`
- read-only scene tools: `daz_get_node`, `daz_find_nodes`, `daz_get_selected_nodes`, `daz_list_cameras`, `daz_list_lights`, `daz_get_render_settings`
- `daz_undo` — undo or redo the last changes on DAZ Studio's undo stack and report their captions

To add only the detailed tools a task needs, list tool domains after the
profile: `DAZ_MCP_PROFILE=desktop,render,camera` is the desktop profile plus
the render and camera/light tools (domains alone, e.g. `render`, start from
`compact`). Domains: `scene` (nodes, transforms, spatial queries), `figure`
(posing, morphs, expressions, rigging), `camera` (cameras and lights), `render`,
`animation`, `cinematic` (shots, staging, light sequences), `materials`,
`wardrobe` (fitting, dForce, hair, geometry shells, exports), `content` (library, assets) and
`scripting` (script execution and inspection utilities).

Every profile also offers four MCP prompts, starting points that walk the
model through a common job with a ready-to-validate scene recipe:
`daz_portrait` (figure, output_dir, engine), `daz_conversation_coverage`
(character_a, character_b, output_dir), `daz_product_turnaround` (product,
views, output_dir) and `daz_author_recipe` (description). Clients show them
as slash commands or prompt pickers.

All low-level primitives are available for development and unusual scene
surgery by setting `DAZ_MCP_PROFILE=expert` in the MCP server's `env`
configuration and restarting the MCP client. That lists every tool, about 72k
tokens of tool descriptions; `uv run python scripts/profile_budget.py` prints
the cost of each profile and domain. Worked examples for the expert tools are
in the `daz://guide/tool_examples` resource.

### Changes in 0.11.0

Requires dazpy 2.20.0 (installed for you). A few features also need a current
DazScriptServer plugin; with an older one they report that instead of failing
silently. Full list in the [changelog](CHANGELOG.md).

- **New `desktop` profile for Claude Desktop** (`DAZ_MCP_PROFILE=desktop`): Claude Desktop can't put script files on your PC, so this profile adds inline DazScript (`daz_execute`, `daz_submit_script`, `daz_write_script`), read-only scene tools and `daz_undo`. Add tool domains after a comma (`desktop,render`) to bring in only the tools a task needs.
- **The model can see what it built**: `daz_preview` returns a viewport image of the scene in a second or two, in every profile.
- **Starter prompts** in every profile: `daz_portrait`, `daz_conversation_coverage`, `daz_product_turnaround` and `daz_author_recipe`, shown by most clients as slash commands.
- **Scene recipes v2**: refer to assets by path, product name or a library search, and declare presets and what each figure wears.
- **Recovering from Studio dialogs**: when DAZ Studio is blocked on a prompt, tools say which one; `daz_get_dialog` and `daz_respond_to_dialog` read and answer it, and `remember=True` answers that dialog automatically next time.
- **Crowds and seating**: `daz_populate_crowd` fills a background with instanced billboard figures where depth of field blurs them; `daz_sit_on` seats a sitting figure on a chair, sofa or bed, checks the fit, and can drape dForce clothing over the seat.
- **Rendering**: one render tool per job with `wait=False` for background renders; depth and normal passes; opt-in culling of off-camera meshes; `daz_render_animation(video="mp4")` and `daz_encode_frames` turn frames into a video with ffmpeg.
- **Content and rigging**: save poses, wearable presets and modifier (morph) assets to your Content Library, render their thumbnails, and edit rigidity and skin weights, hidden facets and geometry shells.
- `daz_get_performance_stats` (now in the compact profile) shows where a session's time went, including time spent waiting for Studio versus running scripts.
- Fixes worth knowing: keyframe tools keyed "frame 30" at frame 0.19; `daz_set_emotion` barely moved stock Genesis 8/9 faces; `daz_execute`'s `args` never reached the script.
- **Breaking / deprecated**: `daz_submit_job` and the macro tools (which never recorded anything) are removed; use `daz_run_script_job`. The `*_async` render tools and `daz_execute_file[_async]` still work but go away in 0.12.0.

### Changes in 0.9.0

- The camera and shot tools build their shots with `dazpy.shot_library` (requires dazpy 2.15.0): two-person coverage keeps the 180-degree rule, shots fit the camera's lens, and cameras are labelled with shot ids (`WS_Alice`, `OTS_Bob_over_Alice`). See the [changelog](CHANGELOG.md) for behaviour changes.
- New `daz_cover_conversation`: cut a two-person conversation from dialogue beats, or set up master / two-shot / OTS / singles coverage, with continuity checks.

### Changes in 0.8.0

- **Renamed** from `vangard-daz-mcp` to `daz-mcp-server` (package, command and server name) and published on PyPI: run it with `uvx daz-mcp-server`. See [Migrating from vangard-daz-mcp](#migrating-from-vangard-daz-mcp).
- Agent guides ship in the package and are served as `daz://guides` and `daz://guide/<name>` resources (also `daz_script_help("guide:<name>")`).
- Plugin compatibility reporting (requires dazpy 2.13.0); see [Compatibility](#compatibility).

### Changes in 0.7.0

- Added five scene-recipe tools to the compact profile, plus the `daz://recipe/schema` resources (requires dazpy 2.12.0 or later).

- **BREAKING:** `daz_materialize_recipe` was renamed to `daz_run_script_job`; its `recipe_file` argument is now `script_file`; behaviour otherwise unchanged; no alias.

### Authentication

The server automatically reads the API token from `~/.daz3d/dazscriptserver_token.txt` (the file created by DazScriptServer).

**Override with environment variable:**
```bash
export DAZ_API_TOKEN="your-token-here"
```

**Important:** DazScriptServer must have authentication enabled (default). The MCP server cannot connect without a valid token.

---

## MCP Client Configuration

### Claude Desktop

Config file location:

- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`

```json
{
  "mcpServers": {
    "daz-mcp-server": {
      "command": "uvx",
      "args": ["daz-mcp-server"],
      "env": {
        "DAZ_HOST": "localhost",
        "DAZ_PORT": "18811",
        "DAZ_MCP_PROFILE": "desktop"
      }
    }
  }
}
```

After saving the config, **restart Claude Desktop**. The `desktop` profile's
tools will appear in Claude's tool palette: the compact workflow tools plus
direct scripting, which Claude Desktop needs because it cannot write files on
your PC (see [Tool profiles](#tool-profiles)). Use `"DAZ_MCP_PROFILE": "expert"`
only when the full low-level catalogue is needed. Set `DAZ_HOST` to
another machine's address to drive a Daz Studio running there (its plugin must
listen on that address, and set `DAZ_API_TOKEN` since the token file is local).

---

### Cursor

Add to `.cursor/mcp.json` in your project, or `~/.cursor/mcp.json` for global access:

```json
{
  "mcpServers": {
    "daz-mcp-server": {
      "command": "uvx",
      "args": ["daz-mcp-server"],
      "env": {
        "DAZ_HOST": "localhost",
        "DAZ_PORT": "18811"
      }
    }
  }
}
```

---

### VS Code (GitHub Copilot / MCP extension)

Add to `.vscode/mcp.json` in your workspace:

```json
{
  "servers": {
    "daz-mcp-server": {
      "type": "stdio",
      "command": "uvx",
      "args": ["daz-mcp-server"],
      "env": {
        "DAZ_HOST": "localhost",
        "DAZ_PORT": "18811"
      }
    }
  }
}
```

---

### Migrating from vangard-daz-mcp

0.8.0 renamed the server. If your MCP client config runs the old command from a
clone, replace the entry:

```json
"vangard-daz-mcp": {
  "command": "uv",
  "args": ["run", "--project", "/absolute/path/to/daz-mcp-server", "vangard-daz-mcp"],
  "env": { "DAZ_HOST": "localhost", "DAZ_PORT": "18811" }
}
```

with:

```json
"daz-mcp-server": {
  "command": "uvx",
  "args": ["daz-mcp-server"],
  "env": { "DAZ_HOST": "localhost", "DAZ_PORT": "18811" }
}
```

Keep your `env` values. The `vangard-daz-mcp` command no longer exists, so the
old entry fails to start. Code importing `vangard_daz_mcp` now imports
`daz_mcp_server`.

---

### Verifying the connection

After configuration, ask your MCP client:

```
Check if DAZ Studio is running
```

Claude will call `daz_status`. A successful response looks like:

```json
{ "running": true, "version": "1.3.0" }
```

If it fails, see the [Troubleshooting](#troubleshooting) section below.

---

## Agent guides

The repository ships six **SKILL files** — curated knowledge documents that you can ask Claude (or any MCP client) to read before working in a particular area of DAZ Studio. They exist because LLMs have reasonable general knowledge about 3D software but will make confident, wrong assumptions about DAZ Studio specifics — inverted rotation signs, broken API methods, generation-specific bone names, and so on. Loading the right SKILL file before a task corrects those assumptions and produces dramatically better results.

### How to use them

The guides ship inside the package and are served to the AI as MCP resources:
`daz://guides` lists them and `daz://guide/<name>` returns one (`actors`,
`cinema`, `daz_studio`, `dazscript`, `recipe`, `scene`). Clients that don't
show resources to the model can use the help tool instead:
`daz_script_help("guides")` and `daz_script_help("guide:<name>")`. Tool
descriptions point at them by URI, so the AI can fetch the one it needs.

You can also ask for one at the start of a task:

```
Read daz://guide/daz_studio before we begin.
```

```
Read daz://guide/daz_studio and daz://guide/cinema — we're going to set up a portrait shot.
```

---

### Guide reference

| File | Domain | Load when… |
|------|--------|------------|
| [`src/daz_mcp_server/guides/daz_studio.md`](src/daz_mcp_server/guides/daz_studio.md) | DAZ Studio conventions | Starting any session — covers coordinate system inversions, camera Y-rotation being backwards, bone rotation limits, and known tool limitations |
| [`src/daz_mcp_server/guides/dazscript.md`](src/daz_mcp_server/guides/dazscript.md) | DazScript API | Writing or debugging custom scripts via `daz_execute` — documents verified-working API patterns and a list of broken/wrong methods to avoid |
| [`src/daz_mcp_server/guides/scene.md`](src/daz_mcp_server/guides/scene.md) | Scene management | Working with scene hierarchy, content library, spatial layout, materials, or batch operations |
| [`src/daz_mcp_server/guides/actors.md`](src/daz_mcp_server/guides/actors.md) | Characters & posing | Working with morphs, emotions, body language, gaze direction, wardrobe, or multi-character interactions |
| [`src/daz_mcp_server/guides/cinema.md`](src/daz_mcp_server/guides/cinema.md) | Cameras, lighting & rendering | Composing shots, setting up lighting rigs, animating cameras, or running renders |
| [`SKILL_DEVELOPMENT.md`](SKILL_DEVELOPMENT.md) | MCP server internals | Modifying or extending the MCP server itself — module layout, how to add tools, the script registry |

---

### When to load `src/daz_mcp_server/guides/daz_studio.md`

This is the most important file and the one most likely to save you from a frustrating session. Key things it corrects:

- **Camera Y rotation is inverted** — positive values turn the camera *left*, not right. Every other 3D application does this the other way.
- **`daz_look_at_point` applies rotations in the wrong direction** — always verify in the viewport and correct manually.
- **`daz_orbit_camera_around` aims at the figure's root (feet), not the face** — use explicit world-space coordinates for portrait work instead.
- **Genesis 9 faces +Z by default** — "in front of" a character is at a positive Z coordinate.
- **Focal distance requires true 3D distance** — using Z distance alone throws portrait shots out of focus.

---

## Available Tools

The full per-tool reference — parameters, defaults, what each tool changes and
which profiles include it — is **[docs/tools.md](docs/tools.md)**, generated
from the registered tools by `scripts/gen_tool_docs.py` (CI fails if it is
stale). It is grouped like the profile domains:

| Section | What |
|---|---|
| workflow | The compact profile: `daz_inspect_scene`, `daz_run_script_job`, `daz_observe_job`, `daz_fetch_artifact`, the five `daz_recipe_*` tools, plus desktop's `daz_submit_script` / `daz_write_script` |
| scene | Nodes, transforms, selection, hierarchy, checkpoints, `daz_undo`, spatial queries |
| figure | Posing, IK, look-at, interaction, rigging, morphs and expressions |
| camera | Cameras and lights: creation, framing, presets, mood and time of day |
| render | `daz_preview`, renders (wait or `wait=False`), batches, animation export, request management |
| animation | Keyframes, timeline, frame range, `daz_sample_figure_frames` |
| cinematic | Shot sequences, coverage, storyboards, staging, light animation, node configs |
| materials | Materials and surfaces, presets, shader conversion |
| wardrobe | Fitting, dForce, hair, geometry shells, export |
| content | Content library browsing, search and asset export |
| scripting | DazScript execution, help, validation, properties, scene events, stats |

Worked examples for the expert tools are in the `daz://guide/tool_examples`
resource.

---

## Features

### 🚀 Script Registry
High-level tools (`daz_scene_info`, `daz_get_node`, etc.) use the DazScriptServer script registry:
- Scripts are registered once at startup via `_registry.py`
- Subsequent calls execute by ID (no retransmission)
- Auto-reregistration on 404 (when DAZ Studio restarts)

### 🔄 Automatic Reconnection
If DAZ Studio restarts and clears the session registry, the server automatically detects 404 responses, re-registers all scripts, and retries the operation.

### 🛡️ Error Handling
- Connection failures → Clear error messages ("Ensure DAZ Studio is running...")
- Timeouts → Actionable guidance (increase `DAZ_TIMEOUT`)
- Authentication failures → Token file location in error message
- Script errors → Full error details with line numbers and captured output

### 🏗️ Modular Architecture (added in v0.4.0)
The server was refactored from a single 15,000-line `server.py` into focused
tool modules under `tools/`. A shared `_mcp.py` holds the `FastMCP` instance
and all execute helpers, avoiding circular imports. Import-time side effects
register the complete expert API; `_profile.py` then applies visibility at the
MCP boundary. `tools/workflow.py` holds the compact job tools and delegates
to the same implementations as the detailed tools.

### 🎬 Cinematic Director Workflow
23 high-level cinematic tools for professional scene creation:
- **Scene Generation**: Create complete scenes from natural language (5 templates: dining, interview, portrait, conversation, generic)
- **Shot Sequences**: Multi-camera cinematography (establishing shots, shot-reverse-shot, orbit, push-in)
- **Dialogue Coverage**: Cut a two-person conversation from dialogue beats, or set up master/two-shot/OTS/singles coverage, with continuity checks
- **Camera Animation**: Dolly, push-in, orbit paths with keyframe control
- **Conversation Choreography**: Automated dialogue animation with look-at behavior and emotion timing
- **Lighting Animation**: Animated light sequences, mood lighting, time-of-day
- **Shot Planning**: Storyboard creation, shot coverage, focus/DOF control
- **Macro System**: Record and replay operation sequences for workflow automation (session-based)

---

## Usage Examples

### Example 1: Check Status
```python
# In Claude Desktop, just ask:
"Check if DAZ Studio is running"

# Claude will use daz_inspect_scene and report back
```

### Example 2: Load and Position Character
```
1. Load Genesis 9 from /Library/Genesis 9/Genesis9.duf
2. Move it 100cm to the right
3. Get the current scene info
```

Claude will:
1. Call `daz_load_file(file_path="/Library/Genesis 9/Genesis9.duf", merge=True)`
2. Call `daz_set_property(node_label="Genesis 9", property_name="X Translate", value=100.0)`
3. Call `daz_scene_info()` and report the results

### Example 3: Custom Lighting Setup
```
Execute this DazScript to create a three-point light setup:
- Key light at (200, 200, 200) pointing at origin
- Fill light at (-100, 150, 150) pointing at origin
- Rim light at (0, 180, -200) pointing at origin
```

Claude will use `daz_execute` with the appropriate DazScript code.

### Example 4: Batch Rendering
```
Render the current scene to these output paths:
- C:/renders/front.png
- C:/renders/side.png
- C:/renders/back.png

Between each render, rotate the character 90 degrees.
```

Claude will loop through, adjusting rotation and calling `daz_render` for each output.

### Example 5: Generate Complete Scene (Phase 4)
```
Create a romantic dinner scene with Alice and Bob
```

Claude will:
1. Call `daz_create_scene("romantic dinner for two", ["Alice", "Bob"])`
   - Positions characters facing each other
   - Creates warm romantic lighting (2 spot lights)
   - Creates wide shot and over-shoulder cameras
   - Returns suggestions: add table, plates, candles
2. Report the created cameras and lighting setup
3. Suggest next steps based on the suggestions

### Example 6: Animated Conversation (Phase 4)
```
Create an animated conversation between Alice and Bob:
- Alice speaks happily from frame 0-60
- Bob responds with surprise from 60-120
- Alice concludes neutrally from 120-180
```

Claude will:
1. Call `daz_animate_conversation("Alice", "Bob", [...dialogue beats...])`
   - Sets up look-at behavior (listener looks at speaker)
   - Applies emotion morphs at beat boundaries
   - Animates head/neck rotation for natural movement
2. Call `daz_create_shot_sequence("shot-reverse-shot", ["Alice", "Bob"], 180)`
   - Creates over-shoulder cameras for conversation
3. Report the animation setup and suggest render workflow

---

## Troubleshooting

### "Cannot connect to DAZ Studio"

**Cause:** DazScriptServer plugin is not running or not listening on the expected port.

**Solutions:**
1. Open DAZ Studio
2. Go to **Window → Panes → Daz Script Server**
3. Click **Start Server**
4. Verify it's running on port 18811 (or update `DAZ_PORT` env var)

---

### "Authentication failed (HTTP 401)"

**Cause:** API token is missing or incorrect.

**Solutions:**
1. Check DazScriptServer UI shows authentication is enabled
2. Verify token file exists: `~/.daz3d/dazscriptserver_token.txt`
3. Copy token exactly from DazScriptServer UI
4. Set `DAZ_API_TOKEN` environment variable if using custom location

---

### "Request timed out after 30s"

**Cause:** Script or render took longer than the timeout.

**Solutions:**
1. Increase timeout: `export DAZ_TIMEOUT=120.0`
2. Update Claude Desktop config with larger timeout in `env` section
3. Restart Claude Desktop after config change

---

### "Script execution failed" or "Node not found"

**Cause:** DazScript error (syntax, missing node, wrong property name).

**Solutions:**
1. Check the error message for line numbers and details
2. Verify node labels match exactly (case-sensitive)
3. Use `daz_get_node` to discover available property names
4. Test scripts manually in DAZ Studio Script IDE first

---

## Development

### Running Tests

```bash
# Run all tests (live DAZ Studio tests are skipped)
uv run pytest tests/ -v

# Live integration tests: opt-in, they change the open scene.
# Connects to DAZ_HOST:DAZ_PORT (default localhost:18811).
DAZ_LIVE_TESTS=1 uv run pytest tests/test_camera_integration.py -v

# Run specific test
uv run pytest tests/test_server.py::test_daz_status_ok -v
```

### Project Structure

```
daz-mcp-server/
├── src/daz_mcp_server/
│   ├── server.py              # Entry point: registers tools, applies profile
│   ├── _mcp.py                # Shared FastMCP instance, lifespan, execute helpers
│   ├── _profile.py            # Compact-default / expert visibility boundary
│   ├── _client.py             # dazpy protocol + content-browser clients
│   ├── _errors.py             # Error handling helpers
│   ├── _registry.py           # Script pre-registration at startup
│   ├── _compat.py             # Plugin compatibility from dazpy version checks
│   ├── _guides.py             # Bundled agent guides (daz://guide/<name>)
│   ├── guides/                # actors, cinema, daz_studio, dazscript, recipe, scene (.md)
│   ├── dazscript_docs.json    # DazScript documentation (daz_script_help)
│   └── tools/
│       ├── __init__.py        # Imports all modules (registers decorators)
│       ├── workflow.py        # Compact job tools (4) and desktop inline-script tools (2) (6 tools)
│       ├── recipe.py          # Scene recipes: validate, plan, apply, observe, render; compact profile (5 tools)
│       ├── spatial.py         # World position, bounding box, distance, layout (7 tools)
│       ├── transform.py       # Node properties, batch ops, visibility, selection (8 tools)
│       ├── scene.py           # Load/save, hierarchy, checkpoints, undo (12 tools)
│       ├── figure.py          # Posing, look-at, IK, interaction, pose library, rigging (11 tools)
│       ├── morph.py           # Morphs, emotions, body language, gaze (7 tools)
│       ├── camera_light.py    # Cameras, lights, presets, mood/time-of-day (15 tools)
│       ├── render.py          # Sync/async render, batch, animation export, frame encoding, preview (19 tools)
│       ├── animation.py       # Keyframes, timeline, frame range, per-frame geometry (8 tools)
│       ├── material.py        # Materials: list, get, set, presets, copy (6 tools)
│       ├── utility.py         # Status, execute, docs, validate, session stats, dialogs, dialog rules (18 tools)
│       ├── content.py         # Content browser, search, compatibility (11 tools)
│       ├── cinematic_camera.py      # Shot sequences, camera moves/paths, coverage, rigs, plans, focus (10 tools)
│       ├── cinematic_performance.py # Scene from text, conversations, staging, timed expressions, crowds (10 tools)
│       ├── cinematic_look.py        # Light animation, atmosphere, visual styles (4 tools)
│       ├── node_config.py           # Node configuration export/import (2 tools)
│       ├── hair.py            # Strand-based hair (2 tools)
│       ├── shell.py           # Geometry shells and their face-group visibility (6 tools)
│       └── wardrobe.py        # Clothing, dForce, subdivision, export (19 tools)
├── tests/
│   └── test_server.py         # Test suite with respx mocks
├── pyproject.toml             # Project config (version, dependencies)
├── docs/archive/              # Archived design docs (implementation plan, async design)
└── README.md
```

### Architecture

- **FastMCP 3.x server** with stdio transport (186 tools registered; 11 visible in the default `compact` profile, 25 in `desktop`)
- **Profiled model boundary**: the compact facade is selected by default; `DAZ_MCP_PROFILE=desktop` adds direct scripting for clients without access to the DAZ machine's files; `DAZ_MCP_PROFILE=expert` reveals every detailed tool without changing their implementation
- **Modular tool package**: focused modules under `tools/`; decorators fire at import time via the shared `mcp` instance from `_mcp.py`, avoiding circular imports with `server.py`
- **One DazScriptServer protocol client**: `dazpy.aio.AsyncDazClient` owns endpoint URLs, wire payloads, timeout policy, request lifecycle, SSE streams, and typed errors
- **dazpy domain SDK**: scene/object helpers that are currently synchronous remain wrapped in `asyncio.to_thread` via `run_dazpy()`; tools never construct DazScriptServer HTTP requests
- **Separate content-browser client**: `httpx.AsyncClient` is retained only for the independent content-browser service
- **Script registry** (`_registry.py`): high-level tool scripts pre-registered at startup, executed by ID; auto-re-registered on 404 when DAZ Studio restarts
- **lifespan context** manages the dazpy protocol client and content-browser client

---

## Requirements

- **Python:** 3.11+
- **Dependencies:**
  - `fastmcp>=3.0` - MCP server framework and component visibility profiles
  - `httpx>=0.27` - Async client for the separate content-browser service
  - `dazpy>=2.10.1` - Sync domain SDK and async DazScriptServer protocol client
- **Dev Dependencies:**
  - `pytest>=8.0`
  - `pytest-asyncio>=0.24`
  - `respx>=0.21` - HTTP mocking for tests

---

## Limitations

- DAZ Studio must be running locally (no remote DAZ Studio support); compatible with DAZ Studio 4.5+ and 6.25+
- DazScriptServer plugin must be installed and active — ensure you install the version matching your DAZ Studio installation
- All scene operations execute on DAZ Studio's main thread — operations are serialized even with async tools
- While a render is running, no other scene operations can execute (scene is locked)
- Scene checkpoints are in-memory only and lost if the MCP server restarts
- No support for binary data (rendered images must be saved to disk, not returned directly)

---

## Related Projects

- **DazScriptServer**: https://github.com/bluemoonfoundry/daz-script-server
  - The HTTP plugin this server wraps
  - Required prerequisite
- **Model Context Protocol**: https://modelcontextprotocol.io
  - Specification this server implements
- **FastMCP**: https://github.com/jlowin/fastmcp
  - Framework used to build this server

---

## Contributing

Contributions welcome! Areas for improvement:

- Support for binary data (screenshot capture, returning rendered images directly)
- Integration tests with a real DAZ Studio instance
- More DazScript documentation topics in `dazscript_docs.json`
- Additional lighting presets and emotion definitions
- Remote DAZ Studio support (connect to DAZ Studio on a different machine)

---

## License

This project is provided as-is for use with DAZ Studio.

**Author:** Blue Moon Foundry

For questions or issues, please open an issue on GitHub.
