"""Iray Canvases (extra render passes) for daz_render (dhu.17)."""
from __future__ import annotations

import os
import tempfile
from typing import Any, Callable

from fastmcp.exceptions import ToolError

from . import _exr


#: Canvas types by lower-case name (Render Settings > Advanced > Canvases).
CANVAS_TYPES = {t.lower(): t for t in (
    "Depth", "Normal", "Distance", "Alpha", "Diffuse", "Specular", "Glossy", "Emission",
    "Irradiance", "Shadow", "AmbientOcclusion", "MaterialID", "ObjectID",
    "TextureCoordinate", "WorldPosition")}

# Studio 6 runs scripts on Qt6's QJSEngine. A canvas definition has no
# QObject parent, so once a script holds one the engine owns it and its GC
# deletes it, while DzIrayPropertyHolder keeps the dangling pointer:
# getCanvasDefinition(i) then reads null, and findCanvasDefinition() or
# clearCanvasDefinitions() crash Studio in QV4::QObjectWrapper::wrap
# (confirmed live on 6.26, dhu.26). So every canvas a script touches is pinned
# in __dazCanvasPins on the script engine's global object (Studio 4's QtScript
# has no globalThis, so it is reached with (function(){ return this; })()), the
# list dazpy, daz-ts and the plugin's
# /render script share in the one persistent script engine (dhu.27); a list
# that already holds a dead entry is reported, never searched; and removal
# walks the list by index instead of calling findCanvasDefinition.
_CANVAS_PRELUDE = """
  var objs = App.getRenderMgr().getRenderElementObjects(), h = null;
  for (var i = 0; i < objs.length; i++)
    if (objs[i] && objs[i].className() == "DzIrayPropertyHolder") { h = objs[i]; break; }
  var g = (function() { return this; })();
  var pins = g.__dazCanvasPins || (g.__dazCanvasPins = []);
  function pin(c) { if (c && pins.indexOf(c) < 0) pins.push(c); return c; }
  function walk() {
    var list = {byName: {}, dead: 0, count: h.getNumCanvasDefinitions()};
    for (var k = 0; k < list.count; k++) {
      var c = pin(h.getCanvasDefinition(k));
      if (c) list.byName[c.name] = c; else list.dead++;
    }
    return list;
  }
  function unpinDeleted() {
    // A deleted canvas reads name undefined on Studio 6; Studio 4 throws.
    g.__dazCanvasPins = pins.filter(function(p) {
      try { return p && p.name !== undefined; } catch (e) { return false; }
    });
  }
"""

# Turns canvases on for one render: adds the missing ones, then a Beauty canvas
# made active, because Studio otherwise saves the last canvas touched (e.g.
# Depth, clipped to 8 bits) as the main image (confirmed live, Studio 4.24).
# Returns what to undo, or {error: ...} after undoing its own additions.
CANVAS_SETUP = """(function(types){""" + _CANVAS_PRELUDE + """
  if (!h) return null;
  var list = walk();
  if (list.dead) return {error: "dead", count: list.count, dead: list.dead};
  var state = {enabled: h.renderToCanvases, added: [], active: null};
  var ac = h.findProperty("Active Canvas");
  if (ac) state.active = ac.getValue();
  var want = types.concat(["Beauty"]);
  for (var t = 0; t < want.length; t++) {
    if (list.byName[want[t]]) continue;
    var c = pin(h.findCanvasDefinition(want[t], true));
    if (!c) {
      for (var a = 0; a < state.added.length; a++) h.removeCanvasDefinition(list.byName[state.added[a]]);
      unpinDeleted();
      return {error: "create", canvas: want[t]};
    }
    c.canvasType = c.canvasTypeFromString(want[t]);
    list.byName[want[t]] = c;
    state.added.push(want[t]);
  }
  h.renderToCanvases = true;
  if (ac) ac.setValueFromString("Beauty");
  return state;
})(getArguments()[0].types)"""

CANVAS_RESTORE = """(function(st){""" + _CANVAS_PRELUDE + """
  if (!h) return false;
  var list = walk();
  for (var a = 0; a < st.added.length; a++) {
    var c = list.byName[st.added[a]];
    if (c) h.removeCanvasDefinition(c);
  }
  unpinDeleted();
  h.renderToCanvases = st.enabled;
  var ac = h.findProperty("Active Canvas");
  if (ac && st.active !== null) ac.setValue(st.active);
  var pane = MainWindow.getPaneMgr().findPane("DzRenderSettingsPane");
  if (pane) pane.refresh();
  return list.dead ? {dead: list.dead} : true;
})(getArguments()[0].state)"""

#: Why a list with a dead entry is refused (see CANVAS_SETUP).
DEAD_CANVAS_HINT = (
    "DAZ Studio's Iray canvas list holds {dead} deleted canvas definition(s), freed by a "
    "script that held them; looking canvases up now can crash DAZ Studio. Save the scene "
    "and restart DAZ Studio before rendering with canvases. Don't call "
    "clearCanvasDefinitions() to fix it: it crashes on the same dead entries.")


def setup_error(state: dict[str, Any]) -> ToolError:
    """The ToolError for a CANVAS_SETUP result that carries ``error``."""
    if state.get("error") == "dead":
        return ToolError(DEAD_CANVAS_HINT.format(dead=state.get("dead")))
    return ToolError(f"DAZ Studio did not create the {state.get('canvas')} canvas "
                     "(findCanvasDefinition returned null); no canvases were changed.")


def canvas_types(canvases: list[str]) -> list[str]:
    types = []
    for name in canvases:
        canonical = CANVAS_TYPES.get(str(name).strip().lower())
        if canonical is None:
            raise ToolError(f"Unknown canvas {name!r}. Valid: {', '.join(sorted(CANVAS_TYPES))}")
        if canonical not in types:
            types.append(canonical)
    return types


def canvas_paths(output_path: str, types: list[str]) -> dict[str, str]:
    """Where Studio writes each canvas: <dir>/<base>_canvases/<base>-<name>-<type>.exr."""
    folder, filename = os.path.split(output_path)
    base = os.path.splitext(filename)[0]
    sep = "\\" if "\\" in output_path and "/" not in output_path else "/"
    root = f"{folder}{sep}{base}_canvases" if folder else f"{base}_canvases"
    return {t.lower(): f"{root}{sep}{base}-{t}-{t}.exr" for t in types}


def fetch_canvas(client: Any, request_id: str, canvas_type: str) -> str | None:
    """Download a render's *canvas_type* EXR through /artifacts into a temp folder.

    For a DAZ Studio on another machine (dhu.14: local first, then fetch). The
    plugin lists canvases as ``kind`` ``canvas`` artifacts labelled with their
    type (dhu.22); an older plugin lists none, and this returns None.
    """
    listing = client.list_artifacts(request_id)
    for art in listing.get("artifacts") or []:
        if (art.get("kind") == "canvas" and art.get("available")
                and str(art.get("label") or "").lower() == canvas_type.lower()):
            name = os.path.basename(str(art.get("filename") or f"{canvas_type}.exr"))
            dest = os.path.join(tempfile.mkdtemp(prefix="daz-mcp-canvas-"), name)
            client.download_artifact(request_id, art["artifact_id"], dest)
            return dest
    return None


def canvas_results(output_path: str, types: list[str], depth_png: int | None,
                   fetch: Callable[[str], str | None] | None = None) -> dict[str, Any]:
    """Canvas paths, plus a normalized depth PNG when asked.

    The PNG is made from the Depth EXR where Studio wrote it when that path is
    readable here; otherwise *fetch* ("Depth" -> local EXR path or None)
    downloads it, and the PNG goes next to the downloaded copy on this machine.
    """
    paths = canvas_paths(output_path, types)
    out: dict[str, Any] = {"canvases": paths}
    if not (depth_png and "depth" in paths):
        return out
    exr, fetched = paths["depth"], False
    if not os.path.exists(exr):
        exr = fetch("Depth") if fetch else None
        fetched = exr is not None
    if exr is None:
        out["depthPngError"] = ("The Depth EXR is not on this machine (DAZ Studio runs "
                                "elsewhere) and this DAZ Studio plugin does not list canvases "
                                "as artifacts, so no PNG was made; copy it and convert there.")
        return out
    try:
        out["depthPng"] = _exr.depth_to_png(exr, exr[:-4] + ".png", depth_png)
        if fetched:
            out["depthPng"]["fetchedFrom"] = paths["depth"]
    except (_exr.ExrError, OSError) as exc:
        out["depthPngError"] = str(exc)
    return out
