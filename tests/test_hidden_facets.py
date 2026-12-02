"""Unit tests for daz_get_hidden_facets / daz_set_hidden_facets (daz-mcp-server-949.7,
harvested from the BlackByteDE fork, bacb15f). No Studio needed."""
from __future__ import annotations

import pytest
from fastmcp.exceptions import ToolError

from daz_mcp_server._registry import _REGISTRY
from daz_mcp_server.tools import shell


@pytest.fixture
def calls(monkeypatch):
    seen = []

    async def fake(script_id, args):
        seen.append((script_id, args))
        return {"node": "G8F"}

    monkeypatch.setattr(shell, "_execute_by_id", fake)
    return seen


async def test_get_payload(calls):
    await shell.daz_get_hidden_facets("G8F", only_hidden=False)
    assert calls == [("vangard-get-hidden-facets", {"nodeLabel": "G8F", "onlyHidden": False})]


async def test_set_payload_defaults(calls):
    await shell.daz_set_hidden_facets("G8F", face_groups=["lThigh"])
    assert calls == [("vangard-set-hidden-facets", {
        "nodeLabel": "G8F", "faceGroups": ["lThigh"], "materialGroups": [],
        "hidden": True, "unhideAll": False})]


async def test_set_needs_groups_or_unhide_all(calls):
    with pytest.raises(ToolError, match="unhide_all"):
        await shell.daz_set_hidden_facets("G8F")
    assert calls == []
    await shell.daz_set_hidden_facets("G8F", unhide_all=True)
    assert calls[0][1]["unhideAll"] is True


def test_scripts_use_the_base_mesh_and_rebuild_the_cache():
    get = _REGISTRY["vangard-get-hidden-facets"][1]
    put = _REGISTRY["vangard-set-hidden-facets"][1]
    for script in (get, put):
        assert "getCurrentShape()" in script and "getGeometry()" in script
        assert "resolveNode(label)" in script  # label, name, elementID or path
    assert "isFacetHidden" in get
    # Hide via a selection, show via the group: plain JS index arrays are rejected.
    assert "hideSelectedFacets" in put and "showFacetsByIndexList(g, false)" in put
    # getCachedGeom only sees the flags after a SubD cache rebuild.
    assert 'findProperty("lodlevel")' in put and "forceCacheUpdate" in put
