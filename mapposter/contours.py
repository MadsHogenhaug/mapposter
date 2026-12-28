"""Contour lines from the height files osm-pipeline makes (`osm-pipeline heights`).

data/<country>/heights/heights.parquet has the heights as small square images (tiles):
metres = red * 256 + green + blue / 256 - 32768. The live map and the poster both get
their lines from `make`, so they show the same ones.
"""

import io
import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from contourpy import contour_generator
from PIL import Image

from . import local_data

SHOW = ("auto", "on", "off")
AUTO_RELIEF = 200       # metres from lowest to highest: "auto" draws lines above this
STEPS = (5, 10, 20, 25, 50, 100, 200, 500)      # the choices on the page, in metres
LINES = 18              # "auto" picks the step that gives about this many heights
MOST_LINES = 120        # more than this would print as solid colour
EVERY = 5               # each fifth line is heavier

# Drawing sizes, for the live map too. Widths are at 30 cm poster width. Above the land,
# below lakes and rivers.
STYLE = {"color": "contour", "width": 0.45, "heavy": 0.9, "opacity": 0.8, "zorder": 3.6}
# The page lists every agency behind the heights, as their licences ask.
CREDIT = "Heights: mapterhorn.com/attribution"

ZOOMS, SIDE = range(8, 12), 512     # levels of detail in the files; a tile's width in points
FINE = 500                          # points across the map, at least


@dataclass
class Contours:
    relief: float = 0           # metres between the lowest and the highest point
    auto: bool = False          # whether "auto" draws lines here
    shown: bool = False
    step: float = 0             # metres between lines
    closest: float = 0          # the smallest step that can be drawn here
    lines: list = field(default_factory=list)       # [(heavy, LineString in lon/lat)]


def files(data):
    """The countries' height files. Empty when they haven't been downloaded."""
    return [c.heights for c in local_data.countries(data) if c.heights.exists()] if data else []


def _pixels(lon, lat, zoom):
    size = SIDE * 2 ** zoom
    return ((lon + 180) / 360 * size,
            (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * size)


def _smooth(grid):
    """Average with the neighbours (1-2-1, both ways)."""
    grid = np.pad(grid, 1, mode="edge")
    grid = (grid[:-2] + 2 * grid[1:-1] + grid[2:]) / 4
    return (grid[:, :-2] + 2 * grid[:, 1:-1] + grid[:, 2:]) / 4


def heights(paths, bounds):
    """(grid of metres, its west and north edge in pixels, zoom) around the bounds, or None.
    Points without a height are NaN."""
    import duckdb

    west, south, east, north = bounds
    for zoom in ZOOMS:
        (x0, y0), (x1, y1) = _pixels(west, north, zoom), _pixels(east, south, zoom)
        if x1 - x0 >= FINE:
            break
    x0, y0, x1, y1 = int(x0) - 4, int(y0) - 4, int(x1) + 5, int(y1) + 5     # room to smooth
    grid = np.full((y1 - y0, x1 - x0), np.nan, dtype="float32")
    try:
        with duckdb.connect() as con:
            tiles = con.execute(
                "SELECT x, y, any_value(tile) FROM read_parquet(?) WHERE z = ? AND x BETWEEN ? AND ? "
                "AND y BETWEEN ? AND ? GROUP BY x, y",
                [[str(p) for p in paths], zoom, x0 // SIDE, x1 // SIDE, y0 // SIDE, y1 // SIDE]).fetchall()
        for x, y, image in tiles:
            rgb = np.asarray(Image.open(io.BytesIO(image)).convert("RGB"), dtype="float32")
            tile = rgb[..., 0] * 256 + rgb[..., 1] + rgb[..., 2] / 256 - 32768
            left, top = x * SIDE - x0, y * SIDE - y0
            a, b = max(left, 0), max(top, 0)
            c, d = min(left + SIDE, x1 - x0), min(top + SIDE, y1 - y0)
            if a < c and b < d:
                grid[b:d, a:c] = tile[b - top:d - top, a - left:c - left]
    except (duckdb.Error, OSError) as e:
        raise local_data.LocalDataError(f"The height files can't be read: {e}") from e
    return (grid, x0, y0, zoom) if tiles else None


def _lines(grid, west, north, per_point, zoom, step):
    """Contour lines as (heavy, LineString in lon/lat). Heights at sea level or below get none."""
    low, high = np.nanmin(grid), np.nanmax(grid)
    found = []
    if not high > low:
        return found
    size = SIDE * 2 ** zoom
    trace = contour_generator(z=np.ma.masked_invalid(grid))
    shortest = 0.015 * max(grid.shape)      # tiny rings are noise, not hills
    for n in range(max(1, math.ceil(low / step)), math.floor(high / step) + 1):
        for points in trace.lines(n * step):
            if len(points) < 2:
                continue
            line = shapely.simplify(shapely.linestrings(points), 0.1)
            if line.length < shortest:
                continue
            x, y = shapely.get_coordinates(line).T
            lon = (west + (x + 0.5) * per_point) / size * 360 - 180
            lat = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * (north + (y + 0.5) * per_point) / size))))
            found.append((n % EVERY == 0, shapely.linestrings(lon, lat)))
    return found


def make(data, bounds, show="auto", step=None):
    """The contour lines for an area (west, south, east, north). None when there are no
    heights for it. Without a step, one that suits the area is picked."""
    paths = files(data)
    found = heights(paths, bounds) if paths else None
    if found is None:
        return None
    grid, west, north, zoom = found
    known = np.isfinite(grid)
    if not known.any():
        return None
    # A small area has few points: put more between them, so the lines bend softly.
    times = max(1, math.ceil(FINE / grid.shape[1]))
    filled = np.where(known, grid, 0)
    if times > 1:
        shape = (grid.shape[1] * times, grid.shape[0] * times)
        filled = np.asarray(Image.fromarray(filled).resize(shape, Image.Resampling.BICUBIC))
        known = np.asarray(Image.fromarray(known).resize(shape, Image.Resampling.NEAREST))
    weight = known.astype("float32")
    filled = filled * weight
    for _ in range(3 * times):
        filled, weight = _smooth(filled), _smooth(weight)
    grid = np.where(known, filled / np.maximum(weight, 1e-6), np.nan)

    edge = 4 * times                        # the extra room isn't on the map
    on_map = grid[edge:-edge, edge:-edge]
    if not np.isfinite(on_map).any():
        return None
    relief = float(np.nanmax(on_map) - np.nanmin(on_map))
    auto = relief > AUTO_RELIEF
    closest = next((s for s in STEPS if relief / s <= MOST_LINES), STEPS[-1])
    if step is None:
        step = min(STEPS, key=lambda s: abs(math.log(max(relief, 1) / LINES / s)))
    step = max(step, closest)
    shown = show == "on" or (show == "auto" and auto)
    lines = _lines(grid, west, north, 1 / times, zoom, step) if shown else []
    return Contours(relief, auto, shown, step, closest, lines)
