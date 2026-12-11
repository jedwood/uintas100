# /// script
# dependencies = ["numpy", "pillow", "pyproj"]
# ///
"""Utah UGRC lidar DEM tiles: static 1 km zips, mostly 0.5 m, covering BOTH slopes of the Uintas.

    uv run scripts/lidar/ugrc.py            # coverage report from the cached tile index
    uv run scripts/lidar/ugrc.py --refresh  # re-download the index (4-5 requests)

USGS withholds the south slope (docs/lidar-plan.md); UGRC serves all of it. Tiles are UTM 12N,
km-aligned, float32 metres. Index -> data/cache/lidar/ugrc_tiles.json, zips -> data/cache/lidar/ugrc/.
"""
import io, json, os, sys, urllib.parse, urllib.request, zipfile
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


def tile(url):
    """One tile as float32 metres (row 0 = north), nodata -> nan. Zip cached forever."""
    raw = fetch.get(url, {}, cache_key(url))
    zf = zipfile.ZipFile(io.BytesIO(raw))
    name = next(n for n in zf.namelist() if n.lower().endswith((".tif", ".img")))
    # shortcut: PIL reads the GeoTIFFs but not the two 2018 Uintah/Heber projects' ERDAS .img; add GDAL if a lake needs them
    z = np.array(Image.open(io.BytesIO(zf.read(name))), dtype=np.float32)
    z[z < -1000] = np.nan  # GDAL_NODATA -999999
    return z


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
            z = tile(t[(tx, ty)][0])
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
