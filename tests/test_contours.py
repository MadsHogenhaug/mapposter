"""Contour lines, from a made-up mountain: no network."""

import io
import json
import math
from types import SimpleNamespace

import duckdb
import numpy as np
import pytest
import shapely
from matplotlib.colors import to_rgb
from PIL import Image

from mapposter import contours, core, local_data, render, web
from mapposter.core import PosterError
from mapposter.layers import PALETTES

LAT, LON = 47.2, 11.9
AREA = (LON - 0.05, LAT - 0.035, LON + 0.05, LAT + 0.035)       # about 7.6 x 7.8 km


def encode(metres):
    value = metres + 32768
    rgb = np.stack([value // 256, value % 256, (value % 1) * 256], axis=-1).astype("uint8")
    out = io.BytesIO()
    Image.fromarray(rgb).save(out, "WEBP", lossless=True)
    return out.getvalue()


@pytest.fixture
def land(tmp_path, monkeypatch):
    """land(top, foot) makes a round mountain in the middle of AREA, 3 km from top to foot."""
    def make(top, foot, only=lambda zoom, x, y: True):
        folder = tmp_path / "heights.parquet"
        rows = []
        for zoom in contours.ZOOMS:
            (px, py), size = contours._pixels(LON, LAT, zoom), contours.SIDE
            metres = 40075016.7 * math.cos(math.radians(LAT)) / (size * 2 ** zoom)
            for x in range(int(px) // size - 1, int(px) // size + 2):
                for y in range(int(py) // size - 1, int(py) // size + 2):
                    if not only(zoom, x, y):
                        continue
                    away = np.hypot(x * size + np.arange(size)[None] + .5 - px,
                                    y * size + np.arange(size)[:, None] + .5 - py) * metres
                    rows.append((zoom, x, y, encode(foot + (top - foot) * np.clip(1 - away / 3000, 0, 1))))
        con = duckdb.connect()
        con.execute("CREATE TABLE t (z TINYINT, x INT, y INT, tile BLOB)")
        con.executemany("INSERT INTO t VALUES (?, ?, ?, ?)", rows)
        con.execute(f"COPY t TO '{folder}' (FORMAT parquet)")
        monkeypatch.setattr(contours, "files", lambda data: [folder])
        monkeypatch.setattr(local_data, "folder", lambda: tmp_path)
        return folder
    return make


def test_lines_are_where_the_heights_are(land):
    land(1490, 510)
    found = contours.make("data", AREA, "on", 100)
    assert found.relief == pytest.approx(980, abs=20) and found.step == 100
    middle = [line for _, line in found.lines if line.is_ring]
    # 1000 m is halfway down the slope: 1.5 km from the top, all the way round
    away = sorted(np.hypot((shapely.get_coordinates(line)[:, 0] - LON) * 75720,
                           (shapely.get_coordinates(line)[:, 1] - LAT) * 111200).mean() for line in middle)
    assert len(away) == 9                               # 600 to 1400 m
    assert min(abs(a - 1500) for a in away) < 25
    heavy = [line for thick, line in found.lines if thick]
    assert len(heavy) == 1                              # only 1000 m


@pytest.mark.parametrize("top, auto", [(690, False), (720, True)])
def test_automatic_from_200_metres(land, top, auto):
    land(top, 500)
    found = contours.make("data", AREA)
    assert (found.auto, found.shown, bool(found.lines)) == (auto, auto, auto)
    assert contours.make("data", AREA, "on").lines
    off = contours.make("data", AREA, "off")
    assert off.auto == auto and not off.shown and not off.lines


def test_step(land):
    land(2500, 500)
    assert contours.make("data", AREA).step == 100
    assert contours.make("data", AREA, step=250).step == 250
    dense = contours.make("data", AREA, step=5)
    assert dense.step == dense.closest == 20             # 5 m would be 400 lines


def test_no_lines_in_the_sea(land):
    land(0, -300)
    found = contours.make("data", AREA, "on", 10)
    assert found.shown and not found.lines


def test_missing_tiles_make_no_cliffs(land):
    # flat land at 1000 m, with nothing known in the west
    land(1000, 1000, only=lambda zoom, x, y: x >= int(contours._pixels(LON, LAT, zoom)[0]) // 512)
    found = contours.make("data", AREA, "on", 10)
    assert found is None or (found.relief < 5 and not found.lines)


def test_no_heights(land):
    land(1000, 500)
    assert contours.make("data", (8, 55, 8.1, 55.1)) is None
    assert core.contours_for(SimpleNamespace(polygon_wgs84=lambda: shapely.box(8, 55, 8.1, 55.1)),
                             "auto", None, print) is None
    with pytest.raises(PosterError, match="no heights") as error:
        core.contours_for(SimpleNamespace(polygon_wgs84=lambda: shapely.box(8, 55, 8.1, 55.1)),
                          "on", None, print)
    assert error.value.code == "heights"


def test_broken_file(land):
    land(1000, 500).write_bytes(b"nothing")
    with pytest.raises(local_data.LocalDataError, match="height files"):
        contours.make("data", AREA)


def test_for_the_live_map(land):
    land(1500, 500)
    query = {"bbox": [",".join(map(str, AREA))], "contours": ["auto"], "every": ["200"]}
    answer = json.loads(json.dumps(web.contour_lines(query)))
    assert answer["shown"] and answer["auto"] and answer["step"] == 200
    assert [f["properties"]["heavy"] for f in answer["lines"]["features"]] == [False, True]
    hidden = web.contour_lines({**query, "contours": ["off"]})
    assert hidden["auto"] and not hidden["shown"]
    assert not any(f["geometry"]["coordinates"] for f in hidden["lines"]["features"])
    for bad in ({"every": ["0"]}, {"every": ["x"]}, {"contours": ["maybe"]}, {"bbox": ["1,2"]}):
        with pytest.raises(PosterError):
            web.contour_lines({**query, **bad})


def test_files_belong_to_a_country(tmp_path):
    version = tmp_path / "austria" / "published" / "1"
    version.mkdir(parents=True)
    (version / "features.parquet").touch()
    (version / "border.geojson").write_text(shapely.to_geojson(shapely.box(9, 46, 17, 49)))
    (version.parent / "latest.json").write_text('{"version": "1", "path": "1/features.parquet"}')
    assert contours.files(tmp_path) == [] and contours.files(None) == []
    (tmp_path / "austria" / "heights").mkdir()
    (tmp_path / "austria" / "heights" / "heights.parquet").touch()
    assert len(contours.files(tmp_path)) == 1


@pytest.mark.parametrize("lines", [True, False])
def test_on_the_poster(tmp_path, monkeypatch, lines):
    from mapposter.area import make_frame
    frame, _ = make_frame(None, 1.14, center=(LAT, LON), radius=2000)
    found = contours.Contours(500, True, True, 100, 5,
                              [(True, shapely.LineString([(LON - 1, LAT), (LON + 1, LAT)]))] if lines else [])
    figures = []
    monkeypatch.setattr(render.plt, "close", figures.append)
    render.render([], {}, frame, render.Texts("A", "B", None), tmp_path / "p", preview=True, contours=found)
    texts = [text.get_text() for text in figures[0].texts]
    assert any(contours.CREDIT in text and render.CREDIT in text for text in texts) == lines
    drawn = [c for c in figures[0].axes[0].collections if len(c.get_segments())]
    assert len(drawn) == lines
    if lines:
        assert tuple(drawn[0].get_colors()[0][:3]) == pytest.approx(to_rgb(PALETTES["cream"]["contour"]))
