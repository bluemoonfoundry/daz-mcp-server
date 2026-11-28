"""_drive_create_new_item_dialog on Qt 6 (DS6, buttons exposed to UIA) and
Qt 4 (DS4, only the title bar is exposed), and its never-leave-it-open rule (vtm)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ToolError

from daz_mcp_server import _ui_automation as u


class FakeButton:
    def __init__(self, exists):
        self._exists, self.invoked = exists, False

    def exists(self, timeout=0):
        return self._exists

    def invoke(self):
        self.invoked = True


class FakeWin:
    def __init__(self, accept_exposed):
        self.accept = FakeButton(accept_exposed)
        self.focused = False

    def child_window(self, **kw):
        return self.accept

    def set_focus(self):
        self.focused = True


@pytest.fixture
def env(monkeypatch):
    state = SimpleNamespace(keys=[], posted=[], open=True, closes_on=("invoke", "{ENTER}"),
                            presses=0, enter_needed=1)
    win = FakeWin(True)
    state.win = win

    class FakeApp:
        def __init__(self, backend):
            pass

        def connect(self, handle):
            return self

        def window(self, handle):
            return state.win

    def send_keys(keys):
        state.keys.append(keys)
        if keys in state.closes_on:
            state.open = False

    def wait_closed(hwnd, timeout, poll_interval=0.3):
        if state.win.accept.invoked and "invoke" in state.closes_on:
            state.open = False
        if state.open:
            raise ToolError("did not close")

    def post(h, msg, w, l):
        state.posted.append((h, msg))
        if msg == 0x100 and "{ENTER}" in state.closes_on:  # WM_KEYDOWN
            state.presses += 1
            if state.presses >= state.enter_needed:
                state.open = False

    monkeypatch.setattr(u, "_require_pywinauto", lambda: None)
    monkeypatch.setattr(u, "require_interactive_desktop", lambda: None)
    monkeypatch.setattr(u, "find_daz_studio_pid", lambda: 1)
    monkeypatch.setattr(u, "_find_window", lambda pid, pred, timeout: 42)
    monkeypatch.setattr(u, "Application", FakeApp, raising=False)
    monkeypatch.setattr(u, "send_keys", send_keys, raising=False)
    monkeypatch.setattr(u, "_wait_until_closed", wait_closed)
    monkeypatch.setattr(u, "win32gui", SimpleNamespace(
        IsWindow=lambda h: state.open, IsWindowVisible=lambda h: state.open,
        PostMessage=post), raising=False)
    monkeypatch.setattr(u, "win32con", SimpleNamespace(
        WM_CLOSE=0x10, WM_KEYDOWN=0x100, WM_KEYUP=0x101, VK_RETURN=0x0D), raising=False)
    return state


KEYDOWN, KEYUP, CLOSE = 0x100, 0x101, 0x10


def test_qt6_clicks_accept_by_automation_id(env):
    u.drive_geometry_shell_create(5)
    assert env.win.accept.invoked and env.posted == []


def test_qt4_posts_enter_without_focus(env):
    env.win = FakeWin(False)  # DS4: no child widgets exposed
    u.drive_geometry_shell_create(5)
    assert env.posted == [(42, KEYDOWN), (42, KEYUP)]
    assert not env.win.focused and env.keys == []


def test_qt4_retries_enter_if_the_first_arrives_too_early(env):
    env.win = FakeWin(False)
    env.enter_needed = 2
    u.drive_geometry_shell_create(5)
    assert env.posted.count((42, KEYDOWN)) == 2 and (42, CLOSE) not in env.posted


def test_failure_closes_the_dialog_instead_of_leaving_it_open(env):
    env.win = FakeWin(False)
    env.closes_on = ()  # Enter does nothing
    with pytest.raises(ToolError):
        u.drive_geometry_shell_create(5)
    assert env.posted.count((42, KEYDOWN)) == 3
    assert env.posted[-1] == (42, CLOSE)  # WM_CLOSE = Qt reject()
