"""Place search: made-up places in a made-up country, no network."""

import json

import duckdb
import pytest
import shapely

from mapposter import places
from mapposter.places import fold, search, tidy

ROWS = [   # name, other names, kind, people, district, region
    ("København", ["Copenhagen", "Kopenhagen"], "city", 600_000, "Københavns Kommune", "Region Hovedstaden"),
    ("København Huse", [], "hamlet", None, "Varde Kommune", "Region Syddanmark"),
    ("Aarhus", ["Århus"], "city", 270_000, "Aarhus Kommune", "Region Midtjylland"),
    ("Aars", [], "town", 8_000, "Vesthimmerlands Kommune", "Region Nordjylland"),
    ("Nørreby", [], "village", None, "Lolland Kommune", "Region Sjælland"),
    ("Nørreby", [], "village", None, "Nordfyns Kommune", "Region Syddanmark"),
    ("Skjern", [], "town", 7_800, "Ringkøbing-Skjern Kommune", "Region Midtjylland"),
    ("Skjern", [], "suburb", None, "Ringkøbing-Skjern Kommune", "Region Midtjylland"),
]


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    folder = tmp_path / "denmark" / "published"
    (folder / "v1").mkdir(parents=True)
    (folder / "latest.json").write_text(json.dumps({"version": "v1", "path": "v1/features.parquet"}))
    (folder / "v1" / "features.parquet").write_text("")
    (folder / "v1" / "border.geojson").write_text(shapely.to_geojson(shapely.box(8, 54, 13, 58)))
    con = duckdb.connect()
    con.execute("CREATE TABLE t (name TEXT, other_names TEXT[], kind TEXT, population BIGINT, "
                "district TEXT, region TEXT, lat DOUBLE, lon DOUBLE)")
    con.executemany("INSERT INTO t VALUES (?, ?, ?, ?, ?, ?, 55, 10)", ROWS)
    con.execute(f"COPY t TO '{folder / 'v1' / 'places.parquet'}' (FORMAT parquet)")
    monkeypatch.setenv("MAPPOSTER_DATA", str(tmp_path))
    return folder


@pytest.mark.parametrize("text", ["kobenhavn", "København", "KØB", "copenhagen", "koebenhavn"])
def test_spelling_is_forgiving(text):
    assert search(text)[0]["name"] == "København"


def test_bigger_places_come_first():
    assert [p["name"] for p in search("aar")] == ["Aarhus", "Aars"]
    assert search("Århus")[0]["name"] == "Aarhus"


def test_same_name_twice():
    assert {p["district"] for p in search("Nørreby")} == {"Lolland", "Nordfyns"}
    assert [p["district"] for p in search("nørreby, lolland")] == ["Lolland"]
    assert len(search("skjern")) == 1            # the town is also there as a district


def test_a_result_has_what_the_page_needs():
    assert search("skjern")[0] == {
        "name": "Skjern", "kind": "town", "district": "Ringkøbing-Skjern", "region": "Midtjylland",
        "country": "denmark", "lat": 55, "lon": 10, "radius": 3000}


@pytest.mark.parametrize("text", ["", "   ", "%_'\"", "xyzzy", "?" * 5000])
def test_nothing_found(text):
    assert search(text) == []


def test_data_without_places(data):
    (data / "v1" / "places.parquet").unlink()
    places._loaded.clear()
    assert search("aar") == []


def test_without_local_data(monkeypatch):
    monkeypatch.delenv("MAPPOSTER_DATA")
    assert search("aar") == []


def test_helpers():
    assert fold("Ærø & Gießen") == "aro giessen"
    assert tidy("Aarhus Kommune") == "Aarhus" and tidy("Bezirk Schwaz") == "Schwaz" and tidy(None) == ""
