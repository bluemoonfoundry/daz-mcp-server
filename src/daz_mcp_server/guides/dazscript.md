# Skill: DazScript Specialist
Rules for writing DazScript for DAZ Studio 4.24+ and Studio 6.

## Globals & Environment
- `Scene` (DzScene), `App` (DzApp), `MainWindow`.
- Version check: `App.longVersionString`.

## Scripting Rules
- **No Bare Returns:** Wrap in IIFE: `(function(){ return {foo:42}; })()`.
- **Node Finding:** Labels are **not** unique (e.g. two `Hip` nodes). Prefer `Scene.findNodeByElementID(id)`, or `parent.findNodeChildByLabel(label, true)`. `findNodeByLabel` returns the first match only.
- **Creation:** Use `new DzBasicCamera()` or `new DzSpotLight()`. Do NOT use UI Actions/Menus.
- **Coordinate System:** Genesis figures face **+Z** (Front).
- **Element ID:** `node.elementID` is a property, not a method.

## Common Property Internal Names
- **Transforms:** `XTranslate`, `YRotate`, `Scale`.
- **Lights:** `Flux`, `Shadow Softness`, `Spread Angle`, `Environment Mode`.

## Verified API Patterns (live-tested against DAZ Studio 4.24)

These were confirmed by running scripts against a live instance. Do not assume alternatives work.

### Saving the scene
```javascript
Scene.saveScene(filePath);   // saves without a dialog — the ONLY working headless save
// BROKEN: App.saveScene(), App.getInterface().saveScene(), Scene.setFilename(),
//         MainWindow.triggerAction(), MainWindow.saveScene(), MainWindow.saveSceneAs()
// BLOCKS (opens UI dialog): MainWindow.doDAZSave(), MainWindow.doDAZSaveAs()
```

### Materials — always go through getCurrentShape()
```javascript
var shape = node.getObject().getCurrentShape();  // DzShape — has getNumMaterials()
// BROKEN: node.getObject().getNumMaterials() — DzObject has no materials directly
```

### Bounding box
```javascript
var bbox = node.getWSBoundingBox();          // returns DzBox3
var cx = (bbox.minX + bbox.maxX) / 2;       // compute center manually: works on every version
// BROKEN: node.getBoundingBox() (undefined)
// bbox.getCenter() works on Studio 6.26 but was reported broken on 4.24 --
// compute the center manually in scripts that must run on both.
```

### Render options — property assignment, no setter methods
```javascript
var opts = App.getRenderMgr().getRenderOptions();
opts.renderImgFilename = path;   // BROKEN: opts.setRenderImgFilename(path)
opts.aspectWidth  = w;           // BROKEN: opts.setImageSize(w, h)
opts.aspectHeight = h;
// Read back the same properties: opts.renderImgFilename, opts.aspectWidth, opts.aspectHeight
```

### Bone naming by generation
**Authoritative** — probed live from DAZ Studio 4.24. Full reference: `genesis_bones.json` in the `daz_mcp_server` package.

Genesis 3 and Genesis 8 share identical internal bone names. Genesis 9 uses a completely different `l_`/`r_` underscore scheme.

| Joint | Genesis 3 & 8 | Genesis 9 |
|-------|--------------|-----------|
| Hip / root | `hip` | `hip` |
| Pelvis | `pelvis` | `pelvis` |
| Spine (low→high) | `abdomenLower`, `abdomenUpper`, `chestLower`, `chestUpper` | `spine1`, `spine2`, `spine3`, `spine4` |
| Neck (low→high) | `neckLower`, `neckUpper` | `neck1`, `neck2` |
| Head | `head` | `head` |
| Eyes | `lEye` / `rEye` | `l_eye` / `r_eye` |
| Shoulder (upper arm) | `lShldrBend` / `rShldrBend` | `l_upperarm` / `r_upperarm` |
| Shoulder twist | `lShldrTwist` / `rShldrTwist` | *(no direct equivalent)* |
| Forearm | `lForearmBend` / `rForearmBend` | `l_forearm` / `r_forearm` |
| Hand | `lHand` / `rHand` | `l_hand` / `r_hand` |
| Thigh | `lThighBend` / `rThighBend` | `l_thigh` / `r_thigh` |
| Shin | `lShin` / `rShin` | `l_shin` / `r_shin` |
| Foot | `lFoot` / `rFoot` | `l_foot` / `r_foot` |

**Detection:** `fig.getName()` contains `"Genesis3"`, `"Genesis8"`, or `"Genesis9"`.

**Fallback pattern for generation-agnostic scripts:**
```javascript
var lUpperArm = findBone(fig, "l_upperarm") || findBone(fig, "lShldrBend");
var neckUp    = findBone(fig, "neck2")      || findBone(fig, "neckUpper");
var lEye      = findBone(fig, "l_eye")      || findBone(fig, "lEye");
var spineTop  = findBone(fig, "spine3")     || findBone(fig, "chestUpper");
```

### Re-parenting nodes
```javascript
// BROKEN: node.setNodeParent(newParent, inPlace)  — method does not exist
// CORRECT: call addNodeChild on the NEW parent; it auto-detaches from current parent
newParent.addNodeChild(node, maintainWorldTransform);
// To explicitly remove from current parent (without deleting):
currentParent.removeNodeChild(node, inPlace);
// inPlace=true preserves world position by adjusting local transform
```

### Cameras — Perspective view is NOT a DzCamera
`Scene.getNumCameras()` returns 0 in a fresh scene. The "Perspective Camera" seen in the
DAZ Studio viewport is a built-in viewport mode, not a `DzCamera` object. Only cameras
created with `new DzBasicCamera()` (or loaded from a `.duf`) appear in `Scene.getNumCameras()`.
Always handle `camera_count == 0` as a valid state.

### Keyframe animation — correct API
Time is in **ticks**, not frames: `var time = frame * Scene.getTimeStep();`

```javascript
// DzFloatProperty (camera controls, morph/transform props): two-arg setValue = keyframe
prop.setValue(time, value);      // creates/overwrites a key at that time (ticks)
prop.setValue(value);            // one-arg: sets current value, NO keyframe

// DzNumericProperty subclass (props from findProperty on figures):
prop.setDoubleValue(time, value);  // two-arg form = keyframe

// READ
prop.getNumKeys();
prop.getKeyTime(i);              // ticks
prop.getKeyValue(i);

// UPDATE existing key by index — never creates a new key
prop.setKeyValue(i, value);

// DELETE one key (range start==end). deleteKey() does not exist.
prop.deleteKeys(time, time);

// DELETE ALL keys on this property — not a substitute for single-key delete
prop.deleteAllKeys();

// BROKEN: prop.setKeyFrame(frame, value) — does not exist on any property class
// BROKEN: prop.getKeyFrame(index)        — use getKeyTime(i)
// BROKEN: prop.deleteKey(index)          — use deleteKeys(time, time)
// BROKEN: prop.setKey(frame, value)      — does not exist on any property class
// BROKEN: prop.getAnimation()            — does not exist
```

### Camera controls — always use dedicated control accessors (DzBasicCamera)
Don't look camera controls up by name with `findProperty()`: some names resolve and others don't.
Use the typed control methods defined in `DzBasicCamera` — they always return a
`DzFloatProperty` / `DzBoolProperty` you can call `.setValue()` on:

```javascript
var time = frame * Scene.getTimeStep();
camera.getDepthOfFieldControl().setBoolValue(true);   // enable DOF (DzBoolProperty)
camera.getFocalDistanceControl().setValue(200);        // focal distance in cm
camera.getFocalDistanceControl().setValue(time, 200);  // keyframe focal distance
camera.getFocalLengthControl().setValue(85);           // focal length in mm
camera.getFocalLengthControl().setValue(time, 85);     // keyframe focal length
camera.getFStopControl().setValue(2.8);               // aperture / F-stop
camera.getFocalPointScaleControl().setValue(1.0);     // focal point scale

// BROKEN: cam.findProperty("Focal Distance")  — returns null on a bare DzBasicCamera
// BROKEN: cam.findProperty("F/Stop")          — same; use getFStopControl()
// cam.findProperty("Focal Length") does resolve (Studio 6.26), but use getFocalLengthControl()
```

### Materials — DzDefaultMaterial vs DzUberIrayMaterial
Content merged into a scene as raw DSON (a hand-authored `.duf`, or a from-scratch scene-merge
exporter's output) reliably instantiates as the legacy `DzDefaultMaterial` ("DAZ Studio Default
(RSL)" in the UI), never `DzUberIrayMaterial`, no matter how complete the material's
`studio_material_channels` data is — confirmed by direct isolation testing (a byte-for-byte copy
of a real, working Iray Uber material's channel data, dropped into a self-contained merge, still
comes back as `DzDefaultMaterial`). The legacy shader doesn't even read modern fields like
`diffuse.channel.image_file`, so textures silently fail to display regardless of how correct the
data is. Use `daz_convert_to_iray_uber(node_label)` to fix this — it goes through Daz's own
shader-preset **application** codepath (`App.getContentMgr().openFile()` on a selected node, the
same thing that runs when a user drags a Shader Preset from Smart Content onto a figure) instead
of describing a shader in JSON, and reliably promotes every zone to genuine `DzUberIrayMaterial`.
This resets every channel to shader defaults — follow up with `daz_set_material_property` per
zone.

### Colors — linear values need `setFloatColorValue`, not `setColorValue`
```javascript
// setColorValue(QColor) is 0-255 sRGB-int and Daz gamma-DECODES it on the way in.
// Correct for a UI hex-picker value ("#RRGGBB", what daz_set_material_property expects),
// WRONG if you already have a linear-space 0-1 float (e.g. from another DCC's shader graph):
prop.setColorValue(new QColor(38, 26, 20));   // feeding linear 0.15 in as if it were sRGB 38/255
prop.getFloatColorValue();                     // reads back ~0.015, NOT 0.15 — silently darkened

// Linear-native setter — round-trips exactly:
prop.setFloatColorValue(new DzFloatColor(0.15, 0.1, 0.08, 1.0));
prop.getFloatColorValue();                     // reads back {red:0.15, green:0.1, blue:0.08, alpha:1}
```

### Texture maps — `setMap()` works on any mappable channel, color or numeric
```javascript
// Confirmed live on both classes — no per-channel-type table needed:
prop.setMap("C:/path/to/texture.png");   // DzFloatColorProperty (e.g. Diffuse Color)
prop.setMap("C:/path/to/rough.png");     // DzFloatProperty too (e.g. Glossy Roughness, Normal Map)
prop.isMapped();                          // true after setMap()
prop.getMapValue().getFilename();         // read back the path
// BROKEN assumption: that setMap only exists on image-specific property classes — it doesn't
// need one; probe with `typeof prop.setMap === 'function'` if unsure on a given class.
```

### Probing unknown objects
When a method name is uncertain, enumerate at runtime before writing the script:
```javascript
var methods = [];
for (var k in SomeObject) {
    if (typeof SomeObject[k] === 'function') methods.push(k);
}
return { methods: methods };
```

### Hidden polygons (Geometry Editor) — confirmed live (4.24 and 6)
The hide state lives on the BASE mesh, not on `getCachedGeom()`:

```javascript
var mesh = node.getObject().getCurrentShape().getGeometry();   // DzFacetMesh
mesh.isFacetHidden(i); mesh.hasHiddenFacets();
var g = mesh.findFaceGroup("lThigh");               // or findMaterialGroup("Legs")
mesh.beginFacetSelectionEdit(); mesh.deselectAllFacets();
mesh.selectFacets(g, true); mesh.finishFacetSelectionEdit();
mesh.hideSelectedFacets();                          // hide
mesh.showFacetsByIndexList(g, false);               // show (true is a no-op)
mesh.hideAllFacets(); mesh.invertHiddenFacets();    // show everything
// BROKEN: plain JS index arrays in any *ByIndexList method ("incompatible arguments").
```

The viewport and exporters read `getCachedGeom()`, which picks the flags up only when the SubD
cache is rebuilt: toggle the shape's `lodlevel` property and call
`obj.forceCacheUpdate(node, true)` (`node.update()` and `invalidateFacetGroups()` don't).
Studio does not save the state in the `.duf`. Found by the BlackByteDE fork; see
`daz_set_hidden_facets`.

### Rigidity weight map — confirmed live (4.24 and 6)
The Node Weight Map Brush's "Rigid" map is `DzShape.getRigidityMap()`, a plain `DzWeightMap`
sized to the BASE vertex count. `DzRigidMapContext.getWeightMap()` returns a
`DzTSharedPointer` DazScript can't dereference, which is why it looked unreachable.

```javascript
var shape = node.getObject().getCurrentShape();
var map = shape.getRigidityMap();             // null until created
if (!map) {
    map = new DzWeightMap();
    map.setNumWeights(shape.getGeometry().getNumVertices());
    shape.setRigidityMap(map);
    map = shape.getRigidityMap();
}
map.setFloatWeight(i, 0.75);   // stored quantized: reads back 0.749996
```

Saved with the geometry (DSON `rigidity`), so it survives a save and reload. Found by the
BlackByteDE fork; see `daz_set_rigidity_weights`.

### Auto-follow morph projection on fitted items — confirmed live (4.24 and 6)
A fitted `DzFigure` (clothing, hair) gets projected copies of the target's active morphs:
body shapes and pose-driven JCMs. On rigid head-weighted hair they move parts with the neck
pose; body morphs make long hair "grow".

```javascript
item.getFollowingProjectionOptions().disableMorphProjection = true;   // saved with the item
// Projected = BOTH: no .dsf (scene-local) AND follows the same-named target morph.
var local = String(m.assetUri.filePath) === "";
var fp = m.getValueControl().getFollowProperty();
var tm = target.getObject().findModifier(m.getName());
var projected = local && fp && tm && fp.getOwner().elementID === tm.elementID;
// BROKEN on 4.24: fp === tm.getValueControl() (wrappers are never ===).
// Vendor fit morphs (FBMHeight ... from the item's .dsf) follow the target too, but have a filePath.
obj.removeModifier(m);   // the switch alone leaves existing projections deforming
```

- Projection runs deferred, after the script returns, for target morphs active at
  `setFollowTarget()` time (and when a target morph is activated later). Set the switch before
  fitting.
- Unfitting leaves the projected morphs on the item; without a target they can't be told
  apart, so check again after the re-fit.
- Switching back on regenerates nothing until a re-fit (`setFollowTarget(null)`, then the target).
- `DzFigure.clearGeneratedMorphs()` is no substitute (removed one of six in the fork's probe).

### Morph Loader Pro (`DzMorphLoader`) — confirmed live
Requires the Morph Loader Pro plugin active in the running instance (`typeof DzMorphLoader
!== "function"` if not). Two gotchas confirmed by live testing (round-tripped a hand-built
cube OBJ through `daz_load_morph_pro`):

```javascript
// setLoadMode(mode, node) validity depends on what node IS — wrong mode raises immediately:
//   plain prop (no skeleton)        -> PrimaryNode only
//   legacy (non-"single skin") figure -> EntireFigure, SelectedNodes, or PrimaryNode
//   "single skin" figure            -> SingleSkinFigure or SingleSkinFigureFromGraft only
// EntireFigure is NOT a safe default for props — check what kind of node you have first.

// createMorph()/createMorphs() need RunSilent on the DzFileIOSettings passed in, same as
// the OBJ importer, or DAZ Studio opens an OBJ import options dialog and blocks:
var settings = new DzFileIOSettings();
settings.setIntValue("RunSilent", 1);

// BROKEN ASSUMPTION: setOverwriteExisting(MakeUnique) silently auto-renames on a name
// collision. It does NOT — DAZ Studio opens a blocking interactive "morph already exists"
// rename dialog regardless of RunSilent on the file settings. There is no known
// FileIOSettings/loader flag that suppresses it. Avoid the collision instead of trying to
// suppress the prompt: check daz_search_morphs/daz_list_morphs for the target name first
// and pass one you know is unique.
```

### Content-Library asset export (`DzNodeSupportAssetFilter`) — confirmed live
`DzSaveFilter`/`DzSaveFilterMgr` are **deprecated** ("script-based presets... in favor of
DSON") — do not use them. The current DSON-based path is the `DzAssetIOFilter` family
(`docs.daz3d.com` group `File Input and Output Objects`), each with an official sample link.
For saving a node as a reusable Prop/Figure Support Asset:

```javascript
var node = Scene.findNodeByLabel("My Prop");
var filter = new DzNodeSupportAssetFilter();
filter.setNode(node);

var settings = new DzFileIOSettings();
filter.getDefaultOptions(settings);
// RunSilent (and every other key on this settings object) is a STRING "yes"/"no", not
// an int/bool — settings.setIntValue("RunSilent", 1) silently does nothing useful here.
settings.setStringValue("RunSilent", "yes");

// REQUIRED or doSave() fails with a generic errCode 98 (DZ_OPERATION_FAILED_ERROR).
// Must be one of App.getContentMgr().getContentDirectoryPath(i) — and outputPath itself
// must be a path INSIDE that same directory. The log (%APPDATA%/DAZ 3D/Studio6/log.txt)
// names this exact cause: dznodesupportassetfilter.cpp(1547): Running silent. No
// "BaseDataPath" defined. — worth checking that log whenever doSave() returns a bare
// numeric error code with no obvious reason.
settings.setStringValue("BaseDataPath", "C:/Users/me/Documents/DAZ 3D/Studio/My Library");
settings.setStringValue("VendorName", "MyStudio");
settings.setStringValue("ProductName", "My Product");
settings.setStringValue("ItemName", "My Prop");

var outputPath = "C:/Users/me/Documents/DAZ 3D/Studio/My Library/Props/MyProduct/My Prop.duf";
var err = filter.doSave(settings, outputPath, "");   // err.valueOf() === 0 on success
```

Confirmed live: writes the `.duf` preset at `outputPath` AND the actual geometry as
`<BaseDataPath>/data/<Vendor>/<Product>/<Item>/....dsf` (Daz's standard content layout) —
round-trip reloadable via the normal scene-merge importer. `doSave()` writes no thumbnail
(a UI-driven save does); see "Asset thumbnails" below.

### Asset thumbnails — confirmed live (4.24 and 6)
No asset filter writes `<name>.duf.png` (91 px, list view) or `<name>.tip.png` (256 px,
tooltip) headless, and on Studio 6's Filament viewport `Dz3DViewport.captureImage()` returns a
null image and `renderThumbnail(node, path)` returns `false`. What works on both versions is a
normal render to file with the Viewport engine, which comes out RGBA with a transparent
background:

```javascript
opts.renderType = opts.ScreenShot;       // "Viewport" engine, no Iray
opts.camera = tempCam;                   // a temporary DzBasicCamera aimed at the subject
opts.renderImgToId = opts.DirectToFile;
opts.imageSize = new QSize(256, 256);    // aspectWidth/aspectHeight are READ-ONLY: assigning throws
opts.renderImgFilename = path;
opts.applyChanges();
App.getRenderMgr().doRender(opts);
```

Frame with distance = bounding-sphere radius / sin(`cam.getFieldOfView()` / 2);
`frameCameraOnBox()` had no visible effect. Rendering the default Perspective view instead of
a scene camera produced an empty image on 4.24. `daz_render_asset_thumbnail` wraps all of this
and restores the scene.

**Node identity:** on Studio 4.24 two lookups of the same node return script wrappers that are
`==` but not `===` (`Scene.findNodeByLabel(x) === Scene.getNode(i)` is false for the same node).
Compare `node.elementID` instead.

### Wearable(s) Preset (`DzWearablesAssetFilter`) — headless, confirmed live (4.24 and 6)
`DzWearablesAssetFilter` has no `setNode()`; the items go in a `NodeNames` sub-settings
object. **The entry's VALUE is the item's LABEL; the key is ignored.** The filter resolves
each value with `Scene.findNodeByLabel()`, so labels must be unique, and only the listed
items are saved:

```javascript
Scene.selectAllNodes(false); figure.select(true);
var filter = new DzWearablesAssetFilter();
var s = new DzFileIOSettings();
filter.getDefaultOptions(s);
s.setBoolValue("RunSilent", true);          // Bool here, NOT the "yes" string of DzNodeSupportAssetFilter
var nn = s.getSettingsValue("NodeNames");   // DzSettings sub-object
nn.setStringValue("0", jacket.getLabel());  // key arbitrary, VALUE = item label
nn.setStringValue("1", boots.getLabel());
// Pose (optional): one sub-settings entry per bone NAME holding property names, plus
// PoseTarget. Saved as "@selection" channels, applied to the figure it is loaded onto.
var bone = new DzSettings(); bone.setStringValue("0", "ZRotate");
nn.setSettingsValue("lShldrBend", bone);
s.setSettingsValue("NodeNames", nn);         // write back onto the parent
s.setBoolValue("PoseTarget", true);          // alone (without bone entries) saves no pose
s.setBoolValue("SmartParent", true);
s.setBoolValue("BypassFilter", true);
var err = filter.doSave(s, "C:/.../Presets/Wearables/Outfit.duf", "");   // 0 on success
// Other Bools: CompressOutput, SaveSimulationData. MaterialNames: sub-settings keyed by
// material, values = property names.
```

The old layout `nodeNames.setStringValue(node.getName(), "1")` (key = node, value = dummy)
makes the filter look for a node *labelled* "1", and `doSave()` fails with the generic
`errCode 98`/`100`; that is why this API looked broken for so long. Return codes: 98 =
`NodeNames` empty or the write failed, 100 = no entry resolved to a node, 528 = empty output
path. `doSave()` writes no thumbnail (see "Asset thumbnails"). The output path need not be in a
content directory. Found by the BlackByteDE fork; `daz_save_wearable_preset` uses it by default.

### Modifier Asset(s) (`DzModifierSupportAssetFilter`) — headless, confirmed live (4.24 and 6)
Saves morphs of a node as `.dsf` files that load with the node's asset. The node must itself
come from a saved `.dsf` (`node.assetUri.filePath`), or Studio shows a modal "Resource Error"
whatever `RunSilent` says. **`NodeNames` holds ONE sub-settings entry keyed by the node's NAME,
whose String VALUES are morph names** (keys ignored):

```javascript
Scene.selectAllNodes(false); node.select(true);   // root = primary selection when RootLabel is ""
var f = new DzModifierSupportAssetFilter(), s = new DzFileIOSettings();
f.getDefaultOptions(s);
s.setBoolValue("RunSilent", true);                 // Bool, NOT the "yes" string
s.setStringValue("RootLabel", "");
s.setStringValue("BaseDataPath", contentDir);      // a configured content directory
s.setStringValue("VendorName", "Me");              // required
s.setStringValue("ProductName", "Product");        // required
var nn = s.getSettingsValue("NodeNames"), sub = new DzSettings();
sub.setStringValue("0", "MyDress_PullDown");       // VALUE = morph name
nn.setSettingsValue(node.getName(), sub);
s.setSettingsValue("NodeNames", nn);
f.doSave(s, "", "");   // path is ignored: <BaseDataPath>/data/<asset dir>/Morphs/<vendor>/<product>/<morph>.dsf
```

Morphs from cloud-encrypted files are skipped silently. Found by the BlackByteDE fork;
`daz_save_modifier_asset` uses it by default.

### Pose Preset (`DzPoseAssetFilter`) — headless, confirmed live (4.24)
Root = primary selection (select the figure, `RootLabel` ""). **`NodeNames` holds one
sub-settings entry per node keyed by the skeleton's or a bone's NAME, whose String VALUES are
property names** (morph names go under the skeleton's key). Offer every numeric property: the
filter keeps what the dialog would, unless `BypassFilter` is set.

```javascript
var nn = new DzSettings();
var bone = new DzSettings(); bone.setStringValue("0", "ZRotate"); /* ... */
nn.setSettingsValue("rShldrBend", bone);
var f = new DzPoseAssetFilter(), s = new DzFileIOSettings();
f.getDefaultOptions(s);
s.setBoolValue("RunSilent", true); s.setStringValue("RootLabel", "");
s.setSettingsValue("NodeNames", nn);
s.setBoolValue("SaveCurFrame", false);              // false = the range below
s.setIntValue("StartFrame", 0); s.setIntValue("EndFrame", 10);   // frames, not ticks
f.doSave(s, "C:/.../Presets/Poses/Wave.duf", "");    // 98 = no root/NodeNames empty, 528 = empty path
```

An "errCode 0 but empty .duf" means the `NodeNames` layout is wrong. Found by the BlackByteDE
fork; `daz_save_pose_preset` uses it.

**Fallback (`use_ui_automation=True`, Studio 6 only): drive the real GUI action's dialogs via Windows UI
Automation** (`pywinauto`, Windows-only — see `daz_save_wearable_preset` /
`_ui_automation.py`). Trigger `MainWindow.getActionMgr().findAction("DzWearablesAssetFilterAction")
.trigger()` (figure pre-selected, must already have ≥1 item fit/parented to it or DAZ shows a
"Selection Error" dialog instead of the save dialog), then automate the two resulting windows:

```python
# 1. Native "Filtered Save" file dialog (class "#32770"). Its filename field's
#    window_text()/WM_GETTEXT ALWAYS show only the static label ("Dateiname:") —
#    checking success that way is a trap. Use UIA ValuePattern instead:
edit = win.child_window(auto_id="1001", control_type="Edit")
edit.set_edit_text(str(output_path))
assert edit.get_value() == str(output_path)   # get_value(), never window_text()

# Its Save button: neither UIA .invoke() nor a raw win32gui BM_CLICK on the button's
# own HWND triggers the action (both return without error, dialog stays open). What
# works — WM_COMMAND/BN_CLICKED sent to the DIALOG window, not the button:
win32gui.SendMessage(dialog_hwnd, win32con.WM_COMMAND, win32api.MAKELONG(1, 0), 0)

# 2. The resulting Qt6 "Wearable(s) Preset Save Options" dialog (auto_id prefix
#    "App.WearablesAssetFilterDialog") behaves normally — .invoke() on
#    "...BasicDlgButtonGrpBox.BasicDlgAcceptDialogBtn" works fine, no workaround needed.
# Its node-inclusion checklist (TreeItems under "...AssetFilterNodeAssetSelectionView")
# has no confirmed toggle mechanism (no TogglePattern, is_selected() always 0 — likely
# custom-painted checkboxes) — left at its default (bundles everything currently
# fitted to the figure).

# DAZ finishes writing the file a moment AFTER the dialog visually closes — poll
# path.exists() briefly rather than checking once immediately after Accept.
```

### Point-at and locked rotations — confirmed live (6.26; 4.24 not probed)
`node.setPointAtTarget(target)` + `setPointAtStrength(1)` writes the aim **into the node's own
X/Y/Z rotation values**. It cannot be limited to yaw, so it cannot turn crowd cards
(billboards) around the vertical axis only:

```javascript
card.getXRotControl().lock(true);  card.getZRotControl().lock(true);
card.setPointAtTarget(cam);   // IGNORES the locks: X and Z still change (31.8°, -60.3°)

[card.getXRotControl(), card.getZRotControl()].forEach(function(p){
    p.setIsClamped(true); p.setMinMax(0, 0); });
card.setPointAtTarget(cam);   // stays upright, but the yaw is WRONG: 17.7° where the
                              // horizontal bearing is 61°; 25.4° where it is -9.5°
```

Also found:
- Which axis it aims depends on the node: a camera aims -Z, a `Geometry.createPrimitive()`
  plane aims +Y (its normal).
- A node built in script (`new DzNode()`, bare or with a `DzFacetMesh` object) did not react
  to point-at at all, even though `getPointAtTarget()` and the Point At control were set.
- Re-evaluate after changing the target with a time nudge
  (`Scene.setTime(t + Scene.getTimeStep()); Scene.setTime(t)`) before reading `getWSRot()`.

**Decision (dhu.8):** no `cylindrical_realtime` mode. Turn crowd cards with a batch pass that
sets only `YRotate` to the horizontal bearing to the camera (`dazpy.crowd` clamped yaw), and
re-run it after the camera moves.

### Creating many nodes in one script — confirmed live (6.26; 4.24 not probed)
Studio is single-threaded, so the viewport does not redraw while a script runs.
`beginViewportRedrawLock()` / `dropViewportRedrawLock()` and `beginUndo()` / `acceptUndo()`
exist as globals but change nothing measurable for 50 quad-mesh nodes (`DzNode` +
`DzFacetMesh` + `Scene.addNode`, position and `YRotate` set). Median of 3 runs in a
651-node scene:

| Wrapper | Build 50 | Remove 50 | Next request after the script |
|---|---|---|---|
| none | 28 ms | 6 ms | 23 ms |
| redraw lock | 29 ms | 7 ms | 23 ms |
| `beginUndo` / `acceptUndo` | 29 ms | 6 ms | 22 ms |
| both | 29 ms | 6 ms | 23 ms |

`Scene.setUpdatesEnabled` does not exist. Nodes added with `Scene.addNode` from a script
**leave no undo item**, even inside `beginUndo()` / `acceptUndo()` (the undo stack count and
caption did not change), so `daz_undo` cannot take a crowd back out. Remove crowd nodes
explicitly, for example by keeping them under one group node.

### Meshes, Iray Uber materials and level cameras from script — confirmed live (4.24; 6.26 not probed)
```javascript
// A quad mesh node with UVs (no primitive dialog, pivot wherever you put the vertices):
var mesh = new DzFacetMesh(); mesh.beginEdit();
mesh.addVertex(-30, 0, 0); mesh.addVertex(30, 0, 0); mesh.addVertex(30, 180, 0); mesh.addVertex(-30, 180, 0);
var uv = new DzUVSet(); uv.setLabel("Default UVs");          // DzUVSet has no setName()
uv.appendPnt2Vec(new DzVec3(0,0,0)); /* ... one per vertex */ mesh.addUVSet(uv); mesh.applyUVSet(uv);
mesh.createMaterialGroup("Card"); mesh.activateMaterial("Card");
mesh.addFacet([0,1,2,3], [0,1,2,3]); mesh.finishEdit();
var shape = new DzFacetShape(); shape.setFacetMesh(mesh);
var mat = new DzUberIrayMaterial();   // a genuine Iray Uber surface, no shader-preset dialog
mat.setName("Card"); shape.addMaterial(mat);   // or shape.replaceMaterial(old, mat) on existing geometry
var obj = new DzObject(); obj.addShape(shape);
var node = new DzNode(); node.setObject(obj); Scene.addNode(node);
```
`Geometry.createPrimitive(settings)` (settings from `Geometry.getDefaultPrimitiveOptions(Geometry.Plane, s)`)
makes a centred plane in YZ (`PrimaryAxis` 0/1) or XZ (2) only, with a `DzDefaultMaterial`.

**`aimAt()` gimbal-locks for a level camera on the ±X side**: from `(992, 89, 0)` aiming at
`(0, 89, 0)` it sets rotations `(89.99, 90, -89.99)` and the camera looks *away* (+X). For a level
camera set `XRotate = ZRotate = 0` and `YRotate` = the azimuth (a camera looks down -Z at 0).

**Iray canvases through `POST /render`**: with a non-Beauty canvas defined (Depth, Normal, ...),
the main output file is the *last canvas touched* (Depth clipped to 8 bits), not the beauty pass.
Add a `Beauty` canvas last and set the holder's `Active Canvas` to it (`daz_render(canvases=...)`
does this and restores the settings after).
