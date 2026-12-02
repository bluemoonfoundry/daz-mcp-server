"""Every tool declares MCP annotations (see _annotations.py for the categories)."""
from __future__ import annotations

import pytest

from daz_mcp_server import _annotations
from daz_mcp_server._mcp import mcp
import daz_mcp_server.tools  # noqa: F401  (registers every tool)

_CATEGORIES = {
    "READ_ONLY": _annotations.READ_ONLY,
    "EDIT": _annotations.EDIT,
    "CREATE": _annotations.CREATE,
    "DESTRUCTIVE": _annotations.DESTRUCTIVE,
}


async def _tools():
    return await mcp.list_tools(run_middleware=False)


async def test_every_tool_declares_one_annotation_category():
    unannotated = [t.name for t in await _tools()
                   if t.annotations not in _CATEGORIES.values()]
    assert not unannotated, f"add annotations=READ_ONLY/EDIT/CREATE/DESTRUCTIVE to: {unannotated}"


async def test_no_tool_claims_open_world_access():
    assert all(t.annotations.openWorldHint is False for t in await _tools())


@pytest.mark.parametrize("name, category", [
    ("daz_delete_node", "DESTRUCTIVE"),
    ("daz_load_file", "DESTRUCTIVE"),
    ("daz_save_scene", "DESTRUCTIVE"),
    ("daz_clear_animation", "DESTRUCTIVE"),
    ("daz_import_node_config", "DESTRUCTIVE"),
    ("daz_execute", "DESTRUCTIVE"),
    ("daz_run_script_job", "DESTRUCTIVE"),
    ("daz_submit_script", "DESTRUCTIVE"),
    ("daz_inspect_scene", "READ_ONLY"),
    ("daz_preview", "READ_ONLY"),
    ("daz_get_node", "READ_ONLY"),
    ("daz_recipe_plan", "READ_ONLY"),
    ("daz_set_property", "EDIT"),
    ("daz_recipe_apply", "EDIT"),
    ("daz_create_camera", "CREATE"),
    ("daz_render_async", "CREATE"),
])
async def test_key_tools_are_classified_as_expected(name, category):
    tool = await mcp.get_tool(name)
    assert tool.annotations == _CATEGORIES[category]


async def test_read_only_tools_do_not_look_like_writers():
    writer_verbs = ("set_", "create_", "delete_", "save_scene", "load_", "execute", "render",
                    "apply_", "animate_", "export_", "import_")
    suspicious = [t.name for t in await _tools()
                  if t.annotations.readOnlyHint
                  and t.name.removeprefix("daz_").startswith(writer_verbs)]
    assert not suspicious
