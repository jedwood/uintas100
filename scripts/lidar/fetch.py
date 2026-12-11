"""Cached, retrying, rate-limited access to the USGS 3DEP 1 m DEM (docs/lidar-plan.md).

Everything is requested in UTM 12N (EPSG:26912) so pixels are true metres. Bytes land in
data/cache/lidar/dem/ (gitignored) and are never re-downloaded.
"""
import io, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path
import numpy as np
from PIL import Image
from pyproj import Transformer

LIDAR = Path(__file__).resolve().parents[2] / "data" / "cache" / "lidar"
CACHE = LIDAR / "dem"
DEM_URL = "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/exportImage"
PAUSE = 2.0   # seconds to wait after every real network request; the Phase 2 crawler raises this to ~60
CHUNK = 1500  # px a side; the server 500/504s above ~1,800
OFFLINE = False  # True = a cache miss raises LookupError instead of downloading (batch jobs run beside the crawler)
to_utm = Transformer.from_crs(4326, 26912, always_xy=True)


def get(url, params, key, tries=4):
    """GET url?params, cached forever as CACHE/key. Retries 5xx/timeouts with backoff."""
    f = Path(CACHE) / key
    if not f.exists():
        if OFFLINE: raise LookupError(f"not cached: {key}")
        f.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(tries):  # the USGS server 504s intermittently
            try:
                body = urllib.request.urlopen(url + "?" + urllib.parse.urlencode(params), timeout=180).read()
                break
            except urllib.error.HTTPError as e:
                if attempt == tries - 1 or e.code < 500: raise
            except (urllib.error.URLError, TimeoutError):
                if attempt == tries - 1: raise
            time.sleep(5 * (attempt + 1))
        tmp = f.with_name(f.name + ".part")  # a killed run must not leave a truncated file posing as cached
        tmp.write_bytes(body); tmp.replace(f)
        time.sleep(PAUSE)
    return f.read_bytes()


def dem(bbox, px=1.0):
    """bbox = (xmin, ymin, xmax, ymax) in UTM 12N metres. Returns float32 elevations, row 0 = north."""
    w, h = round((bbox[2] - bbox[0]) / px), round((bbox[3] - bbox[1]) / px)
    b = ",".join(f"{v:.1f}" for v in bbox)
    key = f"{b}_{px}".replace(",", "_") + ".tif"
    raw = get(DEM_URL, dict(bbox=b, bboxSR=26912, imageSR=26912, size=f"{w},{h}", format="tiff", pixelType="F32",
                            interpolation="RSP_BilinearInterpolation", f="image"), key)
    z = np.array(Image.open(io.BytesIO(raw)), dtype=np.float32)
    assert z.shape == (h, w) and np.nanmax(z) > 2000, f"bad DEM {key}: {z.shape} max {np.nanmax(z)}"
    return z


def dem_mosaic(bbox, px=1.0, chunk=CHUNK, fetch=dem):
    """Stitch a DEM bigger than one request allows. bbox sides must be whole multiples of px."""
    W, H = round((bbox[2] - bbox[0]) / px), round((bbox[3] - bbox[1]) / px)
    z = np.full((H, W), np.nan, np.float32)
    for r0 in range(0, H, chunk):
        for c0 in range(0, W, chunk):
            h, w = min(chunk, H - r0), min(chunk, W - c0)
            x0, y1 = bbox[0] + c0 * px, bbox[3] - r0 * px
            z[r0:r0 + h, c0:c0 + w] = fetch((x0, y1 - h * px, x0 + w * px, y1), px)
    assert not np.isnan(z).any(), "hole in stitched DEM"
    return z
