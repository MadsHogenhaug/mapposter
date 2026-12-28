# mapposter

Command-line tool (`poster`) and local web page (`poster-web`) that make print-ready
map posters of any place from OpenStreetMap data. Started as a one-off Hainzenberg
poster script (`hainzenberg_poster.py`, kept for reference); now a general tool.
Usage, options and setup: see README.md.

## Rules

- **Personal project.** The only remote is the owner's personal GitHub
  (`origin` = github.com/MadsHogenhaug/mapposter, **public**: everything committed
  is visible to anyone, so keep personal and work details out). Pushes go over SSH with a
  key used by this repo only (`core.sshCommand` in the repo's local git config). Never
  push with, or add, any other account or remote, and don't use the `gh` CLI here: it
  may be signed in to a different account. Commits use the owner's GitHub
  noreply address (`git config --local user.email`), never a real email address.
- Code, help text and docs are in English.

## Structure

- `mapposter/core.py`: `make_poster()`, the whole flow (lookup -> orientation -> frame ->
  layer selection -> fetch -> render), shared by the CLI and the web page. User errors
  raise `PosterError`, whose `code` picks the page's translated text (`error.<code>`); progress goes to a `log` callback.
- `mapposter/cli.py`: the `poster` command; parses arguments, calls `make_poster`.
- `mapposter/web/`: the page, plain HTML/CSS/JavaScript without a build step. `app.js`
  keeps the design (in the address after `#`), `map.js` draws the live map with MapLibre
  (in `vendor/`) on OpenFreeMap tiles, `i18n/` has every text, one file
  per language with the same keys (a test checks this); a new file is a new language. Colours, line widths and
  page proportions come from `/api/options`, so change them in Python only. `PARTS` in
  `map.js` says which background features each layer is; a new layer needs an entry.
- `mapposter/web/designs/<name>/`: a look for the page, at `/<name>`: its own `index.html` and
  `style.css`, sharing `app.js`, which finds everything by id. `MAIN_DESIGN` in web.py is the one at
  `/`. Only `notebook` is here; other looks that were tried are not in this repository.
- `mapposter/web/frame.js`: the frame around the poster, to scale (cm). For looking at only: never sent
  to the server or printed. Types and colours are `FRAMES` in web.py. A design offers it by having
  `#frames`, `#finishes` and `#finishName`; `notebook` does.
- `mapposter/places.py`: search-as-you-type in the `places.parquet` files of the local
  data. (The public Nominatim server forbids that.)
- `mapposter/web.py`: `poster-web`, a standard-library HTTP server on 127.0.0.1:8765. `POST /api/render` validates (`poster_args`) and queues a job; one
  worker thread renders jobs in turn (osmnx/matplotlib aren't thread-safe); the page
  polls `GET /api/jobs/<id>`; files are served from `out/web/` by safe name only.
  `GROUPS`/`LABELS` in web.py decide how layers appear on the page; a new layer must
  be added to `GROUPS`, or to `NOT_ON_PAGE` (a test checks this). `/api/ski` returns slopes and
  lifts for the live map, which the background tiles lack. The page sends the last
  theme clicked along with the ticked layers, so theme looks (hiking's paths) apply.
- `mapposter/area.py`: Nominatim lookup (`ox.geocode_to_gdf`), default title/subtitle,
  the `Frame` (a rectangle in a projection centred on the poster) and how it is chosen (`make_frame`).
- `mapposter/fonts/`: fonts for title and subtitle (OFL, licences beside them); every
  `.ttf` there is offered on the page, and needs a `font.<family>` text. Small lines and
  missing letters use DejaVu Sans.
- `mapposter/layers.py`: palettes, the `Layer` registry (`LAYERS`), custom drawing for
  waterways/roads/pistes/lifts, `THEMES`, `select_layers`.
- `mapposter/render.py`: page layout, one combined Overpass fetch split per layer,
  drawing, text block, legend, saving.
- `mapposter/overpass.py`: replaces osmnx's `_overpass._overpass_request` (via
  `install()`, called in render.py) with fallback across public servers. osmnx's own
  version retries a busy server every 55 s forever; this one checks the cache for every
  server, skips busy/broken servers at once (429/502/503/504, HTML error pages, error
  remarks, timeouts), pauses only after all fail, gives up after 3 rounds
  (`ServersBusy` -> `PosterError`). Relies on an osmnx private function: re-check it
  when upgrading osmnx.
- `mapposter/local_data.py`: used instead of Overpass when `MAPPOSTER_DATA` names
  `osm-pipeline`'s data folder. Reads the version each country's `latest.json` points to
  with DuckDB (optional extra `local`) and returns the same kind of table as osmnx.
  Problems raise `LocalDataError` -> `PosterError`. Each version has a `border.geojson`:
  maps mostly outside all borders are refused, and a map across a border between two
  countries is joined from both.
- `mapposter/contours.py`: contour lines from `data/<country>/heights/heights.parquet`
  (`osm-pipeline heights`). `make()` serves the poster and the live map (`/api/contours`), so
  both show the same lines; smoothing, the automatic step and the 200 m rule are there. Not
  a `Layer`: those come from OpenStreetMap tags.
- `mapposter/sea.py`: sea polygons from coastline lines (land left, water right;
  pieces of the frame are classified by votes from both sides of every segment). Islands
  can arrive as Polygons (osmnx does that when they have a second tag like place=island).
- `tests/`: no network. `test_poster.py` makes whole posters from a made-up Overpass
  answer and checks colours, texts and files; the rest is pure logic and request
  validation. Run `pytest`.

## Decisions

- Overpass stays the default; local data is opt-in and covers only a few countries. A layer that
  needs a new tag name also needs it in `TAG_KEYS` in osm-pipeline.
- Contour lines are drawn by themselves only where the map rises more than 200 m
  (`AUTO_RELIEF`): in flat Denmark they looked wrong. They can be turned on anywhere. Such posters
  also print `contours.CREDIT`, as the height licences ask; no option to turn that off.
- osmnx 2.x + matplotlib directly; prettymaps was rejected (old numpy pin, heavy deps).
- Everything is fetched with `features_from_polygon` in **one** request (tags merged
  with `merge_tags`, split back with `match_tags`). Per-layer requests each waited
  minutes for a slot on the public Overpass server. `merge_tags` sorts keys so the same
  layers in any order make the same query, and so hit the cache.
- Server order: overpass-api.de first (fresh data, often at capacity), then mirrors
  (private.coffee, kumi.systems: data can be months old; maps.mail.ru: current).
- Roads are plain OSM ways, not an osmnx road graph, so roads/paths/rail are separate
  layers.
- Framing fits the official boundary by default; centre + radius overrides and is the
  fallback when there is no boundary.
- Every theme with water also has `sea` (except ski): OSM has the open sea only as
  coastline, so without it harbours and coasts stay blank.
- Limits live in area.py (`check_frame`, `local_crs`): 150 km, 80° S to 84° N, no crossing
  of the 180° line. They raise `UnsupportedPlace` -> `PosterError`.
- `requirements.lock` pins what the tests ran with; `.github/workflows/tests.yml` uses it.
- Every poster prints `CREDIT` (render.py): the ODbL requires the OpenStreetMap credit and
  its address. There is no option to turn it off.
- Unused tags are dropped before osmnx builds its table (`trim_tags` in overpass.py): one
  column per tag name cost ~800 MB for a city. The cache still holds every tag.
- matplotlib 3.11 is the minimum: 3.10 draws Arabic titles backwards.
- Cache: `~/.cache/mapposter` (not `./cache`), so it works from any folder.

## Adding a layer

1. Add a `Layer(...)` to `_LAYER_LIST` in `layers.py`: name, description, OSM tags,
   `"area"` or `"line"`, palette key, width, zorder. Mark it `dense=True` if it should
   be dropped on frames over 25 km.
2. Add its colour to every palette in `PALETTES` if it needs a new one.
3. For special drawing, give it `draw=` (signature `draw(ax, gdf, layer, pal, s)`;
   `s` scales widths with poster size) and optionally `legend=`. If it reads a tag that
   isn't in the layer's `tags`, name it in `draw_tags=`, or it is dropped.
4. Add it to any themes that should include it.
5. Add it to `GROUPS` in `web.py` (and `LABELS` if its name isn't a good label), to
   `PARTS` in `web/map.js`, and as `layer.<name>` in every `web/i18n/` file.

## Not done yet (ideas)

Text labels on the map, hillshade, hosting the page.
