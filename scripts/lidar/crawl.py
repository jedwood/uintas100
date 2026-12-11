# /// script
# dependencies = ["numpy", "pillow", "pyproj"]
# ///
"""Polite bulk download of every UGRC DEM tile over the Uintas (docs/lidar-plan.md, Phase 2).

    uv run scripts/lidar/crawl.py            # download what's missing, nearest-to-a-lake first
    uv run scripts/lidar/crawl.py --dry-run  # just size the job

One request at a time with a pause. The cache directory is the manifest: a tile that's on disk is
done, so a killed run resumes where it stopped. Where projects overlap, a tile is skipped if a better
project (0.5 m, then newest) covers its centre. Stops after 10 failures in a row.
"""
import sys, time, zipfile
from pathlib import Path
import fetch, ugrc

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lakes as lake_search  # scripts/lakes.py


def work_list():
    """[(url, project)] best project per cell, sorted by distance from the nearest lake pin."""
    def covers(name, x, y):
        cells = ugrc.tiles()[name]
        side = next(iter(cells.values()))[1]
        return (x // side * side, y // side * side) in cells

    keep = {}  # (centre x, centre y) -> (url, project); dropped when a better project covers the tile's centre
    for name, cells in ugrc.tiles().items():
        better = [n for n in ugrc.tiles() if ugrc._rank(n) < ugrc._rank(name)]
        for (x0, y0), (url, side) in cells.items():
            c = (x0 + side // 2, y0 + side // 2)
            if not any(covers(n, *c) for n in better): keep[c] = (url, name)
    pins = [fetch.to_utm.transform(lng, lat) for lat, lng in
            lake_search.connect().execute("SELECT lat, lng FROM lake_search WHERE lat IS NOT NULL")]
    near = lambda c: min((c[0] - x) ** 2 + (c[1] - y) ** 2 for x, y in pins)
    return [keep[c] for c in sorted(keep, key=near)]


def main():
    todo = work_list()
    have = lambda url: (fetch.CACHE / ugrc.cache_key(url)).exists()
    missing = [t for t in todo if not have(t[0])]
    print(f"{len(todo)} tiles wanted, {len(missing)} to download", flush=True)
    if "--dry-run" in sys.argv: return
    fetch.PAUSE = 1.0  # static bucket, one connection
    fails, t0 = 0, time.time()
    for i, (url, _) in enumerate(missing, 1):
        f = fetch.CACHE / ugrc.cache_key(url)
        try:
            fetch.get(url, {}, ugrc.cache_key(url), tries=3)
            if not zipfile.is_zipfile(f): f.unlink(); raise ValueError("not a zip")
            fails = 0
        except Exception as e:  # one bad tile must not end the night; ten in a row means the server said stop
            fails += 1
            print(f"FAIL {url}: {e!r}", flush=True)
            if fails >= 10: sys.exit("10 failures in a row - stopping")
            time.sleep(30)
        if i % 50 == 0:
            print(f"{i}/{len(missing)}  {(time.time() - t0) / i:.1f} s/tile", flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    main()
