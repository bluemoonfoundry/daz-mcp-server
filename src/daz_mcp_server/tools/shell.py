"""Geometry Shell tools (Bug-Katalog #31/#35).

A Geometry Shell is a copy of a node's surface pushed out by an offset, with
its own materials: used for tattoos, makeup and wet or dirt layers. Shells
carry per-face-group visibility as properties (``facet_group_<name>_vis``),
saved in the .duf. Hiding polygons of a plain mesh the Geometry Editor way is
scriptable too (daz_get_hidden_facets / daz_set_hidden_facets, harvested from
the BlackByteDE fork), but Studio does not save that state.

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


@mcp.tool(annotations=READ_ONLY)
async def daz_get_hidden_facets(node_label: str, only_hidden: bool = True) -> dict[str, Any]:
    """Report which polygons of a mesh are hidden (Geometry Editor hide state).

    Sums the hidden flags of the node's base mesh per face group and per
    material group (surface). daz_export_obj drops hidden polygons unless
    ``include_hidden=True``. Studio does not save this state in the .duf: after
    a reload it reads 0 (a Geometry Shell's visibility is saved).

    Args:
        node_label: Label, name, elementID or Parent/Label of a figure or prop.
        only_hidden: List only groups with hidden polygons (default); False
            lists every group, e.g. to find group names.

    Returns:
        ``node``, ``total_facets``, ``hidden_facets``, ``face_groups`` and
        ``material_groups`` (each ``[{name, facets, hidden}]``).
    """
    return await _execute_by_id("vangard-get-hidden-facets", {
        "nodeLabel": node_label, "onlyHidden": only_hidden})


@mcp.tool(annotations=EDIT)
async def daz_set_hidden_facets(
    node_label: str,
    face_groups: list[str] | None = None,
    material_groups: list[str] | None = None,
    hidden: bool = True,
    unhide_all: bool = False,
) -> dict[str, Any]:
    """Hide or show whole face groups or surfaces of a mesh, like the Geometry Editor.

    Then rebuilds the cached mesh so the viewport, renders and exporters see
    the change at once. Not saved in the .duf; for a hide that persists use a
    Geometry Shell (daz_create_geometry_shell + daz_set_shell_visibility).

    Args:
        node_label: Label, name, elementID or Parent/Label of a figure or prop.
        face_groups: Face group names, e.g. ``["lThigh", "rThigh"]``
            (daz_get_hidden_facets(only_hidden=False) lists them).
        material_groups: Material group (surface) names.
        hidden: True (default) hides the groups, False shows them.
        unhide_all: First show every polygon; with groups, hides exactly those.

    Returns:
        ``node``, ``hidden``, ``applied`` (``[{group, kind, facets}]``),
        ``errors`` (unknown groups, skipped), ``hidden_facets``,
        ``total_facets``, ``cache_refreshed``.
    """
    if not face_groups and not material_groups and not unhide_all:
        raise ToolError("Pass face_groups and/or material_groups, or unhide_all=True.")
    return await _execute_by_id("vangard-set-hidden-facets", {
        "nodeLabel": node_label, "faceGroups": face_groups or [],
        "materialGroups": material_groups or [], "hidden": hidden,
        "unhideAll": unhide_all})
