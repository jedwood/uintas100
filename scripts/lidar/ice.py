# /// script
# dependencies = ["numpy", "scipy", "pillow", "pyproj", "rasterio"]
# ///
"""When does each lake's ice go out? Sentinel-2 passes since 2017, read inside the lidar lake outlines.

    uv run scripts/lidar/ice.py --cells            # lake outlines -> 10 m satellite cells (data/cache/ice/cells.json)
    uv run scripts/lidar/ice.py --fetch 2017 2026  # every pass Apr 20 - Aug 10 -> data/cache/ice/obs-<year>.jsonl (resumable)
    uv run scripts/lidar/ice.py --snotel           # daily snow-water at the Uinta SNOTEL stations -> data/cache/ice/snotel.json
    uv run scripts/lidar/ice.py --summarize        # -> data/lake_iceoff.json

Open water is black in near-infrared, ice and snow are bright, and cloud (unlike ice) is bright in shortwave
infrared. Each pass stores per-lake medians rather than a verdict, so the thresholds can change without refetching.
"""
import datetime, json, os, sys, urllib.request
from multiprocessing.pool import ThreadPool
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parents[2]
ICE = REPO / "data/cache/ice"
STAC = "https://earth-search.aws.element84.com/v1/search"
AWDB = "https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1"
BOX = [-111.15, 40.45, -109.5, 41.05]
OPEN_NIR, ICE_NIR, CLOUD_SWIR = .06, .15, .20  # reflectance; shortcut: eyeballed on 2023, tune against lakes Jed has seen thaw


def lake_cells(row):
    """10 m cells (UTM NW corners) that are at least 90% inside the lidar outline of the lake at this pin."""
    import fetch, ugrc
    from shore import lake_mask
    d, lat, lng, acres = row
    ex, ny = fetch.to_utm.transform(lng, lat)
    cx, cy = round(ex / 10) * 10, round(ny / 10) * 10
    if not ugrc.project_at(ex, ny): return d, []
    half = 10 * round(min(900, max(350, 250 + 2 * ((acres or 1) * 4047) ** .5)) / 10)
    lake = lake_mask(ugrc.mosaic((cx - half, cy - half, cx + half, cy + half), 1.0), 1.0, half, half)
    if lake is None: return d, []
    r, c = np.nonzero(lake.reshape(half // 5, 10, half // 5, 10).mean((1, 3)) >= .9)
    return d, [[int(cx - half + 10 * j), int(cy + half - 10 * i)] for i, j in zip(r, c)]


def scenes(year):
    """[(id, date, {band: url})] for the season, least cloudy first within a day so overlaps prefer the clear tile."""
    out, body = [], {"collections": ["sentinel-2-l2a"], "bbox": BOX, "limit": 200,
                     "datetime": f"{year}-04-20T00:00:00Z/{year}-08-10T23:59:59Z", "query": {"eo:cloud_cover": {"lt": 85}}}
    while body:
        req = urllib.request.Request(STAC, json.dumps(body).encode(), {"Content-Type": "application/json"})
        page = json.load(urllib.request.urlopen(req, timeout=120))
        for f in page["features"]:
            a = f["assets"]
            if all(k in a for k in ("nir", "swir16", "scl")):
                out.append((f["id"], f["properties"]["datetime"][:10], {k: a[k]["href"] for k in ("nir", "swir16", "scl")},
                            f["properties"].get("eo:cloud_cover", 0), bool(f["properties"].get("earthsearch:boa_offset_applied"))))
        nxt = [l for l in page.get("links", []) if l["rel"] == "next"]
        body = nxt[0]["body"] if nxt else None
    return sorted(out, key=lambda s: (s[1], s[3]))


def read_cells(url, X, Y):
    """Raw values of one band at cell NW corners (X, Y); 0 where the tile has no data or doesn't reach."""
    import rasterio
    from rasterio.windows import Window
    with rasterio.open(url) as r:
        px = r.transform.a
        col, row = ((X - r.transform.c) / px).astype(int), ((r.transform.f - Y) / px).astype(int)
        ok = (col >= 0) & (row >= 0) & (col < r.width) & (row < r.height)
        out = np.zeros(len(X), np.uint16)
        bh, bw = r.block_shapes[0]
        for key in np.unique((row[ok] // bh) * 100000 + col[ok] // bw):  # one request per internal tile that holds a lake
            br, bc = divmod(int(key), 100000)
            win = Window(bc * bw, br * bh, min(bw, r.width - bc * bw), min(bh, r.height - br * bh))
            a = r.read(1, window=win)
            m = ok & (row // bh == br) & (col // bw == bc)
            out[m] = a[row[m] - br * bh, col[m] - bc * bw]
    return out


def observe(scene, X, Y, starts, names):
    """One pass -> [{lake, date, n, nir, swir, open, ice, cloud}] for lakes it sees."""
    sid, date, urls, _, offset_applied = scene
    nir, swir, scl = (read_cells(urls[k], X, Y) for k in ("nir", "swir16", "scl"))
    # baseline 04.00+ adds 1000 to every value; Earth Search has already removed it where it says so
    off = 0 if offset_applied or date < "2022-01-25" else 1000
    out = []
    for i, d in enumerate(names):
        s = slice(starts[i], starts[i + 1])
        n8, valid = nir[s], scl[s] > 0  # not nir > 0: the darkest open water is clipped to exactly 0
        if valid.sum() < max(3, .8 * len(n8)): continue
        a, b = (n8[valid].astype(float) - off) / 1e4, (swir[s][valid].astype(float) - off) / 1e4
        out.append({"lake": d, "date": date, "n": int(valid.sum()), "nir": round(float(np.median(a)), 3), "swir": round(float(np.median(b)), 3),
                    "open": round(float(np.mean(a < OPEN_NIR)), 2), "ice": round(float(np.mean((a > ICE_NIR) & (b < CLOUD_SWIR))), 2),
                    "cloud": round(float(np.mean((b >= CLOUD_SWIR) | np.isin(scl[s][valid], (3, 8, 9, 10)))), 2)})
    return sid, out


def state(o):
    """'open', 'ice' or None (cloud, shadow, or half-and-half) for one observation."""
    if o["cloud"] > .3: return None
    return "open" if o["open"] >= .8 else "ice" if o["ice"] >= .6 else None


def ice_off(obs):
    """Day of year the ice went out in one season, from date-sorted observations: (doy, +-days) or None.

    The midpoint between the last clear look at ice and the first clear look at open water after it.
    """
    seen = [(datetime.date.fromisoformat(o["date"]).timetuple().tm_yday, state(o)) for o in obs]
    seen = [(d, s) for d, s in seen if s]
    last_ice = max((d for d, s in seen if s == "ice"), default=None)
    if last_ice is None: return None  # never caught frozen: it opened before the season window, or cloud hid it
    first_open = min((d for d, s in seen if s == "open" and d > last_ice), default=None)
    if first_open is None or first_open - last_ice > 30: return None
    return round((last_ice + first_open) / 2), (first_open - last_ice) / 2


def melt_out(swe):
    """Day of year the snowpack is gone: first zero after the season's peak. swe = [(doy, inches)] Jan 1 on."""
    if not swe or max(v for _, v in swe) < 2: return None
    peak = max(range(len(swe)), key=lambda i: swe[i][1])
    return next((d for d, v in swe[peak:] if v <= 0), None)


def summarize():
    obs = {}
    for p in sorted(ICE.glob("obs-*.jsonl")):
        for line in open(p):
            o = json.loads(line); obs.setdefault(o["lake"], {}).setdefault(o["date"][:4], []).append(o)
    snotel = json.load(open(ICE / "snotel.json")) if (ICE / "snotel.json").exists() else {"stations": []}
    melt = {s["name"]: {y: m for y, v in s["swe"].items() if (m := melt_out(v))} for s in snotel["stations"]}
    sys.path.insert(0, str(REPO / "scripts"))
    import lakes as lake_search
    pos = {d: (lat, lng, el) for d, lat, lng, el in lake_search.connect().execute("SELECT designation, lat, lng, elevation_ft FROM lake_search")}
    fmt = lambda doy: (datetime.date(2023, 1, 1) + datetime.timedelta(doy - 1)).strftime("%b %-d")
    out = {}
    for d, years in sorted(obs.items()):
        got = {y: r for y, o in years.items() if (r := ice_off(sorted(o, key=lambda o: o["date"])))}
        if len(got) < 3: continue
        doys = sorted(v[0] for v in got.values())
        rec = {"typical": fmt(round(float(np.median(doys)))), "earliest": fmt(doys[0]), "latest": fmt(doys[-1]), "doy": round(float(np.median(doys))),
               "years": {y: [fmt(v[0]), round(v[1])] for y, v in sorted(got.items())}}
        # the snow station whose melt-out tracks this lake best: nearest in distance and height, judged by the spread of the lag
        lat, lng, el = pos[d]
        best = None
        for s in snotel["stations"]:
            lag = [got[y][0] - melt[s["name"]][y] for y in got if y in melt[s["name"]]]
            if len(lag) < 3: continue
            away = np.hypot((s["lat"] - lat) * 111, (s["lng"] - lng) * 84) + abs(s["elev_ft"] - (el or 10000)) / 100  # 100 ft of height ~ 1 km
            if best is None or away < best[0]: best = (away, s["name"], round(float(np.median(lag))), round(float(np.std(lag))))
        if best: rec["snotel"] = list(best[1:])  # [station, days after its melt-out, +-days]
        out[d] = rec
    (REPO / "data/lake_iceoff.json").write_text(json.dumps(out, separators=(",", ":")).replace("},\"", "},\n\"") + "\n")
    print(len(out), "lakes with an ice-off history")


if __name__ == "__main__":
    ICE.mkdir(parents=True, exist_ok=True)
    if "--cells" in sys.argv:
        from multiprocessing import Pool
        sys.path.insert(0, str(REPO / "scripts"))
        import lakes as lake_search
        rows = [tuple(r) for r in lake_search.connect().execute("SELECT designation, lat, lng, size_acres FROM lake_search WHERE lat IS NOT NULL ORDER BY designation")]
        with Pool(6) as pool:
            cells = {d: c for d, c in pool.imap_unordered(lake_cells, rows) if len(c) >= 4}  # under 4 clean cells is too small to call
        (ICE / "cells.json").write_text(json.dumps(dict(sorted(cells.items())), separators=(",", ":")))
        print(len(cells), "lakes,", sum(map(len, cells.values())), "cells")
    elif "--fetch" in sys.argv:
        os.environ.update(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY="4", GDAL_HTTP_RETRY_DELAY="2", AWS_NO_SIGN_REQUEST="YES")
        cells = json.load(open(ICE / "cells.json"))
        names = list(cells)
        starts = np.cumsum([0] + [len(cells[d]) for d in names])
        X, Y = np.array([c for d in names for c in cells[d]]).T
        i = sys.argv.index("--fetch")
        only = [a for a in sys.argv[i + 3:] if not a.startswith("--")]  # optional scene-id substrings, for testing
        for year in range(int(sys.argv[i + 1]), int(sys.argv[i + 2]) + 1):
            done_path, obs_path = ICE / f"done-{year}.txt", ICE / f"obs-{year}.jsonl"
            done = set(done_path.read_text().split()) if done_path.exists() else set()
            todo = [s for s in scenes(year) if s[0] not in done and (not only or any(o in s[0] for o in only))]
            print(year, len(todo), "passes to read", flush=True)
            def safe(s):
                try: return observe(s, X, Y, starts, names)
                except Exception as e: return s[0], e
            with ThreadPool(8) as pool, open(obs_path, "a") as fo, open(done_path, "a") as fd:
                for n, (sid, got) in enumerate(pool.imap_unordered(safe, todo), 1):
                    if isinstance(got, Exception): print("  failed", sid, str(got)[:120], flush=True); continue
                    for o in got: fo.write(json.dumps(o) + "\n")
                    fd.write(sid + "\n"); fo.flush(); fd.flush()
                    if n % 20 == 0: print(f"  {n}/{len(todo)}", flush=True)
    elif "--snotel" in sys.argv:
        get = lambda q: json.load(urllib.request.urlopen(f"{AWDB}/{q}", timeout=180))
        st = [s for s in get("stations?stationTriplets=*:UT:SNTL&activeOnly=true")
              if BOX[1] < s["latitude"] < BOX[3] and BOX[0] < s["longitude"] < BOX[2]]
        out = []
        for s in st:
            data = get(f"data?stationTriplets={s['stationTriplet']}&elements=WTEQ&duration=DAILY&beginDate=2017-01-01&endDate={datetime.date.today()}")
            swe = {}
            for v in data[0]["data"][0]["values"]:
                if v.get("value") is None: continue
                dt = datetime.date.fromisoformat(v["date"][:10])
                if dt.month <= 8: swe.setdefault(str(dt.year), []).append([dt.timetuple().tm_yday, v["value"]])
            out.append({"name": s["name"], "elev_ft": s["elevation"], "lat": s["latitude"], "lng": s["longitude"], "swe": swe})
            print(s["name"], {y: melt_out(v) for y, v in swe.items()}, flush=True)
        (ICE / "snotel.json").write_text(json.dumps({"stations": out}))
    elif "--summarize" in sys.argv:
        summarize()
