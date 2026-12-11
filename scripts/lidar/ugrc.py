# /// script
# dependencies = ["numpy", "scipy", "pillow", "pyproj", "rasterio"]
# ///
"""Utah UGRC lidar DEM tiles: static 1 km zips, mostly 0.5 m, covering BOTH slopes of the Uintas.

    uv run scripts/lidar/ugrc.py            # coverage report from the cached tile index
    uv run scripts/lidar/ugrc.py --refresh  # re-download the index (4-5 requests)
    uv run scripts/lidar/ugrc.py --scan     # after a crawl: re-read where each downloaded raster really sits

USGS withholds the south slope (docs/lidar-plan.md); UGRC serves all of it. Tiles are UTM 12N,
km-aligned, float32 metres. Index -> data/cache/lidar/ugrc_tiles.json, zips -> data/cache/lidar/ugrc/.
"""
import functools, io, json, os, sys, urllib.parse, urllib.request, zipfile
from collections import Counter
from pathlib import Path
import numpy as np
import fetch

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


def cache_key(url):
    """Cache path for a tile zip, relative to fetch.CACHE. Tile names repeat across projects, so keep the project."""
    return "../ugrc/" + url.split("/lidar/", 1)[1].replace("/", "__")


# The index footprints are NOT where the rasters are: at a project's edge the footprint is clipped
# to the survey boundary while the file is a whole grid cell (or the reverse), tile sizes vary
# inside a project, and one project (USFS R4 2023) is in Conus Albers. So every downloaded raster
# is placed by its own georeferencing, recorded once in RASTERS by scan().
RASTERS = fetch.LIDAR / "ugrc_rasters.json"
_rasters = None


def _open(url):
    import rasterio
    raw = fetch.get(url, {}, cache_key(url))
    zf = zipfile.ZipFile(io.BytesIO(raw))
    name = next(n for n in zf.namelist() if n.lower().endswith((".tif", ".img")))
    return rasterio.MemoryFile(zf.read(name))


def _is_utm12(crs):
    return crs is None or crs.to_epsg() in (6341, 26912) or "central_meridian\",-111" in crs.to_wkt().replace(" ", "")


def _utm_grid(r):
    """(x0, y1, px, cols, rows) of raster r on the UTM 12N grid; an Albers raster gets the grid it will be warped onto."""
    px = r.res[0]
    if _is_utm12(r.crs): return r.bounds.left, r.bounds.top, px, r.width, r.height
    from rasterio.warp import transform_bounds
    w, s, e, n = transform_bounds(r.crs, "EPSG:26912", *r.bounds)
    x0, y1 = np.floor(w / px) * px, np.ceil(n / px) * px
    return float(x0), float(y1), px, int(np.ceil((e - x0) / px)), int(np.ceil((y1 - s) / px))


def scan():
    """Read every downloaded zip's georeferencing -> RASTERS rows [project, url, xmin, ymin, xmax, ymax, px]."""
    rows = []
    for name, cells in tiles().items():
        for url, _ in cells.values():
            if not (fetch.CACHE / cache_key(url)).exists(): continue
            with _open(url) as mf, mf.open() as r:
                x0, y1, px, w, h = _utm_grid(r)
            if w * h < 100: continue  # a 1x6 px sliver exists
            rows.append([name, url, x0, y1 - h * px, x0 + w * px, y1, px])
    tmp = str(RASTERS) + ".part"
    with open(tmp, "w") as fh: json.dump(rows, fh)
    os.replace(tmp, RASTERS)
    global _rasters
    _rasters = None
    return len(rows)


def rasters():
    """{project: (float array of [xmin, ymin, xmax, ymax] rows, [url, ...], px)} for the downloaded rasters."""
    global _rasters
    if _rasters is None:
        if not RASTERS.exists(): scan()
        by = {}
        for name, url, *box, px in json.load(open(RASTERS)):
            b, u, _ = by.setdefault(name, ([], [], px)); b.append(box); u.append(url)
        _rasters = {n: (np.array(b, float), u, px) for n, (b, u, px) in by.items()}
    return _rasters


def _hits(name, bbox):
    """[(url, [xmin, ymin, xmax, ymax])] of project `name`'s rasters that overlap bbox."""
    b, urls, _ = rasters()[name]
    return [(urls[i], b[i]) for i in np.nonzero((b[:, 0] < bbox[2]) & (b[:, 2] > bbox[0]) & (b[:, 1] < bbox[3]) & (b[:, 3] > bbox[1]))[0]]


@functools.lru_cache(maxsize=12)  # ~16 MB each; neighbouring windows share tiles. Callers must not write into the result
def tile(url):
    """One raster as (float32 array with row 0 = north and nodata -> nan, west edge, north edge, px) in UTM 12N."""
    import rasterio
    with _open(url) as mf, mf.open() as r:
        x0, y1, px, w, h = _utm_grid(r)
        if _is_utm12(r.crs):
            z = r.read(1).astype(np.float32)
        else:
            from rasterio.warp import reproject, Resampling
            from rasterio.transform import from_origin
            z = np.full((h, w), np.nan, np.float32)
            reproject(rasterio.band(r, 1), z, dst_transform=from_origin(x0, y1, px, px), dst_crs="EPSG:26912",
                      dst_nodata=np.nan, resampling=Resampling.bilinear)
    z[z < -1000] = np.nan  # GDAL_NODATA -999999 (.img: -3.4e38)
    return z, x0, y1, px


def project_at(x, y):
    """Name of the best DEM project with data (not just a nodata corner of a tile) at UTM point (x, y), or None."""
    for name in sorted(rasters(), key=_rank):
        for url, _ in _hits(name, (x - .01, y - .01, x + .01, y + .01)):
            z, x0, y1, px = tile(url)
            if not np.isnan(z[min(int((y1 - y) / px), z.shape[0] - 1), min(int((x - x0) / px), z.shape[1] - 1)]): return name
    return None


def _paste(out, bbox, px, name, only_holes):
    """Fill out (bbox at px m) from project `name`, resampling 0.5 <-> 1 m; only_holes leaves existing data alone."""
    from scipy import ndimage
    H, W = out.shape
    for url, b in _hits(name, bbox):
        # overlap in output pixels, snapped inward to the output grid
        c0, c1 = max(int(np.ceil((b[0] - bbox[0]) / px - 1e-9)), 0), min(int(np.floor((b[2] - bbox[0]) / px + 1e-9)), W)
        r0, r1 = max(int(np.ceil((bbox[3] - b[3]) / px - 1e-9)), 0), min(int(np.floor((bbox[3] - b[1]) / px + 1e-9)), H)
        if c1 <= c0 or r1 <= r0: continue
        hole = np.isnan(out[r0:r1, c0:c1]) if only_holes else np.ones((r1 - r0, c1 - c0), bool)
        if not hole.any(): continue
        z, x0, y1, tpx = tile(url)
        sc, sr = round((bbox[0] + c0 * px - x0) / tpx), round((y1 - bbox[3] + r0 * px) / tpx)  # tile index of the overlap's NW pixel
        if tpx > px:    # 1 m -> 0.5 m: bilinear, pixel-area aligned
            oc, orow = round((bbox[0] + c0 * px - x0) / px), round((y1 - bbox[3] + r0 * px) / px)
            zz = ndimage.zoom(z, round(tpx / px), order=1, mode="nearest", grid_mode=True)[orow:orow + r1 - r0, oc:oc + c1 - c0]
        elif tpx < px:  # 0.5 -> 1 m: block mean
            k = round(px / tpx)
            zz = z[sr:sr + (r1 - r0) * k, sc:sc + (c1 - c0) * k].reshape(r1 - r0, k, c1 - c0, k).mean((1, 3))
        else:
            zz = z[sr:sr + r1 - r0, sc:sc + c1 - c0]
        out[r0:r1, c0:c1][hole] = zz[hole]


def dem(bbox, project=None):
    """Mosaic of bbox = (xmin, ymin, xmax, ymax) UTM 12N m from one project at its own resolution. Returns (z, px)."""
    project = project or project_at((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2)
    assert project, f"no UGRC lidar at {bbox}"
    px = rasters()[project][2]
    out = np.full((round((bbox[3] - bbox[1]) / px), round((bbox[2] - bbox[0]) / px)), np.nan, np.float32)
    _paste(out, bbox, px, project, False)
    return out, px


def mosaic(bbox, px=0.5):
    """bbox (whole UTM metres) at `px` m from the best project per pixel; other resolutions are resampled.

    nan where nobody has data. Unlike dem(), this crosses project boundaries - it's what the tile renderer uses.
    """
    out = np.full((round((bbox[3] - bbox[1]) / px), round((bbox[2] - bbox[0]) / px)), np.nan, np.float32)
    for name in sorted(rasters(), key=_rank):  # best first; worse projects only fill what's still empty
        _paste(out, bbox, px, name, True)
    return out


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import lakes as lake_search  # scripts/lakes.py
    tiles("--refresh" in sys.argv)
    if "--scan" in sys.argv: print(scan(), "rasters placed")
    rows = lake_search.connect().execute("SELECT designation, drainage, lat, lng FROM lake_search WHERE lat IS NOT NULL").fetchall()
    by_proj, by_dr, total = Counter(), Counter(), Counter()
    for d, dr, lat, lng in rows:
        p = project_at(*fetch.to_utm.transform(lng, lat))
        by_proj[p] += 1; total[dr] += 1; by_dr[dr] += p is not None
    print(f"{sum(by_dr.values())} of {len(rows)} lakes have UGRC lidar")
    for p, n in by_proj.most_common(): print(f"  {n:4}  {p}")
    for dr in sorted(total): print(f"  {by_dr[dr]:3}/{total[dr]:<3} {dr}")
