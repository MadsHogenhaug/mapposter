"""Posters from your own data files: no network."""

import json

import duckdb
import geopandas as gpd
import matplotlib.pyplot as plt
import pytest
import shapely
from matplotlib.colors import to_rgb
from shapely.geometry import LineString, Point, box

from mapposter import local_data, overpass, render
from mapposter.area import make_frame
from mapposter.core import PosterError, make_poster
from mapposter.layers import PALETTES

RIBE = (55.3283, 8.7630)
PAL = PALETTES["cream"]
DENMARK = box(8, 54.5, 12.62, 58)      # near enough: stops in the water off Helsingborg
TAGS = ("natural", "landuse", "waterway", "highway", "building", "piste:type", "piste:difficulty")


@pytest.fixture
def publish(tmp_path, monkeypatch):
    """publish([(element, id, shape, tags)]) writes a version and switches mapposter to it."""
    monkeypatch.setattr(overpass.requests, "post", lambda *a, **k: pytest.fail("asked a server"))

    def run(rows, version="261225", country="denmark", border=DENMARK):
        folder = tmp_path / "data" / country / "published"
        (folder / version).mkdir(parents=True, exist_ok=True)
        con = duckdb.connect()
        con.execute("CREATE TABLE t (element TEXT, id BIGINT, "
                    + ", ".join(f'"{t}" TEXT' for t in TAGS)
                    + ", xmin DOUBLE, ymin DOUBLE, xmax DOUBLE, ymax DOUBLE, geometry BLOB)")
        for element, id_, shape, tags in rows:
            values = [element, id_, *(tags.get(t) for t in TAGS), *shape.bounds, shapely.to_wkb(shape)]
            con.execute(f"INSERT INTO t VALUES ({', '.join('?' * len(values))})", values)
        con.execute(f"COPY t TO '{folder / version / 'features.parquet'}' (FORMAT parquet)")
        (folder / "latest.json").write_text(
            json.dumps({"version": version, "path": f"{version}/features.parquet"}))
        (folder / version / "border.geojson").write_text(shapely.to_geojson(border))
        monkeypatch.setenv("MAPPOSTER_DATA", str(tmp_path / "data"))
        return folder

    return run


HERE = box(8.7, 55.3, 8.8, 55.4)


def test_picks_rows_by_tag_and_place(publish):
    inside, outside = Point(8.75, 55.35).buffer(0.001), Point(9.5, 55.35).buffer(0.001)
    folder = publish([
        ("way", 1, inside, {"building": "yes"}),
        ("relation", 1, inside, {"natural": "water"}),
        ("way", 2, inside, {"natural": "tree_row"}),
        ("way", 3, outside, {"building": "yes"}),
        ("way", 4, LineString([(8.6, 55.35), (8.75, 55.45)]), {"building": "yes"}),  # box only
        ("way", 5, LineString([(8.6, 55.35), (8.9, 55.35)]), {"piste:type": "downhill",
                                                             "piste:difficulty": "easy"})])
    found = local_data.fetch(folder, HERE, {"building": True, "natural": ["water", "wood"],
                                            "piste:type": "downhill"}, ["piste:difficulty"])
    assert sorted(found.index) == [("relation", 1), ("way", 1), ("way", 5)]
    assert found.index.names == ["element", "id"] and found.crs == "EPSG:4326"
    assert found.loc[("way", 5), "piste:difficulty"] == "easy"
    assert list(render.match_tags(found, {"building": True})).count(True) == 1   # empty isn't a match


def test_nothing_found_is_an_empty_table(publish):
    folder = publish([("way", 1, Point(9.5, 55).buffer(0.001), {"building": "yes"})])
    assert len(local_data.fetch(folder, HERE, {"building": True})) == 0


def test_whole_poster_without_a_server(publish, tmp_path):
    _, _, rect, aspect, _ = render.layout("A4")
    frame = make_frame(None, aspect, RIBE, 3000)[0]

    def part(x0, y0, x1, y1):
        w, h = frame.width, frame.height
        shape = box(frame.xmin + x0 * w, frame.ymin + y0 * h, frame.xmin + x1 * w, frame.ymin + y1 * h)
        return gpd.GeoSeries([shape], crs=frame.crs).to_crs("EPSG:4326").iloc[0]

    west, south, east, north = part(-0.1, -0.1, 1.1, 1.1).bounds
    middle = (west + east) / 2
    publish([("way", 1, part(0.1, 0.1, 0.3, 0.3), {"building": "yes"}),
             # going north: land on the left (west), sea on the right (east)
             ("way", 2, LineString([(middle, south), (middle, north)]), {"natural": "coastline"})])
    log = []
    files = make_poster(center=RIBE, radius=3000, size="A4", title="Ribe", preview=True,
                        out=str(tmp_path / "ribe"), log=log.append)
    image = plt.imread(files[0])
    height, width = image.shape[:2]
    for (x, y), colour in [((0.2, 0.2), "building"), ((0.2, 0.7), "background"), ((0.8, 0.5), "water")]:
        got = image[int((1 - rect[1] - y * rect[3]) * height), int((rect[0] + x * rect[2]) * width), :3]
        assert tuple(got) == pytest.approx(to_rgb(PAL[colour]), abs=0.02), colour
    assert any("local data for Denmark, version 261225" in line for line in log)


def poster_at(lat, lon, **options):
    log = []
    make_poster(center=(lat, lon), radius=3000, title="Test", preview=True, log=log.append, **options)
    return "\n".join(log)


def test_a_map_outside_denmark_is_refused(publish):
    publish([])
    with pytest.raises(PosterError, match="covers Denmark only, and 100%"):
        poster_at(55.60, 13.05)      # Malmö


def test_a_map_partly_outside_denmark_says_so(publish, tmp_path):
    publish([("way", 1, Point(12.61, 56.035).buffer(0.001), {"building": "yes"})])
    log = poster_at(56.035, 12.61, out=str(tmp_path / "helsingor"))    # Sweden is across the water
    assert "lies outside Denmark" in log


@pytest.mark.parametrize("break_it, message", [
    (lambda f: (f / "latest.json").unlink(), "Run osm-pipeline first"),
    (lambda f: (f / "latest.json").write_text("{"), "Run osm-pipeline again"),
    (lambda f: (f / "261225" / "border.geojson").unlink(), "no usable border"),
    (lambda f: (f / "261225" / "features.parquet").unlink(), "doesn't exist"),
    (lambda f: (f / "261225" / "features.parquet").write_bytes(b"half a file"), "Could not read"),
])
def test_unusable_data_gives_a_clear_message(publish, break_it, message):
    break_it(publish([]))
    with pytest.raises(PosterError, match=message):
        poster_at(*RIBE)


def test_a_tag_the_data_lacks_gives_a_clear_message(publish):
    with pytest.raises(local_data.LocalDataError, match="no amenity tags"):
        local_data.fetch(publish([]), HERE, {"amenity": "parking"})


def test_a_map_across_a_border_uses_both_countries(publish, tmp_path):
    west, east = box(8.6, 55.3, 8.75, 55.4), box(8.75, 55.3, 8.9, 55.4)
    road = LineString([(8.71, 55.35), (8.79, 55.35)])
    house = Point(8.72, 55.33).buffer(0.001), Point(8.78, 55.33).buffer(0.001)
    publish([("way", 1, road, {"highway": "primary"}), ("way", 2, house[0], {"building": "yes"})],
            country="westland", border=west)
    publish([("way", 1, road, {"highway": "primary"}), ("way", 3, house[1], {"building": "yes"})],
            country="eastland", border=east)
    log = []
    found = local_data.fetch(tmp_path / "data", HERE, {"building": True, "highway": True}, log=log.append)
    assert sorted(found.index) == [("way", 1), ("way", 2), ("way", 3)]       # the road once
    assert len(log) == 2 and not any("outside" in line for line in log)


def test_a_far_away_country_is_not_read(publish, tmp_path):
    publish([("way", 1, Point(8.75, 55.35).buffer(0.001), {"building": "yes"})])
    far = publish([], country="austria", border=box(9.5, 46.4, 17.2, 49))
    (far / "261225" / "features.parquet").write_bytes(b"not needed here")
    assert len(local_data.fetch(tmp_path / "data", HERE, {"building": True}, log=lambda s: None)) == 1
