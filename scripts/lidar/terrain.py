# /// script
# dependencies = ["numpy", "scipy", "pillow", "pyproj", "rasterio"]
# ///
"""What the lidar says about getting to a lake and being there: inlets, outlet, flat ground, off-trail route.

    uv run scripts/lidar/terrain.py G-15 A-29   # JSON for these lakes
    uv run scripts/lidar/terrain.py --all       # every lake -> data/lidar_terrain.json (--redo to recompute)
    uv run scripts/lidar/terrain.py --ponds     # every flat-water patch with no lake pin -> data/lidar_ponds.json

All of it is inference from bare ground: lidar can't see a bog, timber, or whether a stream is running.
"""
import heapq, json, sys
from multiprocessing import Pool
from pathlib import Path
import numpy as np
from scipy import ndimage, sparse
from scipy.sparse.csgraph import dijkstra
import fetch, ugrc
from render import slope_deg, water_mask
from shore import lake_mask

REPO = Path(__file__).resolve().parents[2]
G = 4                  # coarse grid, m
INLET_M2 = 20000       # a shore cell is an inlet if at least this much ground drains through it
CAMP_FT = 200          # wilderness rule: camp this far from water
WAYS = {"path", "footway", "bridleway", "track", "service", "unclassified", "residential", "tertiary", "secondary", "primary", "motorway"}
to_ll = fetch.Transformer.from_crs(26912, 4326, always_xy=True)


def ll(x, y):
    lng, lat = to_ll.transform(x, y)
    return [round(lat, 5), round(lng, 5)]


def coarse(bbox, k):
    """bbox on a k-metre grid: (mean elevation, mean 1 m slope). The slope keeps the roughness the averaging hides."""
    zs, ss = [], []
    for top in range(bbox[3], bbox[1], -1000):  # 1 km strips keep memory flat on the 10 km windows
        bot = max(top - 1000, bbox[1])
        z = ugrc.mosaic((bbox[0], bot - 1, bbox[2], top + 1), 1.0)
        s = slope_deg(z, 1.0)[1:-1]; z = z[1:-1]
        blk = lambda a: a.reshape(a.shape[0] // k, k, a.shape[1] // k, k).mean((1, 3))  # a nan anywhere blanks the cell
        zs.append(blk(z)); ss.append(blk(s))
    return np.vstack(zs), np.vstack(ss)


def drainage(z, lake, px):
    """Priority-flood from the window edge inward (Barnes 2014), so every cell gets a downstream neighbour.

    Returns (outlet (r, c) or None, [(r, c, m2 draining through), ...] biggest first). The outlet is where the
    flood first reaches the lake; inlets are shore cells whose upstream tree is big. Catchments stop at the
    window edge, so the areas are lower bounds.
    """
    H, W = z.shape
    zl = np.where(np.isnan(z), np.inf, z).ravel().tolist()
    lk = lake.ravel().tolist()
    seen = bytearray(H * W)
    parent = [-1] * (H * W)
    heap, order, outlet = [], [], None
    for i in set(range(W)) | set(range((H - 1) * W, H * W)) | set(range(0, H * W, W)) | set(range(W - 1, H * W, W)):
        seen[i] = 1; heap.append((zl[i], i))
    heapq.heapify(heap)
    while heap:
        lvl, i = heapq.heappop(heap)
        order.append(i)
        if outlet is None and lk[i]:
            outlet = i
            for j in range(H * W):  # the lake floods as one node, or a low shore cell becomes the "inlet" for half the lake
                if lk[j] and not seen[j]:
                    seen[j] = 1; parent[j] = i; heapq.heappush(heap, (lvl, j))
        r, c = divmod(i, W)
        for dr in (-1, 0, 1):
            rr = r + dr
            if rr < 0 or rr >= H: continue
            for dc in (-1, 0, 1):
                cc = c + dc
                if cc < 0 or cc >= W: continue
                j = rr * W + cc
                if seen[j]: continue
                seen[j] = 1; parent[j] = i
                heapq.heappush(heap, (zl[j] if zl[j] > lvl else lvl, j))
    acc = [1] * (H * W)
    for i in reversed(order):
        if parent[i] >= 0: acc[parent[i]] += acc[i]
    need = INLET_M2 / (px * px)
    cand = sorted(((acc[i], i) for i in order if not lk[i] and parent[i] >= 0 and lk[parent[i]] and acc[i] >= need), reverse=True)
    inlets = []
    for a, i in cand:  # one inlet per 40 m of shore
        r, c = divmod(i, W)
        if all(np.hypot(r - r2, c - c2) * px > 40 for r2, c2, _ in inlets): inlets.append((r, c, a * px * px))
    return (divmod(outlet, W) if outlet is not None else None), inlets[:5]


def flats(z, lake, water, n=3):
    """Up to n flat spots (1 m grid) at least CAMP_FT from any water and within 400 m of the lake: [(r, c, mean slope)]."""
    s = np.nan_to_num(slope_deg(z, 1.0), nan=90)
    mean = ndimage.uniform_filter(s, 9)                                   # tent-and-a-bit
    gentle = ndimage.uniform_filter((s < 8).astype(np.float32), 9) > .95  # no boulders or steps in it
    d_lake = ndimage.distance_transform_edt(~lake)
    ok = gentle & (mean < 5) & (ndimage.distance_transform_edt(~water) > CAMP_FT * .3048) & (d_lake < 400)
    score = np.where(ok, -mean - d_lake / 100, -np.inf)  # a degree flatter is worth a 100 m walk
    out = []
    rr, cc = np.ogrid[:z.shape[0], :z.shape[1]]
    for _ in range(n):
        r, c = np.unravel_index(np.argmax(score), score.shape)
        if not np.isfinite(score[r, c]): break
        out.append((int(r), int(c), float(mean[r, c])))
        score[(rr - r) ** 2 + (cc - c) ** 2 < 80 ** 2] = -np.inf
    return out


def route(z, rough, px, src, dst, blocked):
    """Least-time walk from any `src` cell to any `dst` cell. Returns (seconds, [(r, c), ...] src -> dst) or None.

    Tobler's hiking function at 60% (off-trail), slowed by the 1 m roughness; water and >45 deg ground are out.
    """
    H, W = z.shape
    ok = ~np.isnan(z) & ~blocked & (rough < 45)
    idx = np.arange(H * W).reshape(H, W)
    rows, cols, cost = [], [], []
    for dr, dc in ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)):
        a = (slice(max(-dr, 0), H - max(dr, 0)), slice(max(-dc, 0), W - max(dc, 0)))
        b = (slice(max(dr, 0), H - max(-dr, 0)), slice(max(dc, 0), W - max(-dc, 0)))
        good = ok[a] & ok[b]
        d = px * np.hypot(dr, dc)
        kmh = 6 * np.exp(-3.5 * np.abs((z[b] - z[a])[good] / d + .05)) * .6
        rows.append(idx[a][good]); cols.append(idx[b][good])
        cost.append(d / (kmh / 3.6) * (1 + (rough[b][good] / 30) ** 2))
    g = sparse.csr_matrix((np.concatenate(cost), (np.concatenate(rows), np.concatenate(cols))), shape=(H * W, H * W))
    starts = idx[src & ok]
    if not len(starts): return None
    dist, pred, _ = dijkstra(g, directed=True, indices=starts, min_only=True, return_predecessors=True)
    ends = idx[dst & ok]
    if not len(ends): return None
    i = ends[np.argmin(dist[ends])]
    if not np.isfinite(dist[i]): return None
    secs, path = float(dist[i]), []
    while i >= 0:
        path.append(divmod(int(i), W)); i = pred[i]
    return secs, path[::-1]


_ways = None
def ways():
    """Every OSM trail and road vertex, densified to G m: (x array, y array, way index array, names)."""
    global _ways
    if _ways is None:
        xs, ys, ws, names = [], [], [], []
        for e in json.load(open(REPO / "data/cache/osm_routes.json"))["elements"]:
            t, geom = e.get("tags", {}), e.get("geometry")
            if t.get("highway") not in WAYS or not geom or len(geom) < 2: continue
            x, y = fetch.to_utm.transform([p["lon"] for p in geom], [p["lat"] for p in geom])
            x, y = np.array(x), np.array(y)
            seg = np.hypot(np.diff(x), np.diff(y))
            at = np.arange(0, seg.sum(), G)
            cum = np.concatenate([[0], np.cumsum(seg)])
            xs.append(np.interp(at, cum, x)); ys.append(np.interp(at, cum, y))
            ws.append(np.full(len(at), len(names))); names.append(t.get("name") or t.get("ref") or f"unnamed {t['highway']}")
        _ways = np.concatenate(xs), np.concatenate(ys), np.concatenate(ws), names
    return _ways


def compass(dx, dy):
    return "N NE E SE S SW W NW".split()[round(np.degrees(np.arctan2(dx, dy)) / 45) % 8]


def measure(lat, lng, acres_db):
    """Everything for the lake at a pin, or None if there's no lidar or no flat water there."""
    ex, ny = fetch.to_utm.transform(lng, lat)
    cx, cy = round(ex / 8) * 8, round(ny / 8) * 8
    if not ugrc.project_at(ex, ny): return None
    near = 8 * round(min(900, max(350, 250 + 2 * ((acres_db or 1) * 4047) ** .5)) / 8)  # shore.py's window
    z1 = ugrc.mosaic((cx - near, cy - near, cx + near, cy + near), 1.0)
    lake1 = lake_mask(z1, 1.0, near, near)
    if lake1 is None: return None
    water1 = water_mask(z1, 1.0)[0]
    lr, lc = np.nonzero(lake1)
    mx, my = cx - near + lc.mean(), cy + near - lr.mean()  # lake centre, for compass bearings
    out = {"flats": [ll(cx - near + c + .5, cy + near - r - .5) + [round(float(np.hypot(r - lr, c - lc).min()) * 3.28084), round(s, 1)]
                     for r, c, s in flats(z1, lake1, water1)]}

    def grid(half, k):
        """Coarse window of this half-width, with the lake and all water marked on it."""
        z, rough = coarse((cx - half, cy - half, cx + half, cy + half), k)
        o = (half - near) // k
        blk = lambda m: m.reshape(m.shape[0] // k, k, m.shape[1] // k, k).mean((1, 3)) > .5
        lake = np.zeros(z.shape, bool); lake[o:o + 2 * near // k, o:o + 2 * near // k] = blk(lake1)
        xy = lambda r, c: (cx - half + (c + .5) * k, cy + half - (r + .5) * k)
        return z, rough, lake, xy

    half = near + 1000
    z, rough, lake, xy = grid(half, G)
    outlet, inlets = drainage(z, lake, G)
    if outlet:
        x, y = xy(*outlet); out["outlet"] = ll(x, y) + [compass(x - mx, y - my)]
    out["inlets"] = [ll(*xy(r, c)) + [compass(xy(r, c)[0] - mx, xy(r, c)[1] - my), round(m2 / 4047)] for r, c, m2 in inlets]

    wx, wy, wi, names = ways()
    d = np.hypot(wx - cx, wy - cy)
    if d.min() < 7000:
        need = 8 * int((d.min() + 500) / 8 + 1)  # room to pick a gentler way in than the nearest one
        k = G
        if need > half:
            half, k = need, G if need <= 2200 else 2 * G  # shortcut: 8 m cells past 2.2 km keep the graph near a million nodes
            z, rough, lake, xy = grid(half, k)
        n = z.shape[0]
        inside = (np.abs(wx - cx) < half) & (np.abs(wy - cy) < half)
        sr, sc = ((cy + half - wy[inside]) / k).astype(int), ((wx[inside] - (cx - half)) / k).astype(int)
        src = np.zeros(z.shape, bool); src[sr, sc] = True
        way_at = np.full(z.shape, -1); way_at[sr, sc] = wi[inside]
        water = ndimage.binary_opening(rough < .15, np.ones((3, 3)))  # hydro-flattened, so its 1 m slope is ~0
        shore = ndimage.binary_dilation(lake, iterations=2) & ~lake
        found = route(z, rough, k, src, shore, water | lake)
        if found:
            secs, path = found
            pr, pc = np.array(path).T
            dz = np.diff(z[pr, pc])
            out["route"] = {"from": names[way_at[pr[0], pc[0]]], "min": round(secs / 60),
                            "m": round(float(np.hypot(np.diff(pr), np.diff(pc)).sum()) * k),
                            "gain_ft": round(float(dz[dz > 0].sum()) * 3.28084), "loss_ft": round(float(-dz[dz < 0].sum()) * 3.28084),
                            "max_slope": round(float(rough[pr, pc].max())),
                            "line": [ll(*xy(r, c)) for r, c in path[::max(1, 40 // k)] + path[-1:]]}
    return out


def _offline():
    fetch.OFFLINE = True  # batch runs never download; a missing tile raises LookupError


def _one(row):
    d, lat, lng, acres = row
    try:
        return d, measure(lat, lng, float(acres or 0))
    except LookupError:
        return d, "waiting"


def ponds_in(args):
    """Flat-water patches wholly inside one 5 km window whose centre is in its 4 km core: [[lat, lng, acres, elev_ft]]."""
    x0, y0, pins = args
    core, pad = 4000, 500
    bbox = (x0 - pad, y0 - pad, x0 + core + pad, y0 + core + pad)
    z = ugrc.mosaic(bbox, 1.0)
    if np.isnan(z).all(): return []
    water, lab = water_mask(z, 1.0)
    lab = lab * water
    lettered = set()
    for px_, py_ in pins:  # a pin within 80 m of a patch claims it, as shore.py does
        r, c = int(bbox[3] - py_), int(px_ - bbox[0])
        lettered.update(np.unique(lab[max(r - 80, 0):r + 80, max(c - 80, 0):c + 80]).tolist())
    out = []
    for i, sl in enumerate(ndimage.find_objects(lab), 1):
        if sl is None or i in lettered: continue
        if sl[0].start == 0 or sl[1].start == 0 or sl[0].stop == z.shape[0] or sl[1].stop == z.shape[1]: continue  # whole in a neighbour
        m = lab[sl] == i
        r, c = ndimage.center_of_mass(m)
        x, y = bbox[0] + sl[1].start + c, bbox[3] - sl[0].start - r
        elev = float(np.nanmedian(z[sl][m])) * 3.28084
        fill = m.sum() / m.size  # a river reach is a thin diagonal of its bounding box
        if not (x0 <= x < x0 + core and y0 <= y < y0 + core) or elev < 8500 or fill < .2: continue
        out.append(ll(x, y) + [round(float(m.sum()) / 4047, 2), round(elev)])
    return out


if __name__ == "__main__":
    sys.path.insert(0, str(REPO / "scripts"))
    import lakes as lake_search  # scripts/lakes.py
    rows = [tuple(r) for r in lake_search.connect().execute("SELECT designation, lat, lng, size_acres FROM lake_search "
                                                            "WHERE lat IS NOT NULL ORDER BY designation")]
    if "--ponds" in sys.argv:
        pins = [fetch.to_utm.transform(lng, lat) for _, lat, lng, _ in rows]
        boxes = np.vstack([b for b, _, _ in ugrc.rasters().values()])
        cells = {(int(x // 4000), int(y // 4000)) for b in boxes for x in np.arange(b[0], b[2] + 4000, 4000) for y in np.arange(b[1], b[3] + 4000, 4000)}
        jobs = [(i * 4000, j * 4000, [p for p in pins if abs(p[0] - i * 4000 - 2000) < 2700 and abs(p[1] - j * 4000 - 2000) < 2700]) for i, j in sorted(cells)]
        found = []
        with Pool(6, initializer=_offline) as pool:
            for n, got in enumerate(pool.imap_unordered(ponds_in, jobs), 1):
                found += got
                print(f"{n}/{len(jobs)} windows, {len(found)} ponds", flush=True)
        (REPO / "data/lidar_ponds.json").write_text(json.dumps(sorted(found), separators=(",", ":")).replace("],[", "],\n[") + "\n")
        sys.exit()
    path = REPO / "data/lidar_terrain.json"
    if "--all" in sys.argv:
        out = json.load(open(path)) if path.exists() else {}
        todo = [r for r in rows if r[0] not in out or "--redo" in sys.argv]
        with Pool(5, initializer=_offline) as pool:
            for d, r in pool.imap_unordered(_one, todo):
                if isinstance(r, dict): out[d] = r
                print(d, json.dumps(r)[:200], flush=True)
                path.write_text(json.dumps(dict(sorted(out.items())), separators=(",", ":")).replace("},\"", "},\n\"") + "\n")
        print(f"{len(out)} lakes done")
        sys.exit()
    want = [a for a in sys.argv[1:] if not a.startswith("--")]
    print(json.dumps({d: m for d, m in map(_one, [r for r in rows if r[0] in want])}, indent=1))
