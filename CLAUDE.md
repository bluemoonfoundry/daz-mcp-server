# CLAUDE.md (Project Index)

## Primary Commands
- `uv sync` - Install dependencies
- `uv run pytest tests/ -m "not integration and not slow"` - Unit tests only (what CI runs)
- `uv run pytest tests/` - Unit tests; live integration tests are skipped unless `DAZ_LIVE_TESTS=1` is set, even while DAZ Studio is running
- `DAZ_LIVE_TESTS=1 uv run pytest tests/test_<area>_integration.py` - Live tests against DAZ Studio at `DAZ_HOST:DAZ_PORT` (default `localhost:18811`). They render, add and delete nodes and change the open scene, so scope them with `-k` and use a scene you can lose. The root `integration_test.py` script uses the same opt-in.
- `uv run python scripts/gen_tool_docs.py` - Regenerate `docs/tools.md` after changing any tool (a test fails while it is stale)
- `uv run daz-mcp-server` - Run the MCP server (stdio); released builds run with `uvx daz-mcp-server`
- Release: bump `pyproject.toml`, README badge/compatibility row, `CLAUDE.md` version and `CHANGELOG.md`; merge; push tag `vX.Y.Z` → `.github/workflows/release.yml` publishes to PyPI (Trusted Publishing, environment `pypi`) and creates the GitHub release

## Skill Modules (Reference with @)
- **@SKILL_DEVELOPMENT.md**: Server architecture, MCP registry, and testing.
- **@src/daz_mcp_server/guides/dazscript.md**: DazScript environment, globals, syntax rules, and "gotchas."
- **@src/daz_mcp_server/guides/scene.md**: Scene layout, hierarchy, batch operations, and content browsing.
- **@src/daz_mcp_server/guides/actors.md**: Morphs, emotions, posing, interaction, and character movement.
- **@src/daz_mcp_server/guides/cinema.md**: Cameras, lighting, animation, shot composition, and rendering.

## Architecture Summary
- **Version:** 0.10.0 (source of truth: `pyproject.toml`; `tests/test_version_consistency.py` checks the docs and the server match it)
- **Bridge:** Connects to DazScriptServer (port 18811) through `dazpy` (`dazpy.aio.AsyncDazClient` for protocol calls, the sync scene API via `run_dazpy()`); tools never build HTTP requests themselves.
- **Registry:** 173 tools registered across 20 tool modules.
- **Structure:** `_mcp.py` holds the shared FastMCP instance; `tools/__init__.py` imports every module so `@mcp.tool()` decorators fire at import time. Put new tools in the module for their domain (`_profile.DOMAINS` maps domains to modules).
- **Profiles:** `compact` (default, tag `default`), `desktop` (adds tag `desktop`), `expert` (everything), plus per-domain add-ons (`_profile.py`). `daz://profiles` is generated from the tags.
- **Scene recipes:** `tools/recipe.py` wraps `dazpy.recipe` (see src/daz_mcp_server/guides/recipe.md).
- **Script registry:** `_registry.py` holds the few DazScript tools not yet on dazpy, registered by ID at startup and re-registered on 404. Prefer a dazpy primitive over a new registered script.
- **Errors:** route tool bodies through `run_tool()` / `handle_dazpy_error()` (`_errors.py`) so every failure reaches the model as a ToolError with an actionable message.
- **History:** `CHANGELOG.md` records what each release added; `docs/archive/` holds the original phased plan.

## Render API (DazScriptServer native endpoints)
`daz_render`, `daz_render_with_camera` and `daz_batch_render_cameras` (`wait=False` returns at once; the
`*_async` names are deprecated aliases until 0.12.0) use `POST /render` and `POST /render/batch` directly (not the script registry). Render IDs have
prefix `rnd-`; `daz_cancel_request` routes these to `POST /render/:id/cancel` automatically.
`daz_render_batch` — new: submit up to 100 variants with per-variant morph overrides.


<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:6cd5cc61 -->
## Beads Issue Tracker

This project uses **bd (beads)** for issue tracking. Run `bd prime` to see full workflow context and commands.

### Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work
bd close <id>         # Complete work
```

### Rules

- Use `bd` for ALL task tracking — do NOT use TodoWrite, TaskCreate, or markdown TODO lists
- Run `bd prime` for detailed command reference and session close protocol
- Use `bd remember` for persistent knowledge — do NOT use MEMORY.md files

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/SYNC_CONCEPTS.md for details and anti-patterns.

## Agent Context Profiles

The managed Beads block is task-tracking guidance, not permission to override repository, user, or orchestrator instructions.

- **Conservative (default)**: Use `bd` for task tracking. Do not run git commits, git pushes, or Dolt remote sync unless explicitly asked. At handoff, report changed files, validation, and suggested next commands.
- **Minimal**: Keep tool instruction files as pointers to `bd prime`; use the same conservative git policy unless active instructions say otherwise.
- **Team-maintainer**: Only when the repository explicitly opts in, agents may close beads, run quality gates, commit, and push as part of session close. A current "do not commit" or "do not push" instruction still wins.

## Session Completion

This protocol applies when ending a Beads implementation workflow. It is subordinate to explicit user, repository, and orchestrator instructions.

1. **File issues for remaining work** - Create beads for anything that needs follow-up
2. **Run quality gates** (if code changed) - Tests, linters, builds
3. **Update issue status** - Close finished work, update in-progress items
4. **Handle git/sync by active profile**:
   ```bash
   # Conservative/minimal/default: report status and proposed commands; wait for approval.
   git status

   # Team-maintainer opt-in only, unless current instructions forbid it:
   git pull --rebase
   git push
   git status
   ```
5. **Hand off** - Summarize changes, validation, issue status, and any blocked sync/commit/push step

**Critical rules:**
- Explicit user or orchestrator instructions override this Beads block.
- Do not commit or push without clear authority from the active profile or the current user request.
- If a required sync or push is blocked, stop and report the exact command and error.
<!-- END BEADS INTEGRATION -->
