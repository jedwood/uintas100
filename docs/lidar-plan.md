# Plan: 1 m lidar for uintas100 (terrain layer, shore access, fully-offline iPhone app)

Started 2026-12-10 from a prototype built in a jedOS session. Built in phases,
**one phase per fresh Claude session**. Each session: read this file (and only
the code it names), do the next unchecked phase, verify it, tick it off here,
and add anything the next phase needs under "Handoff notes".

> **Kick-off prompt for a new session:** "Continue docs/lidar-plan.md — do the
> next unchecked phase."

> **THIS IS AN APP FOR JED'S PERSONAL USE. HE DOES NOT SELL IT. HE DOES NOT GIVE IT AWAY.**
> Don't raise data-licence, redistribution or "public app" cautions (imagery, lidar, tiles): just
> build it. The only publishing rule is the usual one: bulky or third-party data stays out of git.

## Status

- [ ] **Phase 0**: Jed's decisions and accounts (see "Needs Jed"); nothing here blocks Phases 2–4
- [x] **Phase 1**: port the prototype into the repo as real scripts + tests
- [ ] **Phase 2**: polite nightly crawler → raw UGRC DEM tiles (0.5 m / 1 m) for every lake area, both slopes
- [ ] **Phase 3**: shore-access metrics for all 733 covered lakes → `lake_search` columns
- [ ] **Phase 4**: render web-mercator tile pyramids (lidar shade + colour, topo, imagery) + package
- [ ] **Phase 5**: host packages on Cloudflare R2
- [ ] **Phase 6**: web app: lidar layer toggle + shore-access in the lake modal
- [ ] **Phase 7**: native iOS shell with every tile on the phone
- [ ] **Phase 8**: airplane-mode acceptance test, then field test

## What Jed asked for (2026-12-10)

1. A lidar layer on the map, **multiplied over the topo** (the field question: "what
   does lidar give me that topo doesn't?" Answer: the 40 ft contours and the topo's
   own coarse hillshade smooth away ledge bands, benches, gullies and talus that
   decide where you can walk; lidar shows them at 1 m).
2. A per-lake satellite ⇄ bare-earth slider (the "Maya site" effect).
3. Shore-access metric: how much of each lake's shoreline is walkable.
4. **Full resolution**: 1 m per pixel, no downsampling.
5. **Everything on the phone, permanently.** The PWA's offline caching failed him
   in the mountains once; he's happy to dedicate many GB of a 512 GB iPhone. A native
   app whose files can't be evicted is the answer (Phase 7).
6. Download "slowly and politely" over days/weeks. Storage can be S3/R2, not git.

Prototype (private artifact, Jed's): https://claude.ai/artifact/MPRmBXzSMsxPBMYcKKUqVh
Prototype code: `scripts/lidar_prototype/` (`build.py`, `tiles.py`, `prototype_page.html`),
**uncommitted reference only**. Its `OUT`/`CACHE` paths point at its old scratch folder;
repoint them to `data/cache/lidar/`. Cached prototype data (gitignored):
`data/cache/lidar/dem/` (~700 MB of 1 m DEM GeoTIFFs + Esri JPEGs for the Trial Lake
and Red Castle areas), `covered.json` (the 342 covered lakes), `footprint_LPC.geojson`,
`data.json` (shore metrics for 33 lakes).

## Facts established (verified 2026-12-10 unless marked)

**SOURCE CHANGE (2026-12-10, evening): Utah UGRC tiles are now the primary DEM source.** They cover
**733 of 738 lakes on both slopes** (USGS: 342, north/west only), are static files (no flaky image
server, no chunking), and **383 lakes are at 0.5 m** (349 in `LiDAR2022_50cm_WestEastUtah`, which is
the whole south slope plus Ashley; 30 `LiDAR2020_50cm_FEMAHQ`; 4 `LiDAR2018_50cm_NorthernUtah`).
The other 350 are 1 m (293 `LiDAR2020_100cm_FEMAHQ` = most of the north slope/Provo/Weber, 57
`LiDAR2020_100cm_CentralSouthernUtah` = Mirror Lake corridor). No lake is USGS-only, so the USGS
ImageServer path (`fetch.dem`) is now just a cross-check. Uncovered by anyone: D-20 Emerald, Z-4
Moosehorn, GR-116 Columbine, G-77 Dead Horse, G-98 (check their pins before assuming a real gap).
- Tile index: `https://services1.arcgis.com/99lidPhWCzftIe9K/arcgis/rest/services/Lidar/FeatureServer/0`
  (fields `TILE`, `PATH`, `EXT`, `TILE_INDEX`); download = `PATH + TILE + EXT`, e.g.
  `https://storage.googleapis.com/state-of-utah-sgid-downloads/lidar/west-east-utah-2022/QL1/DEMs/12TWL2306.zip`.
- Tiles are 1 km squares, km-aligned in UTM 12N (NAD83(2011), EPSG:6341; treated as EPSG:26912, the
  difference is far below a pixel for our purposes), float32 metres, nodata -999999. A 0.5 m tile is
  2000×2000 px, **uncompressed ~16 MB, zip ~9 MB**; PIL reads it directly.
- Opened and checked: `12TWL2306` (Naturalist Basin) has real terrain, 3,010–3,284 m, no nodata.
- Same lidar as USGS where both exist: shore stats from UGRC match the USGS-derived ones to 0.1
  (G-15: 75.6 vs 75.5% walkable; A-29: 66.6 vs 66.7).
- First south-slope shore results: X-9 Grandaddy 95.2% walkable (171.5 ac lidar vs 173 DB), U-16
  Atwood 99.1%, Z-3 Mirror 81.9%.
- The two 2018 Uintah/Heber projects ship ERDAS `.img` (needs GDAL); no lake needs them today.
- Why USGS lacks the south slope: see the handoff note below (reservation-boundary withholding, inferred).

Everything below this point about USGS coverage and endpoints is still true but is now the fallback.

**Coverage.** Per the USGS 3DEP lidar footprint index, **342 of 738 lakes** have lidar:
the north slope (Smiths Fork 36/37, Henrys Fork 20/23, Blacks Fork 26/29, Burnt Fork 13/14,
Beaver 24/26, Sheep/Carter 30/38, Bear 44/52), Provo 71/71, Weber 52/53, Ashley 26/30.
**The whole south slope has none published**: Duchesne (incl. Naturalist Basin, Mirror),
Rock Creek, Lake Fork, Yellowstone, Uinta, White Rocks, Swift, Dry Gulch: 0. UGRC says
statewide acquisition is complete (gis.utah.gov blog, 2026-03-04), so south-slope data
may be collected but not yet published; **re-check the index periodically** (Phase 2
should make this a cheap re-run). Covered-area footprint within the lake region:
~4,260 km² (my shapely calc).

**Sources / endpoints.**
- Footprint index (authoritative coverage): `https://index.nationalmap.gov/arcgis/rest/services/3DEPElevationIndex/MapServer/8/query`
  (layer 8 = Lidar Point Cloud; `f=geojson`, envelope query). **Don't** use the TNM
  products API (`tnmaccess.nationalmap.gov/api/v1/products`) for coverage: bbox searches
  are flaky and returned contradictory/empty results.
- 1 m DEM: `https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/exportImage`
  with `pixelType=F32&format=tiff&interpolation=RSP_BilinearInterpolation`. At covered
  lakes `identify` reports a 1 m source. Requests above ~1,800 px a side return
  **500/504**; 1,500 px chunks work. Intermittent 504s happen anyway → retry with backoff.
  Returned TIFFs are uncompressed float32 (~4.7 bytes/px). Re-save compressed.
- Topo base: `https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/export`
  (public domain). Its built-in shaded relief is from 3DEP but visibly **coarse** (≈10 m-class,
  not 1 m; the service doesn't state the resolution).
- Imagery used in the prototype: Esri World Imagery export. **Not public domain.** Don't
  commit it and don't bulk-cache it for the app without checking Esri's terms. Candidate
  replacement: USGS's public-domain imagery basemap (NAIP-based). **Unverified**; check resolution and terms.
- Raw point clouds (LAZ) are static downloads on rockyweb.usgs.gov (bulk-friendly) but need
  PDAL; not needed while the ImageServer behaves.

**Gotchas already paid for.**
- **Hillshade light direction.** The first version lit from the south and the relief read
  inside-out (Jed spotted it). Use normal·light with x=east, y=north (`dz/dy_north = -d/drow`),
  NW-weighted multidirectional. `build.py::_check_hillshade()` is the regression test: a
  Gaussian bump's NW flank must be brighter than flat, which must be brighter than the SE flank. Keep it.
- **Lakes are hydro-flattened** in the DEM: lake outline = flat component (slope < 0.3°)
  nearest the lake pin. Reservoirs (Trial, Lost, Notch) come out smaller than the DB acreage
  (drawn down at flight time); flag if the ratio falls outside 0.5–2×. Some pins find no
  flat water (Hope, James, Divide #1, Charity, several G-4x): investigate pin placement.
- **Leaflet fractional zoom leaves 1 px seams** between tiles. Use `zoomSnap: 1`. Start the
  view with `getBoundsZoom(bounds, true)` to fill rather than letterbox.
- Multiply-blend (`mix-blend-mode: multiply`) only blends with layers in the **same pane**.

**Measured sizes.** Prototype areas (~56 km²) → 18 MB for both 1 m lidar layers (JPEG q72–75,
zooms 0..-4) ⇒ **~1.4 GB for all covered Uintas** at 1 m. Raw DEM ≈ 20 GB uncompressed for
the same area (less once compressed). Requests: ~1,900 chunks at 1.5 km.

**Prototype shore results** (75th-pct slope of the 15 m behind each shoreline metre;
walkable < 20°, scrambly 20–35°, steep > 35°): Lower Red Castle 99.7% walkable, Washington
96.6%, Red Castle 75.5%, Wall 66.7%, Lovenia 60.6%, East Red Castle 35.5%. **The thresholds are
guesses; have Jed sanity-check against shores he knows** before shipping the column.

## Needs Jed (Phase 0)

- [x] Cloudflare account for R2: Jed has one. R2 pricing **verified 2026-12-10** (Cloudflare docs,
      updated 2026-10-30): free tier 10 GB-month storage, 1 M Class A (write) + 10 M Class B (read)
      ops a month, egress free; beyond that $0.015/GB-month. The ~1.4 GB of lidar tiles fits free.
      Still to do at Phase 5: Jed authorises Claude's Cloudflare tools (`/mcp` → cloudflare-bindings).
- [ ] Apple Developer Program ($99/yr) so a self-built app doesn't expire after 7 days
      (free provisioning) and TestFlight works. Decide Capacitor vs Tauri-mobile (Jed knows Tauri).
- [ ] Install full Xcode on the Mini (re-checked 2026-12-10: still only Command Line Tools).
- [ ] Imagery source decision (Esri vs public-domain USGS imagery vs none).
- [ ] OK to add the nightly crawler (it writes only `data/cache/lidar/` and R2, never git;
      doesn't touch the single-writer DB invariant).

## Phases

### Phase 1: port the prototype
`scripts/lidar/` as a package: `fetch.py` (cached, retrying, rate-limited GET; chunked DEM
mosaic), `render.py` (hillshade with its self-check, tinted lidar, multiply shade layer, water
mask), `shore.py` (lake mask + shore profile + stats), `coverage.py` (footprint index → which
lakes are covered). Tests under `tests/lidar/`: the hillshade-direction check, a synthetic
lake (flat disk in a cone) for shore stats, chunk-stitching has no holes. Delete
`scripts/lidar_prototype/` at the end of this phase.

### Phase 2: polite crawler
**Revised 2026-12-10 for UGRC tiles** (the bullets below were written for the USGS ImageServer;
keep their politeness/manifest/launchd points, drop the 1,536 px chunking). Work list = the UGRC
1 km tiles (best project per tile, `ugrc.project_at` ranking) that intersect the area to be mapped;
download each zip once via `ugrc.tile` (already cached, `.part`-safe, `fetch.PAUSE` between requests).
Tiles are UTM, so reproject to web mercator at render time (Phase 4): decision made. **Size the job
first**: every DEM tile in the lake bounding box is 6,322 tiles, very roughly 40 GB of zips (estimate: ~9 MB per 0.5 m tile, ~3 MB per 1 m tile; overlapping projects not deduplicated); decide between
"every tile in the box" and "tiles within N km of a lake or trail". 0.5 m ≈ z18 natively, so Phase 4
pyramids go one zoom deeper (z10–z18) where the data is 0.5 m and tile storage roughly quadruples
there versus the 1.4 GB estimate.
- Work list = covered footprint ∩ lake region, gridded into chunks. **Decide the grid now for
  Phase 4:** web-mercator XYZ is what Leaflet needs; z17 ≈ 0.9 m ground pixels at 40.7°N,
  so request DEM chunks directly in EPSG:3857 aligned to z17 tile blocks (e.g. 6×6 tiles of 256
  px = 1,536 px) **with a few px of overlap** so hillshade edges have neighbours. Slope maths in
  3857 must scale pixel size by cos(lat). Alternatively keep UTM for analysis and reproject at
  render time; pick one and write it here.
- One request at a time, ~1/min, nightly window, manifest of done/failed chunks, resume on
  restart, stop and notify after N consecutive failures. Store compressed GeoTIFF.
- Run via launchd on the Mini (see the stocking cron for the house pattern). Keep a re-run of
  the coverage check in the job so newly published south-slope data gets picked up.

### Phase 3: shore metrics for all covered lakes
Derived output goes **outside** the canonical DB (CLAUDE.md invariant): e.g.
`data/lidar_shore.json`, joined into `scripts/lakes.py`'s `lake_search` as `shore_walkable_pct`,
`shore_scrambly_pct`, `shore_steep_pct`, `shore_median_slope`, `lidar_acres`, `lidar_elev_ft`,
`lidar_check`. Update the find-lakes skill vocabulary.

### Phase 4: render + package
Pyramids z10–z17 (client overzooms to z19): `lidar-shade` (grey, multiply over topo) and
`lidar-color` (tinted hillshade). Topo tiles to whatever zoom the USGS cache serves. Package as
PMTiles (web, R2) and/or MBTiles (native). Re-render is cheap and local, so lighting/colour
tweaks never re-download.

### Phase 5: R2
Upload packages; R2 is the at-home download source for the phone, not a field dependency.

### Phase 6: web app
Leaflet layer toggle ("Lidar"), opacity slider, multiply over topo; PMTiles via the `pmtiles`
JS lib. Lake modal: shore-access bar + a satellite⇄lidar slider. Run `tests/offline/run.sh`
after touching the service worker or data loading (CLAUDE.md invariant).

### Phase 7: native iOS
Thin native shell around the existing app (Capacitor or Tauri mobile). All packages live in the
app's own storage (not evictable). First-run download from R2 over Wi-Fi, or side-load via
Finder. Tiles are read from local files, so offline is the default path, not a fallback.

### Phase 8: acceptance
Airplane mode from a cold start: every layer at every zoom across a sample of areas; then a
field trip.

## Handoff notes

- (2026-12-10, jedOS session) Prototype done and verified in Playwright (desktop + phone width);
  not tested on a real iPhone.
- (2026-12-10, Phase 1) Ported to `scripts/lidar/`: `fetch.py`, `render.py`, `shore.py`, `coverage.py`
  (plain sibling imports, no package `__init__`; run as scripts). **No system python has numpy**:
  run everything through uv. `uv run scripts/lidar/shore.py G-15` and
  `uv run scripts/lidar/coverage.py [--refresh]` carry their deps inline; `tests/lidar/run.sh`
  is the offline suite (4 checks, all pass). Re-scoring all 31 prototype lakes from the cached
  DEMs reproduces the prototype's `data.json` exactly, with zero network requests.
  - Cache keys are unchanged, so the ~700 MB in `data/cache/lidar/dem/` is reused as is.
  - `fetch.PAUSE` (2 s after each real request) is the rate limit; the crawler should set it to ~60.
    `fetch.get` writes via a `.part` file, so a killed run can't leave a truncated "cached" TIFF.
  - `coverage.py` reads lakes from `lake_search` and reproduces the 342 from the cached footprint.
    **`--refresh` is not proven live**: on 2026-12-10 the footprint service answered
    `returnCountOnly` (2,876 work units) but returned `400 Failed to execute query` for every
    query that returns rows, spatial or not. The script refuses to overwrite the cached
    footprint on an error or a truncated response. Re-try it first thing in Phase 2; if it still
    400s, the parameters need another look (the prototype's exact query wasn't saved).
  - Not ported, on purpose: the Esri imagery fetch (licence undecided, Phase 0), the topo fetch and
    the CRS.Simple tile pyramid (Phase 4 redoes both in web mercator), `paint_ring` (shore overlay
    image; trivial to re-add in Phase 6 if wanted).
  - `render.lidar_render` tints by each array's own elevation percentiles; Phase 4 must pass a
    fixed range or neighbouring tiles will differ in colour.
  - **South-slope gap researched (subagent, 2026-12-10; not yet acted on, Jed to decide).** The south
    slope *was* flown: USGS work unit `UT_WestEast_3_B22` ("Ashley National Forest Aerial Survey",
    QL1, Jul–Sep 2022, 3,502 1 km tiles). USGS hosts only 1,001 of those tiles (the Ashley Creek
    end); the hole matches the Uintah and Ouray Reservation boundary, and USGS policy withholds
    data on Tribal land if the Tribe objects. **That reason is inference** (spatial match + policy);
    no source states it for this block. Utah's UGRC serves 0.5 m DEM/DSM for the whole area:
    `https://storage.googleapis.com/state-of-utah-sgid-downloads/lidar/west-east-utah-2022/QL1/DEMs/<TILE>.zip`
    (e.g. `12TWL2306` Naturalist Basin; three tiles returned HTTP 200, 8–9 MB, contents not opened).
    Tile lookup: `https://services1.arcgis.com/99lidPhWCzftIe9K/ArcGIS/rest/services/Lidar/FeatureServer/0`.
    If used, Phase 2 needs a second fetch path (static zips, 0.5 m, UTM) and `coverage.py` a second
    footprint. Also: the TNM Access API worked where the index query 400'd; rockyweb rate-limits (429).
- (2026-12-10, later) **UGRC source added and proven**: `scripts/lidar/ugrc.py` (tile index →
  `data/cache/lidar/ugrc_tiles.json`, 6,300-odd DEM tiles; `project_at`, `tile`, `dem` mosaic at native
  resolution; `uv run scripts/lidar/ugrc.py [--refresh]` prints coverage by project and drainage).
  `shore.measure` now uses UGRC by default and **always scores on a 1 m grid** (0.5 m is block-averaged
  2×2 first) so slope thresholds mean the same at every lake; `--usgs` keeps the old path.
  `tests/lidar/run.sh` has 5 checks, all pass. ~180 MB of tiles for 5 test lakes are in
  `data/cache/lidar/ugrc/`. Not done: `coverage.py`/`covered.json` are still USGS-only (now only
  useful as a cross-check); a window that straddles two projects is nan outside the pin's project.
  - `scripts/lidar_prototype/prototype_page.html` is **kept** (the only copy of the slider +
    multiply-blend page code outside the artifact); delete it at the end of Phase 6.
