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


# ---------------------------------------------------------------------------
# Modifier Asset(s) tree walk (p7j): rows off screen are reached by keyboard
# ---------------------------------------------------------------------------

class FakeRow:
    def __init__(self, tree, index):
        self.tree, self.index = tree, index
        name, leaf = tree.rows[index]
        self.name, self.leaf = name, leaf
        self.element_info = SimpleNamespace(runtime_id=(7, index))

    def window_text(self):
        return self.name

    def children(self, control_type=None):
        return [] if self.leaf else ["child"]

    @property
    def iface_toggle(self):
        return SimpleNamespace(CurrentToggleState=1 if self.index in self.tree.ticked else 0)


class FakeTree:
    """A focused tree: Down moves focus (stops at the end), Space toggles."""

    def __init__(self, rows, broken_space=False):
        self.rows, self.pos, self.ticked = rows, 0, set()
        self.broken_space = broken_space

    def focused(self):
        return FakeRow(self, self.pos)

    def press(self, key):
        if key == "{DOWN}":
            self.pos = min(self.pos + 1, len(self.rows) - 1)
        elif key == "{SPACE}" and not self.broken_space:
            self.ticked ^= {self.pos}


ROWS = [("Lala Daxiushan", False), ("Actor", False), ("Chest", False),
        ("body_bs_BreastsLarge", True)] + [(f"m{i}", True) for i in range(200)] + [
        ("Shoulders", False), ("Shoulder Reveal", True), ("Shoulder Reveal L", True)]


def test_walk_reaches_rows_far_below_the_visible_ones(monkeypatch):
    monkeypatch.setattr(u.time, "sleep", lambda s: None)
    tree = FakeTree(ROWS)
    ticked = u._walk_and_tick([{"Shoulder Reveal", "ShoulderReveal"}], tree.focused, tree.press)
    assert ticked == ["Shoulder Reveal"]
    assert tree.ticked == {ROWS.index(("Shoulder Reveal", True))}


def test_walk_ticks_several_and_skips_group_rows(monkeypatch):
    monkeypatch.setattr(u.time, "sleep", lambda s: None)
    rows = [("Shoulder Reveal", False), ("Shoulder Reveal", True), ("m1", True)]
    tree = FakeTree(rows)
    assert u._walk_and_tick([{"m1"}, {"Shoulder Reveal"}], tree.focused, tree.press) == [
        "Shoulder Reveal", "m1"]
    assert tree.ticked == {1, 2}  # the group row of the same name is not ticked


def test_walk_reports_missing_morph_at_end_of_tree(monkeypatch):
    monkeypatch.setattr(u.time, "sleep", lambda s: None)
    tree = FakeTree(ROWS)
    with pytest.raises(ToolError, match=r"NoSuch.*not found among the 207 rows"):
        u._walk_and_tick([{"NoSuch"}], tree.focused, tree.press)


def test_walk_raises_when_space_does_not_tick(monkeypatch):
    monkeypatch.setattr(u.time, "sleep", lambda s: None)
    tree = FakeTree(ROWS, broken_space=True)
    with pytest.raises(ToolError, match="Could not tick"):
        u._walk_and_tick([{"m3"}], tree.focused, tree.press)


# ---------------------------------------------------------------------------
# Asset Directory combo (p7j): picked from the ComboEditMenuBtn popup menu
# ---------------------------------------------------------------------------

class FakeEdit:
    def __init__(self, value):
        self.value = value

    def get_value(self):
        return self.value

    def set_focus(self):
        pass


class FakeMenuItem:
    def __init__(self, path, edit):
        self.element_info = SimpleNamespace(name=path, automation_id=u._COMBO_MENU_ITEM_ID)
        self.edit = edit

    def invoke(self):
        self.edit.value = self.element_info.name


class FakeComboWin:
    def __init__(self, value, menu_button=True):
        self.edit = FakeEdit(value)
        self.menu_btn = SimpleNamespace(exists=lambda timeout=0: menu_button,
                                        invoke=lambda: None)

    def child_window(self, auto_id, control_type):
        return self.edit if control_type == "Edit" else self.menu_btn

    def set_focus(self):
        pass


DIRS = ["C:/Lib", "X:/DAZ Libraries/Project", "X:/DAZ Libraries/Manual"]
EDIT_ID = u._MODIFIER_ASSET_DIR_EDIT


@pytest.fixture
def combo(monkeypatch):
    monkeypatch.setattr(u.time, "sleep", lambda s: None)
    monkeypatch.setattr(u, "find_daz_studio_pid", lambda: 1)
    keys = []
    monkeypatch.setattr(u, "send_keys", keys.append, raising=False)
    return keys


def test_combo_picks_the_directory_from_the_popup_menu(combo, monkeypatch):
    win = FakeComboWin("X:/DAZ Libraries/Project")
    monkeypatch.setattr(u, "_combo_menu_items", lambda pid: [FakeMenuItem(d, win.edit) for d in DIRS])
    u._select_qt_combo_value(win, EDIT_ID, "X:/DAZ Libraries/Manual")
    assert win.edit.value == "X:/DAZ Libraries/Manual" and combo == []


def test_combo_unknown_directory_closes_the_menu_and_lists_choices(combo, monkeypatch):
    win = FakeComboWin("X:/DAZ Libraries/Project")
    monkeypatch.setattr(u, "_combo_menu_items", lambda pid: [FakeMenuItem(d, win.edit) for d in DIRS])
    with pytest.raises(ToolError, match="not in the dialog's Asset Directory list"):
        u._select_qt_combo_value(win, EDIT_ID, "D:/Elsewhere")
    assert combo == ["{ESC}"]


def test_combo_already_selected_does_nothing(combo, monkeypatch):
    win = FakeComboWin("X:/DAZ Libraries/Manual")
    monkeypatch.setattr(u, "_combo_menu_items", lambda pid: pytest.fail("menu opened"))
    u._select_qt_combo_value(win, EDIT_ID, "X:/DAZ Libraries/Manual")
