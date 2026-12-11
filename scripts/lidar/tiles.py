# /// script
# dependencies = ["numpy", "scipy", "pillow", "pyproj", "rasterio"]
# ///
"""Render the lidar layers as web-mercator map tiles (docs/lidar-plan.md, Phase 4).

    uv run scripts/lidar/tiles.py                 # render every block whose DEM tiles are downloaded, then the pyramid
    uv run scripts/lidar/tiles.py --layer slope   # the slope-angle layer instead of the grey shade
    uv run scripts/lidar/tiles.py --layer shore   # lake outlines coloured by how steep the bank is
    uv run scripts/lidar/tiles.py --near G-15 3   # only blocks within 3 km of a lake (quick look)
    uv run scripts/lidar/tiles.py --pyramid-only

Output: data/cache/lidar/tiles/shade/{z}/{x}/{y}.jpg, greyscale, made to be multiplied over a topo
map (flat ground white, shadowed slopes dark, water white). z18 (0.45 m ground pixels here) is
rendered straight from the 0.5 m DEM mosaic - 1 m areas are upsampled so every area has the same
zooms - and z17..z11 are averaged down from it. Work unit = one z14 tile ("block", ~1.85 km):
its mosaic is shaded once, so there are no seams between the 256 map tiles cut from it. Reads
cached DEM tiles only; a block with a tile still to download is skipped and picked up next run.

The slope layer (tiles/slope/, colour JPEG) bands the slope angle of the 1 m grid - the same grid
the shore metric uses - from z17 down. Gentler than 20 degrees is white, so multiplied over a map
only the steep ground is tinted, whichever way it faces (the shade layer hides sunlit cliffs).

The shore layer (tiles/shore/) outlines every flat water body - not only the lettered lakes - in
the shore metric's classes (shore.CLASSES: walkable green, scrambly yellow, steep red), each
shoreline pixel scored exactly as shore.py scores it. White elsewhere, so it multiplies too.
"""
import math, os, sys
from multiprocessing import Pool
from pathlib import Path
import numpy as np
from PIL import Image
from pyproj import Transformer
from scipy import ndimage
import fetch, render, shore, ugrc

LAYERS = {"shade": (18, 0.5, 72), "slope": (17, 1.0, 82), "shore": (17, 1.0, 82)}  # deepest zoom, DEM pixel (m), JPEG quality
BLOCK_Z, MIN_Z, T = 14, 11, 256
# slope bands: (from degrees, RGB). 20 and 35 are the shore metric's walkable/scrambly/steep limits
SLOPE_BANDS = [(0, (255, 255, 255)), (20, (205, 232, 120)), (25, (255, 232, 80)), (30, (255, 165, 55)),
               (35, (232, 70, 60)), (45, (150, 70, 190)), (60, (45, 60, 160))]


def use(layer):
    global LAYER, OUT, MAX_Z, PX, QUALITY
    LAYER, OUT = layer, fetch.LIDAR / "tiles" / layer
    MAX_Z, PX, QUALITY = LAYERS[layer]


use("shade")


SHORE_RGB = np.array([(255, 255, 255), (88, 214, 141), (244, 200, 66), (235, 87, 87)], np.uint8)  # none + shore.CLASSES, as the modal's bar


def shore_classes(z, valid, px):
    """0 = not shore, 1..3 = shore.CLASSES, as a ~7 m wide ring around every flat water body in the DEM."""
    water, _ = render.water_mask(z, px)
    water &= valid
    if not water.any(): return np.zeros(z.shape, np.float32)
    er, ec, p75 = shore.shore_profile(z, px, water)
    cls = np.zeros(z.shape, np.uint8)
    keep = ~np.isnan(p75) & ~ndimage.binary_dilation(~valid, iterations=3)[er, ec]  # the edge of the data is not a shore
    cls[er[keep], ec[keep]] = 1 + np.digitize(p75[keep], [lo for _, lo, _ in shore.CLASSES[1:]])
    return ndimage.grey_dilation(cls, size=round(7 / px)).astype(np.float32)  # where rings meet, the steeper class wins


def slope_rgb(deg):
    """Slope angle (degrees) -> uint8 RGB by SLOPE_BANDS."""
    return np.array([c for _, c in SLOPE_BANDS], np.uint8)[np.digitize(deg, [d for d, _ in SLOPE_BANDS[1:]])]
PAD = 24  # metres of DEM beyond the block, so hillshade, resampling and the 15 m shore band have neighbours at the edge
from_ll = Transformer.from_crs(4326, 26912, always_xy=True)
to_ll = Transformer.from_crs(26912, 4326, always_xy=True)


def lonlat(z, x, y):
    """Lon/lat of fractional tile coordinates (x, y) at zoom z. Works on arrays."""
    n = 2.0 ** z
    return x / n * 360 - 180, np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * y / n))))


def tile_xy(z, lon, lat):
    """Fractional tile coordinates of a lon/lat at zoom z."""
    n = 2.0 ** z
    return (lon + 180) / 360 * n, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n


def tile_path(z, x, y):
    return OUT / str(z) / str(x) / f"{y}.jpg"


def save(arr, z, x, y):
    f = tile_path(z, x, y)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".part")
    Image.fromarray(arr).save(tmp, "JPEG", quality=QUALITY, optimize=True)
    os.replace(tmp, f)


def render_block(b):
    """Render all deepest-zoom tiles of z14 block b = (bx, by). Returns (b, tiles written) or (b, None) if DEM is missing."""
    bx, by = b
    marker = OUT / "blocks" / f"{bx}_{by}"
    if marker.exists(): return b, 0
    k = 2 ** (MAX_Z - BLOCK_Z)
    ex, ey = lonlat(BLOCK_Z, np.array([bx, bx + 1, bx, bx + 1]), np.array([by, by, by + 1, by + 1]))
    ux, uy = from_ll.transform(ex, ey)
    bbox = (math.floor(ux.min()) - PAD, math.floor(uy.min()) - PAD, math.ceil(ux.max()) + PAD, math.ceil(uy.max()) + PAD)
    try:
        z = ugrc.mosaic(bbox, PX)
    except LookupError:
        return b, None
    valid = ~np.isnan(z)
    n = 0
    if valid.any():
        if LAYER == "shore":
            src = shore_classes(np.where(valid, z, np.float32(0)), valid, PX)
            if not src.any(): valid[:] = False  # no water in this block: write no tiles
        elif LAYER == "slope":
            src = render.slope_deg(np.where(valid, z, np.float32(0)), PX).astype(np.float32)
            src[ndimage.binary_dilation(~valid)] = 0  # no fake cliff where the data stops
        else:
            water, _ = render.water_mask(z, PX)
            src = render.shade_layer(np.where(valid, z, np.float32(0)), PX, water).astype(np.float32)
        frac = (np.arange(k * T) + 0.5) / T  # pixel centres across the block, in MAX_Z tile units
        for j in range(k):  # one row of tiles at a time keeps the coordinate arrays small
            lon, lat = lonlat(MAX_Z, bx * k + frac[None, :], by * k + frac[j * T:(j + 1) * T, None])
            e, nn = from_ll.transform(*np.broadcast_arrays(lon, lat))
            rc = np.array([(bbox[3] - nn) / PX - 0.5, (e - bbox[0]) / PX - 0.5])
            ok = ndimage.map_coordinates(valid.astype(np.float32), rc, order=1, mode="constant") > 0.999
            if not ok.any(): continue
            strip = ndimage.map_coordinates(src, rc, order=0 if LAYER == "shore" else 1, mode="nearest")
            if LAYER == "shore":
                strip = SHORE_RGB[np.where(ok, strip, 0).astype(np.uint8)]
                ok = strip.min(2) < 255  # only tiles with some shoreline in them are written
            elif LAYER == "slope":  # interpolate the angle, then band it, so band edges stay crisp
                strip = slope_rgb(np.where(ok, strip, 0))
            else:
                strip = np.where(ok, strip, 255).astype(np.uint8)
            for i in range(k):
                if ok[:, i * T:(i + 1) * T].any():
                    save(strip[:, i * T:(i + 1) * T], MAX_Z, bx * k + i, by * k + j); n += 1
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(str(n))
    return b, n


def blocks(near=None):
    """z14 blocks touched by any downloaded DEM raster; near = (lon, lat, km) limits it to a radius."""
    out = set()
    for boxes, _, _ in ugrc.rasters().values():
        for x0, y0, x1, y1 in boxes:
            lon, lat = to_ll.transform([x0, x1, x0, x1], [y0, y0, y1, y1])
            xs, ys = zip(*(tile_xy(BLOCK_Z, a, c) for a, c in zip(lon, lat)))
            out |= {(x, y) for x in range(int(min(xs)), int(max(xs)) + 1) for y in range(int(min(ys)), int(max(ys)) + 1)}
    if near:
        cx, cy = tile_xy(BLOCK_Z, near[0], near[1])
        r = near[2] / 1.85
        out = {b for b in out if abs(b[0] + .5 - cx) <= r + .5 and abs(b[1] + .5 - cy) <= r + .5}
    return sorted(out)


def parent(p):
    """Build tile p = (z, x, y) from its four children (missing ones are white)."""
    z, x, y = p
    big = Image.new("L" if LAYER == "shade" else "RGB", (2 * T, 2 * T), "white")
    for dx in (0, 1):
        for dy in (0, 1):
            f = tile_path(z + 1, 2 * x + dx, 2 * y + dy)
            if f.exists(): big.paste(Image.open(f), (dx * T, dy * T))
    save(np.asarray(big.resize((T, T), Image.BOX)), z, x, y)


def pyramid(pool):
    for z in range(MAX_Z - 1, MIN_Z - 1, -1):
        kids = OUT / str(z + 1)
        if not kids.exists(): return
        todo = sorted({(z, int(xd.name) // 2, int(f.stem) // 2) for xd in kids.iterdir() for f in xd.glob("*.jpg")})
        for _ in pool.imap_unordered(parent, todo, chunksize=64): pass
        print(f"z{z}: {len(todo)} tiles", flush=True)


def main():
    render.check_hillshade()
    fetch.OFFLINE = True
    if "--layer" in sys.argv: use(sys.argv[sys.argv.index("--layer") + 1])
    near = None
    if "--near" in sys.argv:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import lakes as lake_search  # scripts/lakes.py
        i = sys.argv.index("--near")
        lat, lng = lake_search.connect().execute("SELECT lat, lng FROM lake_search WHERE designation = ?", (sys.argv[i + 1],)).fetchone()
        near = (lng, lat, float(sys.argv[i + 2]))
    with Pool(6, initializer=_worker, initargs=(LAYER,)) as pool:
        if "--pyramid-only" not in sys.argv:
            todo = blocks(near)
            done = written = skipped = 0
            for b, n in pool.imap_unordered(render_block, todo):
                done += 1; skipped += n is None; written += n or 0
                if done % 50 == 0: print(f"{done}/{len(todo)} blocks, {written} tiles, {skipped} waiting for DEM", flush=True)
            print(f"{done} blocks, {written} new tiles, {skipped} waiting for DEM", flush=True)
        pyramid(pool)


def _worker(layer):
    fetch.OFFLINE = True
    use(layer)


if __name__ == "__main__":
    main()
