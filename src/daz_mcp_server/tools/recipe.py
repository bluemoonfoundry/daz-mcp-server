"""Scene-recipe tools: thin MCP wrappers over the ``dazpy.recipe`` facade.

The loop is validate -> plan -> apply -> render.  All recipe logic lives in
dazpy; these tools only marshal arguments and turn fixable input mistakes into
data the model can act on instead of ``ToolError``.
"""
from __future__ import annotations

import json
import time
from typing import Any

from dazpy import recipe as dz_recipe
from fastmcp.exceptions import ResourceError, ToolError
from dazpy.exceptions import RecipeNotAppliedError, RecipeValidationError

from .._annotations import CREATE, EDIT, READ_ONLY
from .._client import get_scene, run_dazpy
from .._errors import handle_dazpy_error
from .._mcp import mcp
from . import render
from .render import StillRunningError, daz_wait_for_request

_DEFAULT_TAG = {"default"}

_CONFLICT_HELP = """
Conflicts: each has ``path`` (``<entity>.<channel>``, e.g.
``cameras.close_up.transform``), ``kind``, and the ``desired`` (recipe),
``base`` (last applied) and ``live`` (scene) values.  A conflict means the recipe
and the scene both changed since the last apply.  ``on_conflict``: ``ask``
(default; any conflict writes nothing and is returned), ``recipe_wins``
(overwrite hand edits), ``scene_wins`` (keep hand edits).  Use the user's
remembered preference: "always override" -> ``recipe_wins``, "always defer" ->
``scene_wins``, otherwise ``ask``, show the user the conflicts, then send
``resolutions`` mapping each conflict path to ``"recipe"`` or ``"scene"``.
Keeping a removed entity's node (``scene``) releases it: it stays in the scene,
no longer owned by the recipe.  A ``duplicate_record`` conflict (two nodes carry
one entity) cannot be resolved by any policy: ask the user to delete the extra
node.
"""

_V2_HELP = """
Recipe v2 (``recipe_version: 2``; v1 recipes keep working unchanged).  Anywhere a
recipe names an asset, give a path string or an asset reference object:
``path`` (content-relative or absolute), ``product``, ``sku``, ``find``
(free-text search), plus optional ``file`` (pick a file within a product),
``type`` (expected content type) and ``resolved`` (a pin written by tools).
Precedence: ``path`` > ``sku`` > ``product`` > ``find``.  ``find`` searches the
content browser when ``DAZ_BROWSER_URL`` is set and reachable, otherwise
Studio's own search; several matches return an ``ambiguous_asset`` error whose
``allowed`` lists candidates (``product (sku): path``) to pin, so ``find`` plus
validate is how to discover assets (daz://guide/recipe).  An ``asset_ref``
object from a content-browser tool can be pasted in as is.  Actors also accept:
- ``node``: take over the figure with that Scene-pane label if it exists,
  otherwise create the figure from ``asset`` and label it ``node``.
- ``presets``: ordered asset references applied to the figure.
- ``wearing``: ordered fitted-item entries, each one of
  ``{"add": <ref>, "key": K}``;
  ``{"replace": <selector>, "with": <ref>, "key": K, "if_missing": "add"|"error"}``;
  ``{"remove": <selector>, "if_missing": "ignore"|"error"}``.
  ``key`` (1-64 letters, digits, ``_``, ``-``) is required on add and replace and
  names the item the recipe owns.  A selector is an exact Scene-pane label string
  or ``{"type": T}`` (every fitted item of that type: hair, top, bottom, dress,
  outerwear, shoes, hat, accessory, wardrobe, or a raw Daz type prefix).
  replace/remove act once, on content the recipe does not own.
Presets and fitted items are checked against the actor's figure; unresolved,
ambiguous or incompatible references come back as errors before the scene
changes.
"""


def _with_v2_help(fn):
    fn.__doc__ = (fn.__doc__ or "") + _V2_HELP
    return fn


def _invalid(error: RecipeValidationError) -> dict[str, Any]:
    report = error.report.to_dict()
    return {"ok": False, "errors": report["errors"], "warnings": report.get("warnings", [])}


def _with_conflict_help(fn):
    fn.__doc__ = (fn.__doc__ or "") + _CONFLICT_HELP
    return fn


async def _call(fn) -> dict[str, Any]:
    """Run *fn* (a sync dazpy call) off-thread; map fixable errors to data."""
    try:
        return await run_dazpy(fn)
    except RecipeValidationError as e:
        return _invalid(e)
    except RecipeNotAppliedError as e:
        return {"ok": False, "reason": str(e), "observe": e.report.to_dict()}
    except ValueError as e:  # invalid on_conflict / resolution / unknown shot id
        return {"ok": False, "error": str(e)}
    except Exception as e:
        handle_dazpy_error(e)
        raise  # unreachable: handle_dazpy_error always raises


@mcp.tool(tags=_DEFAULT_TAG, annotations=READ_ONLY)
@_with_v2_help
async def daz_recipe_validate(recipe: dict[str, Any]) -> dict[str, Any]:
    """Validate a scene recipe and check that the files it references exist.

    Start of the loop: validate -> plan -> apply -> render.  Read the
    ``daz://recipe/schema`` resource (``/1`` for v1) for the recipe format.  Returns
    ``{ok, errors, warnings}``; each error has ``path``, ``code``, ``message``
    and often a ``suggestion``.  Fix errors and validate again before planning.
    """
    def _run() -> dict:
        return dz_recipe.validate(recipe, get_scene()).to_dict()

    return await _call(_run)


@mcp.tool(tags=_DEFAULT_TAG, annotations=READ_ONLY)
@_with_conflict_help
@_with_v2_help
async def daz_recipe_plan(
    recipe: dict[str, Any],
    on_conflict: str = "ask",
    resolutions: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Dry run: show the steps, conflicts and warnings an apply would produce.

    Reads the scene, changes nothing.  Invalid recipes return
    ``{ok: false, errors}``.
    """
    def _run() -> dict:
        return dz_recipe.plan(
            recipe, get_scene(), on_conflict=on_conflict, resolutions=resolutions
        ).to_dict()

    return await _call(_run)


@mcp.tool(tags=_DEFAULT_TAG, annotations=EDIT)
@_with_conflict_help
@_with_v2_help
async def daz_recipe_apply(
    recipe: dict[str, Any],
    on_conflict: str = "ask",
    resolutions: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Apply a scene recipe to the open scene (idempotent; re-run after edits).

    Loop: validate -> plan -> apply -> render.  Only nodes the recipe created are
    touched.  Returns ``applied`` plus ``conflicts``, ``overwritten``, ``kept``
    and ``warnings``.  Under ``ask`` a conflict returns ``applied: false`` and
    writes nothing.  A failure part-way rolls back.  Invalid recipes return
    ``{ok: false, errors}`` so you can fix them.
    """
    def _run() -> dict:
        return dz_recipe.apply(
            recipe, get_scene(), on_conflict=on_conflict, resolutions=resolutions
        ).to_dict()

    return await _call(_run)


@mcp.tool(tags=_DEFAULT_TAG, annotations=READ_ONLY)
async def daz_recipe_observe(recipe: dict[str, Any]) -> dict[str, Any]:
    """Compare the scene with a recipe without changing anything.

    Returns ``applied``, ``in_sync``, ``drift`` (hand edits kept or nodes deleted
    by hand), ``pending`` (what an apply would change) and ``conflicts``.  Use it
    to see whether the user edited the scene since the last apply.
    """
    def _run() -> dict:
        return dz_recipe.observe(recipe, get_scene()).to_dict()

    return await _call(_run)


@mcp.tool(tags=_DEFAULT_TAG, annotations=CREATE)
async def daz_recipe_render(
    recipe: dict[str, Any],
    shots: list[str] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Render the recipe's shots (all, or the shot ids in ``shots``).

    Last step of validate -> plan -> apply -> render.  Returns
    ``{shots: [{shot_id, camera_label, output, status, result}]}``.  Waits up to
    DAZ_MCP_SYNC_WAIT_SECONDS (default 300) in all; shots still rendering then
    come back with their status and ``done: false``, ``pending`` (request ids)
    and a ``hint``: collect each with ``daz_observe_job(id, 'result')``.  A shot
    that fails has ``status: failed`` and ``result.error``.  Refuses with
    ``{ok: false, reason, observe}`` when the recipe is not applied, has pending
    changes or conflicts, or a shot camera was changed by hand; apply first, or
    pass ``force=True`` to render the scene as it is.
    """
    def _submit() -> dict:
        out = dz_recipe.render(recipe, get_scene(), shots=shots, force=force, wait=False)
        return {"shots": [s.to_dict() for s in out]}

    submitted = await _call(_submit)
    if "shots" not in submitted:
        return submitted  # {ok: false, ...}: fixable, nothing rendered
    return await _wait_for_shots(submitted["shots"])


async def _wait_for_shots(shot_dicts: list[dict[str, Any]]) -> dict[str, Any]:
    """Wait for each submitted shot render within one SYNC_WAIT_SECONDS budget."""
    deadline = time.monotonic() + render.SYNC_WAIT_SECONDS
    pending: list[str] = []
    for shot in shot_dicts:
        result = shot.setdefault("result", {})
        request_id = result.get("request_id")
        if not request_id:
            continue
        try:
            done = await daz_wait_for_request(
                request_id, poll_interval_seconds=2.0,
                timeout_seconds=max(0.0, deadline - time.monotonic()))
        except StillRunningError as e:
            shot["status"] = e.state
            pending.append(request_id)
            continue
        except ToolError as e:
            shot["status"] = "failed"
            result.update(success=False, error=str(e))
            continue
        shot["status"] = done.get("status", "completed")
        if done.get("duration_ms") is not None:
            result["duration_ms"] = done["duration_ms"]
        if isinstance(done.get("result"), dict):
            result.update({k: v for k, v in done["result"].items()
                           if k in ("file_size_bytes", "output_path", "duration_ms")})
    out: dict[str, Any] = {"shots": shot_dicts}
    if pending:
        out.update(done=False, pending=pending, hint=(
            f"{len(pending)} shot(s) are still rendering in DAZ Studio. Collect each with "
            "daz_observe_job(request_id, 'result'), or stop it with daz_observe_job("
            "request_id, 'cancel')."))
    return out


@mcp.resource("daz://recipe/schema")
def daz_recipe_schema_resource() -> str:
    """JSON Schema for scene recipes (current version, 2; v1 at ``/1``)."""
    return json.dumps(dz_recipe.recipe_schema(2))


@mcp.resource("daz://recipe/schema/{version}")
def daz_recipe_schema_version_resource(version: str) -> str:
    """JSON Schema for scene recipes of a given version (1 or 2)."""
    try:
        number: int | str = int(version)
    except ValueError:
        number = version  # recipe_schema rejects it and names the supported versions
    try:
        return json.dumps(dz_recipe.recipe_schema(number))  # type: ignore[arg-type]
    except ValueError as e:
        raise ResourceError(str(e)) from e
