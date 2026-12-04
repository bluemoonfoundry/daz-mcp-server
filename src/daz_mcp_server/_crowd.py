"""Background crowds for the cinematic tools (dhu.11).

Ties the dazpy pieces together: :mod:`dazpy.crowd` plans the points and the
camera's focus zones, :mod:`dazpy.impostor` bakes figures into billboard
cards, :mod:`dazpy.crowd_scene` instances the cards and turns them toward the
camera around Y only. Real figures go in the sharp zone, cards only where the
camera's depth of field blurs them. A crowd lives under one group node: script
added nodes leave no undo item, so it is removed by label, not with daz_undo.
"""
from __future__ import annotations

import math
import random
from typing import Any

from fastmcp.exceptions import ToolError

from ._client import get_daz_client

_UPGRADE = ("Crowds need dazpy with the crowd, impostor and crowd_scene modules "
            "(the release after 2.19.0). Upgrade dazpy and DazScriptServer.")

# Camera state in one call: position, a point on the view axis, lens and DOF.
_CAMERA_JS = """(function(ref){
  var c = Scene.findNodeByLabel(ref) || Scene.findNode(ref);
  if (!c || !c.inherits || !c.inherits("DzBasicCamera")) return null;
  var p = c.getWSPos(), f = c.getWSRot().multVec(new DzVec3(0, 0, -1));
  var dof = c.getDepthOfFieldControl ? c.getDepthOfFieldControl().getBoolValue() : false;
  return {label: c.getLabel(), pos: [p.x, p.y, p.z], fwd: [f.x, f.y, f.z],
          focal_length: c.getFocalLengthControl().getValue(),
          f_stop: c.getFStopControl().getValue(),
          focal_distance: c.getFocalDistanceControl().getValue(), dof: dof};
})(getArguments()[0].camera)"""

# Node class and world box in one call, for sources and keep-outs.
_NODES_JS = """(function(refs){
  var out = [];
  for (var i = 0; i < refs.length; i++) {
    var n = Scene.findNodeByLabel(refs[i]) || Scene.findNode(refs[i]);
    if (!n) { out.push(null); continue; }
    var b = n.getWSBoundingBox();
    out.push({label: n.getLabel(), figure: n.inherits("DzFigure"),
              box: [b.minX, b.minY, b.minZ, b.maxX, b.maxY, b.maxZ]});
  }
  return out;
})(getArguments()[0].refs)"""

_TEMP_DIR_JS = """(function(){
  var d = App.getTempPath() + "/daz-mcp-crowd";
  new DzDir(d).mkpath(d);
  return d;
})()"""

# Merge one .duf and report the new top-level figure, so it can be placed.
# Nothing may be selected: with a figure selected, a character preset opens
# the modal "Character Load Options" (DzDsonCharacterApplyToSelectedDlg) and
# the load blocks until someone answers it (live, 4.24).
_LOAD_FIGURE_JS = """(function(a){
  var before = {}, list = Scene.getNodeList();
  for (var i = 0; i < list.length; i++) before[list[i].elementID] = true;
  Scene.selectAllNodes(false);
  App.getContentMgr().openFile(a.path, true);
  list = Scene.getNodeList();
  for (var j = 0; j < list.length; j++) {
    var n = list[j];
    if (!before[n.elementID] && !n.getNodeParent() && n.inherits("DzFigure")) {
      n.setWSPos(new DzVec3(a.x, a.y, a.z));
      n.getYRotControl().setValue(a.yaw);
      var g = Scene.findNodeByLabel(a.group);
      if (g) g.addNodeChild(n, true);
      return n.getLabel();
    }
  }
  return null;
})(getArguments()[0])"""


_LABEL_TAKEN_JS = "(function(l){return !!Scene.findNodeByLabel(l);})(getArguments()[0].l)"
_NEW_GROUP_JS = ("(function(l){var g = new DzGroupNode(); g.setLabel(l); Scene.addNode(g); "
                 "return 1;})(getArguments()[0].l)")


def _dazpy():
    try:
        from dazpy import crowd, crowd_scene, impostor  # pylint: disable=import-outside-toplevel
    except ImportError as exc:
        raise ToolError(_UPGRADE) from exc
    return crowd, crowd_scene, impostor


def _camera(client: Any, camera: str) -> dict[str, Any]:
    cam = client.execute(_CAMERA_JS, {"camera": camera}).value
    if not cam:
        raise ToolError(f"Camera not found: {camera!r} (pass a scene camera's label)")
    return cam


def _box(info: dict) -> Any:
    from dazpy.math3 import BoundingBox, Vec3  # pylint: disable=import-outside-toplevel

    b = info["box"]
    return BoundingBox(Vec3(b[0], b[1], b[2]), Vec3(b[3], b[4], b[5]))


def _scene_inputs(client: Any, ground: str, keep_out: list[str],
                  sources: list[str]) -> tuple[dict, list[dict], list[dict]]:
    """Ground, keep-out and source node infos, in one call."""
    refs = [ground, *keep_out, *sources]
    infos = client.execute(_NODES_JS, {"refs": refs}).value
    missing = [ref for ref, info in zip(refs, infos) if info is None]
    if missing:
        raise ToolError(f"Not in the scene: {', '.join(map(repr, missing))}")
    return infos[0], infos[1:1 + len(keep_out)], infos[1 + len(keep_out):]


def _keep_out_zone(crowd: Any, info: dict, min_spacing: float) -> Any:
    """A circle around a node's footprint, half a spacing wider."""
    b = _box(info)
    center = ((b.min.x + b.max.x) / 2, (b.min.z + b.max.z) / 2)
    radius = math.hypot(b.max.x - b.min.x, b.max.z - b.min.z) / 2 + min_spacing / 2
    return crowd.KeepOut(center, radius)


def _focus_zones(crowd: Any, cam: dict, ground_y: float) -> Any:
    from dazpy.math3 import Vec3  # pylint: disable=import-outside-toplevel

    pos = Vec3(*cam["pos"])
    aim = Vec3(*(p + f * 100 for p, f in zip(cam["pos"], cam["fwd"])))
    return crowd.focus_zones(pos, aim, focal_length=cam["focal_length"], f_stop=cam["f_stop"],
                             focal_distance=cam["focal_distance"], ground_y=ground_y)


def _card_sources(client: Any, impostor: Any, infos: list[dict],
                  height_px: int) -> tuple[list[str], list[dict]]:
    """Card labels for the sources, baking figures into cards (front view; the
    figure is removed)."""
    labels: list[str] = []
    baked: list[dict] = []
    bake_dir = None
    for info in infos:
        if not info["figure"]:
            labels.append(info["label"])
            continue
        bake_dir = bake_dir or client.execute(_TEMP_DIR_JS).value
        result = impostor.bake_impostor(client, info["label"], bake_dir, angles=1,
                                        height_px=height_px, make_cards=True, remove_source=True)
        labels.append(next(iter(result.cards.values())).describe().label)
        baked.append({"figure": info["label"], "tile": result.tiles[0.0], "card": labels[-1]})
    return labels, baked


def _place_figures(client: Any, crowd: Any, points: list, files: list[str], *,
                   cam_xz: tuple[float, float], ground_y: float, label: str,
                   seed: int) -> list[dict]:
    """Load real figures on sharp points, facing the camera within the clamp."""
    rng = random.Random(seed)
    figures = []
    for i, (x, z) in enumerate(points):
        facing = crowd.facing_yaw((x, z), cam_xz)
        yaw = crowd.clamped_yaw((x, z), cam_xz, facing + rng.uniform(-60.0, 60.0))
        args = {"path": files[i % len(files)], "x": x, "y": ground_y, "z": z, "yaw": yaw,
                "group": label}
        name = client.execute(_LOAD_FIGURE_JS, args, timeout=300).value
        figures.append({"file": args["path"], "label": name, "x": round(x, 1),
                        "z": round(z, 1), "yaw": round(yaw, 1)})
    return figures


def populate(ground: str, camera: str, sources: list[str], *, count: int, min_spacing: float,
             keep_out: list[str], sharp_figures: list[str], max_figures: int, label: str,
             seed: int, scale_jitter: float, allow_sharp_cards: bool,
             bake_height_px: int) -> dict[str, Any]:
    """Plan and build one crowd; see daz_populate_crowd."""
    crowd, crowd_scene, impostor = _dazpy()
    client = get_daz_client()
    if client.execute(_LABEL_TAKEN_JS, {"l": label}).value:
        raise ToolError(f"A node called {label!r} already exists. Pick another label, or "
                        f"remove the old crowd with daz_remove_crowd({label!r}).")
    cam = _camera(client, camera)
    ground_info, keep_infos, source_infos = _scene_inputs(client, ground, keep_out, sources)

    ground_box = _box(ground_info)
    ground_y = ground_box.max.y
    keep = [_keep_out_zone(crowd, k, min_spacing) for k in keep_infos]
    points = crowd.scatter(crowd.Region.from_bounding_box(ground_box), min_spacing=min_spacing,
                           seed=seed, count=count, keep_out=keep)
    zones = _focus_zones(crowd, cam, ground_y)
    in_view = [p for p in points if zones.depth(p) > 0]  # drop points behind the camera
    if cam["dof"]:
        sharp, blurred = zones.split(in_view)
    elif allow_sharp_cards:
        sharp, blurred = [], in_view
    else:
        raise ToolError(
            f"Depth of field is off on {cam['label']!r}, so every card would be in focus and "
            "read as flat. Turn depth of field on (daz_set_focus_point) or pass "
            "allow_sharp_cards=True.")

    card_labels, baked = _card_sources(client, impostor, source_infos, bake_height_px)
    cam_xz = (cam["pos"][0], cam["pos"][2])
    members = [crowd_scene.CrowdMember(x, z, y=ground_y, yaw=crowd.facing_yaw((x, z), cam_xz))
               for x, z in blurred]
    out: dict[str, Any] = {
        "label": label, "camera": cam["label"], "baked": baked, "depthOfField": bool(cam["dof"]),
        "sharpRange": {"near": round(zones.near, 1),
                       "far": None if zones.far is None else round(zones.far, 1)},
        "cards": 0, "cardsBySource": {}}
    if members:
        built = crowd_scene.build_instanced_crowd(client, card_labels, members, label=label,
                                                  seed=seed, scale_jitter=scale_jitter)
        out.update(cards=built.count, cardsBySource=built.members_by_source,
                   buildMs=built.build_ms)

    figures: list[dict[str, Any]] = []
    if sharp and sharp_figures and max_figures > 0:
        if not members:
            client.execute(_NEW_GROUP_JS, {"l": label})
        figures = _place_figures(client, crowd, sharp[:max_figures], sharp_figures,
                                 cam_xz=cam_xz, ground_y=ground_y, label=label, seed=seed)
    out.update(figures=figures,
               skippedSharpPoints=len(sharp) - len(figures),
               pointsBehindCamera=len(points) - len(in_view),
               removeWith=f"daz_remove_crowd({label!r})",
               reorientWith=f"daz_orient_crowd({label!r}, camera)")
    return out


def orient(label: str, camera: str) -> dict[str, Any]:
    """Turn crowd *label*'s cards toward *camera* around Y."""
    _, crowd_scene, _ = _dazpy()
    client = get_daz_client()
    cam = _camera(client, camera)
    turned = crowd_scene.orient_crowd(client, label, (cam["pos"][0], cam["pos"][2]))
    return {"label": label, "camera": cam["label"], "turned": turned}


def remove(label: str) -> dict[str, Any]:
    """Remove crowd *label* and everything under it."""
    _, crowd_scene, _ = _dazpy()
    removed = crowd_scene.remove_crowd(get_daz_client(), label)
    if not removed:
        raise ToolError(f"No crowd called {label!r} in the scene.")
    return {"label": label, "removedNodes": removed}
