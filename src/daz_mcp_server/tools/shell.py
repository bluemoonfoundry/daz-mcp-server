"""Geometry Shell tools (Bug-Katalog #31/#35).

A Geometry Shell is a copy of a node's surface pushed out by an offset, with
its own materials: used for tattoos, makeup and wet or dirt layers. Shells
also carry the only scriptable per-face-group visibility in DAZ Studio: one
``facet_group_<name>_vis`` property per face group. A plain mesh hidden in
the Geometry Editor exposes no hide state to scripts at all, so hiding parts
of an item from a script means putting a shell over it and toggling those.

Registered scripts throughout: dazpy has no geometry-shell API, and creating
a shell needs Studio's ``DzNewGeometryShellAction``, whose confirmation
dialog only a human or Windows UI Automation can accept (``new
DzGeometryShellNode()`` produces no geometry).
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastmcp.exceptions import ToolError

from .._annotations import CREATE, EDIT, READ_ONLY
from .. import _ui_automation
from .._mcp import mcp, _execute_by_id, _execute_by_id_async
from .render import daz_wait_for_request


@mcp.tool(annotations=CREATE)
async def daz_create_geometry_shell(
    target_node_label: str,
    auto_confirm: bool = True,
    dialog_timeout: float = 30.0,
) -> dict[str, Any]:
    """Create a Geometry Shell over a node (Create > New Geometry Shell).

    Studio shows a "Create New Geometry Shell" dialog. With ``auto_confirm``
    (default) this tool clicks Accept through Windows UI Automation and
    returns the result; that needs ``pywinauto`` and this server on the DAZ
    Studio machine. With ``auto_confirm=False`` it returns a ``request_id``
    at once: tell the user to click the dialog straight away (a modal dialog
    left open can crash Studio), then collect it with ``daz_observe_job``.

    Args:
        target_node_label: The figure or prop to shell.
        auto_confirm: Accept the dialog automatically (Windows only).
        dialog_timeout: Seconds to wait for the dialog with ``auto_confirm``.

    Returns:
        The request's result: success, node (the shell's label, parented
        under the target, 0.1 cm offset), target and has_geometry. Set its
        look with the material tools.
    """
    if auto_confirm:
        _ui_automation._require_pywinauto()  # pylint: disable=protected-access
    submitted = await _execute_by_id_async(
        "vangard-create-geometry-shell", {"targetNodeLabel": target_node_label})
    if not auto_confirm:
        return submitted
    await asyncio.to_thread(_ui_automation.drive_geometry_shell_create, dialog_timeout)
    return await daz_wait_for_request(submitted["request_id"], poll_interval_seconds=1.0,
                                      timeout_seconds=dialog_timeout + 60)


@mcp.tool(annotations=READ_ONLY)
async def daz_list_geometry_shells() -> dict[str, Any]:
    """List every Geometry Shell in the scene.

    Returns:
        count and nodes: ``[{label, name, target, has_geometry, materials}]``.
        Pass a material label to the material tools to change the shell's look.
    """
    return await _execute_by_id("vangard-list-geometry-shells")


@mcp.tool(annotations=READ_ONLY)
async def daz_get_shell_visibility(shell_label: str) -> dict[str, Any]:
    """List a Geometry Shell's face groups and whether each is visible.

    Only works on a shell node: Studio exposes no hide state for the face
    groups of a regular mesh (see ``daz_create_geometry_shell``).

    Returns:
        node, count and groups: ``[{name, label, visible}]``.
    """
    return await _execute_by_id("vangard-get-shell-visibility", {"shellLabel": shell_label})


@mcp.tool(annotations=EDIT)
async def daz_set_shell_visibility(
    shell_label: str,
    group_visibility: dict[str, bool],
) -> dict[str, Any]:
    """Show or hide face groups of a Geometry Shell.

    Args:
        shell_label: The shell node.
        group_visibility: Face group to visible, keyed by the group's label
            or its property name (``facet_group_<name>_vis``), as listed by
            ``daz_get_shell_visibility``.

    Returns:
        node, applied (``[{group, name, visible}]``) and errors (unknown
        groups, skipped).
    """
    if not group_visibility:
        raise ToolError("group_visibility is empty")
    return await _execute_by_id("vangard-set-shell-visibility", {
        "shellLabel": shell_label,
        "groupVisibility": group_visibility,
    })
