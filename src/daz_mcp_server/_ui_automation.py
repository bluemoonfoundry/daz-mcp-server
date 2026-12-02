"""Windows UI Automation helpers for DAZ Studio dialogs: confirmations with
no scripted way around them (Create New Geometry Shell / Strand Hair, Missing
Files prompts during a load) and the dialog fallbacks of the asset saves
(``use_ui_automation=True``; the headless ``doSave()`` paths are the default
since the BlackByteDE fork found their settings layout).

Windows-only (``pywinauto``/``pywin32``). Requires the DAZ Studio process to
be running on the same machine as this MCP server process — there is no
remote-UI-automation path.

All findings here were confirmed live (2026-09-09) against DAZ Studio 6.25,
round-tripped end to end against a real figure with a fitted test prop, then
fully cleaned up. See ``docs/daz-mcp-bridge-bugs.md`` #22 for the full
investigation, including approaches that looked reasonable but did not work.
"""
from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastmcp.exceptions import ToolError

try:
    import win32api
    import win32con
    import win32gui
    import win32process
    import win32com.client
    from pywinauto.application import Application
    from pywinauto.keyboard import send_keys

    _PYWINAUTO_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only on non-Windows/no-pywinauto envs
    _PYWINAUTO_AVAILABLE = False


def _require_pywinauto() -> None:
    if not _PYWINAUTO_AVAILABLE:
        raise ToolError(
            "This tool requires pywinauto/pywin32 (Windows-only UI automation) "
            "and a DAZ Studio process running on the same machine as this MCP "
            "server — there is no remote-UI-automation path. Install with "
            "`uv sync` (pywinauto is declared as a Windows-only dependency in "
            "pyproject.toml)."
        )


def require_interactive_desktop() -> None:
    """Fail fast if real mouse/keyboard input is impossible right now.

    Dialogs that need keyboard input (``drive_modifier_asset_save``) cannot
    be driven while the workstation is locked — confirmed live: pywinauto
    then fails mid-dialog with "There is no active desktop". Probing the
    cursor the same way pywinauto does, *before* the dialog is opened,
    avoids leaving a modal dialog up (Bug-Katalog #6).
    """
    _require_pywinauto()
    try:
        win32api.SetCursorPos(win32api.GetCursorPos())
    except Exception as exc:  # pywintypes.error when the desktop is locked
        raise ToolError(
            "No interactive desktop (workstation locked?) — this tool needs real "
            "keyboard/mouse input on the DAZ Studio dialog. Unlock the session and retry."
        ) from exc


def find_daz_studio_pid() -> int:
    """Find the running DAZStudio.exe process ID via WMI (no extra dependency
    beyond pywin32, which pywinauto already requires)."""
    _require_pywinauto()
    wmi = win32com.client.GetObject("winmgmts:")
    for proc in wmi.InstancesOf("Win32_Process"):
        if proc.Name == "DAZStudio.exe":
            return proc.ProcessId
    raise ToolError("DAZStudio.exe process not found — is DAZ Studio running on this machine?")


def _find_window(
    pid: int,
    title_predicate: Callable[[str, str], bool],
    timeout: float,
    poll_interval: float = 0.4,
) -> int:
    """Poll for a visible top-level window owned by ``pid`` whose (title,
    class_name) satisfies ``title_predicate``. Returns its hwnd.

    Polling (not a single check) because the DazScript-side action trigger
    runs asynchronously — the window can take a moment to appear after the
    action fires.
    """
    deadline = time.monotonic() + timeout
    matches: list[int] = []

    def cb(hwnd: int, _):
        try:
            _, wpid = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:  # pragma: no cover - defensive, matches prior live testing
            return True
        if wpid == pid and win32gui.IsWindowVisible(hwnd):
            title = win32gui.GetWindowText(hwnd)
            cls = win32gui.GetClassName(hwnd)
            if title_predicate(title, cls):
                matches.append(hwnd)
        return True

    while time.monotonic() < deadline:
        matches.clear()
        win32gui.EnumWindows(cb, None)
        if matches:
            return matches[0]
        time.sleep(poll_interval)
    raise ToolError(
        f"Timed out after {timeout}s waiting for the expected DAZ Studio dialog window."
    )


def _is_open(hwnd: int) -> bool:
    """A dialog counts as closed once destroyed or hidden (Qt may keep the hwnd)."""
    return bool(win32gui.IsWindow(hwnd) and win32gui.IsWindowVisible(hwnd))


def _wait_until_closed(hwnd: int, timeout: float, poll_interval: float = 0.3) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _is_open(hwnd):
            return
        time.sleep(poll_interval)
    raise ToolError(
        f"Dialog (hwnd={hwnd}) did not close within {timeout}s after confirming it."
    )


def _set_native_filename_field(hwnd: int, auto_id: str, text: str) -> None:
    """Set the filename field on a native Windows "Filtered Save" (Explorer-
    style, class ``#32770``) common dialog.

    Confirmed live: this field's ``window_text()``/classic ``WM_GETTEXT``
    always return only the static label ("Dateiname:"), never the real
    value — checking success that way is a trap. The real value must be set
    *and read back* via pywinauto's UIA ``ValuePattern``
    (``set_edit_text()`` / ``get_value()``). Plain ``win32gui.SendMessage(...,
    WM_SETTEXT, ...)`` on the inner Edit HWND does **not** work — this is a
    modern ``IFileDialog``-based common dialog (Vista+), which ignores that
    classic message entirely.
    """
    app = Application(backend="uia").connect(handle=hwnd)
    win = app.window(handle=hwnd)
    edit = win.child_window(auto_id=auto_id, control_type="Edit")
    edit.set_edit_text(text)
    actual = edit.get_value()
    if actual != text:
        raise ToolError(
            f"Failed to reliably set the filename field (got {actual!r}, expected {text!r})."
        )


def _click_native_dialog_button(hwnd: int, control_id: int) -> None:
    """Trigger a button on a native "Filtered Save" common dialog.

    Confirmed live: neither pywinauto's UIA ``Invoke()`` pattern nor a raw
    ``BM_CLICK`` sent to the button's own HWND actually triggers the Save
    action on this dialog — both return without error but leave the dialog
    open. What works: ``WM_COMMAND``/``BN_CLICKED``
    (``wParam = MAKELONG(control_id, 0)``) sent to the **dialog window
    itself**, not the button. ``lParam`` (conventionally the control's HWND)
    was confirmed unnecessary — 0 works.
    """
    wparam = win32api.MAKELONG(control_id, 0)
    win32gui.SendMessage(hwnd, win32con.WM_COMMAND, wparam, 0)


def _invoke_qt_button(hwnd: int, auto_id: str) -> None:
    """Click a button on a DAZ Studio-native Qt6 dialog (as opposed to a
    native Windows common dialog). Confirmed live: unlike the native
    "Filtered Save" dialog's buttons, these respond normally to UIA
    ``Invoke()`` — no WM_COMMAND workaround needed here.
    """
    app = Application(backend="uia").connect(handle=hwnd)
    win = app.window(handle=hwnd)
    btn = win.child_window(auto_id=auto_id, control_type="Button")
    btn.invoke()


# Auto_id prefix for every control on the "Wearable(s) Preset Save Options"
# dialog, confirmed live 2026-09-09.
_WEARABLES_DLG = "App.WearablesAssetFilterDialog"
_WEARABLES_ACCEPT_BTN = f"{_WEARABLES_DLG}.BasicDlgButtonGrpBox.BasicDlgAcceptDialogBtn"
_WEARABLES_CANCEL_BTN = f"{_WEARABLES_DLG}.BasicDlgButtonGrpBox.BasicDlgCancelDialogBtn"


_FILE_EXISTS_TITLE = "File Already Exists"
_FILE_EXISTS_YES_BTN = "App.FileAlreadyExistsMsgBox.qt_msgbox_buttonbox.YesBtn"
_WEARABLES_TITLE = "Wearable(s) Preset Save Options"
_WEARABLES_TABS = f"{_WEARABLES_DLG}.AssetNodeHierarchyFilterTabWgt.qt_tabwidget_stackedwidget"
_WEARABLES_POSE = f"{_WEARABLES_TABS}.AssetFilterPosingPropertiesWgt"
_WEARABLES_POSE_INCLUDE_CBX = f"{_WEARABLES_POSE}.AssetFilterPoseIncludeCbx"
_WEARABLES_POSE_MENU_BTN = f"{_WEARABLES_POSE}.AssetFilterPoseAdvancedOptionsBtn"
_WEARABLES_FILE_OPTS = f"{_WEARABLES_DLG}.AssetFilterFileOptionsGbx"
_WEARABLES_SIM_DATA_CBX = f"{_WEARABLES_FILE_OPTS}.AssetFilterSaveSimulationDataCbx"
_WEARABLES_COMPRESS_CBX = f"{_WEARABLES_FILE_OPTS}.AssetFilterCompressFileCbx"
# The Pose tab's property-tree menu (the same one right-clicking the tree opens):
# pose_selection -> (submenu, item). Verified live on DS 6.26.
_POSE_SELECTION_MENU = {"modified": ("Check Only", "Check All Modified Only")}


def _popup_windows(pid: int) -> list[int]:
    """Visible Qt popup menus of the Studio process (class ``Qt6...QWindowPopup...``)."""
    found: list[int] = []

    def cb(hwnd: int, _):
        try:
            if (win32gui.IsWindowVisible(hwnd)
                    and win32process.GetWindowThreadProcessId(hwnd)[1] == pid
                    and "QWindowPopup" in win32gui.GetClassName(hwnd)):
                found.append(hwnd)
        except Exception:  # noqa: BLE001 - a window closing mid-enumeration
            pass
        return True

    win32gui.EnumWindows(cb, None)
    return found


def _close_popups(pid: int) -> None:
    """Escape every open popup menu. The pose menu and its submenu stay open
    after an item is invoked (verified live), and would swallow the Accept."""
    for _ in range(3):
        popups = _popup_windows(pid)
        if not popups:
            return
        for hwnd in popups:
            win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, win32con.VK_ESCAPE, 0)
            win32gui.PostMessage(hwnd, win32con.WM_KEYUP, win32con.VK_ESCAPE, 0)
        time.sleep(0.4)


def _set_checkbox(win, auto_id: str, checked: bool) -> None:
    box = win.child_window(auto_id=auto_id, control_type="CheckBox")
    if bool(box.get_toggle_state()) != checked:
        box.toggle()
    if bool(box.get_toggle_state()) != checked:
        raise ToolError(f"Could not set {auto_id.rsplit('.', 1)[-1]} to {checked}.")


def _apply_pose_selection(pid: int, win, selection: str) -> None:
    """Open the pose property menu from its button (no mouse) and pick
    ``selection``'s submenu item, e.g. Check Only > Check All Modified Only."""
    submenu, item = _POSE_SELECTION_MENU[selection]
    before = set(_popup_windows(pid))
    win.child_window(auto_id=_WEARABLES_POSE_MENU_BTN, control_type="Button").invoke()
    time.sleep(0.8)
    menus = [h for h in _popup_windows(pid) if h not in before]
    if not menus:
        raise ToolError("The Pose tab's property menu did not open.")
    menu = Application(backend="uia").connect(handle=menus[0]).window(handle=menus[0])
    menu.child_window(title=submenu, control_type="MenuItem").expand()
    time.sleep(0.6)
    subs = [h for h in _popup_windows(pid) if h not in before and h not in menus]
    if not subs:
        raise ToolError(f"The {submenu!r} submenu did not open.")
    sub = Application(backend="uia").connect(handle=subs[0]).window(handle=subs[0])
    sub.child_window(title=item, control_type="MenuItem").invoke()
    time.sleep(0.6)


def _cancel_options_dialog(pid: int, hwnd: int) -> None:
    _close_popups(pid)
    if not _is_open(hwnd):
        return
    try:
        _invoke_qt_button(hwnd, _WEARABLES_CANCEL_BTN)
    except Exception:  # noqa: BLE001 - Cancel not reachable: close it anyway
        _close_dialog(hwnd)


def drive_wearable_preset_save(
    output_path: str,
    dialog_timeout: float = 30.0,
    *,
    overwrite: bool = False,
    include_pose: bool = False,
    pose_selection: str = "modified",
    include_simulation_data: bool = True,
    compress: bool = True,
) -> dict:
    """Drive the dialogs behind "File > Save As > Wearable(s) Preset" to
    completion, once the DazScript side has selected the figure and triggered
    ``DzWearablesAssetFilterAction`` (worker thread only).

    Filtered Save (native) -> "File Already Exists" (only when overwriting;
    Yes) -> "Wearable(s) Preset Save Options": file options, then optionally
    the Pose tab's "Include Pose Settings in Preset" and a property selection
    (``"modified"`` = Check Only > Check All Modified Only, ``"all"`` = the
    checkbox alone) -> Accept. Every currently fitted/parented item is bundled
    (the Wearable tab's default; its node list exposes no toggles). On any
    failure the options dialog is cancelled rather than left open. DS 6.26
    control ids verified live (2026-11-28); DS4's Qt 4 exposes none of them.
    """
    _require_pywinauto()
    if pose_selection not in ("all", *_POSE_SELECTION_MENU):
        raise ToolError(f"pose_selection must be 'all' or 'modified'; got {pose_selection!r}")
    pid = find_daz_studio_pid()

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    existed = out.exists()
    started = time.time() - 2.0

    save_hwnd = _find_window(
        pid, lambda title, cls: title == "Filtered Save" and cls == "#32770", dialog_timeout
    )
    _set_native_filename_field(save_hwnd, "1001", str(out))
    _click_native_dialog_button(save_hwnd, 1)  # "&Speichern" / Save

    if existed:
        yes_hwnd = _find_window(pid, lambda title, _cls: title == _FILE_EXISTS_TITLE,
                                dialog_timeout)
        if not overwrite:  # the tool refuses earlier; never overwrite by accident
            _close_dialog(yes_hwnd)
            raise ToolError(f"{out} exists; pass overwrite=True to replace it.")
        _invoke_qt_button(yes_hwnd, _FILE_EXISTS_YES_BTN)

    options_hwnd = _find_window(pid, lambda title, _cls: title == _WEARABLES_TITLE,
                                dialog_timeout)
    # Connect by hwnd: a Desktop lookup by title does not find this dialog.
    win = Application(backend="uia").connect(handle=options_hwnd).window(handle=options_hwnd)
    try:
        _set_checkbox(win, _WEARABLES_SIM_DATA_CBX, include_simulation_data)
        _set_checkbox(win, _WEARABLES_COMPRESS_CBX, compress)
        if include_pose:
            win.child_window(title="Pose", control_type="TabItem").select()
            time.sleep(0.6)
            # Default off and not remembered between saves: set it every time.
            _set_checkbox(win, _WEARABLES_POSE_INCLUDE_CBX, True)
            if pose_selection != "all":
                _apply_pose_selection(pid, win, pose_selection)
        _close_popups(pid)
        _invoke_qt_button(options_hwnd, _WEARABLES_ACCEPT_BTN)
        _wait_until_closed(options_hwnd, dialog_timeout)
    except Exception:
        _cancel_options_dialog(pid, options_hwnd)
        raise

    # Studio finishes writing a moment after the dialog closes (confirmed
    # live). On an overwrite the file already exists, so wait for a new mtime.
    write_deadline = time.monotonic() + min(dialog_timeout, 10.0)
    while time.monotonic() < write_deadline:
        if out.exists() and out.stat().st_mtime >= started:
            break
        time.sleep(0.2)
    if not (out.exists() and out.stat().st_mtime >= started):
        raise ToolError(f"The save dialogs completed but {out} was not (re)written.")
    return {"success": True, "outputPath": str(out), "overwrote": existed,
            "includePose": include_pose,
            "poseSelection": pose_selection if include_pose else None,
            "includeSimulationData": include_simulation_data, "compress": compress}


# "Create New <Thing>" confirmation dialogs (Geometry Shell, Strand-Based Hair)
# share the Qt dialog class App.CreateNewItemDlg; only the window title differs.
# Ported from the blackbyte fork, commit 2ba9a37 (confirmed live there,
# 2026-09-19): its Accept button responds to UIA Invoke().
_CREATE_NEW_ITEM_ACCEPT_BTN = "App.CreateNewItemDlg.BasicDlgButtonGrpBox.BasicDlgAcceptDialogBtn"
_STRAND_HAIR_DLG_TITLE = "Create New Strand-Based Hair"
# DzNewGeometryShellAction's dialog: same Qt dialog class, no fields to fill
# (confirmed live on DS6, fork commit e8767d2).
_GEOMETRY_SHELL_DLG_TITLE = "Create New Geometry Shell"


def _close_dialog(hwnd: int) -> None:
    """Close a Qt dialog as Cancel would: WM_CLOSE makes QDialog reject().

    Needs no exposed widgets and no keyboard focus, so it works on DS4's Qt 4
    too, where UI Automation sees only the title bar.
    """
    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)


def _post_enter(hwnd: int) -> None:
    """Press Enter in a Qt dialog without focusing it: Qt routes the posted key
    to the dialog's focus widget, and QDialog turns Enter into its default
    button (verified live on DS 4.24: the shell dialog accepts in 0.2 s)."""
    win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0x001C0001)
    win32gui.PostMessage(hwnd, win32con.WM_KEYUP, win32con.VK_RETURN, 0xC01C0001)


def _drive_create_new_item_dialog(dialog_title: str, dialog_timeout: float) -> None:
    """Wait for a "Create New <Thing>" dialog and accept it (worker thread only).

    Qt 6 (DS6) exposes the Accept button to UI Automation, so it is invoked by
    its automation id. Qt 4 (DS4) exposes only the title bar (verified live on
    DS 4.24), so Enter is posted to the dialog window (no focus needed), again
    if a press arrives before the dialog is ready. Studio can keep the dialog
    up while it builds the node, so the wait is the full ``dialog_timeout``.
    On any failure the dialog is closed (Cancel) rather than left open: a
    modal left up blocks Studio's main thread (Bug-Katalog #6).
    """
    _require_pywinauto()
    pid = find_daz_studio_pid()
    hwnd = _find_window(pid, lambda title, _cls: title == dialog_title, dialog_timeout)
    try:
        win = Application(backend="uia").connect(handle=hwnd).window(handle=hwnd)
        accept = win.child_window(auto_id=_CREATE_NEW_ITEM_ACCEPT_BTN, control_type="Button")
        if accept.exists(timeout=2):
            accept.invoke()
        else:
            for _ in range(3):
                _post_enter(hwnd)
                try:
                    _wait_until_closed(hwnd, 3.0)
                    break
                except ToolError:
                    continue
        _wait_until_closed(hwnd, dialog_timeout)
    except Exception:
        if _is_open(hwnd):
            _close_dialog(hwnd)
        raise


def drive_strand_hair_create(dialog_timeout: float = 30.0) -> None:
    """Confirm Studio's "Create New Strand-Based Hair" dialog."""
    _drive_create_new_item_dialog(_STRAND_HAIR_DLG_TITLE, dialog_timeout)


def drive_geometry_shell_create(dialog_timeout: float = 30.0) -> None:
    """Confirm Studio's "Create New Geometry Shell" dialog."""
    _drive_create_new_item_dialog(_GEOMETRY_SHELL_DLG_TITLE, dialog_timeout)


# "Modifier Asset(s) Save Options" dialog (DzModifierAssetFilterAction),
# confirmed live 2026-10-02 (Bug-Katalog #37).
_MODIFIER_DLG = "App.MorphAssetFilterDlg"
_MODIFIER_DLG_TITLE = "Modifier Asset(s) Save Options"
_MODIFIER_ACCEPT_BTN = f"{_MODIFIER_DLG}.BasicDlgButtonGrpBox.BasicDlgAcceptDialogBtn"
_MODIFIER_CANCEL_BTN = f"{_MODIFIER_DLG}.BasicDlgButtonGrpBox.BasicDlgCancelDialogBtn"
_MODIFIER_EDIT_FMT = f"{_MODIFIER_DLG}.AssetFilterBaseDataFolderGrp.{{}}.ComboEditInputLEdit"
_MODIFIER_ASSET_DIR_EDIT = _MODIFIER_EDIT_FMT.format("AssetDirectoryCmbEdit")
_MODIFIER_VENDOR_EDIT = _MODIFIER_EDIT_FMT.format("AssetFilterVendorNameCmbEdit")
_MODIFIER_PRODUCT_EDIT = _MODIFIER_EDIT_FMT.format("AssetFilterProductNameCmbEdit")
# Shown *instead of* the options dialog (still modal, RunSilent or not) when
# the node itself was never saved as a Figure/Prop Asset.
_RESOURCE_ERROR_TITLE = "Resource Error"
_WARNING_BOX = "App.WarningMessageBox"


def _dismiss_resource_error(hwnd: int) -> str:
    app = Application(backend="uia").connect(handle=hwnd)
    win = app.window(handle=hwnd)
    text = ""
    try:
        text = win.child_window(auto_id=f"{_WARNING_BOX}.qt_msgbox_label").window_text()
    except Exception:  # noqa: BLE001 - best effort, the dismiss below matters more
        pass
    win.child_window(auto_id=f"{_WARNING_BOX}.qt_msgbox_buttonbox.OkBtn").invoke()
    return text


def _set_qt_edit(win, auto_id: str, text: str) -> None:
    edit = win.child_window(auto_id=auto_id, control_type="Edit")
    edit.set_edit_text(text)
    actual = edit.get_value()
    if actual != text:
        raise ToolError(f"Failed to set dialog field {auto_id!r} (got {actual!r}, expected {text!r}).")


_COMBO_MENU_ITEM_ID = "App.ComboEditPopupMenu.QAction"


def _same_path(a: str, b: str) -> bool:
    return Path(a).resolve() == Path(b).resolve()


def _combo_menu_items(pid: int) -> list:
    """Menu items of an open DzComboEdit popup (a separate top-level window)."""
    from pywinauto import Desktop  # pylint: disable=import-outside-toplevel
    items = []
    for w in Desktop(backend="uia").windows(process=pid):
        items += [it for it in w.descendants(control_type="MenuItem")
                  if it.element_info.automation_id == _COMBO_MENU_ITEM_ID]
    return items


def _select_qt_combo_value(win, auto_id: str, text: str, max_steps: int = 20) -> None:
    """Pick ``text`` in a DzComboEdit (the Asset Directory field).

    Its inner Edit rejects ``SetValue`` and, on DS 6.26, ignores arrow keys
    (verified live), but its ``ComboEditMenuBtn`` opens a popup menu with one
    item per content directory, named by its path: invoke the matching item.
    Builds without the menu button fall back to stepping with the arrow keys
    (confirmed on DS 6.25).
    """
    edit = win.child_window(auto_id=auto_id, control_type="Edit")
    if _same_path(edit.get_value(), text):
        return
    menu_btn = win.child_window(
        auto_id=auto_id.replace(".ComboEditInputLEdit", ".ComboEditMenuBtn"), control_type="Button")
    if menu_btn.exists(timeout=1):
        menu_btn.invoke()
        time.sleep(0.5)
        items = _combo_menu_items(find_daz_studio_pid())
        hit = next((it for it in items if _same_path(it.element_info.name, text)), None)
        if hit is None:
            send_keys("{ESC}")
            raise ToolError(f"{text!r} is not in the dialog's Asset Directory list: "
                            f"{[it.element_info.name for it in items]}")
        hit.invoke()
        time.sleep(0.3)
        if _same_path(edit.get_value(), text):
            return
        raise ToolError(f"Picked {text!r} in the Asset Directory menu, but the field "
                        f"shows {edit.get_value()!r}.")
    for key in ("{DOWN}", "{UP}"):
        win.set_focus()
        edit.set_focus()
        for _ in range(max_steps):
            send_keys(key)
            time.sleep(0.15)
            if _same_path(edit.get_value(), text):
                return
    raise ToolError(f"Could not select {text!r} in the dialog's Asset Directory list.")


def _anchor_top_row(win, attempts: int = 3) -> None:
    """Give the property tree keyboard focus with its top row current.

    ``win.set_focus()`` alone can leave focus in a text field (confirmed
    live — Down/Space then toggled nothing), so click the top row's label
    (row center, not the checkbox) until it reports keyboard focus.
    """
    for _ in range(attempts):
        win.set_focus()
        top = win.descendants(control_type="TreeItem")[0]
        top.click_input()
        time.sleep(0.3)
        try:
            if top.has_keyboard_focus():
                return
        except Exception:  # noqa: BLE001 - focus not reported; result is verified later anyway
            return


def _focused_element():
    """The element with keyboard focus, as a pywinauto UIA wrapper."""
    # pylint: disable=import-outside-toplevel
    from pywinauto.controls.uiawrapper import UIAWrapper
    from pywinauto.uia_defines import IUIA
    from pywinauto.uia_element_info import UIAElementInfo
    return UIAWrapper(UIAElementInfo(IUIA().iuia.GetFocusedElement()))


def _walk_and_tick(wanted: list[set[str]], focused: Callable[[], object],
                   press: Callable[[str], None], max_rows: int = 5000) -> list[str]:
    """Walk the focused tree row by row with Down, ticking the leaf rows whose
    text is in one of ``wanted`` with Space, and verifying each tick.

    The dialog's tree reports only the rows on screen to UI Automation
    (verified live on DS 6.26: a 100-morph outfit listed 9 rows), so rows are
    read from keyboard focus as the walk reaches them instead of from
    ``descendants()``. Stops when every target is ticked; raises when Down no
    longer moves (the end of the tree) with targets left.
    """
    remaining = [set(w) for w in wanted]
    ticked: list[str] = []
    rows = 0
    last_id = None
    for _ in range(max_rows):
        item = focused()
        row_id = tuple(item.element_info.runtime_id or ())
        if row_id == last_id:
            break  # Down did not move: end of the tree
        last_id = row_id
        rows += 1
        name = item.window_text()
        hit = next((w for w in remaining if name in w), None)
        if hit is not None and not item.children(control_type="TreeItem"):
            if item.iface_toggle.CurrentToggleState != 1:
                press("{SPACE}")
                time.sleep(0.15)
                if item.iface_toggle.CurrentToggleState != 1:
                    raise ToolError(f"Could not tick {name!r} in the Modifier Asset(s) dialog.")
            ticked.append(name)
            remaining.remove(hit)
            if not remaining:
                return ticked
        press("{DOWN}")
        time.sleep(0.05)
    raise ToolError(
        f"Morph(s) {[sorted(w) for w in remaining]} not found among the {rows} rows of "
        "the Modifier Asset(s) dialog."
    )


def _tick_modifier_tree_items(win, wanted: list[set[str]]) -> list[str]:
    """Check exactly the leaf rows matching ``wanted`` in the dialog's
    property tree (``Node > property group > morph``, everything unchecked
    by default). Returns the row texts that were ticked.

    Confirmed live: UIA ``Expand()``/``Toggle()`` are silent no-ops on this
    custom Qt tree; keyboard input works. Select the top row, ``*`` (numpad
    multiply = Qt "expand all descendants"), then walk the rows with Down
    and toggle targets with Space (see ``_walk_and_tick``).
    """
    items = win.descendants(control_type="TreeItem")
    if not items:
        raise ToolError("Modifier Asset(s) dialog shows no property tree rows for the selected node.")
    # The first click can be swallowed just activating the window (confirmed
    # live: flaky single attempt), so retry until the rows actually appear.
    for _ in range(3):
        _anchor_top_row(win)
        send_keys("{VK_MULTIPLY}")
        time.sleep(0.8)
        if len(win.descendants(control_type="TreeItem")) > 1:
            break
    # Re-anchor right before walking so the walk starts at the top row.
    _anchor_top_row(win)
    return _walk_and_tick(wanted, _focused_element, send_keys)


def drive_modifier_asset_save(
    morphs: list[dict],
    vendor_name: str,
    product_name: str,
    base_data_path: str | None,
    dialog_timeout: float = 30.0,
) -> dict:
    """Fill in and accept the "Modifier Asset(s) Save Options" dialog once
    the DazScript side has selected the node and triggered
    ``DzModifierAssetFilterAction`` (Bug-Katalog #37).

    ``morphs`` are ``{"name", "label"}`` dicts from the preflight script; a
    tree row matches either. Unlike the other dialogs in this module this
    one needs keyboard focus (see ``_tick_modifier_tree_items``), so DAZ
    Studio is briefly brought to the foreground. Any failure after the
    dialog appeared cancels it rather than leaving a modal dialog open
    (crash risk, Bug-Katalog #6).

    Must be called from a worker thread — see ``daz_save_modifier_asset``.
    """
    _require_pywinauto()
    pid = find_daz_studio_pid()
    hwnd = _find_window(
        pid,
        lambda title, _cls: title in (_MODIFIER_DLG_TITLE, _RESOURCE_ERROR_TITLE),
        dialog_timeout,
    )
    if win32gui.GetWindowText(hwnd) == _RESOURCE_ERROR_TITLE:
        text = _dismiss_resource_error(hwnd)
        raise ToolError(
            f"DAZ Studio refused to save Modifier Asset(s): {text or 'Resource Error'} "
            "Save the node as a Figure/Prop Asset first (daz_save_prop_asset), or load it "
            "from the content library, so it is backed by an asset."
        )

    app = Application(backend="uia").connect(handle=hwnd)
    win = app.window(handle=hwnd)
    try:
        # Order matters (confirmed live): ticking rows via keyboard does not
        # re-evaluate the Accept button's enabled state, but editing a text
        # field does — so tick first, then fill in the fields.
        ticked = _tick_modifier_tree_items(
            win.wrapper_object(), [{m["name"], m["label"]} for m in morphs]
        )
        if base_data_path is not None:
            _select_qt_combo_value(win, _MODIFIER_ASSET_DIR_EDIT, base_data_path)
        _set_qt_edit(win, _MODIFIER_VENDOR_EDIT, vendor_name)
        _set_qt_edit(win, _MODIFIER_PRODUCT_EDIT, product_name)
        used_dir = win.child_window(auto_id=_MODIFIER_ASSET_DIR_EDIT, control_type="Edit").get_value()
        accept = win.child_window(auto_id=_MODIFIER_ACCEPT_BTN, control_type="Button")
        deadline = time.monotonic() + 3.0
        while not accept.is_enabled() and time.monotonic() < deadline:
            time.sleep(0.2)
        if not accept.is_enabled():
            raise ToolError("Accept stayed disabled in the Modifier Asset(s) dialog after ticking the morphs.")
    except Exception:
        try:
            _invoke_qt_button(hwnd, _MODIFIER_CANCEL_BTN)
        except Exception:  # noqa: BLE001 - Cancel not exposed: close the dialog anyway
            _close_dialog(hwnd)
        raise
    _invoke_qt_button(hwnd, _MODIFIER_ACCEPT_BTN)
    _wait_until_closed(hwnd, dialog_timeout)
    return {"baseDataPath": used_dir, "ticked": ticked}


# Missing-texture prompts raised by ContentMgr.openFile() (Bug-Katalog #6).
# Harvested from the BlackByteDE fork (bacb15f), which found on Studio 6:
#   1. "Missing Files" (App.MissingAssetsDialog, summary)          -> OK
#   2. "Missing File" (one per file, "Could not find file: <path>",
#      Locate... / Skip / Stop Asking)                            -> Skip
#   3. "Missing Files" again                                       -> OK
# Studio 4.24 (verified live) shows only the two summaries, with no widget
# exposed to UI Automation; a posted Enter accepts them. Left open, the load
# blocks the script server, and the fork saw Studio crash.
_MISSING_FILES_TITLE = "Missing Files"
_MISSING_FILE_TITLE = "Missing File"
_MISSING_FILES_ACCEPT_BTN = "App.MissingAssetsDialog.BasicDlgButtonGrpBox.BasicDlgAcceptDialogBtn"


def _studio_windows(pid: int, titles: tuple[str, ...]) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []

    def cb(hwnd: int, _) -> bool:
        try:
            _, wpid = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:  # noqa: BLE001  # pylint: disable=broad-except  # pragma: no cover
            return True
        if wpid == pid and win32gui.IsWindowVisible(hwnd):
            title = win32gui.GetWindowText(hwnd)
            if title in titles:
                found.append((hwnd, title))
        return True

    win32gui.EnumWindows(cb, None)
    return found


def _dismiss_missing_file_prompt(hwnd: int, title: str) -> None:
    """Skip a per-file prompt or accept a summary, on Qt 6 or DS4's Qt 4."""
    buttons = []
    try:
        win = Application(backend="uia").connect(handle=hwnd).window(handle=hwnd)
        buttons = win.descendants(control_type="Button")
    except Exception:  # noqa: BLE001, S110  # pylint: disable=broad-except  # Qt 4: none
        pass
    by_name = {(b.element_info.name or "").strip().lower(): b for b in buttons}
    by_id = {b.element_info.automation_id: b for b in buttons}
    if title == _MISSING_FILE_TITLE:
        if "skip" in by_name:
            by_name["skip"].invoke()
        else:
            # Never Enter here: the default button may be "Locate...".
            _close_dialog(hwnd)
    elif _MISSING_FILES_ACCEPT_BTN in by_id:
        by_id[_MISSING_FILES_ACCEPT_BTN].invoke()
    else:
        _post_enter(hwnd)


def drive_missing_files_dialogs(done: Callable[[], bool], timeout: float = 300.0,
                                poll_interval: float = 0.15) -> int:
    """Dismiss Missing Files / Missing File prompts until ``done()``; return the count.

    Runs in a worker thread next to the load. Missing files are skipped,
    never located; any other window (the load's Progress box) is left alone.
    """
    pid = find_daz_studio_pid()
    deadline = time.monotonic() + timeout
    dismissed = 0
    while not done() and time.monotonic() < deadline:
        for hwnd, title in _studio_windows(pid, (_MISSING_FILES_TITLE, _MISSING_FILE_TITLE)):
            try:
                _dismiss_missing_file_prompt(hwnd, title)
                _wait_until_closed(hwnd, 5.0, poll_interval=0.05)
                dismissed += 1
            except Exception:  # noqa: BLE001, S112  # pylint: disable=broad-except
                continue  # the window closed meanwhile; the next poll sees what is left
        time.sleep(poll_interval)
    return dismissed


def missing_paths_logged_since(log_file: str, offset: int) -> list[str]:
    """Paths Studio logged as "Could not resolve: <path>" after ``offset``.

    Only lines between "Begin asset load" and "Finished asset load" count:
    Studio repeats the warnings shortly after a load finishes (seen live on
    4.24), and those would otherwise land in the next call's window.
    """
    try:
        with open(log_file, "rb") as fh:
            fh.seek(offset)
            text = fh.read().decode("utf-8", "replace")
    except OSError:
        return []
    out: list[str] = []
    loading = False
    for line in text.splitlines():
        if "Begin asset load" in line:
            loading = True
        elif "Finished asset load" in line:
            loading = False
        _, sep, path = line.partition("Could not resolve: ")
        if loading and sep and path.strip() and path.strip() not in out:
            out.append(path.strip())
    return out


async def run_with_missing_files_driver(work: Awaitable[Any], timeout: float = 300.0
                                        ) -> tuple[Any, int]:
    """Await ``work`` while a worker thread dismisses Missing Files prompts."""
    _require_pywinauto()
    find_daz_studio_pid()  # fail before loading when Studio isn't on this machine
    finished = threading.Event()
    driver = asyncio.create_task(
        asyncio.to_thread(drive_missing_files_dialogs, finished.is_set, timeout))
    try:
        result = await work
    finally:
        finished.set()
    return result, await driver
