"""Offline checks for scripts/lidar/ - synthetic terrain only, no network. Run via tests/lidar/run.sh."""
import sys
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "lidar"))
import coverage, fetch, render, shore, ugrc


def test_hillshade_direction():
    render.check_hillshade()


def cone_lake(slope, n=401, radius=60):
    """A flat disk of water (radius m) in the bottom of a cone whose walls rise at `slope` degrees."""
    y, x = np.mgrid[0:n, 0:n]
    r = np.hypot(x - n // 2, y - n // 2)
    return (3000 + np.maximum(r - radius, 0) * np.tan(np.radians(slope))).astype(np.float32)


def test_shore_synthetic_lake():
    for slope, cls in ((10, "walkable"), (28, "scrambly"), (45, "steep")):
        z = cone_lake(slope)
        lake = shore.lake_mask(z, 1.0, 200, 200)
        assert abs(lake.sum() - np.pi * 60 ** 2) / (np.pi * 60 ** 2) < 0.05, lake.sum()
        st = shore.shore_stats(shore.shore_profile(z, 1.0, lake)[2])
        assert st[cls] == 100.0 and abs(st["median_slope"] - slope) < 1.5, (slope, st)
    # a pin 30 m outside the water still finds the lake; a pin with no water nearby finds nothing
    z = cone_lake(10)
    assert (shore.lake_mask(z, 1.0, 200, 290) == shore.lake_mask(z, 1.0, 200, 200)).all()
    assert shore.lake_mask(cone_lake(10), 1.0, 20, 20) is None


def test_mosaic_stitching():
    """Chunks land in the right place and orientation: a tilted plane must come back exactly."""
    plane = lambda x, y: 3000 + 0.1 * x - 0.07 * y

    def fake(bbox, px):
        xs = np.arange(bbox[0] + px / 2, bbox[2], px); ys = np.arange(bbox[3] - px / 2, bbox[1], -px)
        return plane(xs[None, :], ys[:, None]).astype(np.float32)

    bbox = (500000, 4500000, 503200, 4502100)  # 3200 x 2100: ragged last chunk both ways
    z = fetch.dem_mosaic(bbox, chunk=1500, fetch=fake)
    assert z.shape == (2100, 3200) and np.allclose(z, fake(bbox, 1.0), atol=0.01)
    try:
        fetch.dem_mosaic(bbox, chunk=1500, fetch=lambda b, px: np.full((round(b[3] - b[1]), round(b[2] - b[0])), np.nan))
        raise SystemExit("a hole in the mosaic went unnoticed")
    except AssertionError:
        pass


def test_ugrc_mosaic():
    """A 0.5 m window across four 1 km tiles comes back as the plane it was cut from; a missing tile is nan."""
    plane = lambda x, y: 3000 + 0.1 * x - 0.07 * y

    def fake_tile(url, *cell):  # url = "x0,y0"
        x0, y0 = map(int, url.split(","))
        xs = np.arange(x0 + .25, x0 + 1000, .5); ys = np.arange(y0 + 1000 - .25, y0, -.5)
        return plane(xs[None, :], ys[:, None]).astype(np.float32)

    corners = [(500000, 4500000), (501000, 4500000), (500000, 4501000), (501000, 4501000)]
    old = ugrc._tiles, ugrc.tile
    try:
        ugrc.tile = fake_tile
        ugrc._tiles = {"LiDAR2022_50cm_T_DEM_Tiles": {c: (f"{c[0]},{c[1]}", 1000) for c in corners},
                       "LiDAR2020_100cm_T_DEM_Tiles": {corners[0]: ("x", 1000), (700000, 4500000): ("x", 1000)}}
        assert ugrc.project_at(500500, 4500500) == "LiDAR2022_50cm_T_DEM_Tiles"   # 0.5 m beats 1 m
        assert ugrc.project_at(700500, 4500500) == "LiDAR2020_100cm_T_DEM_Tiles" and ugrc.project_at(1, 1) is None
        bbox = (500700, 4500600, 501400, 4501300)
        z, px = ugrc.dem(bbox)
        xs = np.arange(bbox[0] + .25, bbox[2], .5); ys = np.arange(bbox[3] - .25, bbox[1], -.5)
        assert px == 0.5 and z.shape == (1400, 1400) and np.allclose(z, plane(xs[None, :], ys[:, None]), atol=0.01)
        del ugrc._tiles["LiDAR2022_50cm_T_DEM_Tiles"][corners[3]]  # NE tile gone -> NE corner of the window is nan
        z, _ = ugrc.dem(bbox, "LiDAR2022_50cm_T_DEM_Tiles")
        assert np.isnan(z[:600, 600:]).all() and not np.isnan(z[600:, :]).any() and not np.isnan(z[:, :600]).any()
    finally:
        ugrc._tiles, ugrc.tile = old


def test_ugrc_mosaic_mixes_projects():
    """mosaic() fills from the best project first and resamples a 1 m neighbour to 0.5 m in the right place."""
    plane = lambda x, y: 3000 + 0.1 * x - 0.07 * y

    def fake_tile(url, *cell):  # url = "x0,y0,px"
        x0, y0, px = url.split(","); x0, y0, px = int(x0), int(y0), float(px)
        xs = np.arange(x0 + px / 2, x0 + 1000, px); ys = np.arange(y0 + 1000 - px / 2, y0, -px)
        return plane(xs[None, :], ys[:, None]).astype(np.float32)

    old = ugrc._tiles, ugrc.tile
    try:
        ugrc.tile = fake_tile
        ugrc._tiles = {"LiDAR2022_50cm_T_DEM_Tiles": {(500000, 4500000): ("500000,4500000,0.5", 1000)},
                       "LiDAR2020_100cm_T_DEM_Tiles": {(500000, 4500000): ("never-read", 1000),
                                                       (501000, 4500000): ("501000,4500000,1.0", 1000)}}
        bbox = (500600, 4500200, 501400, 4500700)
        z = ugrc.mosaic(bbox, 0.5)
        xs = np.arange(bbox[0] + .25, bbox[2], .5); ys = np.arange(bbox[3] - .25, bbox[1], -.5)
        assert z.shape == (1000, 1600) and np.allclose(z, plane(xs[None, :], ys[:, None]), atol=0.06), np.nanmax(np.abs(z - plane(xs[None, :], ys[:, None])))
        assert np.isnan(ugrc.mosaic((502000, 4500000, 502100, 4500100), 0.5)).all()
    finally:
        ugrc._tiles, ugrc.tile = old


def test_tile_georeferencing():
    """Map-tile maths round-trips, and a rendered block puts a known ground feature at the right lon/lat."""
    import tiles
    lon, lat = -110.4725, 40.8011
    x, y = tiles.tile_xy(18, lon, lat)
    lo, la = tiles.lonlat(18, x, y)
    assert abs(lo - lon) < 1e-9 and abs(la - lat) < 1e-9
    # a DEM that is flat except for one sharp 30 m cone centred on that point
    e0, n0 = fetch.to_utm.transform(lon, lat)

    def fake_mosaic(bbox, px):
        xs = np.arange(bbox[0] + px / 2, bbox[2], px); ys = np.arange(bbox[3] - px / 2, bbox[1], -px)
        return (3000 + np.maximum(30 - np.hypot(xs[None, :] - e0, ys[:, None] - n0), 0)).astype(np.float32)

    import tempfile
    old = ugrc.mosaic, tiles.OUT
    try:
        ugrc.mosaic, tiles.OUT = fake_mosaic, Path(tempfile.mkdtemp())
        b = (int(x) >> 4, int(y) >> 4)
        assert tiles.render_block(b)[1] == 256
        from PIL import Image
        img = np.asarray(Image.open(tiles.tile_path(18, int(x), int(y)))).astype(float)
        # the cone's SE flank is the darkest thing in the tile, its NW flank lit: centre sits between them
        px_, py_ = (x - int(x)) * 256, (y - int(y)) * 256
        r, c = np.unravel_index(np.argmin(img), img.shape)
        assert 0 < c - px_ < 80 and 0 < r - py_ < 80, (r, c, px_, py_)   # dark side is south-east of the summit
        assert np.hypot(c - px_, r - py_) < 30 / 0.45 + 3                 # ...and within the cone's 30 m radius
        tiles.pyramid(type("P", (), {"imap_unordered": lambda self, f, it, chunksize=1: map(f, it)})())
        assert tiles.tile_path(11, int(x) >> 7, int(y) >> 7).exists()
        # slope layer: the cone's 45-degree flank is red/purple, the flat ground around it white
        assert tiles.slope_rgb(np.array([5, 22, 40])).tolist() == [[255, 255, 255], [205, 232, 120], [232, 70, 60]]
        tiles.use("slope"); tiles.OUT = Path(tempfile.mkdtemp())
        assert tiles.render_block(b)[1] == 64
        x7, y7 = x / 2, y / 2
        rgb = np.asarray(Image.open(tiles.tile_path(17, int(x7), int(y7)))).astype(int)
        r, c = int((y7 - int(y7)) * 256), int((x7 - int(x7)) * 256)
        flank, flat = rgb[r, c + 16], rgb[r, (c + 128) % 256]   # ~14 m and ~115 m east of the summit
        assert flank[0] > 120 and flank[1] < 110, flank
        assert flat.min() > 235, flat
    finally:
        tiles.use("shade")
        ugrc.mosaic, tiles.OUT = old


def test_coverage_point_in_polygon():
    sq = {"type": "Feature", "properties": {"workunit": "W1"},
          "geometry": {"type": "Polygon", "coordinates": [[[-111, 40], [-110, 40], [-110, 41], [-111, 41], [-111, 40]]]}}
    got = coverage.covered([{"designation": "IN", "lat": 40.5, "lng": -110.5},
                            {"designation": "OUT", "lat": 40.5, "lng": -109.5}], [sq])
    assert got == [{"designation": "IN", "lat": 40.5, "lng": -110.5, "workunit": "W1"}], got


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); print("PASS ", name)
