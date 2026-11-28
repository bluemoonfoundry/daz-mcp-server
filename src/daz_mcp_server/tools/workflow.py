"""Small task-oriented facade for ordinary model-driven DAZ work.

The detailed tools in the sibling modules remain the expert API.  This module
provides the stable workflow boundary advertised by the default MCP profile.
"""
from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import dazpy.exceptions as daz_exc
from fastmcp.exceptions import ToolError
from fastmcp.utilities.types import File, Image
from mcp.types import (
    BlobResourceContents,
    EmbeddedResource,
    ImageContent,
    TextResourceContents,
)
from pydantic import AnyUrl

from .._annotations import DESTRUCTIVE, EDIT, READ_ONLY
from .. import _compat
from .._client import get_async_daz_client
from .._errors import handle_dazpy_error
from .._guides import guide_index, read_guide
from .._profile import DOMAINS, PROFILE_TAGS, tagged_tool_names
from .._mcp import _execute_raw, check_idempotency_key, mcp, with_args_variable
from .render import (
    OBSERVE_WAIT_SECONDS,
    daz_cancel_request,
    daz_get_request_result,
    daz_get_request_status,
)
from .scene import daz_scene_info
from .utility import daz_execute_file_async, daz_script_help


_DEFAULT_TAG = {"default"}
_DESKTOP_TAG = {"desktop"}
_IMAGE_SUFFIXES = {".bmp", ".gif", ".jpeg", ".jpg", ".png", ".webp"}

# A script file name: letters, digits, "_" and "-", starting with a letter or
# digit, optionally ending in .dsa / .ds. No path separators, so a name can
# never leave the scripts folder.
_SCRIPT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}(\.dsa|\.ds)?$", re.IGNORECASE)

# Runs inside DAZ Studio: writes args.content to <Studio temp>/daz-mcp-scripts/
# <args.file_name>. The content arrives as a job argument, never spliced into
# this source, so any script text is written byte for byte.
_WRITE_SCRIPT_JS = """(function () {
    var args = getArguments()[0];
    var base = App.getTempPath();
    var dir = base + "/daz-mcp-scripts";
    if (!new DzDir(dir).exists() && !new DzDir(base).mkpath("daz-mcp-scripts"))
        return {error: "cannot create the scripts folder " + dir};
    var path = dir + "/" + args.file_name;
    var file = new DzFile(path);
    if (!file.open(DzFile.WriteOnly | DzFile.Truncate))
        return {error: "cannot open " + path + " for writing"};
    file.write(args.content);
    file.close();
    return {path: path, bytes: new DzFileInfo(path).size()};
})()"""


@mcp.tool(tags=_DEFAULT_TAG, annotations=READ_ONLY)
async def daz_inspect_scene() -> dict[str, Any]:
    """Inspect the open scene before choosing or running a script job.

    Returns the scene file, selected node, figures, cameras, lights, and node
    count.  Use the ``daz://help/{topic}`` resource for static DazScript help.
    When the Daz Studio plugin is too old for this server, the result also has
    ``plugin_compatibility`` with upgrade advice.
    """
    info = await daz_scene_info()
    if _compat.incompatible_note() is not None and isinstance(info, dict):
        info = {**info, "plugin_compatibility": _compat.summary()}
    return info


@mcp.tool(tags=_DEFAULT_TAG, annotations=EDIT)
async def daz_observe_job(
    request_id: str,
    action: Literal["status", "result", "cancel"] = "status",
    wait: bool = True,
    timeout_seconds: int = OBSERVE_WAIT_SECONDS,
) -> dict[str, Any]:
    """Observe, collect, or cancel one asynchronous DAZ job.

    ``status`` is non-blocking and includes live structured observations.
    ``result`` waits up to ``timeout_seconds`` (default 25) for the terminal
    response; a job still running then comes back with ``done: false`` and
    keeps running, so call ``result`` again. ``cancel`` stops a queued job or
    requests cancellation of running work.
    """
    if action == "status":
        return await daz_get_request_status(request_id)
    if action == "result":
        return await daz_get_request_result(request_id, wait, timeout_seconds)
    return await daz_cancel_request(request_id)


@mcp.tool(tags=_DEFAULT_TAG, annotations=DESTRUCTIVE)
async def daz_run_script_job(
    script_file: str,
    parameters: dict[str, Any] | None = None,
    report_file: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Run a .dsa/.ds script file through the asynchronous job boundary.

    This is the escape hatch for any file-backed work a recipe cannot express.
    The file must be a ``.dsa`` or ``.ds`` file on the DAZ Studio machine; it
    reads ``parameters`` through ``getArguments()[0]``. Pass a unique
    ``report_file`` (JSONL) so ``daz_observe_job`` can show structured
    progress, logs and an output manifest. Poll the returned request with
    ``daz_observe_job``. Pass an ``idempotency_key`` (1-255 printable ASCII,
    no spaces) to make a retry of a timed-out call return the original job
    instead of queuing a second one.
    """
    suffix = Path(script_file).suffix.lower()
    if suffix not in {".ds", ".dsa"}:
        raise ToolError("A script job file must be a .dsa or .ds file")
    return await daz_execute_file_async(script_file, parameters, report_file,
                                        idempotency_key=idempotency_key)


# Largest file returned inline; a bigger one (a 4K EXR, a frame sequence's
# video) would flood the model's context. Ask for a thumbnail instead.
_MAX_INLINE_BYTES = 20 * 1024 * 1024


def _select_artifact(outputs: list[dict[str, Any]], artifact: int | str,
                     request_id: str) -> dict[str, Any]:
    """The manifest entry *artifact* names: an index, artifact_id, path or label."""
    if not outputs:
        raise ToolError(f"Job {request_id} has not declared any artifacts")
    if isinstance(artifact, int):
        if artifact < 0 or artifact >= len(outputs):
            raise ToolError(
                f"Artifact index {artifact} is outside the manifest range "
                f"0..{len(outputs) - 1}"
            )
        return outputs[artifact]
    for item in outputs:
        if artifact in (item.get("artifact_id"), item.get("path"), item.get("label")):
            return item
    names = ", ".join(str(o.get("label") or o.get("filename") or o.get("path")) for o in outputs)
    raise ToolError(f"Artifact is not in job {request_id}'s manifest: {artifact} "
                    f"(declared: {names})")


def _content(data: bytes, mime: str, filename: str) -> Any:
    """MCP image content for an image, else an embedded resource."""
    if mime.startswith("image/"):
        return ImageContent(type="image", data=base64.b64encode(data).decode(), mimeType=mime)
    uri = AnyUrl("file:///" + quote(filename or "artifact"))
    if mime.startswith("text/") or mime in {"application/json", "application/xml"}:
        resource: Any = TextResourceContents(uri=uri, mimeType=mime,
                                             text=data.decode("utf-8", "replace"))
    else:
        resource = BlobResourceContents(uri=uri, mimeType=mime,
                                        blob=base64.b64encode(data).decode())
    return EmbeddedResource(type="resource", resource=resource)


async def _fetch_local(request_id: str, artifact: int | str) -> Any:
    """Read a manifest file from the MCP host's disk: for plugins without /artifacts."""
    status = await daz_get_request_status(request_id)
    observation = status.get("observation") or {}
    outputs = (observation.get("output_manifest") or {}).get("outputs") or []
    selected = _select_artifact(outputs, artifact, request_id)
    path_text = selected.get("path")
    if not isinstance(path_text, str) or not path_text:
        raise ToolError("The selected artifact has no usable path")
    path = Path(path_text)
    if not path.is_file():
        raise ToolError(
            "This DAZ Studio plugin has no /artifacts route and the artifact is not "
            f"readable from the MCP host: {path_text}. Upgrade the plugin, or run "
            "the MCP server on the DAZ Studio machine."
        )
    if path.suffix.lower() in _IMAGE_SUFFIXES or selected.get("kind") == "image":
        return Image(path=path)
    return File(path=path)


@mcp.tool(tags=_DEFAULT_TAG, annotations=READ_ONLY)
async def daz_fetch_artifact(
    request_id: str,
    artifact: int | str = 0,
    thumbnail: int | None = None,
) -> Any:
    """Fetch one file declared by a job's output manifest.

    Select by zero-based manifest index, ``artifact_id``, exact path, or output
    label. Render jobs declare their output images too. The file is downloaded
    through DAZ Studio's server, so the MCP process need not run on the DAZ
    machine. Images are returned as MCP image content; other files as embedded
    resources (up to 20 MB). ``thumbnail`` (16-1024) returns a scaled PNG of an
    image artifact, longest edge in pixels: a cheap preview of a large render.
    Arbitrary paths are not accepted: the file must have been declared by this
    job and lie in the server's allowed artifact folders.
    """
    if thumbnail is not None and not 16 <= thumbnail <= 1024:
        raise ToolError(f"thumbnail must be 16-1024 pixels; got {thumbnail}")
    client = get_async_daz_client()
    try:
        listing = await client.list_artifacts(request_id)
    except daz_exc.ServerResponseError as exc:
        if exc.error_code == "ROUTE_NOT_FOUND" and thumbnail is None:
            return await _fetch_local(request_id, artifact)
        if exc.status_code == 404:
            raise ToolError(f"Job {request_id} is unknown to DAZ Studio (artifacts expire "
                            "with the job after an hour)") from exc
        handle_dazpy_error(exc)
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)

    entry = _select_artifact(listing.get("artifacts") or [], artifact, request_id)
    name = entry.get("filename") or Path(str(entry.get("path", ""))).name
    if not entry.get("available", True):
        raise ToolError(
            f"DAZ Studio will not serve {entry.get('path')}: the file is missing or "
            "outside the server's allowed artifact folders (security.artifact_roots "
            "in /capabilities; configurable in the DazScriptServer pane)."
        )
    try:
        if thumbnail is not None:
            if entry.get("thumbnail_supported") is False:
                raise ToolError(f"DAZ Studio cannot make a thumbnail of {name}")
            data = await client.get_artifact_thumbnail(request_id, entry["artifact_id"],
                                                       thumbnail)
            return _content(data, "image/png", name)
        size = entry.get("size")
        if isinstance(size, int) and size > _MAX_INLINE_BYTES:
            hint = (" Pass thumbnail=512 for a preview." if entry.get("thumbnail_supported")
                    else "")
            raise ToolError(f"{name} is {size / 1048576:.0f} MB, over the 20 MB inline "
                            f"limit.{hint} It is at {entry.get('path')} on the DAZ machine.")
        data = await client.download_artifact(request_id, entry["artifact_id"])
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)
    mime = entry.get("content_type") or "application/octet-stream"
    return _content(data, mime, name)


@mcp.tool(tags=_DESKTOP_TAG, annotations=DESTRUCTIVE)
async def daz_submit_script(
    script: str,
    parameters: dict[str, Any] | None = None,
    report_file: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Queue inline DazScript as a background job and return immediately.

    Use this for long work (renders, simulations, sweeps) when you have the
    script text but no file on the DAZ Studio machine. ``parameters`` is
    available in the script as ``args`` (and ``getArguments()[0]``). A
    top-level ``return`` is a syntax error: wrap the script in an IIFE or end
    it with an expression, whose value becomes the job's result. Poll the
    returned request with ``daz_observe_job``. For short calls whose result you
    want back at once, use ``daz_execute``. A script that needs
    ``getScriptFileName()`` or relative ``include()`` must be saved first with
    ``daz_write_script`` and run with ``daz_run_script_job``. An
    ``idempotency_key`` (1-255 printable ASCII, no spaces) makes a retry with
    the same script and parameters return the original job.
    """
    if not script.strip():
        raise ToolError("The script is empty")
    try:
        request_id = await get_async_daz_client().execute_async_submit(
            with_args_variable(script), parameters, report_file=report_file,
            idempotency_key=check_idempotency_key(idempotency_key),
        )
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)
    return {"request_id": request_id, "status": "queued"}


@mcp.tool(tags=_DESKTOP_TAG, annotations=DESTRUCTIVE)
async def daz_write_script(name: str, script: str) -> dict[str, Any]:
    """Save DazScript as a file on the DAZ Studio machine and return its path.

    DAZ Studio itself writes the file, into ``daz-mcp-scripts`` under its temp
    folder, so this works even when you cannot write files on that machine
    (for example from Claude Desktop). Pass the returned ``path`` to
    ``daz_run_script_job``. ``name`` is a plain file name
    (letters, digits, ``_`` and ``-``, up to 64 characters); ``.dsa`` is added
    unless it ends in ``.dsa`` or ``.ds``. Writing the same name again replaces
    the file. The file is saved exactly as given: inside it, read job
    parameters with ``getArguments()[0]`` (a file has no ``args`` variable),
    and end with an expression rather than a top-level ``return``.
    """
    if not _SCRIPT_NAME.match(name or ""):
        raise ToolError(
            "The script name must be 1-64 letters, digits, '_' or '-' (starting "
            "with a letter or digit), optionally ending in .dsa or .ds; got "
            f"{name!r}"
        )
    file_name = name if name.lower().endswith((".dsa", ".ds")) else f"{name}.dsa"
    payload = await _execute_raw(_WRITE_SCRIPT_JS, {"file_name": file_name, "content": script})
    result = payload.get("result")
    if not payload.get("success") or not isinstance(result, dict):
        raise ToolError(f"DAZ Studio could not write {file_name}: {payload.get('error')}")
    if result.get("error"):
        raise ToolError(f"DAZ Studio could not write {file_name}: {result['error']}")
    return {"path": result.get("path"), "bytes": result.get("bytes")}


@mcp.resource("daz://help/{topic}")
async def daz_help_resource(topic: str) -> str:
    """Read static DazScript guidance without adding another visible tool."""
    return await daz_script_help(topic)


@mcp.resource("daz://guides")
def daz_guides_resource() -> str:
    """List the bundled agent guides (read one at daz://guide/{name})."""
    return guide_index()


@mcp.resource("daz://guide/{name}")
def daz_guide_resource(name: str) -> str:
    """Read one bundled agent guide: actors, cinema, daz_studio, dazscript, recipe, scene."""
    return read_guide(name)


def _code_list(names: list[str]) -> str:
    return ", ".join(f"`{name}`" for name in names)


@mcp.resource("daz://profiles")
def daz_profiles_resource() -> str:
    """Describe the compact, desktop and expert MCP profiles."""
    compact = tagged_tool_names(next(iter(PROFILE_TAGS["compact"])))
    desktop_extra = [n for n in tagged_tool_names("desktop") if n not in compact]
    recipe_tools = [n for n in compact if n.startswith("daz_recipe_")]
    return (
        f"The default compact profile exposes {len(compact)} tools: "
        f"{_code_list(compact)}. The job tools inspect the scene, run and observe "
        "script jobs and fetch artifacts; `daz_preview` is a quick look (a "
        f"viewport render returned as an image); the {len(recipe_tools)} "
        "recipe tools (validate, plan, apply, observe, render) are the "
        "declarative way to build a scene (see daz://guide/recipe and the "
        "daz://recipe/schema resource).\n\n"
        "Set DAZ_MCP_PROFILE=desktop for clients that cannot write files on the "
        "DAZ Studio machine, such as Claude Desktop. It keeps every compact tool "
        "and adds direct scripting (`daz_execute` runs DazScript and returns its "
        "result, `daz_submit_script` queues inline DazScript as a job, and "
        "`daz_write_script` has DAZ Studio save a .dsa file and returns its path "
        "for `daz_run_script_job`), read-only scene tools and `daz_undo`. Its "
        f"{len(desktop_extra)} extra tools: {_code_list(desktop_extra)}.\n\n"
        "Add tool domains after a comma to get only the detailed tools a task "
        "needs, e.g. DAZ_MCP_PROFILE=desktop,render,camera. Domains: "
        f"{', '.join(DOMAINS)}.\n\n"
        "Set DAZ_MCP_PROFILE=expert to expose the full low-level DAZ operation "
        "catalogue (about 65k tokens of tool descriptions). Worked examples for "
        "those tools are in daz://guide/tool_examples."
    )
