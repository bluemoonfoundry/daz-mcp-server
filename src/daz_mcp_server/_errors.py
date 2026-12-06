"""Map dazpy and httpx exceptions to FastMCP ToolError."""
from __future__ import annotations

import os
import sys
import traceback
from typing import Callable, TypeVar

from fastmcp.exceptions import ToolError

import dazpy.exceptions as daz_exc

from ._client import DAZ_TIMEOUT, TOKEN_FILE, daz_client_options
from ._compat import incompatible_note

_T = TypeVar("_T")


def handle_dazpy_error(exc: Exception) -> None:
    """Re-raise *exc* as a ToolError with a helpful message.

    Call this inside an except block:  handle_dazpy_error(exc)
    The function always raises; it never returns normally. A ToolError passes
    through unchanged. dazpy exceptions get specific messages; anything else
    (a KeyError or ValueError from a tool body, say) becomes
    ``ToolError("<Type>: <message>")`` with its traceback logged to stderr, so
    the model sees an actionable message instead of a generic internal error.
    """
    if isinstance(exc, ToolError):
        raise exc
    if isinstance(exc, daz_exc.ConnectionError):
        raise ToolError(
            "Cannot connect to DAZ Studio. Ensure DAZ Studio is running with "
            "the DazScriptServer plugin active."
        ) from exc
    if isinstance(exc, (daz_exc.TimeoutError, daz_exc.DazBusyError)):
        # A script can open a dialog itself (a load that asks a question), and
        # then the call just times out or later calls see "busy". Ask GET
        # /dialog straight away so the model learns which dialog it is.
        modal = _open_dialog()
        if modal:
            raise ToolError(_modal_message(modal, str(exc))) from exc
    if isinstance(exc, daz_exc.TimeoutError):
        raise ToolError(
            f"No answer from DAZ Studio within {DAZ_TIMEOUT:g}s. If this call ran a "
            "script, it may still be running in DAZ Studio (or waiting on a dialog "
            "there), and Studio answers nothing else until it finishes. Don't retry "
            "with other DAZ tools: wait, and check daz_status (main_thread_state and "
            "modal show a script still running or a dialog) if you have it. Run long work as a job "
            "(daz_submit_script, daz_run_script_job), or raise DAZ_TIMEOUT."
        ) from exc
    if isinstance(exc, daz_exc.AuthenticationError):
        source = (
            "DAZ_API_TOKEN environment variable" if os.environ.get("DAZ_API_TOKEN") else TOKEN_FILE
        )
        raise ToolError(
            f"Authentication failed. Verify the API token in: {source}"
        ) from exc
    if isinstance(exc, (daz_exc.NodeNotFoundError, daz_exc.AmbiguousNodeError,
                        daz_exc.PropertyNotFoundError)):
        raise ToolError(str(exc)) from exc
    if isinstance(exc, daz_exc.DazBusyError):
        raise ToolError(
            f"DAZ Studio is busy: {exc.reason}. Wait a few seconds and retry; other "
            "DAZ tools get the same answer until Studio is free."
        ) from exc
    if isinstance(exc, (daz_exc.ScriptRuntimeError, daz_exc.ScriptSyntaxError)):
        raise ToolError(exc.diagnostic) from exc
    if isinstance(exc, daz_exc.ServerResponseError):
        if exc.error_code == "MODAL_BLOCKED":
            raise ToolError(_modal_blocked_message(exc)) from exc
        if exc.error_code == "IDEMPOTENCY_KEY_IN_FLIGHT":
            raise ToolError(
                "A submission with this idempotency_key is still being processed. "
                "Retry in a few seconds with the same key and arguments to get its "
                "request_id."
            ) from exc
        if exc.error_code == "IDEMPOTENCY_KEY_REUSED":
            raise ToolError(
                "This idempotency_key was already used with different arguments. "
                "Use a new key for a different job, or resend the original arguments "
                "to get the original request_id."
            ) from exc
        message = str(exc)
        detail = getattr(exc, "detail", None)
        if detail and str(detail) not in message:
            message = f"{message}: {detail}"  # e.g. "bone not found: rHand"
        note = incompatible_note() if exc.status_code == 404 else None
        raise ToolError(f"{message}\n{note}" if note else message) from exc
    if isinstance(exc, daz_exc.DazError):
        raise ToolError(str(exc) or type(exc).__name__) from exc
    # stdout carries the MCP stdio protocol; diagnostics go to stderr only.
    traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
    message = str(exc)
    raise ToolError(
        f"{type(exc).__name__}: {message}" if message else type(exc).__name__
    ) from exc


def _open_dialog() -> dict | None:
    """The dialog DAZ Studio is blocked on (GET /dialog), or None.

    Its own short-timeout client: the error path must not wait DAZ_TIMEOUT
    again, nor share the main client's session. Any failure means "unknown".
    """
    # pylint: disable=import-outside-toplevel
    from dazpy import DazClient

    try:
        client = DazClient(**{**daz_client_options(), "timeout": 3.0,
                              "check_version": False, "on_version_check": None})
        try:
            modal = client.dialog()
        finally:
            client.close()
    except Exception:  # pylint: disable=broad-exception-caught
        return None
    return modal if isinstance(modal, dict) and modal.get("active") else None


def _modal_blocked_message(exc: Exception) -> str:
    """Name the dialog Studio is waiting on and how to get past it."""
    modal = getattr(exc, "modal", None)  # dazpy's ModalBlockedError carries it
    return _modal_message(modal if isinstance(modal, dict) else {}, str(exc))


def _modal_message(modal: dict, fallback: str) -> str:
    """The ToolError text for a dialog snapshot (title, message, buttons)."""
    title = str(modal.get("title") or "")
    buttons = [str(b) for b in modal.get("buttons") or []]
    message = str(modal.get("message") or "").strip()
    if not title and not buttons:
        return (f"{fallback}. DAZ Studio answers nothing until the dialog is closed. "
                "Read it with daz_get_dialog and answer it with daz_respond_to_dialog, "
                "or ask the user to answer it in DAZ Studio.")
    parts = [f'DAZ Studio is waiting on a dialog titled "{title}"']
    if message:
        parts.append(f": {message[:300]}")
    parts.append(f". Buttons: {', '.join(buttons) or '(none)'}. ")
    parts.append("Studio answers nothing until it is closed. Choose a button with "
                 f'daz_respond_to_dialog(button=..., title="{title}") if the right answer '
                 "is clear, otherwise ask the user to answer it in DAZ Studio.")
    return "".join(parts)


async def run_tool(fn: Callable[[], _T]) -> _T:
    """Run a synchronous dazpy tool body off the event loop, mapping dazpy
    exceptions to ToolError (a ToolError raised by *fn* passes through)."""
    from ._client import run_dazpy  # pylint: disable=import-outside-toplevel

    try:
        return await run_dazpy(fn)
    except ToolError:
        raise
    except Exception as e:  # pylint: disable=broad-exception-caught
        handle_dazpy_error(e)
        raise  # unreachable: handle_dazpy_error always raises
