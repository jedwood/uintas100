"""Turn a 1 m lidar DEM array into pictures: hillshade, tinted relief, multiply-shade layer, water mask.

Pure numpy/scipy, no I/O. `z` is float32 metres, row 0 = north; `px` = metres per pixel.
"""
import numpy as np
from scipy import ndimage


def slope_deg(z, px):
    gy, gx = np.gradient(z, px)
    return np.degrees(np.arctan(np.hypot(gx, gy)))


def hillshade(z, px):
    """Lambert shade: surface normal . light vector, lit from the NW so relief doesn't read inverted."""
    gr, gc = np.gradient(z, px)
    n = np.stack([-gc, gr, np.ones_like(z)])  # (-dz/dx_east, -dz/dy_north, 1); rows run south so dz/dy_north = -gr
    n /= np.linalg.norm(n, axis=0)
    out = np.zeros_like(z)
    for az, wgt in ((315, .5), (270, .2), (0, .2), (225, .1)):  # multidirectional, NW-weighted
        a, alt = np.radians(az), np.radians(40)
        out += wgt * np.tensordot([np.sin(a) * np.cos(alt), np.cos(a) * np.cos(alt), np.sin(alt)], n, 1)
    return np.clip(out, 0, 1)


def check_hillshade():
    """Regression for the inside-out relief bug: on a bump, NW flank > flat > SE flank. Call before rendering."""
    y, x = np.mgrid[0:101, 0:101]
    h = hillshade(100 * np.exp(-((x - 50) ** 2 + (y - 50) ** 2) / 400.), 1.0)
    assert h[39, 39] > h[2, 2] > h[61, 61], "hillshade light direction is wrong"


def water_mask(z, px):
    """Lidar DEMs are hydro-flattened: water = big perfectly flat patches. Returns (mask, component labels)."""
    flat = slope_deg(z, px) < 0.3
    lab, n = ndimage.label(flat)
    sizes = ndimage.sum(flat, lab, range(1, n + 1)) * px * px
    return np.isin(lab, 1 + np.flatnonzero(sizes > 400)), lab


RAMP = np.array([[0, 74, 98, 72], [.25, 128, 140, 92], [.5, 180, 160, 120], [.75, 196, 184, 172], [1, 250, 248, 244]])


def lidar_render(z, px, water):
    """Elevation-tinted hillshade, RGB uint8."""
    # shortcut: tint range is this array's own percentiles, so adjacent tiles would differ; pass a fixed range in Phase 4
    lo, hi = np.nanpercentile(z, 1), np.nanpercentile(z, 99.5)
    t = np.clip((z - lo) / (hi - lo), 0, 1)
    tint = np.stack([np.interp(t, RAMP[:, 0], RAMP[:, i]) for i in (1, 2, 3)], -1)
    rgb = tint * (0.35 + 0.85 * hillshade(z, px)[..., None])
    rgb[water] = (28, 52, 78)
    return np.clip(rgb, 0, 255).astype(np.uint8)


def shade_layer(z, px, water):
    """Grey shade for multiply-blending over topo: flat ground ~white, only shadowed slopes darken."""
    g = np.clip(hillshade(z, px) / np.sin(np.radians(40)), 0, 1) ** 1.3 * 255
    g[water] = 255  # leave topo's own water colour
    return g.astype(np.uint8)
