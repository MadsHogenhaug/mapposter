"""A small local web page for making posters: `poster-web`, then open
http://localhost:8765.

Standard library only. Renders run one at a time in a background thread
(osmnx and matplotlib are not safe to run in parallel, and the public
Overpass server limits requests anyway); the page polls for progress.
"""

import argparse
import json
import queue
import re
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import shapely

from . import contours, local_data, places
from .area import LARGE_FRAME_M, MAX_LAT, MIN_LAT, slug
from .core import PosterError, make_poster
from .layers import (
    LAYERS,
    LIFT_TYPES,
    PALETTES,
    PISTE_LABELS,
    ROAD_STYLES,
    THEMES,
    WATERWAY_WIDTHS,
    piste_levels,
)
from .render import (
    CREDIT,
    CREDIT_GAP,
    DIVIDER_AT,
    DIVIDER_HALF,
    FALLBACK_FONT,
    FONTS,
    SIDE_MARGIN,
    SIZES_CM,
    TEXT_BAND,
    TEXT_LINES,
)

WEB_DIR = Path(__file__).with_name("web")
STATIC_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
                ".json": "application/json", ".ttf": "font/ttf", ".jpg": "image/jpeg"}
# Only these files are served: {address: file}. Listed once, at the start.
STATIC = {f"/{p.relative_to(WEB_DIR).as_posix()}": p
          for p in sorted(WEB_DIR.rglob("*")) if p.suffix in STATIC_TYPES}
# The page can have several looks: designs/<name>/index.html is at /<name>.
DESIGNS = {p.parent.name: p for p in WEB_DIR.glob("designs/*/index.html")}
for _name, _file in DESIGNS.items():
    STATIC[f"/{_name}"] = STATIC.pop(f"/designs/{_name}/index.html")
MAIN_DESIGN = "notebook"                             # the one that opens at the plain address
STATIC["/"] = STATIC[f"/{MAIN_DESIGN}"]
STATIC |= {f"/fonts/{file.name}": file for file in FONTS.values()}
# Frames the page can show around the poster: width in cm and the colours each type comes in.
# Only for looking at, never printed. A new name needs a text in web/i18n/; frame.js draws them.
FRAMES = {
    "wood": {"width": 2.0, "finishes": {"oak": "#c79f6e", "walnut": "#6f4a33", "whitewashed": "#e3d8c6", "blackwood": "#2d2926"}},
    "metal": {"width": 1.1, "finishes": {"black": "#26272a", "silver": "#b4b8bc", "brass": "#bd9a55", "copper": "#b5775a"}},
    "painted": {"width": 2.8, "finishes": {"white": "#f3f1ec", "black": "#26272a", "green": "#3f5f4d", "blue": "#2f4c6b"}},
    "hanger": {"width": 2.0, "finishes": {"oak": "#c79f6e", "walnut": "#6f4a33", "white": "#f3f1ec", "black": "#26272a"}},
}
LANGUAGES = {p.stem: json.loads(p.read_text()) for p in sorted((WEB_DIR / "i18n").glob("*.json"))}
OUT_DIR = Path("out/web")

# How the layers are grouped on the page (every layer must appear once, or be in
# NOT_ON_PAGE).
GROUPS = [
    ("Land", ["forest", "meadow", "farmland", "parks", "wetland", "beach", "rock", "glacier"]),
    ("Water", ["sea", "water", "waterways"]),
    ("Getting around", ["roads", "paths", "rail"]),
    ("Built", ["buildings"]),
    ("Skiing", ["pistes", "lifts"]),
]
NOT_ON_PAGE = {"boundary"}   # needs a place name, and the page only has coordinates
LABELS = {      # for error messages; the page has its own names, in web/i18n/
    "sea": "Sea / ocean", "waterways": "Rivers & streams", "water": "Lakes",
    "pistes": "Ski slopes", "lifts": "Ski lifts",
}

LEGEND_WORDS = {**PISTE_LABELS, "lift": "Lift"}   # {the page's name: the poster's word}

MIN_RADIUS, MAX_RADIUS = 200, 50_000

JOBS = {}
JOB_QUEUE = queue.Queue()
JOBS_LOCK = threading.Lock()


def options():
    """What the page needs to know. The live map draws with the same colours, widths and
    proportions as the poster, so they all come from here."""
    return {
        "groups": [{"name": g, "layers": names} for g, names in GROUPS],
        "layers": {name: {"color": lyr.color, "width": lyr.width, "zorder": lyr.zorder,
                          "dense": lyr.dense} for name, lyr in LAYERS.items()},
        "themes": {name: {"layers": list(t.layers), "overrides": t.overrides}
                   for name, t in THEMES.items()},
        "palettes": PALETTES,
        "fonts": {name: f"/fonts/{file.name}" for name, file in FONTS.items()},
        "fallbackFont": FALLBACK_FONT,
        "languages": {code: words["language"] for code, words in LANGUAGES.items()},
        "roads": ROAD_STYLES, "waterways": WATERWAY_WIDTHS,
        "sizes": SIZES_CM, "frames": FRAMES,
        "sheet": {"margin": SIDE_MARGIN, "band": TEXT_BAND, "lines": TEXT_LINES,
                  "divider": [DIVIDER_AT, DIVIDER_HALF], "credit": CREDIT},
        "contours": {**contours.STYLE, "steps": contours.STEPS, "limit": contours.AUTO_RELIEF, "credit": CREDIT_GAP + contours.CREDIT,
                     "available": bool(contours.files(local_data.folder()))},
        "radius": [MIN_RADIUS, MAX_RADIUS],
        "large": LARGE_FRAME_M,
        "maxOutside": local_data.MAX_OUTSIDE,
        "local": local_data.folder() is not None,
    }


def coverage():
    """Where there is map data: the countries' names and their borders as GeoJSON."""
    data = local_data.folder()
    found = local_data.countries(data) if data else []
    return {"countries": [c.key for c in found],
            "borders": [json.loads(shapely.to_geojson(c.border)) for c in found]}


SKI_TAGS = {"piste:type": "downhill", "aerialway": LIFT_TYPES}


def _bbox(text):
    """"west,south,east,north" -> four numbers."""
    try:
        west, south, east, north = map(float, text.split(","))
    except ValueError:
        raise PosterError("bbox must be west,south,east,north") from None
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90
            and east - west <= 5 and north - south <= 3):
        raise PosterError("bbox is empty or too big")
    return west, south, east, north


def ski(bbox):
    """Slopes and lifts inside "west,south,east,north", which the background map lacks."""
    west, south, east, north = _bbox(bbox)
    features, data = [], local_data.folder()
    if data:
        try:
            found = local_data.fetch(data, shapely.box(west, south, east, north), SKI_TAGS,
                                     ("piste:difficulty",), log=lambda line: None)
        except local_data.LocalDataError:      # mostly outside the data: nothing to show
            found = None
        if found is not None and len(found):
            found["level"] = piste_levels(found).where(found["aerialway"].isna(), "lift")
            shapes = shapely.set_precision(found.geometry.values, 0.00001, mode="pointwise")
            features = [{"type": "Feature", "properties": {"level": level},
                         "geometry": json.loads(shapely.to_geojson(shape))}
                        for level, shape in zip(found["level"], shapes)
                        if shape.geom_type != "Point"]
    return {"type": "FeatureCollection", "features": features}


def contour_lines(query):
    """Contour lines for the live map: the same as the poster will have."""
    ask = {key: values[0] for key, values in query.items()}
    found = contours.make(local_data.folder(), _bbox(ask.get("bbox", "")), **contour_args(ask))
    if found is None:
        return {"available": False}
    kinds = {heavy: shapely.set_precision(
        shapely.MultiLineString([line for kind, line in found.lines if kind == heavy]),
        0.00001, mode="pointwise") for heavy in (False, True)}
    return {"available": True, "relief": round(found.relief), "auto": found.auto,
            "shown": found.shown, "step": found.step, "closest": found.closest,
            "lines": {"type": "FeatureCollection", "features": [
                {"type": "Feature", "properties": {"heavy": heavy},
                 "geometry": json.loads(shapely.to_geojson(shape))} for heavy, shape in kinds.items()]}}


def _number(body, key, lo, hi, required=True):
    value = body.get(key)
    if value in (None, ""):
        if required:
            raise PosterError(f"{key} is missing")
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise PosterError(f"{key} must be a number") from None
    if not lo <= value <= hi:
        raise PosterError(f"{key} must be between {lo:g} and {hi:g}")
    return value


def _choice(body, key, default, allowed):
    value = body.get(key) or default
    if not isinstance(value, str) or value not in allowed:
        raise PosterError(f"{key} must be one of {', '.join(allowed)}")
    return value


def contour_args(body):
    return {"show": _choice(body, "contours", "auto", contours.SHOW),
            "step": _number(body, "every", 1, 1000, required=False)}


def poster_args(body):
    """Validate the page's JSON request and turn it into make_poster arguments."""
    lat = _number(body, "lat", MIN_LAT, MAX_LAT)
    lon = _number(body, "lon", -180, 180)
    radius = _number(body, "radius", MIN_RADIUS, MAX_RADIUS)
    layers = body.get("layers") or []
    if not isinstance(layers, list) or not all(isinstance(n, str) for n in layers):
        raise PosterError("layers must be a list of names")
    if not layers:
        raise PosterError("Pick at least one thing to show")
    unknown = [n for n in layers if n not in LAYERS or n in NOT_ON_PAGE]
    if unknown:
        raise PosterError(f"Unknown layer(s): {', '.join(unknown)}")
    dense = [LABELS.get(n, n).lower() for n in layers if LAYERS[n].dense]
    if 2 * radius > LARGE_FRAME_M and dense:
        raise PosterError(f"The map is over {LARGE_FRAME_M / 1000:.0f} km wide, too big to show "
                          f"{' and '.join(dense)}. Untick them, or use a smaller radius.")
    theme = _choice(body, "theme", "default", THEMES)
    size = _choice(body, "size", "30x40", SIZES_CM)
    orientation = _choice(body, "orientation", "portrait", ("portrait", "landscape"))
    palette = _choice(body, "palette", "cream", PALETTES)
    font = _choice(body, "font", FALLBACK_FONT, FONTS)
    words = LANGUAGES[_choice(body, "language", "en", LANGUAGES)]

    heights = contour_args(body)

    marker = None
    if body.get("marker_lat") not in (None, "") or body.get("marker_lon") not in (None, ""):
        marker = (_number(body, "marker_lat", -90, 90), _number(body, "marker_lon", -180, 180))

    title = str(body.get("title", "")).strip()[:60]
    subtitle = str(body.get("subtitle", "")).strip()[:80]
    return dict(center=(lat, lon), radius=radius, only=layers, theme=theme, size=size,
                orientation=orientation, title=title, subtitle=subtitle,
                no_coords=not body.get("coords", True), legend=bool(body.get("legend")),
                contours=heights["show"], contour_step=heights["step"],
                marker=marker, palette=palette, font=font,
                words={english: words[f"level.{key}"] for key, english in LEGEND_WORDS.items()},
                preview=body.get("quality", "preview") != "print")


# --- jobs ---------------------------------------------------------------------

def new_job(kwargs):
    job_id = uuid.uuid4().hex[:10]
    stem = f"{slug(kwargs['title'] or 'poster')}_{kwargs['size']}_{job_id}"
    kwargs["out"] = str(OUT_DIR / stem)
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "queued", "log": [], "files": [], "error": None, "code": None, "values": {},
                        "started": None, "finished": None}
    JOB_QUEUE.put((job_id, kwargs))
    return job_id


def _update(job_id, **changes):
    with JOBS_LOCK:
        JOBS[job_id].update(changes)


def worker():
    while True:
        job_id, kwargs = JOB_QUEUE.get()

        def log(line, job_id=job_id):
            with JOBS_LOCK:
                JOBS[job_id]["log"].append(line)
            print(f"[{job_id}] {line}", flush=True)

        _update(job_id, status="running", started=time.time())
        try:
            files = make_poster(log=log, **kwargs)
            _update(job_id, status="done", files=[Path(f).name for f in files])
        except PosterError as e:
            _update(job_id, status="error", error=str(e), code=e.code, values=e.values)
        except Exception as e:  # network trouble, bad data: details in the terminal
            traceback.print_exc()
            _update(job_id, status="error", error=f"{type(e).__name__}: {e}", code="other")
        finally:
            _update(job_id, finished=time.time())
            JOB_QUEUE.task_done()


def job_view(job_id):
    with JOBS_LOCK:
        job = dict(JOBS[job_id])
        job["log"] = list(job["log"])
        # jobs are kept in creation order, so the busy ones before this one are ahead of it
        ahead = 0
        for other_id, other in JOBS.items():
            if other_id == job_id:
                break
            ahead += other["status"] in ("queued", "running")
    job["ahead"] = ahead if job["status"] == "queued" else 0
    start = job["started"]
    job["elapsed"] = round((job["finished"] or time.time()) - start) if start else 0
    job["files"] = [{"name": f, "url": f"/files/{f}"} for f in job["files"]]
    return job


# --- HTTP ---------------------------------------------------------------------

SAFE_NAME = re.compile(r"^[A-Za-z0-9_.-]+\.(png|pdf)$")
CONTENT_TYPES = {"png": "image/png", "pdf": "application/pdf"}


class Handler(BaseHTTPRequestHandler):
    server_version = "mapposter"

    def log_message(self, fmt, *args):  # keep the terminal quiet while the page polls
        pass

    def _send(self, status, body, content_type="application/json", headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        address = urlsplit(self.path)
        path, query = address.path, parse_qs(address.query, keep_blank_values=True)
        if path in STATIC:
            file = STATIC[path]
            return self._send(200, file.read_bytes(), STATIC_TYPES[file.suffix])
        lookups = {"/api/options": options, "/api/coverage": coverage,
                   "/api/places": lambda: {"places": places.search(query.get("q", [""])[0])},
                   "/api/contours": lambda: contour_lines(query),
                   "/api/ski": lambda: ski(query.get("bbox", [""])[0])}
        if path in lookups:
            try:
                return self._send(200, lookups[path]())
            except (PosterError, local_data.LocalDataError) as e:
                return self._send(400, {"error": str(e)})
        if path.startswith("/api/jobs/"):
            job_id = path.rsplit("/", 1)[-1]
            if job_id not in JOBS:
                return self._send(404, {"error": "no such job"})
            return self._send(200, job_view(job_id))
        if path.startswith("/files/"):
            name = path.rsplit("/", 1)[-1]
            file = OUT_DIR / name
            if not SAFE_NAME.match(name) or not file.is_file():
                return self._send(404, {"error": "no such file"})
            ext = name.rsplit(".", 1)[-1]
            how = "attachment" if "download" in query else "inline"
            nice = re.sub(r"_[0-9a-f]{10}(?=[_.])", "", name)     # without the job's number
            return self._send(200, file.read_bytes(), CONTENT_TYPES[ext],
                              {"Content-Disposition": f'{how}; filename="{nice}"'})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/api/render":
            return self._send(404, {"error": "not found"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(min(length, 100_000)) or b"{}")
            if not isinstance(body, dict):
                raise PosterError("expected a JSON object")
            job_id = new_job(poster_args(body))
        except json.JSONDecodeError:
            return self._send(400, {"error": "the request body must be JSON"})
        except PosterError as e:
            return self._send(400, {"error": str(e), "code": e.code, "values": e.values})
        except ValueError as e:
            return self._send(400, {"error": str(e), "code": "other"})
        self._send(202, {"job": job_id})


def main(argv=None):
    p = argparse.ArgumentParser(prog="poster-web", description="Local web page for posters.")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--host", default="127.0.0.1",
                   help="Address to listen on (default 127.0.0.1: this machine only)")
    args = p.parse_args(argv)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=worker, daemon=True).start()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Poster page: http://localhost:{args.port}   (Ctrl+C to stop)", flush=True)
    print(f"Files are saved in {OUT_DIR.resolve()}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
