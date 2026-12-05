"""Utility tools: status, script execution, script help, property inspection,
scene validation, event waiting, session stats and the last error.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Literal

import dazpy.exceptions as daz_exc
from fastmcp.exceptions import ToolError

from .._annotations import CREATE, DESTRUCTIVE, EDIT, READ_ONLY
from .._mcp import (
    mcp,
    _execution_payload,
    _execute_by_id,
    _execute_raw,
    check_idempotency_key,
    with_args_variable,
)
from .._client import get_async_daz_client, get_scene
from .._errors import handle_dazpy_error, run_tool
from .._validation import validate_scene
from .._guides import GUIDE_NAMES, guide_index, read_guide
from .. import _compat
from .. import _session_stats

# ---------------------------------------------------------------------------
# Module-level state
# ---------------------------------------------------------------------------

_DOCS_FILE = Path(__file__).parent.parent / "dazscript_docs.json"
_DAZSCRIPT_DOCS: dict = {}
try:
    with open(_DOCS_FILE) as f:
        _DAZSCRIPT_DOCS = json.load(f)
except (OSError, json.JSONDecodeError):
    pass



# ---------------------------------------------------------------------------
# Tools — connectivity / execution
# ---------------------------------------------------------------------------


@mcp.tool(tags={"desktop"}, annotations=READ_ONLY)
async def daz_status() -> dict[str, Any]:
    """Check DAZ Studio connectivity and what this Studio supports.

    Returns status, version, ``main_thread_state`` (``modal_blocked``: see
    daz_get_dialog), ``plugin_compatibility`` (versions, upgrade advice) and
    ``capabilities``: Studio version, enabled ``features``, ``limits``,
    ``render_engines``, ``companion_plugins``, ``artifact_roots`` and route counts.
    """
    client = get_async_daz_client()
    try:
        # /health has everything /status has, plus main_thread_state and modal.
        status = await client.health()
    except daz_exc.ServerResponseError as exc:
        if exc.status_code != 404:
            handle_dazpy_error(exc)
        status = await client.status()  # plugin older than /health
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)
    out = {**status, "plugin_compatibility": _compat.summary()}
    try:
        out["capabilities"] = _capabilities_summary(await client.capabilities())
    except daz_exc.DazError as exc:  # older plugin without GET /capabilities
        out["capabilities"] = None
        out["capabilities_note"] = f"capabilities unavailable: {exc}"
    return out


# ---------------------------------------------------------------------------
# Tools — modal dialogs
# ---------------------------------------------------------------------------

_DIALOG_REFUSALS = {
    "NO_MODAL_DIALOG": ("No dialog is open (or it is a native OS dialog, such as a file "
                        "picker, which can't be answered from here)."),
    "DIALOG_CHANGED": "A different dialog is open now. Read it with daz_get_dialog.",
    "DIALOG_BUTTON_UNAVAILABLE": "The dialog has no single enabled button with that label.",
}


def _dialog_client():
    """The async client, refusing a dazpy that predates the dialog API."""
    client = get_async_daz_client()
    if not hasattr(client, "respond_to_dialog"):
        raise ToolError("Dialog tools need a newer dazpy (with AsyncDazClient.dialog) and "
                        "DazScriptServer with GET /dialog. Upgrade the MCP server.")
    return client


@mcp.tool(annotations=READ_ONLY)
async def daz_get_dialog() -> dict[str, Any]:
    """Read the modal dialog DAZ Studio is blocked on, if any.

    While a dialog is open, Studio answers nothing else (other tools fail with
    "waiting on a dialog"). Returns ``{"active": false}`` when none is open,
    otherwise ``title``, ``message``, ``buttons`` (labels to pass to
    daz_respond_to_dialog), ``class_name`` and ``duration_ms``. Native OS
    dialogs such as file pickers are not reported.
    """
    client = _dialog_client()
    try:
        return await client.dialog()
    except Exception as exc:  # pylint: disable=broad-exception-caught
        handle_dazpy_error(exc)
        raise  # unreachable


_RULE_REFUSALS = ("DIALOG_RULE_PROTECTED", "DIALOG_RULE_LIMIT")


def _rules_client():
    """The async client, refusing a dazpy that predates dialog rules (dhu.2)."""
    client = _dialog_client()
    if not hasattr(client, "add_dialog_rule"):
        raise ToolError("Dialog rules need a newer dazpy (with AsyncDazClient.add_dialog_rule) "
                        "and DazScriptServer with /dialog/rules. Upgrade the MCP server.")
    return client


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_respond_to_dialog(button: str, title: str | None = None,
                                remember: bool = False) -> dict[str, Any]:
    """Click a button on the modal dialog DAZ Studio is blocked on.

    Args:
        button: Exact label from the dialog's ``buttons`` (daz_get_dialog, or
            the error that reported the dialog), e.g. ``"No"``.
        title: The dialog's title. Pass it so the click is refused if a
            different dialog has opened since you read it.
        remember: Also save a rule to click ``button`` whenever a dialog with
            this exact ``title`` opens again (needs ``title``). Only for a
            dialog whose answer is always right for this user and can't lose
            work. Rules do nothing until the user ticks "Auto-dismiss known
            dialogs using rules" in the DazScriptServer pane: the result's
            ``rule.enabled`` says whether they fire; if false, tell the user.

    Only answer when the right choice is clear from the task; buttons such as
    "Don't Save" or "Replace" can lose work, so ask the user otherwise. On
    refusal nothing is clicked. Returns ``clicked``, ``title`` and
    ``class_name`` (plus ``rule`` with ``remember``: ``saved`` and
    ``enabled``, or ``saved: false``, a ``reason`` and, when readable,
    ``enabled``); another dialog may open next, so check daz_get_dialog.
    """
    if remember and not (title or "").strip():
        raise ToolError("remember=True needs the dialog's title; nothing was clicked.")
    client = _rules_client() if remember else _dialog_client()
    try:
        result = await client.respond_to_dialog(button, title=title)
    except daz_exc.ServerResponseError as exc:
        hint = _DIALOG_REFUSALS.get(exc.error_code)
        if hint is None:
            handle_dazpy_error(exc)
        detail = f" ({exc.detail})" if exc.detail else ""
        raise ToolError(f"Nothing was clicked. {hint}{detail}") from exc
    except Exception as exc:  # pylint: disable=broad-exception-caught
        handle_dazpy_error(exc)
        raise  # unreachable
    if not remember:
        return result
    try:
        saved = await client.add_dialog_rule(title.strip(), button.strip())
        return {**result, "rule": {"saved": True, "enabled": bool(saved.get("enabled"))}}
    except daz_exc.ServerResponseError as exc:  # protected, limit, or any other refusal
        rule = {"saved": False, "reason": exc.detail or str(exc)}
    except daz_exc.DazError as exc:  # the click stands; report why the rule didn't save
        rule = {"saved": False, "reason": str(exc)}
    # Still say whether existing rules fire, so the model can tell the user.
    try:
        rule["enabled"] = bool((await client.dialog_rules()).get("enabled"))
    except Exception:  # pylint: disable=broad-exception-caught
        pass  # best effort: leave enabled out rather than guess
    return {**result, "rule": rule}


@mcp.tool(annotations=EDIT)
async def daz_dialog_rules(action: Literal["list", "add", "remove"] = "list",
                           title: str | None = None, button: str | None = None) -> dict[str, Any]:
    """List, add or remove dialog auto-dismiss rules.

    A rule is an exact dialog title plus one button label: "when a dialog
    titled Joint Limits opens, click No". Copy both from daz_get_dialog.

    Args:
        action: ``list`` (default), ``add`` (needs ``title`` and ``button``;
            replaces an existing rule for that title) or ``remove`` (needs
            ``title``).
        title: The dialog's exact title.
        button: The button to click, an exact label from the dialog's buttons.

    Only add a rule for a dialog whose answer is always right for this user
    and can't lose work; dialogs about overwriting, missing files or saving
    are refused. Rules do nothing until the user ticks "Auto-dismiss known
    dialogs using rules" in the DazScriptServer pane: check ``enabled`` in the
    result and tell the user if it is false. ``list`` returns ``enabled``,
    ``scope`` (DS4 and DS6 keep separate lists), ``rules``, ``recent``
    (last auto-clicks) and ``auto_dismissed``.
    """
    if action == "add" and not ((title or "").strip() and (button or "").strip()):
        raise ToolError("action='add' needs both title and button (copy them from daz_get_dialog).")
    if action == "remove" and not (title or "").strip():
        raise ToolError("action='remove' needs the rule's title.")
    client = _rules_client()
    try:
        if action == "add":
            return await client.add_dialog_rule(title.strip(), button.strip())
        if action == "remove":
            return await client.remove_dialog_rule(title.strip())
        return await client.dialog_rules()
    except daz_exc.ServerResponseError as exc:
        if exc.error_code in _RULE_REFUSALS:
            raise ToolError(f"Rule not saved. {exc.detail or exc}") from exc
        handle_dazpy_error(exc)
        raise  # unreachable
    except Exception as exc:  # pylint: disable=broad-exception-caught
        handle_dazpy_error(exc)
        raise  # unreachable


def _capabilities_summary(caps: dict[str, Any]) -> dict[str, Any]:
    """The parts of GET /capabilities a model can act on, without the route table."""
    features = caps.get("features") or {}
    engines = caps.get("render_engines") or {}
    return {
        "server": caps.get("server"),
        "studio": caps.get("studio"),
        "features": sorted(k for k, v in features.items() if v is True),
        "limits": caps.get("limits"),
        "render_engines": {k: engines[k] for k in ("selectable", "active_class")
                           if k in engines},
        "companion_plugins": caps.get("companion_plugins") or [],
        "artifact_roots": (caps.get("security") or {}).get("artifact_roots") or [],
        "route_count": len(caps.get("routes") or []),
        "plugin_route_count": len(caps.get("plugin_routes") or []),
    }


@mcp.tool(tags={"desktop"}, annotations=DESTRUCTIVE)
async def daz_execute(
    script: str | None = None,
    args: dict[str, Any] | None = None,
    script_file: str | None = None,
) -> dict[str, Any]:
    """Execute DazScript in DAZ Studio and return its result.

    Pass inline ``script`` or a ``script_file`` on the DAZ Studio machine
    (``getScriptFileName()`` and relative ``include()`` work for files). For
    long work run it as a job instead: daz_submit_script (inline) or
    daz_run_script_job (file).

    Scripts run in the DAZ Studio JavaScript environment. Global objects:
    Scene (DzScene), App (DzApp), MainWindow.

    ⚠️ CRITICAL GOTCHAS - READ BEFORE WRITING SCRIPTS:

    1. ❌ NEVER use Action classes (DzNewCameraAction, DzNewLightAction, etc.)
       They pop modal dialogs and cause TIMEOUTS.
       ✅ Use direct constructors: new DzBasicCamera(), new DzSpotLight()

    2. ❌ NEVER set "Point At" property for camera/light aiming.
       ✅ Use: node.aimAt(new DzVec3(x, y, z))

    3. ✅ A top-level ``return`` is a syntax error. Wrap scripts returning
       values in an IIFE, or end with an expression (its value is the result):
       (function(){ return Scene.getNumNodes(); })()

    4. ✅ Environment node is ALWAYS Scene.getNode(1) - not findNodeByLabel()

    5. ❌ NEVER use MainWindow.menuBar() — not Q_INVOKABLE (undefined on DS6).
       ✅ MainWindow.getActionMgr().findAction("DzERCFreezeAction")
       ✅ mgr.getMenu() walks DzActionMenu (item.label / item.action)
       ✅ new DzERCFreeze() for headless ERC freeze — do not act.trigger()

    6. ❌ NEVER loop setValue() on figure bone rotations (IK/search): each
       costs ~10 ms (corrective morphs); 1000s freeze Studio for minutes.
       ✅ Do the math in JS, then set each rotation once.

    Examples: daz_script_help.

    Args:
        script: DazScript (JavaScript) source code to execute.
        args: Optional JSON object: the ``args`` variable in an inline script,
            ``getArguments()[0]`` in both.
        script_file: Absolute path to a .dsa/.ds file to run instead of ``script``.

    Returns:
        Object with keys: success, result, output (list of print() lines), error.
    """
    if (script is None) == (script_file is None):
        raise ToolError("Pass exactly one of script or script_file")
    if script is not None:
        return await _execute_raw(with_args_variable(script), args)
    try:
        result = await get_async_daz_client().execute_file(script_file, args)
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)
    return _execution_payload(result)


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_execute_file(
    script_file: str,
    args: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deprecated, removed in 0.12.0: use daz_execute(script_file=...)."""
    return await daz_execute(args=args, script_file=script_file)


async def submit_file_job(
    script_file: str,
    args: dict[str, Any] | None = None,
    report_file: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Queue a DazScript file as a background job; returns its request id.

    DAZ Studio loads the file when the job starts, so ``getScriptFileName()``
    and relative ``include()`` keep working. ``report_file`` is a per-job
    JSONL event file whose progress, log tail and output manifest the request
    status/result calls expose.
    """
    try:
        request_id = await get_async_daz_client().execute_file_async_submit(
            script_file, args, report_file=report_file,
            idempotency_key=check_idempotency_key(idempotency_key),
        )
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)
    return {"request_id": request_id, "status": "queued"}


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_execute_file_async(
    script_file: str,
    args: dict[str, Any] | None = None,
    report_file: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Deprecated, removed in 0.12.0: use daz_run_script_job."""
    return await submit_file_job(script_file, args, report_file, idempotency_key)


@mcp.tool(tags={"desktop"}, annotations=READ_ONLY)
async def daz_script_help(topic: str = "overview") -> str:
    """Get DazScript documentation, examples, and best practices.

    Use this tool BEFORE writing DazScript to learn correct patterns and avoid
    common mistakes. Topics cover critical gotchas, working examples, and
    detailed API references.

    Available topics:
    - overview: DazScript environment basics
    - gotchas: Critical mistakes that cause timeouts or incorrect results
    - camera: Camera creation, positioning, and aiming
    - light: Light creation, types, and three-point lighting setup
    - environment: Iray environment settings and lighting modes
    - scene: Scene management (new, save, load, selection)
    - properties: Node properties, transforms, and morphs
    - content: Browsing and loading content from library
    - coordinates: Coordinate system and positioning reference
    - posing: Figure posing, bone hierarchy, morphs vs poses, rotation gotchas
    - morphs: Morph discovery, searching, value ranges, and management
    - hierarchy: Scene hierarchy, parent-child relationships, parenting operations
    - interaction: Multi-character interaction, look-at mechanics, world-space posing
    - batch: Batch operations for efficient multi-node/multi-property modifications
    - viewport: Viewport and camera control, positioning, framing, presets
    - animation: Animation system, keyframing, timeline control, rendering animations
    - rendering: Advanced rendering control, multi-camera, batch rendering, animation export
    - guides: list the bundled agent guides; guide:<name> returns one
      (actors, cinema, daz_studio, dazscript, recipe, scene)

    Args:
        topic: Documentation topic to retrieve (default: "overview")

    Returns:
        Formatted documentation with examples for the requested topic.
    """
    if topic == "guides":
        return guide_index()
    if topic.startswith("guide:"):
        try:
            return read_guide(topic.split(":", 1)[1])
        except KeyError:
            return (
                f"Unknown topic: '{topic}'\n\nAvailable guides: "
                + ", ".join(f"guide:{name}" for name in GUIDE_NAMES)
            )
    if topic not in _DAZSCRIPT_DOCS:
        available = ", ".join(sorted(_DAZSCRIPT_DOCS.keys()))
        return f"Unknown topic: '{topic}'\n\nAvailable topics: {available}"

    doc = _DAZSCRIPT_DOCS[topic]
    title = doc.get("title", topic.title())
    content = doc.get("content", "No content available.")

    return f"# {title}\n\n{content}"


@mcp.tool(annotations=READ_ONLY)
async def daz_find_actions(
    query: str,
    max_results: int = 30,
) -> dict[str, Any]:
    """Search DAZ Studio actions without walking Qt menus.

    ``MainWindow.menuBar()`` is not scriptable (not Q_INVOKABLE). Use this
    instead of guessing menu APIs. Searches ``DzActionMgr`` by className,
    simpleText, description, defaultMenu, and actionGroup.

    Does **not** trigger actions — many ``Dz*Action`` classes open modal
    dialogs and time out the script server.

    Args:
        query: Case-insensitive substring (e.g. ``"ERC Freeze"``,
            ``"DzERCFreezeAction"``, ``"Transfer Utility"``).
        max_results: Cap on returned matches (default 30, max 100).

    Returns:
        Dict with query, count, scanned, truncated, and
        matches[{className, simpleText, description, defaultMenu, actionGroup}].
    """
    # Stays on its registered script: dazpy has no DzActionMgr API, and this
    # is read-only discovery (it never triggers an action).
    return await _execute_by_id(
        "vangard-find-actions",
        {"query": query, "maxResults": max_results},
    )


# ---------------------------------------------------------------------------
# Tools — property operations
# ---------------------------------------------------------------------------


@mcp.tool(annotations=EDIT)
async def daz_batch_set_properties(
    operations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Set multiple properties on one or more nodes in a single call.

    Executes multiple property-setting operations with individual error handling.
    Failed operations don't abort the entire batch - each operation returns
    success status and error details.

    Args:
        operations: List of operation objects, each containing:
            - nodeLabel (str): Display label of the node
            - propertyName (str): Property label or internal name
            - value (float): New value for the property

    Returns:
      - results: Array of result objects with success, node, property, value, error
      - successCount: Number of successful operations
      - failureCount: Number of failed operations
      - total: Total number of operations attempted

    Note:
        This is significantly more efficient than calling daz_set_property
        individually for each operation. All operations execute in a single
        script call to DAZ Studio.
    """
    ops = []
    for i, op in enumerate(operations):
        if not isinstance(op, dict) or not {"nodeLabel", "propertyName", "value"} <= op.keys():
            raise ToolError(
                f"operations[{i}] needs nodeLabel, propertyName and value; got {op!r}")
        ops.append((op["nodeLabel"], op["propertyName"], op["value"]))

    def _run() -> dict[str, Any]:
        results = []
        for (node_label, _prop, _value), r in zip(ops, get_scene().set_numeric_properties(ops)):
            if r.ok:
                results.append({"success": True, "node": r.node, "property": r.property,
                                "value": r.value})
            else:
                results.append({"success": False, "node": node_label, "error": r.error})
        ok = sum(1 for r in results if r["success"])
        return {"results": results, "successCount": ok, "failureCount": len(results) - ok,
                "total": len(results)}

    return await run_tool(_run)


@mcp.tool(annotations=READ_ONLY)
async def daz_inspect_properties(
    node_label: str,
    property_type: str = "all",
) -> dict[str, Any]:
    """List all properties on a node with their types, values, and constraints.

    Use this to discover what properties are available on a node before
    using daz_set_property. Much more reliable than guessing property names.

    Args:
        node_label: Display label of the node
        property_type: Filter type — one of:
            "all"       - all properties
            "numeric"   - all numeric (float/bool) properties
            "transform" - XTranslate/YTranslate/ZTranslate/XRotate/YRotate/ZRotate/Scale
            "morph"     - numeric properties that are not transforms
            "bool"      - boolean properties only
            "string"    - string properties only

    Returns:
        {
            "node": "Spotlight 1",
            "properties": [
                {
                    "label": "Luminous Flux (Lumen)",
                    "name": "Flux",
                    "type": "DzFloatProperty",
                    "value": 1500.0,
                    "min": 0.0,
                    "max": 100000.0,
                    "path": "Light/Photometrics",
                    "is_animatable": true
                }
            ],
            "count": 45
        }
    """
    kinds = ("all", "numeric", "transform", "morph", "bool", "string")
    if property_type not in kinds:
        raise ToolError(f"property_type must be one of {', '.join(kinds)}; got {property_type!r}")

    def _run() -> dict[str, Any]:
        node = get_scene().resolve_node(node_label)
        props = [{"label": d.label, "name": d.name, "type": d.type, "value": d.value,
                  "min": d.min, "max": d.max, "path": d.path, "is_animatable": d.is_animatable}
                 for d in node.property_details(property_type)]
        return {"node": node.describe().label, "properties": props, "count": len(props)}

    return await run_tool(_run)


@mcp.tool(annotations=READ_ONLY)
async def daz_get_property_metadata(
    node_label: str,
    property_name: str,
) -> dict[str, Any]:
    """Get detailed metadata for a single named property on a node.

    Accepts either the display label (e.g. "Luminous Flux (Lumen)") or the
    internal name (e.g. "Flux"). Use this to validate a value is within
    min/max range before setting it.

    Args:
        node_label: Display label of the node
        property_name: Property label or internal name

    Returns:
        {
            "label": "Luminous Flux (Lumen)",
            "name": "Flux",
            "type": "DzFloatProperty",
            "current_value": 1500.0,
            "default_value": 1500.0,
            "min": 0.0,
            "max": 100000.0,
            "is_animatable": true,
            "path": "Light/Photometrics",
            "node": "Spotlight 1"
        }
    """
    def _run() -> dict[str, Any]:
        node = get_scene().resolve_node(node_label)
        try:
            d = node.property_detail(property_name)
        except daz_exc.PropertyNotFoundError as e:
            raise ToolError(f"Property not found: {property_name} on {node_label}") from e
        return {"label": d.label, "name": d.name, "type": d.type, "current_value": d.value,
                "default_value": d.default, "min": d.min, "max": d.max,
                "is_animatable": d.is_animatable, "path": d.path,
                "node": node.describe().label}

    return await run_tool(_run)


# ---------------------------------------------------------------------------
# Tools — script / scene validation
# ---------------------------------------------------------------------------

@mcp.tool(tags={"desktop"}, annotations=READ_ONLY)
async def daz_validate_script(script: str) -> dict[str, Any]:
    """Check a DazScript string for known anti-patterns before execution.

    Performs static analysis only — no script is sent to DAZ Studio.
    Returns errors for known crash/timeout patterns and warnings for
    deprecated or error-prone usage.

    Args:
        script: DazScript (JavaScript) source code to validate

    Returns:
        {
            "valid": false,
            "errors": [
                {
                    "line": 3,
                    "pattern": "DzNewCameraAction",
                    "message": "Action classes pop modal dialogs and cause timeouts",
                    "suggestion": "Use: var cam = new DzBasicCamera(); Scene.addNode(cam);"
                }
            ],
            "warnings": [...],
            "suggestions": [...]
        }
    """
    lines = script.splitlines()
    errors = []
    warnings_list = []
    suggestions = []

    anti_patterns = [
        # (regex_fragment, is_error, message, suggestion)
        (
            "DzNewCameraAction",
            True,
            "Action classes pop modal dialogs and cause timeouts",
            "Use: var cam = new DzBasicCamera(); Scene.addNode(cam);",
        ),
        (
            "DzNewLightAction",
            True,
            "Action classes pop modal dialogs and cause timeouts",
            "Use: var light = new DzSpotLight(); Scene.addNode(light);",
        ),
        (
            r'findProperty\s*\(\s*["\']Point At["\']',
            True,
            "'Point At' property does not link nodes correctly via setValue",
            "Use: node.aimAt(new DzVec3(x, y, z));",
        ),
        (
            r"DzFileInfo\s*\(",
            True,
            "DzFileInfo constructor is not available in the scripting environment",
            "Use DzDir or App.getContentMgr() for file operations",
        ),
        (
            r"^\s*return\s",
            True,
            "Bare top-level return is not allowed in DazScript",
            "Wrap the script in an IIFE: (function(){ return ...; })()",
        ),
        (
            r"getElementID\s*\(",
            False,
            "node.getElementID() is not a method — elementID is a property",
            "Use: node.elementID  (not node.getElementID())",
        ),
        (
            r"setImageSize\s*\(",
            False,
            "setImageSize() is not reliably exposed in DazScript",
            "Set image dimensions in DAZ Studio UI instead",
        ),
        (
            r"Scene\.findNode\s*\(",
            False,
            "Scene.findNode() matches by internal name; multiple nodes can share a name",
            "Prefer Scene.findNodeByLabel() for unique label-based lookup",
        ),
    ]

    has_iife = "(function()" in script or "(function (" in script

    for line_idx, line in enumerate(lines, start=1):
        for pattern, is_error, message, suggestion in anti_patterns:
            if re.search(pattern, line):
                entry = {
                    "line": line_idx,
                    "pattern": pattern,
                    "message": message,
                    "suggestion": suggestion,
                }
                if is_error:
                    errors.append(entry)
                else:
                    warnings_list.append(entry)

    if "return" in script and not has_iife:
        suggestions.append(
            "Script uses 'return' but is not wrapped in an IIFE — "
            "wrap in (function(){ ... })() to return values to the caller"
        )

    if "Scene.getNumNodes()" in script:
        suggestions.append(
            "Avoid iterating all nodes via getNumNodes() — scenes can have 3000+ nodes. "
            "Use Scene.findNodeByLabel(), getNumSkeletons(), getNumCameras(), or "
            "getNumLights() instead"
        )

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings_list,
        "suggestions": suggestions,
    }


@mcp.tool(annotations=READ_ONLY)
async def daz_validate_scene() -> dict[str, Any]:
    """Validate the current scene for common issues before rendering.

    Checks:
    - Character/figure bounding box collisions (top-level figures only)
    - Whether anything lights the render (lights, environment dome/sun, camera
      headlamp; dazpy ``DazScene.check``), and single-light scenes
    - Whether each figure is in the active viewport camera's frame
    - Camera presence
    - Empty scene (no figures)

    Issue/warning ``type`` is ``collision``, a dazpy check code (``no_light``,
    ``no_subject_in_frame``, ``subject_out_of_frame``,
    ``subject_not_in_frame``), ``poor-lighting``, ``no-camera`` or
    ``no-figures``. ``findings`` holds the raw dazpy check findings.

    Returns a score (0-100) and breakdown by category, plus actionable
    suggestions for any issues found.

    Returns:
        {
            "valid": true,
            "issues": [
                {
                    "type": "collision",
                    "severity": "high",
                    "nodes": ["Alice", "Bob"],
                    "description": "Alice and Bob bounding boxes overlap by ~15 cm",
                    "suggestion": "Move one character away to resolve interpenetration"
                }
            ],
            "warnings": [...],
            "score": 75,
            "score_breakdown": {
                "lighting": 100,
                "collision": 30,
                "camera": 100,
                "figures": 100
            },
            "summary": {
                "figures": 2,
                "cameras": 1,
                "lights": 3,
                "lit": true
            },
            "findings": [...]
        }
    """
    return await run_tool(lambda: validate_scene(get_scene()))


# ---------------------------------------------------------------------------
# Tools — scene events
# ---------------------------------------------------------------------------


@mcp.tool(annotations=READ_ONLY)
async def daz_wait_for_scene_event(
    event_types: list[str],
    timeout_seconds: int = 30,
) -> dict[str, Any]:
    """Wait for one of the specified scene events via the server's SSE stream.

    Opens a Server-Sent Events connection and returns as soon as any of the
    requested event types fires, or raises ToolError if the timeout is reached.

    Common use-cases:
    - Wait for a render to finish: event_types=["render.finished"]
    - Detect when a file load completes: event_types=["scene.loaded"]
    - Detect any scene or render completion: event_types=["render.finished", "scene.loaded"]

    Available event types (from daz-script-server):
        render.started, render.finished, render.progress,
        scene.loaded, scene.saved,
        node.added, node.removed, node.renamed,
        selection.primary_changed,
        time.changed,
        playback.started, playback.stopped,
        light.added, light.removed,
        camera.added, camera.removed,
        skeleton.added, skeleton.removed

    The filter query param is derived automatically from the event type prefixes
    (e.g. ["render.finished", "scene.loaded"] → ?filter=render,scene).

    Args:
        event_types: One or more event type strings to wait for.
        timeout_seconds: Maximum seconds to wait before raising ToolError (default 30).

    Returns:
        The first matching SSE event dict, e.g.:
        {"type": "render.finished", "ts": "2026-01-01T12:00:00Z", "data": {...}}
    """
    if not event_types:
        raise ToolError("event_types must not be empty")

    event_types_set = set(event_types)
    categories = list({t.split(".")[0] for t in event_types})
    client = get_async_daz_client()

    async def _listen() -> dict[str, Any] | None:
        async for _, event in client.stream_scene_events(
            sorted(categories), stream_timeout=float(timeout_seconds + 5)
        ):
            if event.get("type") in event_types_set:
                return event
        return None

    try:
        result = await asyncio.wait_for(_listen(), timeout=float(timeout_seconds))
    except asyncio.TimeoutError as exc:
        raise ToolError(
            f"Timeout: none of {event_types} fired within {timeout_seconds}s"
        ) from exc
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)

    if result is None:
        raise ToolError(
            f"SSE stream closed before any of {event_types} was received"
        )
    return result


# ---------------------------------------------------------------------------
# Tools — intelligence / meta
# ---------------------------------------------------------------------------


@mcp.tool(annotations=CREATE)
async def daz_auto_improve_scene() -> dict[str, Any]:
    """Automatically validate the scene and attempt to fix common issues."""
    validation = await run_tool(lambda: validate_scene(get_scene()))
    fixed = []
    if any(i["type"] == "no_light" for i in validation["issues"]):
        def _add_light() -> None:
            light = get_scene().create_light("distant")
            light.label = "Auto Light"
        await run_tool(_add_light)
        fixed.append("Added missing light")
    return {"validation": validation, "fixed": fixed, "count": len(fixed)}


@mcp.tool(tags={"default"}, annotations=READ_ONLY)
async def daz_get_performance_stats(reset: bool = False) -> dict[str, Any]:
    """Where this session's time went: per-tool timings, ``response_bytes`` and
    ``gap_before_ms`` (approximate, see ``notes``), tool time (``tool_busy_s``)
    versus between calls (``between_calls_s``) and a ``timeline``, since server
    start or the last reset.

    Args:
        reset: Return the stats, then clear them, to time one task on its own.
    """
    stats = _session_stats.performance_stats()
    if reset:
        _session_stats.reset()
        stats["reset"] = True
    return stats


@mcp.tool(tags={"desktop"}, annotations=READ_ONLY)
async def daz_explain_last_error() -> dict[str, Any]:
    """Explain the most recent tool error in this session and how to fix it.

    Returns ``last_error`` (``tool``, ``error_type``, ``message``, ``arguments``
    and ``at``, or null when no tool has failed yet) and ``hints``: fixes for
    the kind of error it was. With no error yet, ``hints`` lists the common
    errors and their fixes.
    """
    error = _session_stats.last_error()
    if error is None:
        return {
            "last_error": None,
            "hints": [hint for _, hint in _session_stats.ERROR_HINTS],
        }
    hints = _session_stats.hints_for(error["message"]) or [
        "No known cause matched. Read the message: a DazScript error names the "
        "line; a dazpy error names the node or property it couldn't use."
    ]
    return {"last_error": error, "hints": hints}
