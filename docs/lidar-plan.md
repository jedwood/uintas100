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
- [x] **Phase 2**: crawler → raw UGRC DEM tiles (0.5 m / 1 m), every tile in the lake box, both slopes (5,879 zips, 40 GB, done 2026-12-11)
- [x] **Phase 3**: shore-access metrics for all 733 covered lakes → `lake_search` columns (thresholds still need Jed's sanity check)
- [~] **Phase 4**: grey shade pyramid z11–z18 rendered as loose JPEGs (2026-12-11). Not done: colour layer, topo/imagery pyramids, PMTiles/MBTiles packaging
- [ ] **Phase 5**: host packages on Cloudflare R2. **Deferred by Jed 2026-12-10: the Mini serves tiles over Tailscale for now** (`/api/lidar/shade/z/x/y.jpg` on the edits server)
- [x] **Phase 6**: web app: lidar overlay + strength slider, Esri satellite basemap, shore-access bar in the lake modal, lidar in the offline downloader (committed, **not pushed**)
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
- [x] Imagery source decision: **Esri World Imagery** (Jed, 2026-12-10).
- [x] Crawler: Jed chose "everything in the box"; it ran once overnight 2026-12-10/11 and is finished. No launchd job was added (nothing left to crawl).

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
- (2026-12-11, overnight run) **Phases 2, 3, 6 done; Phase 4 partly.** Jed's decisions that night: download
  everything in the box; commit but don't push; tiles hosted by the Mini over Tailscale (R2 later); Esri imagery.
  - **Raw data**: `scripts/lidar/crawl.py` fetched every DEM tile in the index: 5,879 zips, 40 GB, in
    `data/cache/lidar/ugrc/` (cache key includes the project path because tile names repeat across projects).
    ~1.7 s a tile at a 1 s pause, no failures. One project (`heber-valley-uintah-basin-2018`, 269 tiles) is
    ERDAS `.img`, read through rasterio; everything else is GeoTIFF read by PIL. Edge tiles are cropped files and
    are placed by their own georeferencing.
  - **Shore** (`uv run scripts/lidar/shore.py --all [--redo]` → `data/lidar_shore.json` → `lake_search` columns and
    `lakes_data.json`'s `shore`): scored on `ugrc.mosaic` (best project per pixel) so lakes at a project's edge
    work. `lidar_check`: `ok`, `area_mismatch` (lidar outline <0.5× or >2× the DB acreage: drawn-down reservoir or
    the wrong pond; the modal says so), `no_water` (no flat surface within 80 m of the pin: tiny/unflattened pond,
    a misplaced pin, or a hole in the data, e.g. Betsey X-7 sits just past the edge of a cropped tile). A-49 and
    A-38 find the same pond. Five lakes have no UGRC tile at all (D-20, Z-4, GR-116, G-77, G-98).
  - **Tiles** (`uv run scripts/lidar/tiles.py [--near <lake> <km>] [--pyramid-only]`): work unit is a z14 block;
    mosaic at 0.5 m (1 m upsampled) → hillshade → reproject → 256 z18 tiles; z17…z11 averaged from children.
    **Decision: z18 everywhere** (not just where the data is 0.5 m) to keep one code path. Greyscale JPEG q72 in
    `data/cache/lidar/tiles/shade/{z}/{x}/{y}.jpg`; `blocks/` holds done-markers, delete one to re-render it.
    Re-render is local and resumable. Loose files, no PMTiles: the Mini serves them straight from disk.
    Full run 2026-12-11: 2,377 blocks, 573,920 z18 tiles, ~767,000 tiles in all, 6.8 GB, about 30 minutes on
    6 cores. The z11 overview shows a few hairline gaps where surveys don't quite meet.
  - **Serving**: `scripts/edits_server.py` `GET /api/lidar/shade/{z}/{x}/{y}.jpg` (30-day cache header). The
    LaunchAgent was restarted 2026-12-11 so it is live at `http://olaf.local:8802` and
    `https://olaf.tail89dcea.ts.net:8443`.
  - **App** (`index.html`, `service-worker.js`): overlay "Lidar relief" on both maps, multiply over topo, plain
    blend over "Satellite (Esri)" so the strength slider cross-fades photo ⇄ bare earth; maps zoom to 20
    (overzoom); viewed tiles go in the persistent `uintas-tiles` store under a host-independent key; lidar and
    Esri are in the ⤓ offline downloader; shore-access bar in the lake modal. Off github.io the tiles only load
    when the phone can reach the Mini (tailnet), so offline use depends on the downloader until Phase 7.
  - **Not done / not checked**: colour (tinted) layer; a dedicated compare control in the lake modal; bulk
    offline download of lidar in a real browser; WebKit run of `tests/journal/run.sh`; anything on a real
    iPhone; `coverage.py --refresh` (USGS, now only a cross-check). `scripts/lidar_prototype/prototype_page.html`
    can be deleted now.
  - **Next**: Jed sanity-checks the shore thresholds against lakes he knows, then push. Phase 7 still needs
    Xcode, the Apple Developer Program and the Capacitor/Tauri choice. Phase 5 needs `/mcp` → cloudflare-bindings;
    the pyramid is several GB, so check it against R2's 10 GB free tier first.
- (2026-12-11, morning; Jed's requests after seeing it) **Pushed.** Added:
  - **Slope-angle layer** (`uv run scripts/lidar/tiles.py --layer slope` → `tiles/slope/`, served at
    `/api/lidar/slope/...`): slope of the 1 m grid, banded like CalTopo's (20/25/30/35/45/60°, colours in
    `tiles.SLOPE_BANDS`, mirrored in `index.html`), white below 20° so it multiplies over any basemap. z17 down.
    This is the answer to "steep ground facing the light looks benign in the hillshade". Overlay "Slope angle"
    with a legend; also in the offline downloader.
  - **"Lidar only" basemap**: the shade tiles with nothing blended in.
  - **"Sat ⇄ Lidar" button** on both maps: switches to Esri satellite + lidar overlay so the strength slider
    cross-fades them; tap again to go back to what was showing.
  - **Known data gaps**: white rectangles in the relief (e.g. ~1.5 × 3.5 km east of Wall Lake A-29) are real
    holes between the state surveys, not render bugs. USGS 3DEP 1 m covers the north and west slopes, so
    `fetch.dem` could fill those; not done.
  - Browser-probe gotcha: on `localhost` the app's sync fallback finds the live edits server at
    `localhost:8802`. A test harness must answer `/api/ping` itself and the probe must block `:8802`.
- (2026-12-11, later) **The "holes between surveys" were a placement bug, now fixed.** The UGRC index footprint is
  not where the raster is: at a project's edge the footprint is clipped to the survey boundary while the file is a
  whole grid cell (or the other way round), tile sizes vary inside a project (1, 1.5 and 2 km), and USFS R4 2023
  (218 tiles, 0.5 m, the newest) is in Conus Albers. The old code looked tiles up on a fixed grid by footprint
  corner, so every clipped edge tile and the whole Albers project were silently skipped. `ugrc.py` now records
  each downloaded raster's own extent in `data/cache/lidar/ugrc_rasters.json` (`ugrc.py --scan`, ~3 min, run it
  after any crawl) and places by that; Albers rasters are warped to UTM on read (agrees with the 2018 survey to
  ~0.1 m). `ugrc.tiles()` is now only the download list. Result: **all 738 placed lakes have lidar** (Betsey X-7
  and the five "uncovered" lakes included), and genuinely missing ground totals 0.18 km² across the range,
  largest piece ~175 m across. No USGS fill needed. Shore scores and both tile sets were redone.
  - Shore scores after the fix: 632 ok, 63 area_mismatch, 43 no_water (of 738).
  - **Shore-steepness layer** (`tiles.py --layer shore` → `tiles/shore/`, overlay "Shore steepness"): the
    prototype's coloured lake outlines, as tiles. Every flat water body in the DEM (not only lettered lakes) gets a
    ~7 m ring in the shore-access bar's colours, each shoreline pixel scored by `shore.shore_profile`. Tiles exist
    only where there is shoreline, so the set is small.
- **2026-12-11, terrain features** (Jed picked these from a brainstorm): `scripts/lidar/terrain.py --all` →
  `data/lidar_terrain.json` (per lake: outlet, up to 5 inlets, up to 3 flat spots, least-time route from the
  nearest OSM trail/road with its line); `--ponds` → `data/lidar_ponds.json` (flat water with no lake pin, above
  8,500 ft). Both ride in `lakes_data.json` (`lake.terrain`, top-level `ponds`) and `lake_search` (`offtrail_*`,
  `n_inlets`, `inlet_acres_max`, `outlet_side`, `flat_spots`). App: overlays "Inlets · camps · routes" (on by
  default, z13+) and "Unlettered ponds" (off by default, z12+), a terrain block in the lake modal, and "Where
  next" / "Progress" rows in the mission menu. The "where next" score lives in `lakes.rank_next` and
  `export_web_data.py` now imports `lakes.py` for it. Every number here is a first-guess model: the inlet
  threshold (5 acres), the flat-ground test, the walking-speed model and the score weights all want Jed's
  eye against lakes he knows.
- **2026-12-11, ice-off history**: `scripts/lidar/ice.py` reads Sentinel-2 L2A (Earth Search STAC, public COGs, no
  account) inside the lidar lake outlines: `--cells` (664 lakes with 4+ clean 10 m cells), `--fetch 2017 2026`
  (2,772 passes, Apr 20 - Aug 10, ~2 h, resumable; per-lake medians in gitignored `data/cache/ice/`), `--snotel`
  (daily SWE for the 28 Uinta stations), `--summarize` → `data/lake_iceoff.json` (655 lakes). Per-year date =
  midpoint of last clear ice and first clear open water, median ±8 days. Yearly medians track the snow record
  (2019 latest, 2018 and 2026 earliest). Each lake carries its lag behind the nearest station's melt-out, which is
  the hook for a live spring forecast and push ("--fetch <this year>" + "--summarize" on a schedule); not built.
  Thresholds (`OPEN_NIR`, `ICE_NIR`, `CLOUD_SWIR`) are eyeballed, not validated against a thaw Jed has seen.
