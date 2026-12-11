# /// script
# dependencies = ["shapely"]
# ///
"""Which lakes have published USGS 3DEP lidar? Footprint index -> data/cache/lidar/covered.json.

    uv run scripts/lidar/coverage.py            # use the cached footprint
    uv run scripts/lidar/coverage.py --refresh  # re-download it (one request) - picks up newly published areas

The footprint index is the authoritative source; the TNM products API is flaky (docs/lidar-plan.md).
"""
import json, os, sys, urllib.parse, urllib.request
from pathlib import Path
from shapely.geometry import Point, shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lakes as lake_search  # scripts/lakes.py

LIDAR = Path(__file__).resolve().parents[2] / "data" / "cache" / "lidar"
INDEX_URL = "https://index.nationalmap.gov/arcgis/rest/services/3DEPElevationIndex/MapServer/8/query"  # 8 = Lidar Point Cloud


def footprint(bbox, refresh=False):
    """GeoJSON features of lidar work units intersecting bbox = (west, south, east, north) degrees."""
    f = LIDAR / "footprint_LPC.geojson"
    if refresh or not f.exists():
        q = dict(where="1=1", geometry=",".join(map(str, bbox)), geometryType="esriGeometryEnvelope", inSR=4326,
                 spatialRel="esriSpatialRelIntersects", outFields="project,workunit,ql", outSR=4326, f="geojson")
        g = json.loads(urllib.request.urlopen(INDEX_URL + "?" + urllib.parse.urlencode(q), timeout=120).read())
        # an ArcGIS error or a truncated page would silently shrink coverage - refuse to cache either
        assert g.get("features") and not g.get("exceededTransferLimit") \
            and not g.get("properties", {}).get("exceededTransferLimit"), f"bad footprint response: {str(g)[:300]}"
        LIDAR.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(g))
    return json.load(open(f))["features"]


def covered(lakes, features):
    """Lakes (dicts with lat/lng) that fall inside a footprint polygon, each tagged with its work unit."""
    polys = [(shape(ft["geometry"]), ft["properties"]["workunit"]) for ft in features]
    out = []
    for L in lakes:
        unit = next((u for p, u in polys if p.contains(Point(L["lng"], L["lat"]))), None)
        if unit: out.append({**L, "workunit": unit})
    return out


def main():
    conn = lake_search.connect()
    conn.row_factory = lambda cur, row: {c[0]: v for c, v in zip(cur.description, row)}
    lakes = conn.execute("SELECT designation, name, drainage, lat, lng, fishable, size_acres FROM lake_search "
                         "WHERE lat IS NOT NULL ORDER BY drainage, name, designation").fetchall()
    pad = 0.05
    bbox = (min(L["lng"] for L in lakes) - pad, min(L["lat"] for L in lakes) - pad,
            max(L["lng"] for L in lakes) + pad, max(L["lat"] for L in lakes) + pad)
    cov = covered(lakes, footprint(bbox, "--refresh" in sys.argv))
    out = LIDAR / "covered.json"
    old = {r["designation"] for r in json.load(open(out))} if out.exists() else set()
    new = {r["designation"] for r in cov}
    tmp = str(out) + ".part"
    with open(tmp, "w") as fh: json.dump(cov, fh)
    os.replace(tmp, out)
    print(f"{len(cov)} of {len(lakes)} lakes covered  (+{len(new - old)} / -{len(old - new)} vs previous)")
    for d in sorted(new - old): print("  newly covered:", d)
    for d in sorted(old - new): print("  no longer covered:", d)


if __name__ == "__main__":
    main()
