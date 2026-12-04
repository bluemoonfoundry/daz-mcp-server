"""Read single-channel scanline OpenEXR images and write grayscale PNGs.

Just enough of OpenEXR, in the standard library, to turn an Iray Depth canvas
(one FLOAT ``Y`` channel, ZIP compression) into a normalized 8- or 16-bit
grayscale PNG. Supports scanline images with NONE, ZIPS or ZIP compression and
HALF or FLOAT pixels; anything else raises :class:`ExrError`.
"""
from __future__ import annotations

import array
import itertools
import math
import struct
import sys
import zlib
from pathlib import Path

_MAGIC = b"\x76\x2f\x31\x01"
_LINES_PER_BLOCK = {0: 1, 2: 1, 3: 16}  # NONE, ZIPS, ZIP
_PIXEL_BYTES = {1: 2, 2: 4}  # HALF, FLOAT (UINT=0 not supported)
# Depth at or beyond this many cm counts as background (no surface hit).
_FAR = 1.0e9


class ExrError(ValueError):
    """The file isn't an EXR this reader supports."""


def _cstr(data: bytes, pos: int) -> tuple[str, int]:
    end = data.index(b"\0", pos)
    return data[pos:end].decode("latin-1"), end + 1


def _header(data: bytes) -> tuple[dict[str, tuple[str, bytes]], int]:
    if data[:4] != _MAGIC:
        raise ExrError("not an OpenEXR file")
    if data[5] & 0x02:  # version flags: single-part tiled
        raise ExrError("tiled EXR images are not supported")
    attrs: dict[str, tuple[str, bytes]] = {}
    pos = 8
    while data[pos] != 0:
        name, pos = _cstr(data, pos)
        kind, pos = _cstr(data, pos)
        (size,) = struct.unpack_from("<i", data, pos)
        pos += 4
        attrs[name] = (kind, data[pos:pos + size])
        pos += size
    return attrs, pos + 1


def _channels(raw: bytes) -> list[tuple[str, int]]:
    out, pos = [], 0
    while raw[pos] != 0:
        name, pos = _cstr(raw, pos)
        (pixel_type,) = struct.unpack_from("<i", raw, pos)
        pos += 16  # pixel type, pLinear + 3 reserved, xSampling, ySampling
        out.append((name, pixel_type))
    return out


def _unzip(block: bytes, expected: int) -> bytes:
    """Undo OpenEXR's ZIP filter: inflate, then the delta predictor, then de-interleave."""
    raw = zlib.decompress(block)
    if len(raw) != expected:
        raise ExrError(f"ZIP block inflated to {len(raw)} bytes, expected {expected}")
    # Predictor: each byte stored as (b[i] - b[i-1] + 128) & 0xff.
    vals = bytes(itertools.accumulate(raw, lambda prev, d: (prev + d - 128) & 0xFF))
    half = (len(vals) + 1) // 2
    out = bytearray(len(vals))
    out[0::2] = vals[:half]
    out[1::2] = vals[half:]
    return bytes(out)


def read_single_channel(path: str | Path) -> tuple[int, int, list[float]]:
    """Width, height and row-major float values of a one-channel scanline EXR."""
    data = Path(path).read_bytes()
    attrs, pos = _header(data)
    chans = _channels(attrs["channels"][1])
    if len(chans) != 1:
        raise ExrError(f"expected one channel, found {[c[0] for c in chans]}")
    pixel_type = chans[0][1]
    if pixel_type not in _PIXEL_BYTES:
        raise ExrError(f"unsupported pixel type {pixel_type}")
    compression = attrs["compression"][1][0]
    if compression not in _LINES_PER_BLOCK:
        raise ExrError(f"unsupported EXR compression {compression} (NONE, ZIPS, ZIP only)")
    xmin, ymin, xmax, ymax = struct.unpack("<4i", attrs["dataWindow"][1])
    width, height = xmax - xmin + 1, ymax - ymin + 1
    lines = _LINES_PER_BLOCK[compression]
    blocks = math.ceil(height / lines)
    offsets = struct.unpack_from(f"<{blocks}Q", data, pos)
    row_bytes = width * _PIXEL_BYTES[pixel_type]
    pixels = bytearray()
    for offset in offsets:
        y, size = struct.unpack_from("<ii", data, offset)
        rows = min(lines, ymax - y + 1)
        block = data[offset + 8:offset + 8 + size]
        expected = rows * row_bytes
        # A block that didn't shrink is stored uncompressed.
        pixels += block if compression == 0 or size == expected else _unzip(block, expected)
    if pixel_type == 1:  # HALF
        return width, height, [v for (v,) in struct.iter_unpack("<e", pixels)]
    values = array.array("f")
    values.frombytes(bytes(pixels))
    if sys.byteorder != "little":
        values.byteswap()
    return width, height, values.tolist()


def _png(width: int, height: int, rows: bytes, bit_depth: int) -> bytes:
    def chunk(tag: bytes, body: bytes) -> bytes:
        return (struct.pack(">I", len(body)) + tag + body
                + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", width, height, bit_depth, 0, 0, 0, 0)  # grayscale
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def depth_to_png(exr_path: str | Path, png_path: str | Path,
                 bit_depth: int = 16) -> dict[str, float | int | str]:
    """Write *exr_path*'s depth as a grayscale PNG: near = white, far = dark.

    Values are normalized over the surfaces in view (min..max of finite depth
    below 1e9 cm); background pixels (no hit) are black. Returns the PNG path
    and the depth range in the file's units (cm), so values can be recovered.
    """
    if bit_depth not in (8, 16):
        raise ValueError("bit_depth must be 8 or 16")
    width, height, values = read_single_channel(exr_path)
    hits = [v for v in values if 0.0 < v < _FAR and math.isfinite(v)]
    if not hits:
        raise ExrError("the depth canvas has no surfaces in view")
    near, far = min(hits), max(hits)
    top = (1 << bit_depth) - 1
    span = far - near or 1.0
    # Hits map to 1..top so the nearest surface is white and the farthest still
    # differs from background (0).
    levels = [0 if not (0.0 < v < _FAR and math.isfinite(v))
              else 1 + round((far - v) / span * (top - 1)) for v in values]
    rows = bytearray()
    for y in range(height):
        rows.append(0)  # filter: none
        row = levels[y * width:(y + 1) * width]
        rows += bytes(row) if bit_depth == 8 else struct.pack(f">{width}H", *row)
    Path(png_path).write_bytes(_png(width, height, bytes(rows), bit_depth))
    return {"path": str(png_path), "near_cm": round(near, 3), "far_cm": round(far, 3),
            "bit_depth": bit_depth, "width": width, "height": height}
