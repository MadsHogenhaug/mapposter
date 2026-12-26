"""The web page's server: no network."""

import http.client
import json
import re
import threading

import pytest

from mapposter import web
from mapposter.core import PosterError, layers_for
from mapposter.layers import LAYERS
from mapposter.web import GROUPS, NOT_ON_PAGE, SAFE_NAME, options, poster_args

GOOD = {"lat": "47.2182", "lon": "11.9", "radius": "3000", "layers": ["forest", "pistes"],
        "title": "Hainzenberg", "subtitle": "", "size": "30x40", "orientation": "portrait",
        "coords": True, "legend": True, "quality": "preview"}


def test_good_request():
    args = poster_args(GOOD)
    assert args["center"] == (47.2182, 11.9)
    assert args["radius"] == 3000
    assert args["only"] == ["forest", "pistes"]
    assert args["preview"] is True and args["legend"] is True and args["no_coords"] is False
    assert args["marker"] is None


def test_print_quality_and_marker():
    args = poster_args({**GOOD, "quality": "print", "marker_lat": "47.23", "marker_lon": "11.89"})
    assert args["preview"] is False
    assert args["marker"] == (47.23, 11.89)


@pytest.mark.parametrize("change, message", [
    ({"lat": "95"}, "lat must be between"),
    ({"lon": ""}, "lon is missing"),
    ({"radius": "abc"}, "radius must be a number"),
    ({"radius": "100"}, "radius must be between"),
    ({"layers": []}, "at least one"),
    ({"layers": ["forest", "lava"]}, "Unknown layer"),
    ({"layers": ["boundary"]}, "Unknown layer"),
    ({"radius": "20000", "layers": ["roads", "buildings", "paths"]}, "too big to show buildings and paths"),
    ({"theme": "nope"}, "theme must be one of"),
    ({"theme": ["ski"]}, "theme must be one of"),
    ({"palette": "pink"}, "palette must be one of"),
    ({"font": "../x"}, "font must be one of"),
    ({"language": ["da"]}, "language must be one of"),
    ({"size": "1x1"}, "size must be one of"),
    ({"orientation": "sideways"}, "orientation"),
    ({"marker_lat": "47.2", "marker_lon": ""}, "marker_lon is missing"),
])
def test_bad_requests(change, message):
    with pytest.raises(PosterError, match=message):
        poster_args({**GOOD, **change})


def test_big_map_without_dense_layers_is_fine():
    assert poster_args({**GOOD, "radius": "20000", "layers": ["roads"]})["radius"] == 20000


def test_theme_look_reaches_the_poster():
    args = poster_args({**GOOD, "layers": ["paths"], "theme": "hiking"})
    assert layers_for(theme=args["theme"], only=args["only"])[0].width == 0.6
    assert layers_for(only=["paths"])[0].width == LAYERS["paths"].width


def test_every_layer_is_on_the_page_once():
    grouped = [n for _, names in GROUPS for n in names]
    assert sorted([*grouped, *NOT_ON_PAGE]) == sorted(LAYERS)
    assert len(options()["groups"]) == len(GROUPS)


@pytest.mark.parametrize("name, ok", [
    ("hainzenberg_30x40_ab12.png", True), ("x.pdf", True),
    ("../secret.png", False), ("a/b.png", False), ("x.txt", False), ("", False),
])
def test_file_names(name, ok):
    assert bool(SAFE_NAME.match(name)) is ok


def test_layers_for_only_keeps_order_and_dedupes():
    assert [lyr.name for lyr in layers_for(only=["roads", "forest", "roads"])] == ["roads", "forest"]
    with pytest.raises(PosterError):
        layers_for(only=["nope"])


# --- what the page asks for ------------------------------------------------------------

@pytest.fixture
def ask():
    """ask(address) -> (status, headers, body) from a real server on a free port."""
    server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def get(address):
        con = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        con.request("GET", address)
        answer = con.getresponse()
        return answer.status, answer.headers, answer.read()

    yield get
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("address, kind", [
    ("/", "text/html"), ("/app.js", "text/javascript"), ("/map.js", "text/javascript"),
    ("/style.css", "text/css"), ("/vendor/maplibre-gl.mjs", "text/javascript"),
    ("/i18n/en.json", "application/json"), ("/fonts/DejaVuSans.ttf", "font/ttf"),
])
def test_page_files(ask, address, kind):
    status, headers, body = ask(address)
    assert status == 200 and headers["Content-Type"].startswith(kind) and body


@pytest.mark.parametrize("address", ["/web.py", "/../web.py", "/%2e%2e/web.py", "/vendor/", "/index.html"])
def test_nothing_else_is_served(ask, address):
    assert ask(address)[0] == 404


def test_lookups_without_local_data(ask, monkeypatch):
    monkeypatch.delenv("MAPPOSTER_DATA", raising=False)
    assert json.loads(ask("/api/options")[2])["local"] is False
    assert json.loads(ask("/api/coverage")[2]) == {"countries": [], "borders": []}
    assert json.loads(ask("/api/places?q=ribe")[2]) == {"places": []}
    assert json.loads(ask("/api/ski?bbox=11,47,12,48")[2])["features"] == []


@pytest.mark.parametrize("bbox", ["", "1,2,3", "a,b,c,d", "12,47,11,48", "0,0,90,80", "nan,1,2,3"])
def test_bad_ski_area(ask, bbox):
    assert ask(f"/api/ski?bbox={bbox}")[0] == 400


def test_download_name(ask, monkeypatch, tmp_path):
    monkeypatch.setattr(web, "OUT_DIR", tmp_path)
    (tmp_path / "ribe_30x40_0123456789.pdf").write_bytes(b"pdf")
    shown, saved = ask("/files/ribe_30x40_0123456789.pdf"), ask("/files/ribe_30x40_0123456789.pdf?download")
    assert shown[1]["Content-Disposition"].startswith("inline")
    assert saved[1]["Content-Disposition"] == 'attachment; filename="ribe_30x40.pdf"'


def test_every_text_exists_in_every_language():
    page = (web.WEB_DIR / "index.html").read_text()
    code = (web.WEB_DIR / "app.js").read_text()
    used = set(re.findall(r'data-t(?:-\w+)?="(\w+)"', page)) | set(re.findall(r'\bt\("([\w.]+)"', code))
    for kind, names in {
        "theme": options()["themes"], "palette": options()["palettes"], "font": options()["fonts"],
        "layer": [n for _, names in GROUPS for n in names], "group": [g for g, _ in GROUPS],
        "level": web.LEGEND_WORDS, "country": ["denmark", "austria"],
        "error": ["other", "letters", "marker", "place", "busy", "data", "outside", "nothing"],
    }.items():
        used |= {f"{kind}.{name}" for name in names}
    english = web.LANGUAGES["en"]
    for words in web.LANGUAGES.values():
        assert used <= set(words) and set(words) == set(english)
        for key, text in words.items():      # the same blanks to fill in
            assert set(re.findall(r"{\w+}", text)) == set(re.findall(r"{\w+}", english[key])), key


def test_look_and_language_reach_the_poster():
    args = poster_args({**GOOD, "palette": "night", "font": "Bebas Neue", "language": "da"})
    assert (args["palette"], args["font"]) == ("night", "Bebas Neue")
    assert args["words"] == {"Easy": "Let", "Intermediate": "Mellem", "Advanced": "Svær", "Lift": "Lift"}


def test_errors_carry_a_code(monkeypatch):
    def broken(**kwargs):
        raise PosterError("no 東", "letters", letters="東")

    monkeypatch.setattr(web, "make_poster", broken)
    monkeypatch.setattr(web, "JOBS", {})
    job = web.new_job(poster_args(GOOD))
    threading.Thread(target=web.worker, daemon=True).start()
    web.JOB_QUEUE.join()
    view = web.job_view(job)
    assert (view["status"], view["code"], view["values"]) == ("error", "letters", {"letters": "東"})


def test_live_map_knows_every_layer():
    code = (web.WEB_DIR / "map.js").read_text()
    for name in (n for _, names in GROUPS for n in names):
        assert re.search(rf'^  {name}: \[|name === "{name}"', code, re.M), name
