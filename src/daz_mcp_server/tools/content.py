"""Content browser tools: category listing, browsing, metadata, search, and product loading."""
from __future__ import annotations

import asyncio
import json as _json
import os
import time
from pathlib import Path
from typing import Any, Literal

import httpx
from dazpy.exceptions import DazError
from fastmcp.exceptions import ToolError

from .._annotations import CREATE, DESTRUCTIVE, READ_ONLY
from .._mcp import mcp, _execute_by_id, _execute_by_id_async
from .._client import get_content_browser_client, get_scene, CONTENT_BROWSER_URL
from .._errors import run_tool
from .. import _ui_automation
from .render import daz_wait_for_request


# ---------------------------------------------------------------------------
# Tools — content library (DAZ Studio Script Server registered scripts)
# ---------------------------------------------------------------------------


@mcp.tool(annotations=READ_ONLY)
async def daz_list_categories(parent_path: str = "") -> dict[str, Any]:
    """List content library category subdirectories under a parent path.

    Searches across all configured DAZ content directories and deduplicates by name.

    Args:
        parent_path: Relative path within content directories to list (e.g. "People/Genesis 9").
                     Leave empty to list top-level categories.

    Returns:
        Dict with parent, categories (list of {name, path, duf_count}), and count.
    """
    def _run() -> dict[str, Any]:
        cats = get_scene().content_categories(parent_path)
        return {"parent": parent_path or "/", "count": len(cats),
                "categories": [{"name": c.name, "path": c.path, "duf_count": c.duf_count}
                               for c in cats]}

    return await run_tool(_run)


@mcp.tool(annotations=READ_ONLY)
async def daz_browse_category(
    category_path: str,
    sort_by: Literal["name", "path"] = "name",
) -> dict[str, Any]:
    """List .duf content files in a content library category path.

    Searches all configured DAZ content directories and deduplicates by filename.

    Args:
        category_path: Relative path within content directories (e.g. "People/Genesis 9/Hair").
        sort_by: "name" (case-insensitive by display name, default) or "path"
            (by full path, which groups items by content directory).

    Returns:
        Dict with category, items (list of {name, filename, full_path}), and count.
    """
    sort_keys = {"name": lambda f: (f.name.casefold(), f.full_path.casefold()),
                 "path": lambda f: f.full_path.casefold()}
    if sort_by not in sort_keys:
        raise ToolError(f"sort_by must be one of {', '.join(sort_keys)}; got {sort_by!r}")

    def _run() -> dict[str, Any]:
        files = sorted(get_scene().content_files(category_path), key=sort_keys[sort_by])
        return {"category": category_path or "/", "count": len(files),
                "items": [{"name": f.name, "filename": f.filename, "full_path": f.full_path}
                          for f in files]}

    return await run_tool(_run)


@mcp.tool(annotations=READ_ONLY)
async def daz_get_content_info(file_path: str) -> dict[str, Any]:
    """Read metadata from a .duf content file without loading it into the scene.

    Parses the JSON structure of a .duf file to extract name, type, contributor,
    and other available metadata fields.

    Args:
        file_path: Absolute path to a .duf file on disk.

    Returns:
        Dict with name, type, file_version, contributor, revision, modified, and
        any scene-level asset info found in the file.

    Raises:
        ToolError: If the file does not exist, is not readable, or is not valid JSON.
    """
    path = Path(file_path)
    if not path.exists():
        raise ToolError(f"File not found: {file_path}")
    if not path.suffix.lower() == ".duf":
        raise ToolError(f"Not a .duf file: {file_path}")

    try:
        with open(path, encoding="utf-8") as f:
            data = _json.load(f)
    except (OSError, _json.JSONDecodeError) as e:
        raise ToolError(f"Failed to read {file_path}: {e}") from e

    asset_info = data.get("asset_info", {})
    contributor = asset_info.get("contributor", {})

    result: dict[str, Any] = {
        "path": str(path),
        "name": path.stem,
        "file_version": data.get("file_version", "unknown"),
        "asset_id": asset_info.get("id", ""),
        "type": asset_info.get("type", "unknown"),
        "revision": asset_info.get("revision", ""),
        "modified": asset_info.get("modified", ""),
        "contributor": {
            "author": contributor.get("author", ""),
            "studio": contributor.get("studio", ""),
            "website": contributor.get("website", ""),
        },
    }

    # Try to extract a human-readable description from common locations
    if "scene" in data:
        scene = data["scene"]
        nodes = scene.get("nodes", [])
        if nodes:
            first = nodes[0]
            result["label"] = first.get("label", path.stem)
            if "description" in first:
                result["description"] = first["description"]

    return result


# ---------------------------------------------------------------------------
# Tools — content browser FastAPI server
# ---------------------------------------------------------------------------


@mcp.tool(annotations=READ_ONLY)
async def daz_search_content(query: str, max_results: int = 10) -> dict[str, Any]:
    """Search the DAZ product catalog using semantic vector search.

    Calls the daz-content-browser FastAPI server (POST /api/v1/search).
    Returns a list of matching products with sku, name, description,
    compatible_figures, tags, and store_url fields.

    Returns {"available": false, "reason": "..."} gracefully if the content
    browser is not running.

    Args:
        query: Natural-language search query, e.g. "sci-fi armor for Genesis 9".
        max_results: Maximum number of results to return (default 10).
    """
    client = get_content_browser_client()
    try:
        response = await client.post(
            "/api/v1/search",
            json={"query": query, "max_results": max_results},
        )
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.TimeoutException):
        return {
            "available": False,
            "reason": "Content browser not reachable at " + CONTENT_BROWSER_URL,
        }
    if response.status_code != 200:
        return {
            "available": False,
            "reason": f"Content browser returned HTTP {response.status_code}",
        }
    return response.json()


@mcp.tool(annotations=CREATE)
async def daz_load_product(product_name: str) -> dict[str, Any]:
    """Find a DAZ product by name and load it into the current scene.

    Queries the daz-content-browser product index (GET /api/v1/products?q=<name>)
    to resolve the absolute .duf path, then calls POST /api/v1/scene/load which
    delegates to the DazScriptServer to merge the asset into the scene.

    Returns {"available": false, "reason": "..."} gracefully if the content
    browser is not running or no matching product is found.

    Args:
        product_name: Partial or full product name to search for.
    """
    client = get_content_browser_client()
    try:
        search_response = await client.get("/api/v1/products", params={"q": product_name})
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.TimeoutException):
        return {
            "available": False,
            "reason": "Content browser not reachable at " + CONTENT_BROWSER_URL,
        }
    if search_response.status_code != 200:
        return {
            "available": False,
            "reason": f"Content browser returned HTTP {search_response.status_code}",
        }

    products = search_response.json()
    if isinstance(products, dict):
        products = products.get("products", products.get("results", []))
    if not products:
        return {
            "available": True,
            "found": False,
            "reason": f"No product found matching '{product_name}'",
        }

    product = products[0]
    duf_path = product.get("path") or product.get("file_path") or product.get("duf_path")
    if not duf_path:
        return {
            "available": True,
            "found": True,
            "error": "Product record has no file path",
            "product": product,
        }

    try:
        load_response = await client.post("/api/v1/scene/load", json={"path": duf_path})
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.TimeoutException):
        return {"available": False, "reason": "Content browser not reachable during load"}
    if load_response.status_code != 200:
        return {
            "available": False,
            "reason": f"Scene load returned HTTP {load_response.status_code}",
        }

    result = load_response.json()
    result["product"] = product
    return result


# ---------------------------------------------------------------------------
# Tools — asset compatibility
# ---------------------------------------------------------------------------


@mcp.tool(annotations=READ_ONLY)
async def daz_check_compatibility(asset_path: str, figure_label: str) -> dict[str, Any]:
    """Check if an asset is compatible with the specified figure generation.

    Reads the asset's .duf file to inspect compatible_figures metadata.
    """
    try:
        if not os.path.exists(asset_path):
            return {"compatible": False, "reason": "Asset file not found"}
        with open(asset_path, encoding="utf-8") as f:
            data = _json.load(f)
        asset_info = data.get("asset_info", {})
        compatible = asset_info.get("compatible_figures", [])
        return {
            "asset_path": asset_path,
            "figure_label": figure_label,
            "compatible_figures": compatible,
            "likely_compatible": any(
                figure_label.lower() in str(c).lower() or str(c).lower() in figure_label.lower()
                for c in compatible
            ) if compatible else None,
        }
    except Exception as e:
        return {"compatible": None, "error": str(e)}


# ---------------------------------------------------------------------------
# Tools — Content-Library asset creation
# ---------------------------------------------------------------------------


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_save_prop_asset(
    node_label: str,
    output_path: str,
    vendor_name: str = "Author",
    product_name: str = "Product",
    item_name: str | None = None,
    category: str | None = None,
    compatibility_base: str | None = None,
    compatible_with: str | None = None,
    smart_parent: bool | None = None,
    write_geometry: bool | None = None,
    write_parameters: bool | None = None,
    write_uvs: bool | None = None,
    force_unique_ids: bool | None = None,
    compress_output: bool | None = None,
) -> dict[str, Any]:
    """Save a node as a reusable Content-Library Prop/Figure Support Asset (.duf).

    Silent equivalent of File > Save As > Support Asset > Prop (or Figure)
    Asset via ``DzNodeSupportAssetFilter``: writes the ``.duf`` at
    ``output_path`` and the geometry/UV/rigging data under
    ``<content dir>/data/<vendor>/<product>/<item>/``. The asset then loads
    like any library prop (daz_load_file). No thumbnail is written. For a
    fit-to-figure Wearable Preset use daz_save_wearable_preset.

    Args:
        node_label: Label, name, elementID or Parent/Label of the node.
        output_path: Absolute ``.duf`` path inside one of Studio's configured
            content directories (the error lists them otherwise).
        vendor_name: Asset vendor (default "Author").
        product_name: Asset product (default "Product").
        item_name: Asset item name (default: node_label).
        category: Content-Library category, e.g. "Props/Furniture".
        compatibility_base: Figure the asset declares compatibility with.
        compatible_with: Extra compatible-figure declaration.
        smart_parent: Enable Smart Parent when the asset is applied.
        write_geometry: Include geometry (plugin default: on).
        write_parameters: Include parameter/morph definitions (default: on).
        write_uvs: Include UV sets (default: on).
        force_unique_ids: Regenerate unique asset IDs.
        compress_output: Compress the written files (default: on).

    Returns:
        ``success``, ``node``, ``outputPath``, ``baseDataPath``, ``vendorName``,
        ``productName``, ``itemName``.
    """
    def _run() -> dict[str, Any]:
        node = get_scene().resolve_node(node_label)
        label = node.describe().label
        try:
            base = node.save_support_asset(
                output_path, vendor=vendor_name, product=product_name, item=item_name,
                category=category, compatibility_base=compatibility_base,
                compatible_with=compatible_with, smart_parent=smart_parent,
                write_geometry=write_geometry, write_parameters=write_parameters,
                write_uvs=write_uvs, force_unique_ids=force_unique_ids,
                compress=compress_output)
        except (ValueError, DazError) as e:
            raise ToolError(str(e)) from e
        return {"success": True, "node": label, "outputPath": output_path,
                "baseDataPath": base, "vendorName": vendor_name, "productName": product_name,
                "itemName": item_name or label}

    return await run_tool(_run)


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_save_wearable_preset(
    figure_label: str,
    output_path: str,
    dialog_timeout: float = 30.0,
) -> dict[str, Any]:
    """Save a figure (with everything currently fitted to it) as a reusable
    Wearable(s) Preset — the fit-to-figure asset type, as opposed to
    ``daz_save_prop_asset``'s plain geometry-only Support Asset.

    Headless-*ish* equivalent of **File > Save As > Wearable(s) Preset**.
    "Headless-ish" because the underlying ``DzWearablesAssetFilter`` script
    API (``doSave()``) was found to reproducibly fail with an unexplained
    generic error code under every configuration tried (see
    ``docs/daz-mcp-bridge-bugs.md`` Bug 22 Teil 2 for the full investigation)
    — but the real GUI action works, so this tool drives *that* action's two
    native dialogs directly via Windows UI Automation (``pywinauto``)
    instead. No DAZ Studio window needs to be focused or in the foreground
    for this — everything is done via the accessibility tree and posted
    window messages.

    **Windows-only, and only works when this MCP server process runs on the
    same machine as DAZ Studio** — there is no remote-UI-automation path.

    Args:
        figure_label: Display label of the figure to save (e.g.
            ``"Genesis 8 Female"``). Must already have at least one item
            fit or parented to it — DAZ Studio itself refuses to save a
            Wearable(s) Preset otherwise ("A figure in the scene with other
            objects fit or parented to it must be selected...").
        output_path: Absolute path for the ``.duf`` file. Its parent
            directory is created automatically if missing (the native save
            dialog does **not** create missing subfolders on its own and
            errors instead).
        dialog_timeout: Seconds to wait for each native dialog to appear/
            close before giving up (default 30s). Increase if DAZ Studio is
            slow to respond (e.g. a very heavy scene).

    Returns:
        Dict with success and outputPath.

    Notes:
        - Bundles **every** item currently fit/parented to the figure, not
          just one you care about — the dialog's own node-selection
          checklist has no confirmed programmatic toggle mechanism (its
          items are custom-painted, not standard checkable controls; see
          Bug 22 Teil 2). If the figure is wearing other things you don't
          want included, unfit them first (``daz_unfit_item``), save, then
          re-fit them.
        - Produces a real thumbnail (``<output>.duf.png``/``.tip.png``)
          automatically — unlike ``daz_save_prop_asset``, which does not.
        - Live-verified end to end (2026-09-09) against a real figure with
          a fitted test prop, then fully reverted — no lasting scene changes.
    """
    _ui_automation._require_pywinauto()  # pylint: disable=protected-access
    # Stays a registered script: DzWearablesAssetFilterAction opens Studio's
    # save dialog, which only UI automation (below) can drive; its asset filter
    # has no working silent doSave() (see docstring).
    await _execute_by_id_async("vangard-trigger-wearable-save", {"figureLabel": figure_label})
    return await asyncio.to_thread(
        _ui_automation.drive_wearable_preset_save, output_path, dialog_timeout
    )


def _find_saved_modifier_files(
    base_data_path: str, vendor_name: str, product_name: str, morphs: list[dict], since: float,
) -> dict[str, str]:
    """Locate the ``.dsf`` written for each morph, newer than ``since``.

    DAZ Studio writes ``<base>/data/<asset vendor>/<asset product>/<item>/
    Morphs/<vendor>/<product>/<morph>.dsf``; the first three folders come from
    the *node's* own asset, not from the dialog, so they are globbed.
    """
    data_dir = Path(base_data_path) / "data"
    found: dict[str, str] = {}
    for m in morphs:
        for stem in dict.fromkeys((m["name"], m["label"])):
            pattern = f"*/*/*/Morphs/{vendor_name}/{product_name}/{stem}.dsf"
            hits = [p for p in data_dir.glob(pattern) if p.stat().st_mtime >= since]
            if hits:
                found[m["name"]] = str(max(hits, key=lambda p: p.stat().st_mtime))
                break
    return found


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_save_modifier_asset(
    node_label: str,
    morph_names: list[str],
    vendor_name: str,
    product_name: str,
    base_data_path: str | None = None,
    dialog_timeout: float = 30.0,
) -> dict[str, Any]:
    """Save named morphs of a node as Content-Library Modifier Assets (.dsf).

    File > Save As > Support Asset > Modifier Asset(s) with exactly
    ``morph_names`` ticked: the morphs then load with the item in every scene
    (e.g. a morph made with daz_load_morph_pro on clothing). The script API
    writes nothing (Bug-Katalog #37), so this drives the dialog by UI
    Automation and keyboard: Windows only, same machine as DAZ Studio, an
    unlocked desktop, and Studio comes to the foreground briefly (don't type
    meanwhile). The node must be backed by a saved Figure/Prop Asset
    (daz_save_prop_asset), else Studio refuses and the error says so.
    Overwrites existing .dsf files of the same name.

    Args:
        node_label: Label, name, elementID or Parent/Label of the node.
        morph_names: Internal names or labels of the morphs to save.
        vendor_name: Folder Morphs/<vendor>/.
        product_name: Folder Morphs/<vendor>/<product>/.
        base_data_path: A configured content directory (default: the dialog's).
        dialog_timeout: Seconds to wait for the dialog (default 30).

    Returns:
        ``success``, ``node``, ``baseDataPath``, ``vendorName``,
        ``productName``, ``morphs`` (ticked rows) and ``files`` (morph -> .dsf).
    """
    _ui_automation.require_interactive_desktop()
    if not morph_names:
        raise ToolError("morph_names must list at least one morph to save.")

    pre = await _execute_by_id(
        "vangard-modifier-asset-preflight",
        {"nodeLabel": node_label, "morphNames": morph_names},
    )
    if str(pre.get("studioVersion", "")).startswith("4."):
        # DS4's Qt 4 exposes none of the dialog's widgets (tree, fields,
        # buttons) to UI Automation (verified live on 4.24), so the dialog
        # cannot be driven there; refuse before it is opened.
        raise ToolError(
            f"daz_save_modifier_asset needs DAZ Studio 6; this is {pre['studioVersion']}, "
            "whose dialogs UI Automation cannot drive."
        )
    if pre["missing"]:
        available = [a["name"] for a in pre["available"]]
        raise ToolError(
            f"Morph(s) {pre['missing']} not found on '{pre['node']}'. Available: {available}"
        )
    if base_data_path is not None:
        norm = os.path.normcase(os.path.normpath(base_data_path))
        dirs = pre["contentDirectories"]
        match = next((d for d in dirs if os.path.normcase(os.path.normpath(d)) == norm), None)
        if match is None:
            raise ToolError(
                f"base_data_path {base_data_path!r} is not a configured content directory: {dirs}"
            )
        base_data_path = match

    started = time.time() - 2.0
    # Stays a registered script: DzModifierAssetFilterAction opens a modal dialog
    # that only UI automation (below) can drive.
    submitted = await _execute_by_id_async(
        "vangard-trigger-modifier-asset-save", {"nodeLabel": node_label}
    )
    ui = await asyncio.to_thread(
        _ui_automation.drive_modifier_asset_save,
        pre["morphs"], vendor_name, product_name, base_data_path, dialog_timeout,
    )
    await daz_wait_for_request(submitted["request_id"], poll_interval_seconds=0.5,
                               timeout_seconds=dialog_timeout + 30)

    # DAZ finishes writing shortly after the dialog closes: poll briefly.
    deadline = time.monotonic() + min(dialog_timeout, 10.0)
    files = _find_saved_modifier_files(ui["baseDataPath"], vendor_name, product_name,
                                       pre["morphs"], started)
    while len(files) < len(pre["morphs"]) and time.monotonic() < deadline:
        await asyncio.sleep(0.3)
        files = _find_saved_modifier_files(ui["baseDataPath"], vendor_name, product_name,
                                           pre["morphs"], started)
    missing_files = [m["name"] for m in pre["morphs"] if m["name"] not in files]
    if missing_files:
        raise ToolError(
            f"Dialog accepted, but no new .dsf found for {missing_files} under "
            f"{ui['baseDataPath']}/data/*/*/*/Morphs/{vendor_name}/{product_name}/"
        )
    return {
        "success": True,
        "node": pre["node"],
        "baseDataPath": ui["baseDataPath"],
        "vendorName": vendor_name,
        "productName": product_name,
        "morphs": ui["ticked"],
        "files": files,
    }
