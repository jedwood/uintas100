# /// script
# dependencies = ["numpy", "scipy", "pillow", "pyproj", "rasterio"]
# ///
"""Shore-access metric: how much of a lake's shoreline is walkable, from the 1 m lidar DEM.

    uv run scripts/lidar/shore.py G-15 A-29     # JSON records for these lakes, from UGRC tiles
    uv run scripts/lidar/shore.py --usgs G-15   # same from the USGS 1 m ImageServer (north/west slopes only)
    uv run scripts/lidar/shore.py --all         # every lake -> data/lidar_shore.json, from cached tiles only

Lakes are hydro-flattened in the DEM, so the lake = the flat patch at/near the lake pin; each
shoreline pixel is scored by the 75th-pct slope of the 15 m of land behind it.
"""
import json, sys
import numpy as np
from scipy import ndimage
import fetch, ugrc
from render import slope_deg, water_mask

# shortcut: thresholds are guesses (docs/lidar-plan.md), tune once Jed has checked them against shores he knows
CLASSES = [("walkable", 0, 20), ("scrambly", 20, 35), ("steep", 35, 90)]


def lake_mask(z, px, r, c):
    """The flat component at/near pixel (r, c); pins aren't always inside the water. None if no water within 80 m."""
    water, lab = water_mask(z, px)
    lab = lab * water
    rad = int(80 / px)
    win = lab[max(r - rad, 0):r + rad, max(c - rad, 0):c + rad]
    ids, counts = np.unique(win[win > 0], return_counts=True)
    if not len(ids): return None
    return lab == (lab[r, c] if lab[r, c] > 0 else ids[np.argmax(counts)])


def shore_profile(z, px, lake, band=15):
    """Per shoreline pixel: 75th-pct slope of the land within `band` m. Returns (edge rows, cols, slope)."""
    s = slope_deg(z, px)
    edge = lake & ~ndimage.binary_erosion(lake)
    dist, (ir, ic) = ndimage.distance_transform_edt(~edge, return_indices=True)
    land = (~lake) & (dist * px > 2) & (dist * px <= band)
    owner = ir[land] * z.shape[1] + ic[land]
    er, ec = np.nonzero(edge)
    eid = er * z.shape[1] + ec
    order = np.argsort(owner); owner, vals = owner[order], s[land][order]
    starts = np.searchsorted(owner, eid); ends = np.searchsorted(owner, eid, side="right")
    p75 = np.array([np.percentile(vals[a:b], 75) if b > a else np.nan for a, b in zip(starts, ends)])
    return er, ec, p75


def shore_stats(p75):
    v = p75[~np.isnan(p75)]
    return {name: round(100 * float(np.mean((v >= lo) & (v < hi))), 1) for name, lo, hi in CLASSES} | \
           {"median_slope": round(float(np.median(v)), 1)}


def measure(lat, lng, acres_db, usgs=False):
    """Score the shore of the lake at a pin, on a 1 m grid. None if there's no lidar or no flat water there."""
    ex, ny = fetch.to_utm.transform(lng, lat)
    half = min(900, max(350, 250 + 2 * ((acres_db or 1) * 4047) ** .5))  # scales with the lake; >~1.8 km windows 504
    bbox = (round(ex - half), round(ny - half), round(ex + half), round(ny + half))
    if usgs:
        z, source = fetch.dem(bbox), "USGS 3DEP 1m"
    else:
        if not ugrc.project_at(ex, ny): return None
        # mosaic, not one project: a project's index cell can be all nodata at its edge (Betsey X-7, Cliff G-5)
        z = ugrc.mosaic(bbox, 1.0)  # 0.5 m is block-averaged, so slopes (and the thresholds) mean the same thing everywhere
        source = px = None
        for name in sorted(ugrc.tiles(), key=ugrc._rank):  # label = the best project with data at the pin
            cells = ugrc.tiles()[name]
            side = next(iter(cells.values()))[1]
            x0, y0 = int(ex // side * side), int(ny // side * side)
            if (x0, y0) not in cells: continue
            t = ugrc.tile(cells[(x0, y0)][0], x0, y0, side)
            tpx = side / t.shape[0]
            if source is None: source, px = name, tpx  # fallback if the pin is a void in every project
            if not np.isnan(t[int((y0 + side - ny) / tpx), int((ex - x0) / tpx)]):
                source, px = name, tpx
                break
    lake = lake_mask(z, 1.0, z.shape[0] // 2, z.shape[1] // 2)
    if lake is None: return {"source": source, "check": "no_water"}  # pin misplaced, or a pond too small/shallow to be flattened
    acres = float(lake.sum()) / 4047
    return {"source": source, "res_m": 1.0 if usgs else px, "acres_db": acres_db, "acres_lidar": round(acres, 1), "elev_ft": round(float(np.median(z[lake])) * 3.28084),
            **shore_stats(shore_profile(z, 1.0, lake)[2]),
            # reservoirs drawn down at flight time, or a pin that found the wrong pond
            "check": "ok" if not acres_db or 0.5 < acres / acres_db < 2 else "area_mismatch"}  # no DB acreage = nothing to contradict


if __name__ == "__main__":
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import lakes as lake_search  # scripts/lakes.py
    conn, usgs = lake_search.connect(), "--usgs" in sys.argv
    if "--all" in sys.argv:
        fetch.OFFLINE = True  # never race the crawler for a tile; lakes whose tiles aren't down yet are retried next run
        path = Path(__file__).resolve().parents[2] / "data" / "lidar_shore.json"
        out = json.load(open(path)) if path.exists() else {}
        waiting = 0
        for d, lat, lng, acres in conn.execute("SELECT designation, lat, lng, size_acres FROM lake_search "
                                               "WHERE lat IS NOT NULL ORDER BY designation").fetchall():
            if d in out and "--redo" not in sys.argv: continue
            try:
                r = measure(lat, lng, float(acres or 0))
            except LookupError:
                waiting += 1; continue
            if r: r.pop("acres_db", None); out[d] = r
            print(d, r, flush=True)
        path.write_text(json.dumps(dict(sorted(out.items())), indent=0) + "\n")
        print(f"{len(out)} lakes scored, {waiting} waiting for tiles")
        sys.exit()
    out = {}
    for d in sys.argv[1:]:
        if d.startswith("--"): continue
        lat, lng, acres = conn.execute("SELECT lat, lng, size_acres FROM lake_search WHERE designation = ?", (d,)).fetchone()
        out[d] = measure(lat, lng, float(acres or 0), usgs)
    print(json.dumps(out, indent=1))
