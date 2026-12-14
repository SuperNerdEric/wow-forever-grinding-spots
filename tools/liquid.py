"""Water surface heights for Eastern Kingdoms / Kalimdor from the WoW Classic Era client's map tiles.

Each continent's WDT lists one root ADT file per 533⅓ yd tile; a root ADT's MH2O chunk holds the
liquid (water, ocean, magma, slime) per 33⅓ yd chunk: an 8×8 cell mask and a surface height map.
Files come from wago.tools (raw client files by FileDataID) and are cached in raw/adt/, so a
rebuild only downloads tiles it hasn't seen. Water inside buildings and caves (WMO liquid) is not
covered: a spawn there reads as dry, or as deep under the outdoor water above it.

    surface(map, x, y) -> (height, liquid type id) of the highest water at that point, or None
"""
import os
import struct
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "raw", "adt")
URL = "https://wago.tools/api/casc/{}?download&branch=wow_classic_era"
UA = {"User-Agent": "wow-grinding-spots-data-build"}

TILE = 1600.0 / 3
CHUNK = TILE / 16
CELL = CHUNK / 8
WDT = {0: 775971, 1: 782779}  # FileDataIDs of Azeroth.wdt, Kalimdor.wdt
WATER_TYPES = (0, 1)          # LiquidType: 1 Water, 2 Ocean, 3 Magma, 4 Slime, then Slow/Fast variants of each

_roots, _tiles = {}, {}
failed = []                   # FileDataIDs that could not be downloaded this run


def _fetch(fd):
    path = os.path.join(CACHE, str(fd))
    if os.path.exists(path):
        with open(path, "rb") as f:
            return f.read()
    os.makedirs(CACHE, exist_ok=True)
    req = urllib.request.Request(URL.format(fd), headers=UA)
    for attempt in range(8):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
            break
        except (urllib.error.URLError, TimeoutError) as e:
            if isinstance(e, urllib.error.HTTPError) and e.code not in (429, 500, 502, 503, 504):
                raise
            time.sleep(5 * (attempt + 1))
    else:
        raise OSError(f"wago.tools kept refusing file {fd}")
    time.sleep(0.3)  # wago.tools rate-limits bursts
    with open(path + ".tmp", "wb") as f:
        f.write(data)
    os.replace(path + ".tmp", path)
    return data


def _chunks(b):
    i = 0
    while i + 8 <= len(b):
        n = struct.unpack_from("<I", b, i + 4)[0]
        yield b[i:i + 4][::-1], i + 8, n
        i += 8 + n


def _root_ids(m):
    if m not in _roots:
        b = _fetch(WDT[m])
        for tag, o, n in _chunks(b):
            if tag == b"MAID":  # 4096 tiles × 8 FileDataIDs; the first is the root ADT
                ids = struct.unpack_from("<%dI" % (n // 4), b, o)
                _roots[m] = [ids[k * 8] for k in range(4096)]
    return _roots[m]


def _parse(b):
    """MH2O -> {chunk index: [(type, x0, y0, w, h, heights or None, max height, mask or None)]}."""
    out = {}
    for tag, o, n in _chunks(b):
        if tag != b"MH2O":
            continue
        for c in range(256):
            off, count, _ = struct.unpack_from("<III", b, o + c * 12)
            for k in range(count if off else 0):
                lt, lvf, _mn, mx, x0, y0, w, h, om, ov = struct.unpack_from("<HHffBBBBII", b, o + off + k * 24)
                heights = None
                if ov and lvf in (0, 1, 3):  # vertex formats that carry a height per vertex
                    heights = struct.unpack_from("<%df" % ((w + 1) * (h + 1)), b, o + ov)
                mask = b[o + om:o + om + (w * h + 7) // 8] if om else None
                out.setdefault(c, []).append((lt, x0, y0, w, h, heights, mx, mask))
    return out


def surface(m, x, y):
    """Highest liquid surface at world (x, y) on map 0 or 1: (height, LiquidType id), or None."""
    if m not in WDT:
        return None
    tx, ty = int(32 - y / TILE), int(32 - x / TILE)  # ADT file map_<tx>_<ty>
    if not (0 <= tx < 64 and 0 <= ty < 64):
        return None
    fd = _root_ids(m)[ty * 64 + tx]
    if not fd:
        return None
    if fd not in _tiles:
        try:
            _tiles[fd] = _parse(_fetch(fd))
        except OSError as e:
            print("  liquid: tile", fd, "unavailable:", e, file=sys.stderr)
            failed.append(fd)
            _tiles[fd] = None
    tile = _tiles[fd]
    if tile is None:
        return None
    # offsets from the tile's north-west corner (largest x and y): rows run along -x, columns along -y
    fx, fy = (32 - ty) * TILE - x, (32 - tx) * TILE - y
    row, col = min(int(fx // CHUNK), 15), min(int(fy // CHUNK), 15)
    cx, cy = (fy - col * CHUNK) / CELL, (fx - row * CHUNK) / CELL  # cell coordinates 0..8
    ix, iy = int(min(cx, 7.999)), int(min(cy, 7.999))
    best = None
    for lt, x0, y0, w, h, heights, mx, mask in tile.get(row * 16 + col, []):
        if not (x0 <= ix < x0 + w and y0 <= iy < y0 + h):
            continue
        if mask is not None:
            bit = (iy - y0) * w + (ix - x0)
            if not (mask[bit >> 3] >> (bit & 7)) & 1:
                continue
        if heights:
            gx, gy = min(max(cx - x0, 0.0), w), min(max(cy - y0, 0.0), h)
            i, j = min(int(gx), w - 1), min(int(gy), h - 1)
            u, v = gx - i, gy - j

            def hv(a, b_):
                return heights[b_ * (w + 1) + a]
            z = (hv(i, j) * (1 - u) * (1 - v) + hv(i + 1, j) * u * (1 - v)
                 + hv(i, j + 1) * (1 - u) * v + hv(i + 1, j + 1) * u * v)
        else:
            z = mx
        if best is None or z > best[0]:
            best = (z, lt)
    return best


def submerged(m, x, y, z, min_depth=2.0, max_depth=50.0):
    """True when the point is under water (not magma or slime) by min_depth..max_depth yards.

    Deeper than max_depth means the spawn is inside a building or cave under an outdoor lake or the
    sea (Sunken Temple, Undercity), not in the water; the deepest open-sea spawns sit about 45 yd down."""
    s = surface(m, x, y)
    if s is None or ((s[1] - 1) % 4) not in WATER_TYPES:
        return False
    return min_depth <= s[0] - z <= max_depth
