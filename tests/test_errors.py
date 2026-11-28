"""Unit tests for dazpy-to-ToolError error mapping in _errors.py.

Pure unit tests — no live DAZ Studio connection needed.
"""
from __future__ import annotations

import pytest
from fastmcp.exceptions import ToolError

import dazpy.exceptions as daz_exc

from daz_mcp_server._errors import handle_dazpy_error


class TestHandleDazpyErrorBusy:
    """StudioBusyError/ConcurrencyLimitError map to a clear, retry-friendly ToolError."""

    def test_studio_busy_error_maps_to_tool_error_with_reason(self):
        """503 STUDIO_BUSY surfaces the server's reason text in the tool error."""
        exc = daz_exc.StudioBusyError(
            "DAZ Studio's main thread is busy; please retry shortly",
            reason="DAZ Studio is currently loading a scene",
            retry_after=2.0,
        )
        with pytest.raises(ToolError) as ctx:
            handle_dazpy_error(exc)
        message = str(ctx.value)
        assert "DAZ Studio is busy" in message
        assert "DAZ Studio is currently loading a scene" in message
        assert "Wait a few seconds and retry" in message

    def test_concurrency_limit_error_maps_to_tool_error_with_reason(self):
        """429 CONCURRENT_LIMIT_EXCEEDED also maps through the busy-error path."""
        exc = daz_exc.ConcurrencyLimitError(
            "Server busy: maximum concurrent requests reached, please retry",
            reason="Server busy: maximum concurrent requests reached, please retry",
            retry_after=2.0,
        )
        with pytest.raises(ToolError) as ctx:
            handle_dazpy_error(exc)
        message = str(ctx.value)
        assert "DAZ Studio is busy" in message
        assert "maximum concurrent requests reached" in message

    def test_busy_error_is_not_reported_as_script_error(self):
        """DazBusyError must never be mistaken for a script failure."""
        exc = daz_exc.StudioBusyError("busy", reason="rendering", retry_after=2.0)
        with pytest.raises(ToolError) as ctx:
            handle_dazpy_error(exc)
        assert "diagnostic" not in str(ctx.value).lower()


class TestHandleDazpyErrorExistingBehaviorUnchanged:
    """Guard against regressions to the pre-existing mappings."""

    def test_connection_error(self):
        """ConnectionError still maps to a connect-failure ToolError."""
        with pytest.raises(ToolError, match="Cannot connect to DAZ Studio"):
            handle_dazpy_error(daz_exc.ConnectionError("refused"))

    def test_authentication_error(self):
        """AuthenticationError still maps to an auth-failure ToolError."""
        with pytest.raises(ToolError, match="Authentication failed"):
            handle_dazpy_error(daz_exc.AuthenticationError("HTTP 401"))

    def test_script_runtime_error_uses_diagnostic(self):
        """ScriptRuntimeError still surfaces its line-numbered diagnostic."""
        exc = daz_exc.ScriptRuntimeError("TypeError: bad", script="bad();", request_id="r1")
        with pytest.raises(ToolError) as ctx:
            handle_dazpy_error(exc)
        assert "bad();" in str(ctx.value)

    def test_unmapped_exception_becomes_tool_error_with_type(self, capsys):
        """Non-dazpy exceptions map to a ToolError naming the type and message,
        and the traceback goes to stderr (a4m.9)."""
        try:
            raise ValueError("not a dazpy error")
        except ValueError as exc:
            with pytest.raises(ToolError) as ctx:
                handle_dazpy_error(exc)
        assert str(ctx.value) == "ValueError: not a dazpy error"
        assert isinstance(ctx.value.__cause__, ValueError)
        assert "Traceback" in capsys.readouterr().err

    def test_key_error_message_is_readable(self):
        """KeyError's repr-quoted message still names the missing key."""
        with pytest.raises(ToolError, match="KeyError: 'label'"):
            handle_dazpy_error(KeyError("label"))

    def test_tool_error_passes_through_unchanged(self):
        """A ToolError (e.g. StillRunningError) is re-raised as the same object."""
        original = ToolError("already actionable")
        with pytest.raises(ToolError) as ctx:
            handle_dazpy_error(original)
        assert ctx.value is original

    def test_unmapped_dazpy_error_uses_its_message(self):
        """A dazpy error with no specific mapping keeps its own message."""
        with pytest.raises(ToolError, match="something odd"):
            handle_dazpy_error(daz_exc.DazError("something odd"))


def test_server_response_error_keeps_the_servers_detail():
    """The envelope's detail names the bad field (e.g. 'bone not found: rHand');
    the generic message alone is useless to the model."""
    exc = daz_exc.ServerResponseError("A field in the request has an invalid value",
                                      status_code=400)
    exc.error_code, exc.detail = "INVALID_FIELD", "bone not found: rHand"
    with pytest.raises(ToolError) as ctx:
        handle_dazpy_error(exc)
    assert str(ctx.value) == "A field in the request has an invalid value: bone not found: rHand"


def test_server_response_error_detail_already_in_message_is_not_repeated():
    exc = daz_exc.ServerResponseError("Script not found: x", status_code=400)
    exc.detail = "Script not found: x"
    with pytest.raises(ToolError) as ctx:
        handle_dazpy_error(exc)
    assert str(ctx.value) == "Script not found: x"
