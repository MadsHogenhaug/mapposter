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

from .area import LARGE_FRAME_M, MAX_LAT, MIN_LAT, slug
from .core import PosterError, make_poster
from .layers import LAYERS, THEMES
from .render import SIZES_CM

PAGE = Path(__file__).with_name("web.html")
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
LABELS = {
    "sea": "Sea / ocean", "waterways": "Rivers & streams", "water": "Lakes",
    "pistes": "Ski slopes", "lifts": "Ski lifts",
}

MIN_RADIUS, MAX_RADIUS = 200, 50_000

JOBS = {}
JOB_QUEUE = queue.Queue()
JOBS_LOCK = threading.Lock()


def options():
    return {
        "groups": [{"name": g, "layers": [
            {"name": n, "label": LABELS.get(n, n.capitalize()),
             "description": LAYERS[n].description} for n in names]}
            for g, names in GROUPS],
        "themes": {name: list(t.layers) for name, t in THEMES.items()},
        "sizes": list(SIZES_CM),
        "radius": [MIN_RADIUS, MAX_RADIUS],
    }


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
    theme = body.get("theme") or "default"
    if not isinstance(theme, str) or theme not in THEMES:
        raise PosterError(f"theme must be one of {', '.join(THEMES)}")
    size = body.get("size", "30x40")
    if size not in SIZES_CM:
        raise PosterError(f"size must be one of {', '.join(SIZES_CM)}")
    orientation = body.get("orientation", "portrait")
    if orientation not in ("portrait", "landscape"):
        raise PosterError("orientation must be portrait or landscape")

    marker = None
    if body.get("marker_lat") not in (None, "") or body.get("marker_lon") not in (None, ""):
        marker = (_number(body, "marker_lat", -90, 90), _number(body, "marker_lon", -180, 180))

    title = str(body.get("title", "")).strip()[:60]
    subtitle = str(body.get("subtitle", "")).strip()[:80]
    return dict(center=(lat, lon), radius=radius, only=layers, theme=theme, size=size,
                orientation=orientation, title=title, subtitle=subtitle,
                no_coords=not body.get("coords", True), legend=bool(body.get("legend")),
                marker=marker, preview=body.get("quality", "preview") != "print")


# --- jobs ---------------------------------------------------------------------

def new_job(kwargs):
    job_id = uuid.uuid4().hex[:10]
    stem = f"{slug(kwargs['title'] or 'poster')}_{kwargs['size']}_{job_id}"
    kwargs["out"] = str(OUT_DIR / stem)
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "queued", "log": [], "files": [], "error": None,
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
            _update(job_id, status="error", error=str(e))
        except Exception as e:  # network trouble, bad data: show it on the page
            traceback.print_exc()
            _update(job_id, status="error", error=f"{type(e).__name__}: {e}")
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
        path = self.path.split("?", 1)[0]
        if path == "/":
            return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        if path == "/api/options":
            return self._send(200, options())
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
            return self._send(200, file.read_bytes(), CONTENT_TYPES[ext],
                              {"Content-Disposition": f'inline; filename="{name}"'})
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
        except (PosterError, ValueError) as e:
            return self._send(400, {"error": str(e)})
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
