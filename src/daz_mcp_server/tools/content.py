"""Content browser tools: category listing, browsing, metadata, search, and product loading."""
from __future__ import annotations

import asyncio
import functools
import gzip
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
from .._client import (CONTENT_BROWSER_URL, get_async_daz_client,
                       get_content_browser_client, get_scene)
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
    like any library prop (daz_load_file). It writes no thumbnail; run
    daz_render_asset_thumbnail on the node afterwards. For a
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


def _thumbnail_outputs(duf_path: str) -> list[dict[str, Any]]:
    """The Content Library's thumbnail files for a ``.duf``: ``<name>.duf.png``
    (91x91, list view) and ``<name>.tip.png`` (256x256, tooltip)."""
    duf = duf_path.replace("\\", "/")
    stem = duf[:-4] if duf.lower().endswith(".duf") else duf
    return [{"path": f"{stem}.duf.png", "size": 91}, {"path": f"{stem}.tip.png", "size": 256}]


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_render_asset_thumbnail(node_labels: list[str], duf_path: str) -> dict[str, Any]:
    """Render Content-Library thumbnails for an asset ``.duf``.

    Writes ``<name>.duf.png`` (91 px) and ``<name>.tip.png`` (256 px) next to
    ``duf_path`` (transparent background, replacing existing ones); asset saves
    write none. A Viewport-engine render of only ``node_labels`` and their
    children from a temporary 3/4 front camera; the scene is restored after.

    Args:
        node_labels: Label, name or elementID of each node; framed together.
        duf_path: The asset's ``.duf`` path (need not exist yet).

    Returns:
        success, nodes, files (``{path, size}``), restoreErrors (normally empty).
    """
    if not node_labels:
        raise ToolError("node_labels must name at least one node")
    return await _execute_by_id(
        "vangard-render-asset-thumbnail",
        {"nodeLabels": node_labels, "outputs": _thumbnail_outputs(duf_path)})


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_save_wearable_preset(
    figure_label: str,
    output_path: str,
    items: list[str] | None = None,
    overwrite: bool = False,
    include_pose: bool = False,
    pose_selection: Literal["modified", "all"] = "modified",
    include_simulation_data: bool = True,
    compress: bool = True,
    smart_parent: bool = True,
    thumbnail: bool = True,
    use_ui_automation: bool = False,
    dialog_timeout: float = 30.0,
) -> dict[str, Any]:
    """Save items fitted to a figure as a Wearable(s) Preset (.duf).

    Headless File > Save As > Wearable(s) Preset (``DzWearablesAssetFilter``):
    no dialogs, any OS, Studio 4.24 or 6. Loading the preset fits its items to
    the selected figure. Safe to repeat with ``overwrite=True``.

    Args:
        figure_label: The figure the items are fitted or parented to.
        output_path: Absolute path; the extension becomes ``.duf``.
        items: Labels of the items to save (default: everything fitted or
            parented to the figure). Labels must be unique in the scene.
        overwrite: Replace an existing file; otherwise it is refused.
        include_pose: Save the figure's pose too (e.g. a heel pose for shoes),
            applied to the figure the preset is loaded onto.
        pose_selection: With include_pose: "modified" (only values that differ
            from default) or "all" (every transform).
        include_simulation_data: Include dForce simulation data (default on).
        compress: Compress the file (default on).
        smart_parent: Smart-parent the items on load (default on).
        thumbnail: Also write the Content Library thumbnails
            (daz_render_asset_thumbnail); a failure is reported as
            ``thumbnailError`` and does not fail the save.
        use_ui_automation: Drive the real dialogs instead (Windows, Studio 6,
            same machine; always bundles every item, so no ``items``).
        dialog_timeout: Seconds per dialog with ``use_ui_automation``.

    Returns:
        ``success``, ``figure``, ``outputPath``, ``items``, ``overwrote``,
        ``poseProperties`` and ``thumbnails`` (or ``thumbnailError``).
    """
    if use_ui_automation:
        return await _save_wearable_preset_ui(
            figure_label, output_path, items, overwrite, include_pose, pose_selection,
            include_simulation_data, compress, dialog_timeout)
    result = await _execute_by_id("vangard-save-wearable-preset", {
        "figureLabel": figure_label, "outputPath": output_path, "items": items or [],
        "overwrite": overwrite, "includePose": include_pose, "poseSelection": pose_selection,
        "saveSimulationData": include_simulation_data, "compress": compress,
        "smartParent": smart_parent})
    if thumbnail:
        try:
            thumbs = await daz_render_asset_thumbnail(result["items"], result["outputPath"])
            result["thumbnails"] = thumbs["files"]
        except ToolError as exc:
            result["thumbnailError"] = str(exc)
    return result


async def _save_wearable_preset_ui(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    figure_label: str, output_path: str, items: list[str] | None, overwrite: bool,
    include_pose: bool, pose_selection: str, include_simulation_data: bool, compress: bool,
    dialog_timeout: float,
) -> dict[str, Any]:
    """daz_save_wearable_preset through Studio's own dialogs (Windows UI Automation)."""
    if items:
        raise ToolError("items can't be combined with use_ui_automation=True: the dialog "
                        "always bundles every item fitted to the figure")
    _ui_automation._require_pywinauto()  # pylint: disable=protected-access
    out = Path(output_path)
    if out.exists() and not overwrite:
        raise ToolError(f"{out} already exists; pass overwrite=True to replace it.")
    try:
        studio = str(((await get_async_daz_client().capabilities()).get("studio")
                      or {}).get("version", ""))
    except DazError:
        studio = ""  # older plugin without /capabilities: let the dialogs decide
    if studio.startswith("4."):
        raise ToolError(
            f"use_ui_automation needs DAZ Studio 6; this is {studio}, whose dialogs UI "
            "Automation cannot drive. Use the default headless save.")
    await _execute_by_id_async("vangard-trigger-wearable-save", {"figureLabel": figure_label})
    return await asyncio.to_thread(functools.partial(
        _ui_automation.drive_wearable_preset_save, output_path, dialog_timeout,
        overwrite=overwrite, include_pose=include_pose, pose_selection=pose_selection,
        include_simulation_data=include_simulation_data, compress=compress))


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


async def _save_modifier_asset_headless(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    pre: dict[str, Any], base_data_path: str | None, vendor_name: str, product_name: str,
    compress: bool, force_unique_ids: bool,
) -> dict[str, Any]:
    """daz_save_modifier_asset through DzModifierSupportAssetFilter.doSave()."""
    base = base_data_path or pre.get("assetContentDir") or pre["contentDirectories"][0]
    names = [m["name"] for m in pre["morphs"]]
    started = time.time() - 2.0
    await _execute_by_id("vangard-save-modifier-asset", {
        "nodeLabel": pre["node"], "morphNames": names, "baseDataPath": base,
        "vendorName": vendor_name, "productName": product_name,
        "compress": compress, "forceUniqueIds": force_unique_ids})
    files: dict[str, str] | None = None
    if Path(base).is_dir():
        files = _find_saved_modifier_files(base, vendor_name, product_name, pre["morphs"], started)
        missing = [n for n in names if n not in files]
        if missing:
            raise ToolError(
                f"doSave succeeded, but no new .dsf found for {missing} under "
                f"{base}/data/*/*/*/Morphs/{vendor_name}/{product_name}/ (Studio skips "
                "morphs from cloud-encrypted files)")
    return {"success": True, "node": pre["node"], "baseDataPath": base,
            "vendorName": vendor_name, "productName": product_name,
            "morphs": names, "files": files}


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_save_modifier_asset(
    node_label: str,
    morph_names: list[str],
    vendor_name: str,
    product_name: str,
    base_data_path: str | None = None,
    compress: bool = True,
    force_unique_ids: bool = False,
    use_ui_automation: bool = False,
    dialog_timeout: float = 30.0,
) -> dict[str, Any]:
    """Save named morphs of a node as Content-Library Modifier Assets (.dsf).

    Headless File > Save As > Support Asset > Modifier Asset(s)
    (``DzModifierSupportAssetFilter``): the morphs then load with the item in
    every scene (e.g. a morph made with daz_load_morph_pro on clothing). The
    node must be backed by a saved Figure/Prop Asset (daz_save_prop_asset).
    Overwrites existing .dsf files of the same name.

    Args:
        node_label: Label, name, elementID or Parent/Label of the node.
        morph_names: Internal names or labels of the morphs to save.
        vendor_name: Folder Morphs/<vendor>/.
        product_name: Folder Morphs/<vendor>/<product>/.
        base_data_path: A configured content directory (default: the one the
            node's asset is in).
        compress: Compress the files (default on).
        force_unique_ids: Give the saved morphs new unique ids.
        use_ui_automation: Drive the real dialog instead (Windows, Studio 6,
            unlocked desktop; Studio comes to the foreground briefly).
        dialog_timeout: Seconds to wait for the dialog with use_ui_automation.

    Returns:
        ``success``, ``node``, ``baseDataPath``, ``vendorName``,
        ``productName``, ``morphs`` and ``files`` (morph -> .dsf; null when
        the content directory isn't reachable from this machine).
    """
    if not morph_names:
        raise ToolError("morph_names must list at least one morph to save.")
    if use_ui_automation:
        _ui_automation.require_interactive_desktop()

    pre = await _execute_by_id(
        "vangard-modifier-asset-preflight",
        {"nodeLabel": node_label, "morphNames": morph_names},
    )
    if use_ui_automation and str(pre.get("studioVersion", "")).startswith("4."):
        # DS4's Qt 4 exposes none of the dialog's widgets (tree, fields,
        # buttons) to UI Automation (verified live on 4.24), so the dialog
        # cannot be driven there; refuse before it is opened.
        raise ToolError(
            f"use_ui_automation needs DAZ Studio 6; this is {pre['studioVersion']}, whose "
            "dialogs UI Automation cannot drive. Use the default headless save."
        )
    if pre["missing"]:
        available = [a["name"] for a in pre["available"]]
        raise ToolError(
            f"Morph(s) {pre['missing']} not found on '{pre['node']}'. Available: {available}"
        )
    if not pre.get("isSavedAsset", True):
        raise ToolError(
            f"'{pre['node']}' is not backed by a saved Figure/Prop Asset (.dsf; asset file: "
            f"{pre.get('assetFile') or 'none'}). Save it with daz_save_prop_asset first."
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

    if not use_ui_automation:
        return await _save_modifier_asset_headless(
            pre, base_data_path, vendor_name, product_name, compress, force_unique_ids)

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


def _pose_preset_stats(path: Path) -> dict[str, int]:
    """Count the channels in a written pose preset (gzip or plain DSON)."""
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    channels = _json.loads(raw).get("scene", {}).get("animations", [])
    keys = [len(c.get("keys", [])) for c in channels]
    return {"channels": len(channels), "animatedChannels": sum(1 for n in keys if n > 1),
            "maxKeys": max(keys, default=0)}


@mcp.tool(annotations=DESTRUCTIVE)
async def daz_save_pose_preset(
    figure_label: str,
    output_path: str,
    start_frame: int | None = None,
    end_frame: int | None = None,
    current_frame_only: bool = False,
    include_morphs: bool = True,
    bypass_filter: bool = False,
    overwrite: bool = False,
    compress: bool | None = None,
    thumbnail: bool = False,
) -> dict[str, Any]:
    """Save a figure's pose as a Content-Library Pose Preset (.duf).

    Headless File > Save As > Pose Preset (``DzPoseAssetFilter``). By default
    the scene's animated range, like the dialog's Animated Range; the channels
    match a dialog save. Unlike daz_save_pose (JSON for daz_load_pose), the
    preset loads in Studio's Content Library: daz_load_file on a selected
    figure.

    Args:
        figure_label: Label, name, elementID or Parent/Label of the figure.
        output_path: Absolute path; the extension becomes ``.duf``.
        start_frame: First frame (default: the scene range's start).
        end_frame: Last frame, inclusive (default: the scene range's end).
        current_frame_only: Save only the current frame (a static pose).
        include_morphs: Offer the figure's morphs too (default on; the filter
            still drops non-pose morphs).
        bypass_filter: Save every offered property, not just pose ones.
        overwrite: Replace an existing file; otherwise it is refused.
        compress: Compress the file (Studio default: on).
        thumbnail: Also write the Content Library thumbnails of the figure.

    Returns:
        ``success``, ``figure``, ``outputPath``, ``overwrote``, ``startFrame``
        / ``endFrame`` (null with current_frame_only), and when the file is
        reachable from here ``channels``, ``animatedChannels``, ``maxKeys``.
    """
    if (not current_frame_only and start_frame is not None and end_frame is not None
            and end_frame < start_frame):
        raise ToolError(f"end_frame ({end_frame}) is before start_frame ({start_frame})")
    duf = Path(output_path).with_suffix(".duf")
    optional = {"startFrame": start_frame, "endFrame": end_frame, "compressOutput": compress}
    payload: dict[str, Any] = {
        "figureLabel": figure_label, "outputPath": duf.as_posix(),
        "currentFrameOnly": current_frame_only, "includeMorphs": include_morphs,
        "bypassFilter": bypass_filter, "overwrite": overwrite,
        **{k: v for k, v in optional.items() if v is not None}}
    result = await _execute_by_id("vangard-save-pose-preset", payload)
    if duf.is_file():
        stats = _pose_preset_stats(duf)
        if stats["channels"] == 0:
            raise ToolError(f"doSave succeeded, but {duf} has no channels: nothing on "
                            f"'{result['figure']}' passed the Pose Preset filter")
        result.update(stats)
    if thumbnail:
        try:
            thumbs = await daz_render_asset_thumbnail([result["figure"]], result["outputPath"])
            result["thumbnails"] = thumbs["files"]
        except ToolError as exc:
            result["thumbnailError"] = str(exc)
    return result
