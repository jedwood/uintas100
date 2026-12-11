# /// script
# dependencies = ["numpy", "scipy", "pillow", "pyproj", "rasterio"]
# ///
"""Utah UGRC lidar DEM tiles: static 1 km zips, mostly 0.5 m, covering BOTH slopes of the Uintas.

    uv run scripts/lidar/ugrc.py            # coverage report from the cached tile index
    uv run scripts/lidar/ugrc.py --refresh  # re-download the index (4-5 requests)

USGS withholds the south slope (docs/lidar-plan.md); UGRC serves all of it. Tiles are UTM 12N,
km-aligned, float32 metres. Index -> data/cache/lidar/ugrc_tiles.json, zips -> data/cache/lidar/ugrc/.
"""
import functools, io, json, os, sys, urllib.parse, urllib.request, zipfile
from collections import Counter
from pathlib import Path
import numpy as np
from PIL import Image
import fetch

Image.MAX_IMAGE_PIXELS = None  # tiles are 2000-4000 px a side, well past PIL's bomb guard for some projects
INDEX_URL = "https://services1.arcgis.com/99lidPhWCzftIe9K/arcgis/rest/services/Lidar/FeatureServer/0/query"
INDEX = fetch.LIDAR / "ugrc_tiles.json"
REGION = (-111.31, 40.50, -109.74, 41.05)  # every lake pin +0.05 deg
_tiles = None


def _rank(name):
    """Best project first where several overlap: 0.5 m beats 1 m, then newest. Name is like LiDAR2022_50cm_..."""
    return ("_50cm_" not in name, -int(name[5:9]))


def tiles(refresh=False):
    """{TILE_INDEX name: {(x0, y0) SW corner in whole UTM metres: (url, side m)}} for bare-earth DEM tiles."""
    global _tiles
    if refresh or not INDEX.exists():
        rows, off = [], 0
        while True:
            q = dict(where="TILE_INDEX LIKE '%DEM_Tiles'", geometry=",".join(map(str, REGION)),
                     geometryType="esriGeometryEnvelope", inSR=4326, spatialRel="esriSpatialRelIntersects",
                     outFields="TILE,PATH,EXT,TILE_INDEX", outSR=26912, geometryPrecision=0, orderByFields="OBJECTID",
                     resultOffset=off, resultRecordCount=2000, f="json")
            g = json.loads(urllib.request.urlopen(INDEX_URL + "?" + urllib.parse.urlencode(q), timeout=120).read())
            assert "features" in g, f"bad index response: {str(g)[:300]}"  # never cache an ArcGIS error as "no coverage"
            for ft in g["features"]:
                a, ring = ft["attributes"], ft["geometry"]["rings"][0]
                xs, ys = [p[0] for p in ring], [p[1] for p in ring]
                rows.append([a["TILE_INDEX"], round(min(xs)), round(min(ys)), round(max(xs) - min(xs)),
                             a["PATH"] + a["TILE"] + a["EXT"]])
            off += len(g["features"])
            if not g.get("exceededTransferLimit"): break
        assert len(rows) > 1000, f"only {len(rows)} tiles - index query went wrong"
        tmp = str(INDEX) + ".part"
        with open(tmp, "w") as fh: json.dump(rows, fh)
        os.replace(tmp, INDEX)
        _tiles = None
    if _tiles is None:
        _tiles = {}
        for name, x0, y0, side, url in json.load(open(INDEX)):
            _tiles.setdefault(name, {})[(x0, y0)] = (url, side)
    return _tiles


def project_at(x, y):
    """Name of the best DEM project with a tile over UTM point (x, y), or None."""
    hits = [n for n, t in tiles().items() if any((x // s * s, y // s * s) in t for s in {v[1] for v in t.values()})]
    return min(hits, key=_rank) if hits else None


def cache_key(url):
    """Cache path for a tile zip, relative to fetch.CACHE. Tile names repeat across projects, so keep the project."""
    return "../ugrc/" + url.split("/lidar/", 1)[1].replace("/", "__")


@functools.lru_cache(maxsize=12)  # ~16 MB each; neighbouring windows share tiles. Callers must not write into the result
def tile(url, x0, y0, side):
    """The tile whose SW corner is (x0, y0), as a full side x side m float32 array (row 0 = north), nodata -> nan.

    Tiles at a project's edge are cropped files, so the raster is placed by its own GeoTIFF origin.
    """
    raw = fetch.get(url, {}, cache_key(url))
    zf = zipfile.ZipFile(io.BytesIO(raw))
    name = next(n for n in zf.namelist() if n.lower().endswith((".tif", ".img")))
    data = zf.read(name)
    if name.lower().endswith(".img"):  # the 2018 Heber/Uintah Basin project ships ERDAS .img, which PIL can't read
        import rasterio
        with rasterio.MemoryFile(data) as mf, mf.open() as r:
            z, px, ux, uy = r.read(1), r.res[0], r.bounds.left, r.bounds.top
    else:
        im = Image.open(io.BytesIO(data))
        z = np.array(im, dtype=np.float32)
        px, (_, _, _, ux, uy, _) = im.tag_v2[33550][0], im.tag_v2[33922]  # ModelPixelScale, ModelTiepoint (upper-left corner)
    z[z < -1000] = np.nan  # GDAL_NODATA -999999 (.img: -3.4e38)
    n = round(side / px)
    if z.shape == (n, n) and round(ux) == x0 and round(uy) == y0 + side: return z
    full = np.full((n, n), np.nan, np.float32)
    r, c = round((y0 + side - uy) / px), round((ux - x0) / px)
    assert r >= 0 and c >= 0 and r + z.shape[0] <= n and c + z.shape[1] <= n, f"{url}: raster outside its index cell"
    full[r:r + z.shape[0], c:c + z.shape[1]] = z
    return full


def dem(bbox, project=None):
    """Mosaic of bbox = (xmin, ymin, xmax, ymax) UTM 12N m from one project. Returns (z, px); nan where no tile."""
    project = project or project_at((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2)
    assert project, f"no UGRC lidar at {bbox}"
    t = tiles()[project]
    side = next(iter(t.values()))[1]
    out = px = None
    for ty in range(int(bbox[1] // side * side), int(bbox[3]), side):
        for tx in range(int(bbox[0] // side * side), int(bbox[2]), side):
            if (tx, ty) not in t: continue
            z = tile(t[(tx, ty)][0], tx, ty, side)
            if out is None:
                px = side / z.shape[0]
                out = np.full((round((bbox[3] - bbox[1]) / px), round((bbox[2] - bbox[0]) / px)), np.nan, np.float32)
            assert z.shape == (round(side / px),) * 2, f"tile size changed mid-project: {z.shape}"
            # overlap of this tile and the window, in window pixels (r0 = rows down from the window's north edge)
            c0, c1 = max(round((tx - bbox[0]) / px), 0), min(round((tx + side - bbox[0]) / px), out.shape[1])
            r0, r1 = max(round((bbox[3] - ty - side) / px), 0), min(round((bbox[3] - ty) / px), out.shape[0])
            tc, tr = round((bbox[0] - tx) / px) + c0, round((ty + side - bbox[3]) / px) + r0
            out[r0:r1, c0:c1] = z[tr:tr + r1 - r0, tc:tc + c1 - c0]
    assert out is not None, f"no {project} tile inside {bbox}"
    return out, px


def mosaic(bbox, px=0.5):
    """bbox (whole UTM metres) at `px` m from the best project per pixel; other resolutions are resampled.

    nan where nobody has data. Unlike dem(), this crosses project boundaries - it's what the tile renderer uses.
    """
    from scipy import ndimage
    H, W = round((bbox[3] - bbox[1]) / px), round((bbox[2] - bbox[0]) / px)
    out = np.full((H, W), np.nan, np.float32)
    for name in sorted(tiles(), key=_rank):  # best first; worse projects only fill what's still empty
        cells = tiles()[name]
        side = next(iter(cells.values()))[1]
        for ty in range(int(bbox[1] // side * side), int(bbox[3]), side):
            for tx in range(int(bbox[0] // side * side), int(bbox[2]), side):
                if (tx, ty) not in cells: continue
                c0, c1 = max(round((tx - bbox[0]) / px), 0), min(round((tx + side - bbox[0]) / px), W)
                r0, r1 = max(round((bbox[3] - ty - side) / px), 0), min(round((bbox[3] - ty) / px), H)
                hole = np.isnan(out[r0:r1, c0:c1])
                if not hole.any(): continue
                z = tile(cells[(tx, ty)][0], tx, ty, side)
                tpx = side / z.shape[0]
                if tpx > px:    # 1 m -> 0.5 m: bilinear, pixel-area aligned
                    z = ndimage.zoom(z, round(tpx / px), order=1, mode="nearest", grid_mode=True)
                elif tpx < px:  # 0.5 m -> 1 m: block mean
                    k = round(px / tpx)
                    z = z.reshape(z.shape[0] // k, k, z.shape[1] // k, k).mean((1, 3))
                tc, tr = round((bbox[0] - tx) / px) + c0, round((ty + side - bbox[3]) / px) + r0
                out[r0:r1, c0:c1][hole] = z[tr:tr + r1 - r0, tc:tc + c1 - c0][hole]
    return out


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import lakes as lake_search  # scripts/lakes.py
    tiles("--refresh" in sys.argv)
    rows = lake_search.connect().execute("SELECT designation, drainage, lat, lng FROM lake_search WHERE lat IS NOT NULL").fetchall()
    by_proj, by_dr, total = Counter(), Counter(), Counter()
    for d, dr, lat, lng in rows:
        p = project_at(*fetch.to_utm.transform(lng, lat))
        by_proj[p] += 1; total[dr] += 1; by_dr[dr] += p is not None
    print(f"{sum(by_dr.values())} of {len(rows)} lakes have UGRC lidar")
    for p, n in by_proj.most_common(): print(f"  {n:4}  {p}")
    for dr in sorted(total): print(f"  {by_dr[dr]:3}/{total[dr]:<3} {dr}")
