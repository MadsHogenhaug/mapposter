"""Map data from your own files instead of the public Overpass servers.

Set MAPPOSTER_DATA to the folder osm-pipeline publishes to (the one holding
latest.json). Its table has a row per shape: element, id, a text column per tag
name, the shape's bounding box (xmin, ymin, xmax, ymax) and the shape itself.
The rows are sorted by place, so reading one town touches a small part of the file.

Needs DuckDB: pip install -e '.[local]'
"""

import json
import os
from functools import cache
from pathlib import Path

import geopandas as gpd
import shapely

# Denmark with its territorial waters, simplified. The data stops there, so a map
# across the border would show Sweden or Germany as empty land, or as sea.
BORDER = Path(__file__).with_name("denmark.geojson")
MAX_OUTSIDE = 0.5      # refuse a map with more than this share outside the border
NOTE_OUTSIDE = 0.01    # mention it from here


class LocalDataError(ValueError):
    """The local data can't be used for this map."""


def folder():
    """The folder with published data, or None to use the Overpass servers."""
    path = os.environ.get("MAPPOSTER_DATA", "").strip()
    return Path(path).expanduser() if path else None


def current_file(published):
    """The version latest.json points to. Returns (path, version)."""
    try:
        latest = json.loads((published / "latest.json").read_text())
        path, version = published / latest["path"], latest["version"]
    except (OSError, ValueError, KeyError) as e:
        raise LocalDataError(f"MAPPOSTER_DATA is {published}, but there is no usable "
                             "latest.json there. Run osm-pipeline first.") from e
    if not path.exists():
        raise LocalDataError(f"latest.json points to {path}, which doesn't exist.")
    return path, version


@cache
def border():
    return shapely.from_geojson(BORDER.read_text())


def share_outside(polygon):
    return 1 - polygon.intersection(border()).area / polygon.area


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


def fetch(published, polygon, tags, draw_tags=(), log=print):
    """The same kind of table osmnx.features_from_polygon returns: indexed by
    (element, id), a column per tag name, in longitude/latitude."""
    try:
        import duckdb
    except ImportError as e:
        raise LocalDataError("MAPPOSTER_DATA is set, but DuckDB isn't installed. "
                             "Run: pip install -e '.[local]'") from e
    path, version = current_file(published)

    outside = share_outside(polygon)
    if outside > MAX_OUTSIDE:
        raise LocalDataError("The local map data covers Denmark only, and "
                             f"{outside:.0%} of this map lies outside it.")
    if outside > NOTE_OUTSIDE:
        log(f"  note: {outside:.0%} of this map lies outside Denmark and will be blank, "
            "or look like sea")

    con = duckdb.connect()
    try:
        # Shapes as plain bytes for shapely, so DuckDB's map add-on isn't needed.
        con.execute("SET enable_geoparquet_conversion = false")
        source = "read_parquet(?)"
        columns = [row[0] for row in
                   con.execute(f"DESCRIBE SELECT * FROM {source}", [str(path)]).fetchall()]
        condition, values = _where(tags, columns)
        keep = [key for key in dict.fromkeys([*tags, *draw_tags]) if key in columns]
        west, south, east, north = polygon.bounds
        table = con.execute(
            f"SELECT element, id, {', '.join(map(_name, keep))}, geometry FROM {source} "
            f"WHERE xmax >= ? AND xmin <= ? AND ymax >= ? AND ymin <= ? AND ({condition})",
            [str(path), west, east, south, north, *values]).df()
    except duckdb.Error as e:
        raise LocalDataError(f"Could not read {path}: {e}") from e
    finally:
        con.close()

    shapes = shapely.from_wkb([bytes(shape) for shape in table.pop("geometry")])
    found = gpd.GeoDataFrame(table, geometry=shapes, crs="EPSG:4326")
    found = found[found.intersects(polygon)].set_index(["element", "id"])
    log(f"  using local data, version {version}")
    return found
