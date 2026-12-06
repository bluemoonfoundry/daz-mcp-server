"""daz_get_dialog / daz_respond_to_dialog / daz_dialog_rules and the MODAL_BLOCKED error message
(dhu.1, dhu.2)."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import dazpy.exceptions as daz_exc
import pytest
from fastmcp.exceptions import ToolError

from daz_mcp_server._errors import handle_dazpy_error
from daz_mcp_server.tools import utility

MODAL = {"active": True, "class_name": "QMessageBox", "title": "Save Changes?",
         "message": "Save the scene?", "buttons": ["Yes", "No", "Cancel"], "duration_ms": 900}


def _client(**methods):
    client = MagicMock(spec=["dialog", "respond_to_dialog", "dialog_rules",
                             "add_dialog_rule", "remove_dialog_rule"])
    for name, value in methods.items():
        setattr(client, name, value)
    return client


def _run(coro_fn, client, *args, **kwargs):
    with patch.object(utility, "get_async_daz_client", return_value=client):
        return asyncio.run(coro_fn(*args, **kwargs))


def _refusal(code: str, detail: str) -> daz_exc.ServerResponseError:
    return daz_exc.ServerResponseError("refused", status_code=409, error_code=code, detail=detail)


def test_get_dialog_returns_snapshot():
    client = _client(dialog=AsyncMock(return_value=MODAL))
    assert _run(utility.daz_get_dialog, client) == MODAL


def test_get_dialog_none_open():
    client = _client(dialog=AsyncMock(return_value={"active": False}))
    assert _run(utility.daz_get_dialog, client) == {"active": False}


def test_respond_passes_button_and_title():
    ok = {"success": True, "clicked": "No", "title": "Save Changes?", "class_name": "QMessageBox"}
    respond = AsyncMock(return_value=ok)
    result = _run(utility.daz_respond_to_dialog, _client(respond_to_dialog=respond),
                  "No", title="Save Changes?")
    assert result == ok
    respond.assert_awaited_once_with("No", title="Save Changes?")


def test_respond_without_title():
    respond = AsyncMock(return_value={"success": True})
    _run(utility.daz_respond_to_dialog, _client(respond_to_dialog=respond), "OK")
    respond.assert_awaited_once_with("OK", title=None)


@pytest.mark.parametrize("code,needle", [
    ("NO_MODAL_DIALOG", "No dialog is open"),
    ("DIALOG_CHANGED", "daz_get_dialog"),
    ("DIALOG_BUTTON_UNAVAILABLE", "buttons: Yes, No"),
])
def test_respond_refusals_say_nothing_was_clicked(code, needle):
    detail = 'no button labelled "Ok"; buttons: Yes, No'
    client = _client(respond_to_dialog=AsyncMock(side_effect=_refusal(code, detail)))
    with pytest.raises(ToolError) as excinfo:
        _run(utility.daz_respond_to_dialog, client, "Ok")
    assert "Nothing was clicked" in str(excinfo.value)
    assert needle in str(excinfo.value)



# --- remember= and daz_dialog_rules (dhu.2) ----------------------------------

CLICKED = {"success": True, "clicked": "No", "title": "Save Changes?", "class_name": "QMessageBox"}


def test_remember_requires_title():
    respond = AsyncMock(return_value=CLICKED)
    with pytest.raises(ToolError, match="title"):
        _run(utility.daz_respond_to_dialog, _client(respond_to_dialog=respond), "No", remember=True)
    respond.assert_not_awaited()


def test_remember_saves_rule():
    add = AsyncMock(return_value={"success": True, "rule": {}, "replaced": False, "enabled": False})
    client = _client(respond_to_dialog=AsyncMock(return_value=CLICKED), add_dialog_rule=add)
    result = _run(utility.daz_respond_to_dialog, client, "No", title="Joint Limits", remember=True)
    add.assert_awaited_once_with("Joint Limits", "No")
    assert result["clicked"] == "No"
    assert result["rule"] == {"saved": True, "enabled": False}


def test_remember_protected_keeps_click():
    add = AsyncMock(side_effect=_refusal("DIALOG_RULE_PROTECTED", 'title contains "save"'))
    client = _client(respond_to_dialog=AsyncMock(return_value=CLICKED), add_dialog_rule=add)
    result = _run(utility.daz_respond_to_dialog, client, "No", title="Save Changes?", remember=True)
    assert result["clicked"] == "No"
    assert result["rule"]["saved"] is False
    assert 'title contains "save"' in result["rule"]["reason"]


def test_remember_failed_save_still_reports_enabled():
    """dhu.28: a refused rule still says whether rules fire, read from the rule list."""
    add = AsyncMock(side_effect=_refusal("DIALOG_RULE_LIMIT", "at most 50 dialog rules"))
    rules = AsyncMock(return_value={"success": True, "enabled": True, "rules": []})
    client = _client(respond_to_dialog=AsyncMock(return_value=CLICKED), add_dialog_rule=add,
                     dialog_rules=rules)
    result = _run(utility.daz_respond_to_dialog, client, "No", title="Joint Limits", remember=True)
    assert result["rule"] == {"saved": False, "reason": "at most 50 dialog rules", "enabled": True}


def test_remember_failed_save_omits_enabled_when_unreadable():
    add = AsyncMock(side_effect=_refusal("DIALOG_RULE_LIMIT", "at most 50 dialog rules"))
    rules = AsyncMock(side_effect=daz_exc.DazError("connection lost"))
    client = _client(respond_to_dialog=AsyncMock(return_value=CLICKED), add_dialog_rule=add,
                     dialog_rules=rules)
    result = _run(utility.daz_respond_to_dialog, client, "No", title="Joint Limits", remember=True)
    assert result["rule"] == {"saved": False, "reason": "at most 50 dialog rules"}


def test_remember_trims_rule_fields():
    """dhu.28: the rule gets the trimmed title; the click keeps what was passed."""
    add = AsyncMock(return_value={"success": True, "enabled": False})
    respond = AsyncMock(return_value=CLICKED)
    client = _client(respond_to_dialog=respond, add_dialog_rule=add)
    _run(utility.daz_respond_to_dialog, client, " No ", title="  Joint Limits ", remember=True)
    respond.assert_awaited_once_with(" No ", title="  Joint Limits ")
    add.assert_awaited_once_with("Joint Limits", "No")


def test_dialog_rules_trims_fields():
    add = AsyncMock(return_value={"success": True, "enabled": False})
    remove = AsyncMock(return_value={"success": True, "removed": True})
    client = _client(add_dialog_rule=add, remove_dialog_rule=remove)
    _run(utility.daz_dialog_rules, client, "add", title=" Joint Limits ", button=" No ")
    _run(utility.daz_dialog_rules, client, "remove", title=" Joint Limits ")
    add.assert_awaited_once_with("Joint Limits", "No")
    remove.assert_awaited_once_with("Joint Limits")


def test_remember_not_saved_when_click_refused():
    add = AsyncMock()
    client = _client(respond_to_dialog=AsyncMock(side_effect=_refusal("NO_MODAL_DIALOG", "")),
                     add_dialog_rule=add)
    with pytest.raises(ToolError):
        _run(utility.daz_respond_to_dialog, client, "No", title="Joint Limits", remember=True)
    add.assert_not_awaited()


def test_dialog_rules_list():
    rules = {"success": True, "enabled": True, "scope": "Studio6", "rules": [],
             "recent": [], "auto_dismissed": 0}
    client = _client(dialog_rules=AsyncMock(return_value=rules))
    assert _run(utility.daz_dialog_rules, client) == rules


def test_dialog_rules_add_needs_button():
    add = AsyncMock()
    with pytest.raises(ToolError, match="button"):
        _run(utility.daz_dialog_rules, _client(add_dialog_rule=add), "add", title="Joint Limits")
    add.assert_not_awaited()


def test_dialog_rules_add_calls_client():
    add = AsyncMock(return_value={"success": True, "enabled": False})
    result = _run(utility.daz_dialog_rules, _client(add_dialog_rule=add), "add",
                  title="Joint Limits", button="No")
    add.assert_awaited_once_with("Joint Limits", "No")
    assert result["enabled"] is False


def test_dialog_rules_remove_calls_client():
    remove = AsyncMock(return_value={"success": True, "removed": True})
    result = _run(utility.daz_dialog_rules, _client(remove_dialog_rule=remove), "remove",
                  title="Joint Limits")
    remove.assert_awaited_once_with("Joint Limits")
    assert result["removed"] is True


def test_dialog_rules_remove_needs_title():
    with pytest.raises(ToolError, match="title"):
        _run(utility.daz_dialog_rules, _client(), "remove")


def test_dialog_rules_limit_is_tool_error():
    add = AsyncMock(side_effect=_refusal("DIALOG_RULE_LIMIT", "at most 50 dialog rules"))
    with pytest.raises(ToolError, match="Rule not saved"):
        _run(utility.daz_dialog_rules, _client(add_dialog_rule=add), "add",
             title="Joint Limits", button="No")


def test_dialog_rules_old_dazpy_gives_upgrade_hint():
    client = MagicMock(spec=["dialog", "respond_to_dialog"])  # dazpy with dhu.1 only
    with pytest.raises(ToolError, match="dazpy"):
        _run(utility.daz_dialog_rules, client)


def test_old_dazpy_without_dialog_api_gives_upgrade_hint():
    client = MagicMock(spec=["execute"])  # dazpy < the release with dialog()
    with pytest.raises(ToolError) as excinfo:
        _run(utility.daz_get_dialog, client)
    assert "dazpy" in str(excinfo.value)


def test_modal_blocked_error_lists_buttons_and_next_step():
    exc = daz_exc.ServerResponseError(
        "DAZ Studio is blocked on a modal dialog waiting for user input: Save Changes?",
        status_code=423, error_code="MODAL_BLOCKED")
    exc.modal = MODAL  # what dazpy's ModalBlockedError carries
    with pytest.raises(ToolError) as excinfo:
        handle_dazpy_error(exc)
    message = str(excinfo.value)
    assert '"Save Changes?"' in message
    assert "Yes, No, Cancel" in message
    assert "daz_respond_to_dialog" in message
    assert "Save the scene?" in message


def test_modal_blocked_error_without_snapshot():
    exc = daz_exc.ServerResponseError("blocked: Oops", status_code=423, error_code="MODAL_BLOCKED")
    with pytest.raises(ToolError) as excinfo:
        handle_dazpy_error(exc)
    assert "daz_get_dialog" in str(excinfo.value)


# --- a timeout or busy answer while a dialog is open (the call opened it) -----

def _with_dialog(monkeypatch, snapshot):
    from daz_mcp_server import _errors
    monkeypatch.setattr(_errors, "_open_dialog", lambda: snapshot)


@pytest.mark.parametrize("exc", [
    daz_exc.TimeoutError("timed out"),
    daz_exc.StudioBusyError("busy", reason="main thread busy"),
])
def test_timeout_or_busy_names_the_open_dialog(monkeypatch, exc):
    snap = {"active": True, "title": "Character Load Options", "message": "Loading a preset...",
            "buttons": ["Accept", "Cancel"]}
    _with_dialog(monkeypatch, snap)
    with pytest.raises(ToolError) as info:
        handle_dazpy_error(exc)
    text = str(info.value)
    assert 'dialog titled "Character Load Options"' in text
    assert "Accept, Cancel" in text and "daz_respond_to_dialog" in text


def test_timeout_without_a_dialog_keeps_the_timeout_message(monkeypatch):
    _with_dialog(monkeypatch, None)
    with pytest.raises(ToolError, match="No answer from DAZ Studio"):
        handle_dazpy_error(daz_exc.TimeoutError("timed out"))


def test_open_dialog_probe_is_quiet_when_studio_is_unreachable():
    from daz_mcp_server import _errors  # conftest points the probe at a closed port
    assert _errors._open_dialog() is None
