"""Singleton accessors for dazpy clients and the separate content browser.

Two dazpy clients talk to the same DazScriptServer, configured identically
(``daz_client_options``):

- ``AsyncDazClient`` for the protocol surface (execute, jobs, renders,
  artifacts, registry). The server lifespan opens and closes it.
- ``DazClient`` + ``DazScene`` for the scene primitives, which dazpy offers
  only synchronously. Tools run them in worker threads through
  ``run_dazpy``, one at a time: ``DazClient`` holds a ``requests.Session``,
  which is not thread-safe, and DAZ Studio runs scene work on its single main
  thread anyway. Created on first use; the lifespan closes it.
"""
from __future__ import annotations

import asyncio
import os
import threading
from typing import Any, Callable, TypeVar

import httpx
from dazpy import DazClient, DazScene
from dazpy.aio import AsyncDazClient

from ._session_stats import note_daz_timing

_T = TypeVar("_T")


# ---------------------------------------------------------------------------
# Timed clients: report each result's queue_wait_ms/exec_ms to the session stats
# ---------------------------------------------------------------------------

class TimedDazClient(DazClient):
    """``DazClient`` that adds each result's server timings to the running tool call.

    Covers the calls that return a finished script result: ``execute``,
    ``execute_file``, ``execute_registered`` and ``get_request_result`` (the
    scene API and ``execute_long`` go through these). See
    ``_session_stats.note_daz_timing``.
    """

    def execute(self, *args: Any, **kwargs: Any):
        return _noted(super().execute(*args, **kwargs))

    def execute_file(self, *args: Any, **kwargs: Any):
        return _noted(super().execute_file(*args, **kwargs))

    def execute_registered(self, *args: Any, **kwargs: Any):
        return _noted(super().execute_registered(*args, **kwargs))

    def get_request_result(self, *args: Any, **kwargs: Any):
        return _noted(super().get_request_result(*args, **kwargs))


class TimedAsyncDazClient(AsyncDazClient):
    """``AsyncDazClient`` counterpart of ``TimedDazClient``."""

    async def execute(self, *args: Any, **kwargs: Any):
        return _noted(await super().execute(*args, **kwargs))

    async def execute_file(self, *args: Any, **kwargs: Any):
        return _noted(await super().execute_file(*args, **kwargs))

    async def execute_registered(self, *args: Any, **kwargs: Any):
        return _noted(await super().execute_registered(*args, **kwargs))

    async def get_request_result(self, *args: Any, **kwargs: Any):
        return _noted(await super().get_request_result(*args, **kwargs))


def _noted(result: _T) -> _T:
    note_daz_timing(result)
    return result

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DAZ_HOST: str = os.environ.get("DAZ_HOST", "localhost")
DAZ_PORT: int = int(os.environ.get("DAZ_PORT", "18811"))
# Above the plugin's default 30 s main-thread queue timeout, so a request stuck
# behind a running script gets the server's 503 STUDIO_BUSY (which says why)
# before this client gives up with a bare timeout (daz-mcp-server-zpb).
DAZ_TIMEOUT: float = float(os.environ.get("DAZ_TIMEOUT", "45.0"))

CONTENT_BROWSER_URL: str = os.environ.get("DAZ_CONTENT_BROWSER_URL", "http://localhost:8080")

TOKEN_FILE: str = os.path.join(os.path.expanduser("~"), ".daz3d", "dazscriptserver_token.txt")


def _load_token_from_file() -> str:
    try:
        with open(TOKEN_FILE) as f:
            return f.read().strip()
    except OSError:
        return ""


DAZ_API_TOKEN: str = os.environ.get("DAZ_API_TOKEN") or _load_token_from_file()


def daz_client_options() -> dict[str, Any]:
    """Connection options shared by the async and sync dazpy clients."""
    from ._compat import record  # pylint: disable=import-outside-toplevel  # _compat imports this module

    return {
        "host": DAZ_HOST,
        "port": DAZ_PORT,
        # None, not "": with no env var and no token file dazpy then looks for
        # the token file itself, the same way for both clients.
        "token": DAZ_API_TOKEN or None,
        "timeout": DAZ_TIMEOUT,
        "on_version_check": record,
    }

# ---------------------------------------------------------------------------
# Shared protocol/content clients — set/cleared by the server lifespan
# ---------------------------------------------------------------------------

# Mutable singleton state reassigned via `global` in set_async_daz_client()/
# set_content_browser_client() below, not a real constant; pylint's naming checker
# treats any module-scope scalar assignment as one regardless of case.
_async_daz_client: AsyncDazClient | None = None  # pylint: disable=invalid-name
_content_browser_client: httpx.AsyncClient | None = None  # pylint: disable=invalid-name


def set_async_daz_client(client: AsyncDazClient | None) -> None:
    """Set or clear the sole async Daz Script Server protocol client."""
    global _async_daz_client  # pylint: disable=global-statement
    _async_daz_client = client


def set_content_browser_client(client: httpx.AsyncClient | None) -> None:
    """Set (or clear) the shared content-browser httpx client."""
    global _content_browser_client  # pylint: disable=global-statement
    _content_browser_client = client


def get_async_daz_client() -> AsyncDazClient:
    """Return the shared async dazpy client once lifespan has initialized it."""
    if _async_daz_client is None:
        raise RuntimeError("AsyncDazClient not initialised — server lifespan not running")
    return _async_daz_client


def get_content_browser_client() -> httpx.AsyncClient:
    """Return the shared content-browser httpx client, once the server lifespan has set it."""
    if _content_browser_client is None:
        raise RuntimeError("Content browser client not initialised — server lifespan not running")
    return _content_browser_client


# ---------------------------------------------------------------------------
# dazpy singletons — created lazily on first access
# ---------------------------------------------------------------------------

_daz_client: DazClient | None = None  # pylint: disable=invalid-name
_daz_scene: DazScene | None = None  # pylint: disable=invalid-name

# Serializes every synchronous dazpy call (see the module docstring); also
# guards creating the sync client.
_dazpy_lock = threading.RLock()


def get_daz_client() -> DazClient:
    """Return the singleton DazClient, creating it on first access."""
    global _daz_client  # pylint: disable=global-statement
    with _dazpy_lock:
        if _daz_client is None:
            _daz_client = TimedDazClient(**daz_client_options())
        return _daz_client


def close_daz_client() -> None:
    """Close the sync DazClient (its connection pool) and forget the scene.

    Called when the server lifespan ends; the next ``get_daz_client`` opens a
    fresh client. An injected test scene (``set_scene``) is left alone.
    """
    global _daz_client, _daz_scene  # pylint: disable=global-statement
    with _dazpy_lock:
        client, _daz_client = _daz_client, None
        if client is not None:
            if _daz_scene is not None and getattr(_daz_scene, "_client", None) is client:
                _daz_scene = None
            client.close()


def get_scene() -> DazScene:
    """Return the singleton DazScene, creating it on first access."""
    global _daz_scene  # pylint: disable=global-statement
    if _daz_scene is None:
        _daz_scene = DazScene(get_daz_client())
    return _daz_scene


def set_scene(scene: DazScene | None) -> None:
    """Override the DazScene singleton — for injecting a test double.

    Without this, tests that mock only the httpx client (e.g. via respx) can
    silently fall through to a real DazScene/DazClient connection for any tool
    that uses get_scene()/run_dazpy(), reaching a live DAZ Studio instance.
    """
    global _daz_scene  # pylint: disable=global-statement
    _daz_scene = scene


def _locked(fn: Callable[[], _T]) -> _T:
    with _dazpy_lock:
        return fn()


async def run_dazpy(fn: Callable[[], _T]) -> _T:
    """Run a synchronous dazpy call in a worker thread, one call at a time.

    Off the event loop so async tools (job polling, renders) keep running; one
    at a time because the sync client's session is not thread-safe.
    """
    return await asyncio.to_thread(_locked, fn)
