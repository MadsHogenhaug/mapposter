"""Map data from your own files instead of the public Overpass servers.

Set MAPPOSTER_DATA to osm-pipeline's data folder. Every country in it is used:

    data/<country>/published/latest.json                   which version is in use
    data/<country>/published/<version>/features.parquet    the shapes
    data/<country>/published/<version>/border.geojson      where the data stops
    data/<country>/heights/heights.parquet                 the ground's heights (contours.py)

It can also name one country's published folder. The table has a row per shape:
element, id, a text column per tag name, the shape's bounding box (xmin, ymin, xmax,
ymax) and the shape itself, sorted by place, so reading one town touches a small part
of the file.

Needs DuckDB: pip install -e '.[local]'
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import pandas as pd
import shapely

# Across the border the data stops, so a map there shows empty land, or sea.
MAX_OUTSIDE = 0.5      # refuse a map with more than this share outside the borders
NOTE_OUTSIDE = 0.01    # mention it from here


class LocalDataError(ValueError):
    """The local data can't be used for this map."""

    def __init__(self, message, code="data"):
        super().__init__(message)
        self.code = code


@dataclass
class Country:
    name: str
    version: str
    path: Path          # features.parquet
    border: object      # shapely shape, longitude/latitude
    heights: Path       # heights.parquet, for contour lines; may not exist

    @property
    def key(self):
        return self.name.lower()


def folder():
    """The folder with your data, or None to use the Overpass servers."""
    path = os.environ.get("MAPPOSTER_DATA", "").strip()
    return Path(path).expanduser() if path else None


def _country(published):
    """The version one latest.json points to."""
    try:
        latest = json.loads((published / "latest.json").read_text())
        path, version = published / latest["path"], latest["version"]
    except (OSError, ValueError, KeyError) as e:
        raise LocalDataError(f"{published / 'latest.json'} can't be used. "
                             "Run osm-pipeline again.") from e
    if not path.exists():
        raise LocalDataError(f"latest.json points to {path}, which doesn't exist.")
    try:
        border = shapely.from_geojson((path.parent / "border.geojson").read_text())
    except (OSError, shapely.errors.ShapelyError) as e:
        raise LocalDataError(f"{path.parent} has no usable border.geojson. "
                             "Run osm-pipeline again.") from e
    home = published.resolve().parent
    return Country(home.name.capitalize(), version, path, border, home / "heights" / "heights.parquet")


def countries(data):
    """Every country with published data in the folder."""
    if (data / "latest.json").exists():
        return [_country(data)]
    found = sorted(data.glob("*/published/latest.json"))
    if not found:
        raise LocalDataError(f"MAPPOSTER_DATA is {data}, but there is no published data "
                             "there. Run osm-pipeline first.")
    return [_country(latest.parent) for latest in found]


def _name(column):
    return '"' + column.replace('"', '""') + '"'


def _where(tags, columns):
    """osmnx tags -> (SQL condition, values). True means any value."""
    unknown = [key for key in tags if key not in columns]
    if unknown:
        raise LocalDataError(f"The local data has no {', '.join(unknown)} tags. Add them to "
                             "TAG_KEYS in osm-pipeline, or unset MAPPOSTER_DATA.")
    parts, values = [], []
    for key, value in tags.items():
        if value is True:
            parts.append(f"{_name(key)} IS NOT NULL")
        else:
            wanted = [value] if isinstance(value, str) else list(value)
            parts.append(f"{_name(key)} IN ({', '.join('?' * len(wanted))})")
            values += wanted
    return " OR ".join(parts), values


def _read(con, path, polygon, tags, draw_tags):
    """The rows of one country's file that match the tags inside the polygon."""
    columns = [row[0] for row in
               con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [str(path)]).fetchall()]
    condition, values = _where(tags, columns)
    keep = [key for key in dict.fromkeys([*tags, *draw_tags]) if key in columns]
    west, south, east, north = polygon.bounds
    table = con.execute(
        f"SELECT element, id, {', '.join(map(_name, keep))}, geometry FROM read_parquet(?) "
        f"WHERE xmax >= ? AND xmin <= ? AND ymax >= ? AND ymin <= ? AND ({condition})",
        [str(path), west, east, south, north, *values]).df()
    shapes = shapely.from_wkb([bytes(shape) for shape in table.pop("geometry")])
    found = gpd.GeoDataFrame(table, geometry=shapes, crs="EPSG:4326")
    return found[found.intersects(polygon)].set_index(["element", "id"])


def fetch(data, polygon, tags, draw_tags=(), log=print):
    """The same kind of table osmnx.features_from_polygon returns: indexed by
    (element, id), a column per tag name, in longitude/latitude."""
    try:
        import duckdb
    except ImportError as e:
        raise LocalDataError("MAPPOSTER_DATA is set, but DuckDB isn't installed. "
                             "Run: pip install -e '.[local]'") from e
    available = countries(data)
    covered = shapely.union_all([c.border.intersection(polygon) for c in available])
    outside = 1 - covered.area / polygon.area
    names = " and ".join(c.name for c in available)
    if outside > MAX_OUTSIDE:
        raise LocalDataError(f"The local map data covers {names} only, and "
                             f"{outside:.0%} of this map lies outside it.", "outside")
    if outside > NOTE_OUTSIDE:
        log(f"  note: {outside:.0%} of this map lies outside {names} and will be blank, "
            "or look like sea")

    tables = []
    con = duckdb.connect()
    try:
        # Shapes as plain bytes for shapely, so DuckDB's map add-on isn't needed.
        con.execute("SET enable_geoparquet_conversion = false")
        for country in available:
            if country.border.intersects(polygon):
                try:
                    tables.append(_read(con, country.path, polygon, tags, draw_tags))
                except duckdb.Error as e:
                    raise LocalDataError(f"Could not read {country.path}: {e}") from e
                log(f"  using local data for {country.name}, version {country.version}")
    finally:
        con.close()
    if len(tables) == 1:
        return tables[0]
    found = pd.concat(tables)
    return found[~found.index.duplicated()]     # a road across the border is in both files
