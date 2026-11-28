"""Shared FastMCP instance, lifespan, and DazScriptServer execution helpers.

All tool modules import ``mcp`` from here to register ``@mcp.tool()`` functions
without creating circular imports with ``server.py``.
"""
from __future__ import annotations

import re
from contextlib import asynccontextmanager
from importlib.metadata import version as _package_version
from typing import Any

import httpx
from dazpy.aio import AsyncDazClient
import dazpy.exceptions as daz_exc
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from ._client import (
    CONTENT_BROWSER_URL,
    DAZ_TIMEOUT,
    close_daz_client,
    daz_client_options,
    get_async_daz_client,
    set_async_daz_client,
    set_content_browser_client,
)
from . import _compat
from ._session_stats import SessionStatsMiddleware
from ._errors import handle_dazpy_error
from ._registry import _register_scripts


# ---------------------------------------------------------------------------
# Execute helpers — used by all tool modules
# ---------------------------------------------------------------------------

def _execution_payload(result: Any) -> dict[str, Any]:
    """Preserve the public diagnostic shape for any dazpy execution result."""
    return {
        "success": result.success,
        "result": result.value,
        "output": result.output,
        "error": result.error or None,
        "request_id": result.request_id,
        "duration_ms": result.duration_ms,
    }


# The plugin passes a request's ``args`` only through ``getArguments()[0]``; it
# defines no ``args`` variable. Model-facing script tools document one, so they
# prepend this on the script's first line (no newline: error line numbers in a
# script stay where the model wrote them).
ARGS_PRELUDE = "var args = getArguments()[0]; "


def with_args_variable(script: str) -> str:
    """``script`` with an ``args`` variable bound to its arguments."""
    return ARGS_PRELUDE + script


# The server's Idempotency-Key rule: 1-255 printable ASCII, no spaces.
_IDEMPOTENCY_KEY = re.compile(r"^[!-~]{1,255}$")


def check_idempotency_key(key: str | None) -> str | None:
    """Return *key* (None stays None), or raise a ToolError if the server would reject it."""
    if key is not None and not _IDEMPOTENCY_KEY.match(key):
        raise ToolError(
            "idempotency_key must be 1-255 printable ASCII characters with no spaces; "
            f"got {key!r}"
        )
    return key


async def _execute_raw(script: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute inline source through dazpy and preserve the diagnostic shape."""
    try:
        result = await get_async_daz_client().execute(script, args)
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)
    return _execution_payload(result)


async def _execute(script: str, args: dict[str, Any] | None = None) -> Any:
    """Execute inline DazScript and unwrap its result value."""
    data = await _execute_raw(script, args)
    return data.get("result")


async def _execute_by_id(script_id: str, args: dict[str, Any] | None = None) -> Any:
    """Call a registered script by ID; re-registers once on 404 (DAZ Studio restart)."""
    client = get_async_daz_client()
    try:
        result = await client.execute_registered(script_id, args)
    except daz_exc.ServerResponseError as exc:
        if exc.status_code != 404:
            handle_dazpy_error(exc)
        await _register_scripts(client)
        try:
            result = await client.execute_registered(script_id, args)
        except daz_exc.DazError as retry_exc:
            handle_dazpy_error(retry_exc)
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)
    return result.value


async def _execute_by_id_async(
    script_id: str,
    args: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Submit a registered script for async execution; returns immediately with request_id."""
    client = get_async_daz_client()
    try:
        request_id = await client.execute_registered_async_submit(script_id, args)
    except daz_exc.ServerResponseError as exc:
        if exc.status_code != 404:
            handle_dazpy_error(exc)
        await _register_scripts(client)
        try:
            request_id = await client.execute_registered_async_submit(script_id, args)
        except daz_exc.DazError as retry_exc:
            handle_dazpy_error(retry_exc)
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)
    return {"request_id": request_id, "status": "queued"}


async def _execute_render(params: dict[str, Any],
                          idempotency_key: str | None = None) -> dict[str, Any]:
    """Submit a render through dazpy's typed protocol surface."""
    check_idempotency_key(idempotency_key)
    try:
        return await get_async_daz_client().render_submit(
            params["output_path"],
            width=params.get("width", 0),
            height=params.get("height", 0),
            camera=params.get("camera", ""),
            engine=params.get("engine", ""),
            iray_samples=params.get("iray_samples", 0),
            idempotency_key=idempotency_key,
        )
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)


async def _execute_render_batch(body: dict[str, Any],
                                idempotency_key: str | None = None) -> dict[str, Any]:
    """Submit a render batch through dazpy's typed protocol surface."""
    check_idempotency_key(idempotency_key)
    try:
        return await get_async_daz_client().render_batch_submit(
            body["variants"], body.get("base"), idempotency_key=idempotency_key
        )
    except daz_exc.DazError as exc:
        handle_dazpy_error(exc)


# ---------------------------------------------------------------------------
# Lifespan and shared FastMCP instance
# ---------------------------------------------------------------------------

@asynccontextmanager
async def _lifespan(server: FastMCP):  # pylint: disable=unused-argument
    # `server` is required by FastMCP's lifespan callback signature.
    try:
        async with AsyncDazClient(**daz_client_options()) as client:
            set_async_daz_client(client)
            await _register_scripts(client)
            async with httpx.AsyncClient(
                base_url=CONTENT_BROWSER_URL, timeout=DAZ_TIMEOUT
            ) as cb_client:
                set_content_browser_client(cb_client)
                yield
            set_content_browser_client(None)
        set_async_daz_client(None)
    finally:
        # The sync client is created on first use by a scene tool; close its
        # connection pool with the server.
        close_daz_client()


# version: what MCP clients see in serverInfo (without it FastMCP reports its own version).
mcp = FastMCP("daz-mcp-server", version=_package_version("daz-mcp-server"), lifespan=_lifespan)
mcp.add_middleware(_compat.CompatibilityMiddleware())
mcp.add_middleware(SessionStatsMiddleware())
