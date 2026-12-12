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


def _fake_rasters(spec):
    """{project: [(x0, y0, side, px), ...]} -> (ugrc._rasters value, fake tile()) cut from one plane."""
    plane = lambda x, y: 3000 + 0.1 * x - 0.07 * y
    ras = {n: (np.array([[x, y, x + s, y + s] for x, y, s, _ in cells], float), [f"{x},{y},{s},{px}" for x, y, s, px in cells], cells[0][3])
           for n, cells in spec.items()}

    def tile(url):
        x0, y0, side, px = map(float, url.split(","))
        xs = np.arange(x0 + px / 2, x0 + side, px); ys = np.arange(y0 + side - px / 2, y0, -px)
        return plane(xs[None, :], ys[:, None]).astype(np.float32), x0, y0 + side, px
    return ras, tile, plane


def test_ugrc_mosaic():
    """A 0.5 m window across four tiles comes back as the plane it was cut from; a missing tile is nan.
    Tiles are placed by their own extent: one here is 1.5 km and off the km grid, as at real project edges."""
    A, B = "LiDAR2022_50cm_T_DEM_Tiles", "LiDAR2020_100cm_T_DEM_Tiles"
    ras, tile, plane = _fake_rasters({A: [(500000, 4500000, 1000, .5), (501000, 4500000, 1000, .5), (500000, 4501000, 1000, .5),
                                          (501000, 4501000, 1500, .5)],
                                      B: [(500000, 4500000, 1000, 1.), (700000, 4500000, 1000, 1.)]})
    old = ugrc._rasters, ugrc.tile
    try:
        ugrc._rasters, ugrc.tile = ras, tile
        assert ugrc.project_at(500500, 4500500) == A   # 0.5 m beats 1 m
        assert ugrc.project_at(700500, 4500500) == B and ugrc.project_at(1, 1) is None
        bbox = (500700, 4500600, 502400, 4502300)
        z, px = ugrc.dem(bbox)
        xs = np.arange(bbox[0] + .25, bbox[2], .5); ys = np.arange(bbox[3] - .25, bbox[1], -.5)
        want = plane(xs[None, :], ys[:, None])
        have = ~np.isnan(z)
        assert px == 0.5 and z.shape == (3400, 3400) and np.allclose(z[have], want[have], atol=0.01)
        assert have[:2600, 600:].all() and have[2600:, :2600].all()          # the big NE tile reaches past the km grid
        assert not have[2600:, 2600:].any()                                    # ...and nothing lies south of it, east of 502000
        ras[A] = (ras[A][0][:3], ras[A][1][:3], .5)  # NE tile gone -> NE corner of the window is nan
        z, _ = ugrc.dem(bbox, A)
        assert np.isnan(z[:2600, 600:]).all() and not np.isnan(z[2600:, :2600]).any()
    finally:
        ugrc._rasters, ugrc.tile = old


def test_ugrc_mosaic_mixes_projects():
    """mosaic() fills from the best project first and resamples a 1 m neighbour to 0.5 m in the right place."""
    A, B = "LiDAR2022_50cm_T_DEM_Tiles", "LiDAR2020_100cm_T_DEM_Tiles"
    ras, tile, plane = _fake_rasters({A: [(500000, 4500000, 1000, .5)], B: [(500000, 4500000, 1000, 1.), (501000, 4500000, 1000, 1.)]})
    old = ugrc._rasters, ugrc.tile
    try:
        ugrc._rasters, ugrc.tile = ras, tile
        bbox = (500600, 4500200, 501400, 4500700)
        for px in (0.5, 1.0):
            z = ugrc.mosaic(bbox, px)
            xs = np.arange(bbox[0] + px / 2, bbox[2], px); ys = np.arange(bbox[3] - px / 2, bbox[1], -px)
            assert z.shape == (round(500 / px), round(800 / px)) and np.allclose(z, plane(xs[None, :], ys[:, None]), atol=0.06), px
        assert np.isnan(ugrc.mosaic((502000, 4500000, 502100, 4500100), 0.5)).all()
    finally:
        ugrc._rasters, ugrc.tile = old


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
        # shore layer: a flat 40 m disk in a 10-degree cone is a lake with an all-walkable (green) outline
        def lake_mosaic(bbox, px):
            xs = np.arange(bbox[0] + px / 2, bbox[2], px); ys = np.arange(bbox[3] - px / 2, bbox[1], -px)
            return (3000 + np.maximum(np.hypot(xs[None, :] - e0, ys[:, None] - n0) - 40, 0) * np.tan(np.radians(10))).astype(np.float32)
        ugrc.mosaic = lake_mosaic
        tiles.use("shore"); tiles.OUT = Path(tempfile.mkdtemp())
        assert 1 <= tiles.render_block(b)[1] <= 4          # only the tiles the outline touches
        rgb = np.asarray(Image.open(tiles.tile_path(17, int(x7), int(y7)))).astype(int)
        ring, mid = rgb[r, c + 45], rgb[r, c + 10]           # ~40 m east of the centre is shoreline; 9 m is open water
        assert ring[1] > 180 and ring[0] < 140 and ring[2] < 190, ring
        assert mid.min() > 235, mid
    finally:
        tiles.use("shade")
        ugrc.mosaic, tiles.OUT = old


def test_coverage_point_in_polygon():
    sq = {"type": "Feature", "properties": {"workunit": "W1"},
          "geometry": {"type": "Polygon", "coordinates": [[[-111, 40], [-110, 40], [-110, 41], [-111, 41], [-111, 40]]]}}
    got = coverage.covered([{"designation": "IN", "lat": 40.5, "lng": -110.5},
                            {"designation": "OUT", "lat": 40.5, "lng": -109.5}], [sq])
    assert got == [{"designation": "IN", "lat": 40.5, "lng": -110.5, "workunit": "W1"}], got


def test_terrain_drainage_flats_route():
    import terrain
    # a south-tilted plane with a V valley down the middle and a flat lake in it: water comes in from the N, leaves S
    y, x = np.mgrid[0:200, 0:200]
    z = (3000 + (200 - y) * .05 + np.abs(x - 100) * .1).astype(np.float32)
    lake = np.hypot(x - 100, y - 100) < 20
    z[lake] = z[lake].min()
    outlet, inlets = terrain.drainage(z, lake, 4)
    assert outlet[0] > 110 and abs(outlet[1] - 100) < 8, outlet
    assert inlets and inlets[0][0] < 90 and abs(inlets[0][1] - 100) < 8, inlets
    assert inlets[0][2] > 100 * 80 * 16 * .5, inlets  # most of the valley above the lake drains through it

    # flat spots: a level bench 150 m from a pond qualifies, the 12 degree hillside doesn't, nor anything < 200 ft out
    y, x = np.mgrid[0:400, 0:400]
    z = (3000 + np.maximum(np.hypot(x - 200, y - 200) - 40, 0) * np.tan(np.radians(12))).astype(np.float32)
    bench = (abs(x - 350) < 15) & (abs(y - 200) < 15)
    z[bench] = z[200, 350]
    water = np.hypot(x - 200, y - 200) < 40
    got = terrain.flats(z, water, water)
    assert len(got) == 1 and abs(got[0][0] - 200) < 12 and abs(got[0][1] - 350) < 12, got

    # route: a cliff band with one gap; the path must go through the gap, and uphill costs more than down
    z = np.zeros((60, 60), np.float32); rough = np.full((60, 60), 3., np.float32)
    rough[30, :] = 60; rough[30, 50] = 3
    src = np.zeros((60, 60), bool); src[5, 10] = True
    dst = np.zeros((60, 60), bool); dst[55, 10] = True
    secs, path = terrain.route(z, rough, 4, src, dst, np.zeros((60, 60), bool))
    assert path[0] == (5, 10) and path[-1] == (55, 10) and (30, 50) in path, path
    ramp = np.tile(np.arange(60, dtype=np.float32)[:, None] * 2, (1, 60))  # rises 2 m per 4 m cell going down the array
    up = terrain.route(ramp, np.full((60, 60), 3., np.float32), 4, src, dst, np.zeros((60, 60), bool))[0]
    down = terrain.route(ramp, np.full((60, 60), 3., np.float32), 4, dst, src, np.zeros((60, 60), bool))[0]
    assert up > down * 1.2, (up, down)


def test_terrain_ponds():
    import terrain
    # two ponds in one window: the one with a lake pin is skipped, the other is reported
    y, x = np.mgrid[0:5000, 0:5000]
    z = (3000 + x * .02 + y * .02).astype(np.float32)
    for cx, cy in ((1500, 1500), (3000, 3000)):
        m = np.hypot(x - cx, y - cy) < 30
        z[m] = z[cy, cx]
    old, terrain.ugrc.mosaic = terrain.ugrc.mosaic, lambda bbox, px: z
    try:
        got = terrain.ponds_in((400000, 4500000, [(400000 - 500 + 1500, 4500000 + 4500 - 1500)]))
    finally:
        terrain.ugrc.mosaic = old
    assert len(got) == 1 and abs(got[0][2] - np.pi * 900 / 4047) < .05, got


def test_ice_off_and_melt_out():
    import ice
    ob = lambda date, open_, ice_, cloud=0: {"date": date, "open": open_, "ice": ice_, "cloud": cloud}
    frozen, clear, cloudy = ob("2023-05-30", 0, 1), ob("2023-06-15", 1, 0), ob("2023-06-09", 1, 0, .9)
    assert ice.ice_off([frozen, cloudy, clear]) == (158, 8), ice.ice_off([frozen, cloudy, clear])  # the cloudy look doesn't count
    assert ice.ice_off([clear, ob("2023-07-01", 1, 0)]) is None            # never seen frozen
    assert ice.ice_off([frozen, ob("2023-07-20", 1, 0)]) is None           # 51 days between looks says nothing
    assert ice.ice_off([frozen, ob("2023-06-04", .5, .5), clear]) == (158, 8)  # half-and-half is neither
    assert ice.ice_off([ob("2023-05-01", 1, 0), frozen, clear]) == (158, 8)    # an early thaw then refreeze: the last ice counts
    assert ice.melt_out([[1, 5], [60, 12], [120, 6], [150, 0], [151, 0]]) == 150
    assert ice.melt_out([[1, 0], [30, 3], [60, 12], [140, .1], [155, 0]]) == 155  # the zero before the peak isn't melt-out
    assert ice.melt_out([[1, .5], [40, 1]]) is None                               # no real snowpack


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); print("PASS ", name)
