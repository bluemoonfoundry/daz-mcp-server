"""daz_render canvases / depth_png (dhu.17) and the stdlib EXR reader."""
from __future__ import annotations

import itertools
import struct
import zlib
from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ToolError

from daz_mcp_server import _exr
from daz_mcp_server.tools import render


# --- a tiny OpenEXR writer (the inverse of _exr's reader) ----------------------

def _attr(name: str, kind: str, body: bytes) -> bytes:
    return name.encode() + b"\0" + kind.encode() + b"\0" + struct.pack("<i", len(body)) + body


def _zip_block(raw: bytes) -> bytes:
    inter = bytearray(len(raw))
    half = (len(raw) + 1) // 2
    inter[:half] = raw[0::2]
    inter[half:] = raw[1::2]
    deltas = bytes((b - a + 128) & 0xFF for a, b in zip(b"\0" + bytes(inter[:-1]), inter))
    deltas = bytes([inter[0]]) + deltas[1:]
    return zlib.compress(deltas)


def write_exr(path, width, height, values, compression=3, pixel_type=2):
    code = "<f" if pixel_type == 2 else "<e"
    chlist = b"Y\0" + struct.pack("<iB3xii", pixel_type, 0, 1, 1) + b"\0"
    header = (b"\x76\x2f\x31\x01" + b"\x02\0\0\0"
              + _attr("channels", "chlist", chlist)
              + _attr("compression", "compression", bytes([compression]))
              + _attr("dataWindow", "box2i", struct.pack("<4i", 0, 0, width - 1, height - 1))
              + _attr("displayWindow", "box2i", struct.pack("<4i", 0, 0, width - 1, height - 1))
              + _attr("lineOrder", "lineOrder", b"\0") + b"\0")
    lines = {0: 1, 2: 1, 3: 16}[compression]
    blocks = []
    for y in range(0, height, lines):
        rows = values[y * width:min(height, y + lines) * width]
        raw = b"".join(struct.pack(code, v) for v in rows)
        body = raw if compression == 0 else _zip_block(raw)
        if len(body) >= len(raw):  # OpenEXR stores a block raw when zip doesn't shrink it
            body = raw
        blocks.append(struct.pack("<ii", y, len(body)) + body)
    table_at = len(header)
    offsets, pos = [], table_at + 8 * len(blocks)
    for block in blocks:
        offsets.append(pos)
        pos += len(block)
    path.write_bytes(header + struct.pack(f"<{len(blocks)}Q", *offsets) + b"".join(blocks))


def _read_png(path):
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width, height, depth = struct.unpack(">IIB", data[16:25])
    idat = data[data.index(b"IDAT") + 4:data.index(b"IEND") - 8]
    raw = zlib.decompress(idat)
    stride = 1 + width * depth // 8
    rows = [raw[y * stride + 1:(y + 1) * stride] for y in range(height)]
    if depth == 16:
        return width, height, depth, [list(struct.unpack(f">{width}H", r)) for r in rows]
    return width, height, depth, [list(r) for r in rows]


# --- reader ---------------------------------------------------------------------

@pytest.mark.parametrize("compression", [0, 2, 3])
@pytest.mark.parametrize("pixel_type", [1, 2])
def test_reader_round_trips(tmp_path, compression, pixel_type):
    width, height = 7, 20  # 20 rows: one full 16-row ZIP block plus a short one
    values = [float(i % 13) * 2.5 for i in range(width * height)]
    write_exr(tmp_path / "d.exr", width, height, values, compression, pixel_type)
    w, h, got = _exr.read_single_channel(tmp_path / "d.exr")
    assert (w, h) == (width, height)
    assert got == pytest.approx(values)


def test_reader_rejects_other_files(tmp_path):
    (tmp_path / "x.exr").write_bytes(b"not an exr")
    with pytest.raises(_exr.ExrError, match="not an OpenEXR"):
        _exr.read_single_channel(tmp_path / "x.exr")


# --- depth_to_png ---------------------------------------------------------------

@pytest.mark.parametrize("bits", [8, 16])
def test_depth_png_near_is_white_background_black(tmp_path, bits):
    bg = 4.7e37  # what Iray writes where no surface is hit
    values = [100.0, 200.0, 300.0, bg]
    write_exr(tmp_path / "d.exr", 2, 2, values)
    info = _exr.depth_to_png(tmp_path / "d.exr", tmp_path / "d.png", bits)
    assert (info["near_cm"], info["far_cm"]) == (100.0, 300.0)
    _, _, depth, rows = _read_png(tmp_path / "d.png")
    top = (1 << bits) - 1
    assert depth == bits
    assert rows == [[top, (top + 1) // 2], [1, 0]]


def test_depth_png_with_nothing_in_view(tmp_path):
    write_exr(tmp_path / "d.exr", 2, 1, [4.7e37, 4.7e37])
    with pytest.raises(_exr.ExrError, match="no surfaces"):
        _exr.depth_to_png(tmp_path / "d.exr", tmp_path / "d.png")


# --- daz_render(canvases=...) ----------------------------------------------------

class _FakeClient:
    def __init__(self, state):
        self.state = state
        self.calls = []
        self.artifacts = []
        self.remote = None
        self.listed = []
        self.downloaded = []
        self.restored = True

    def execute(self, script, args=None):
        self.calls.append(("setup" if "concat" in script else "restore", args))
        return SimpleNamespace(value=self.state if "concat" in script else self.restored)

    def list_artifacts(self, request_id):
        self.listed.append(request_id)
        return {"request_id": request_id, "artifacts": self.artifacts}

    def download_artifact(self, request_id, artifact_id, dest):
        self.downloaded.append((request_id, artifact_id))
        art = next(a for a in self.artifacts if a["artifact_id"] == artifact_id)
        with open(dest, "wb") as f:
            f.write((self.remote / art["filename"]).read_bytes())
        return dest


@pytest.fixture
def fake(monkeypatch, tmp_path):
    client = _FakeClient({"enabled": False, "added": ["Depth", "Beauty"], "active": 0})
    renders = []

    async def fake_render(params, key=None, cull=None):
        renders.append(params)
        if params.get("fail"):
            raise ToolError("render failed")
        out = params["output_path"]
        folder = tmp_path / "shot_canvases"
        folder.mkdir(exist_ok=True)
        write_exr(folder / "shot-Depth-Depth.exr", 2, 1, [50.0, 150.0])
        return {"request_id": "rnd-1", "result": {"status": "completed", "out": out}}

    monkeypatch.setattr(render, "get_daz_client", lambda: client)
    monkeypatch.setattr(render, "_render_and_wait", fake_render)
    return SimpleNamespace(client=client, renders=renders, out=str(tmp_path / "shot.png"),
                           tmp=tmp_path)


async def test_canvases_are_set_up_and_restored(fake):
    out = await render.daz_render(fake.out, canvases=["DEPTH", "normal", "depth"])
    assert [c[0] for c in fake.client.calls] == ["setup", "restore"]
    assert fake.client.calls[0][1] == {"types": ["Depth", "Normal"]}
    assert fake.client.calls[1][1] == {"state": fake.client.state}
    assert out["canvases"]["depth"].replace("\\", "/").endswith(
        "shot_canvases/shot-Depth-Depth.exr")
    assert out["canvases"]["normal"].replace("\\", "/").endswith(
        "shot_canvases/shot-Normal-Normal.exr")
    assert "depthPng" not in out


async def test_depth_png_adds_the_depth_canvas_and_converts(fake):
    out = await render.daz_render(fake.out, depth_png=8)
    assert fake.client.calls[0][1] == {"types": ["Depth"]}
    assert out["depthPng"]["near_cm"] == 50.0 and out["depthPng"]["bit_depth"] == 8
    assert (fake.tmp / "shot_canvases" / "shot-Depth-Depth.png").exists()


async def test_settings_are_restored_when_the_render_fails(fake, monkeypatch):
    async def boom(params, key=None, cull=None):
        raise ToolError("render failed")
    monkeypatch.setattr(render, "_render_and_wait", boom)
    with pytest.raises(ToolError, match="render failed"):
        await render.daz_render(fake.out, canvases=["normal"])
    assert [c[0] for c in fake.client.calls] == ["setup", "restore"]


async def test_depth_png_reports_a_missing_exr(fake, monkeypatch):
    async def no_files(params, key=None, cull=None):
        return {"request_id": "rnd-2", "result": {}}
    monkeypatch.setattr(render, "_render_and_wait", no_files)
    fake.client.artifacts = []  # an older plugin lists no canvases
    out = await render.daz_render(fake.out, depth_png=16)
    assert "not on this machine" in out["depthPngError"]
    assert fake.client.listed == ["rnd-2"]


async def test_depth_png_downloads_the_exr_when_studio_is_remote(fake, monkeypatch, tmp_path):
    remote = tmp_path / "studio"
    remote.mkdir()
    write_exr(remote / "shot-Depth-Depth.exr", 2, 1, [40.0, 80.0])

    async def remote_render(params, key=None, cull=None):
        return {"request_id": "rnd-3", "result": {}}
    monkeypatch.setattr(render, "_render_and_wait", remote_render)
    fake.client.artifacts = [
        {"artifact_id": "0", "kind": "render", "available": True, "filename": "shot.png"},
        {"artifact_id": "1", "kind": "canvas", "label": "Normal", "available": True,
         "filename": "shot-Normal-Normal.exr"},
        {"artifact_id": "2", "kind": "canvas", "label": "Depth", "available": True,
         "filename": "shot-Depth-Depth.exr"},
    ]
    fake.client.remote = remote
    out = await render.daz_render("D:/elsewhere/shot.png", depth_png=8)
    assert fake.client.downloaded == [("rnd-3", "2")]
    png = out["depthPng"]
    assert png["near_cm"] == 40.0
    assert png["fetchedFrom"].endswith("shot_canvases/shot-Depth-Depth.exr")
    assert png["path"].endswith("shot-Depth-Depth.png") and "daz-mcp-canvas-" in png["path"]


async def test_no_canvases_means_no_setup(fake):
    await render.daz_render(fake.out)
    assert fake.client.calls == []


@pytest.mark.parametrize("kwargs, match", [
    ({"canvases": ["sparkles"]}, "Unknown canvas"),
    ({"depth_png": 12}, "8 or 16"),
    ({"canvases": ["depth"], "wait": False}, "wait=True"),
])
async def test_canvas_validation(fake, kwargs, match):
    with pytest.raises(ToolError, match=match):
        await render.daz_render(fake.out, **kwargs)
    assert fake.client.calls == []


async def test_non_iray_renderer_is_reported(fake):
    fake.client.state = None
    with pytest.raises(ToolError, match="Iray"):
        await render.daz_render(fake.out, canvases=["depth"])


# --- dhu.26: script GC frees canvas definitions -----------------------------------

async def test_a_dead_canvas_list_is_refused_before_rendering(fake):
    fake.client.state = {"error": "dead", "count": 2, "dead": 1}
    with pytest.raises(ToolError, match="restart DAZ Studio"):
        await render.daz_render(fake.out, canvases=["depth"])
    assert [c[0] for c in fake.client.calls] == ["setup"]
    assert fake.renders == []


async def test_a_canvas_studio_does_not_create_is_reported(fake):
    fake.client.state = {"error": "create", "canvas": "Depth"}
    with pytest.raises(ToolError, match="Depth canvas"):
        await render.daz_render(fake.out, canvases=["depth"])
    assert fake.renders == []


async def test_dead_entries_found_on_restore_are_reported(fake):
    fake.client.restored = {"dead": 2}
    out = await render.daz_render(fake.out, canvases=["normal"])
    assert "2 deleted canvas" in out["canvasWarning"]


def test_canvas_scripts_pin_what_they_touch():
    from daz_mcp_server._render_canvases import CANVAS_RESTORE, CANVAS_SETUP
    for script in (CANVAS_SETUP, CANVAS_RESTORE):
        # Studio 4's QtScript has no globalThis: pin on the global object itself.
        assert "globalThis" not in script
        assert "g.__dazCanvasPins" in script
        # Studio 4 throws reading a deleted pin's name (Studio 6 reads undefined).
        assert "catch (e) { return false; }" in script
        assert "pin(h.getCanvasDefinition(k))" in script
        # findCanvasDefinition(name, false) walks the list and crashed Studio on a
        # dead entry; lookups go through walk() instead.
        assert ", false)" not in script
        assert "clearCanvasDefinitions" not in script
    # Creation happens only after walk() found no dead entry, and is pinned at once.
    assert CANVAS_SETUP.index("if (list.dead) return") < CANVAS_SETUP.index(
        "pin(h.findCanvasDefinition(want[t], true))")
    assert "findCanvasDefinition" not in CANVAS_RESTORE
