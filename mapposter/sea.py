"""Sea areas from OSM coastlines.

OSM has no sea polygons, only coastline lines, drawn with land on the left
and water on the right. We cut the frame rectangle into pieces along the
coastline, then let every coastline segment vote: a point just to its right
is water, a point just to its left is land. A piece is sea when its water
votes win. Voting (rather than trusting one segment) keeps sharp corners
and slightly messy data from flipping a piece.
"""

import math

import numpy as np
import shapely
from shapely.geometry import LineString, MultiLineString, Polygon
from shapely.ops import polygonize, unary_union

# An island way with a second tag (place=island) reaches us as a filled Polygon.
COAST_TYPES = (LineString, MultiLineString, Polygon)
EPS = 0.5  # metres: how far beside the line the vote points sit


def _segments(lines):
    for geom in lines:
        parts = geom.geoms if isinstance(geom, MultiLineString) else [geom]
        for part in parts:
            coords = list(part.coords)
            yield from zip(coords[:-1], coords[1:])


def vote_points(lines):
    """Arrays of points just right (water) and just left (land) of each segment."""
    water, land = [], []
    for (x0, y0), (x1, y1) in _segments(lines):
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        if length == 0:
            continue
        eps = min(EPS, length / 4)
        nx, ny = dy / length * eps, -dx / length * eps   # right-hand normal
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        water.append((mx + nx, my + ny))
        land.append((mx - nx, my - ny))
    return np.array(water).reshape(-1, 2), np.array(land).reshape(-1, 2)


def sea_polygons(coastlines, frame_box):
    """Sea pieces of `frame_box` (a shapely Polygon) given coastline geometries
    in the same projected CRS. Returns a list of Polygons (empty if no coast)."""
    lines = [g.exterior if isinstance(g, Polygon) else g
             for g in coastlines if isinstance(g, COAST_TYPES)]
    lines = [g for g in lines if g.intersects(frame_box)]
    if not lines:
        return []
    clipped = [g.intersection(frame_box) for g in lines]
    noded = unary_union([frame_box.boundary, *clipped])
    faces = [f for f in polygonize(noded) if f.area > 0]  # islands come out as holes

    water, land = vote_points(lines)
    inside = shapely.contains_xy(frame_box, water[:, 0], water[:, 1])
    water = water[inside]
    land = land[shapely.contains_xy(frame_box, land[:, 0], land[:, 1])]

    sea = []
    for face in faces:
        w = shapely.contains_xy(face, water[:, 0], water[:, 1]).sum() if len(water) else 0
        l = shapely.contains_xy(face, land[:, 0], land[:, 1]).sum() if len(land) else 0
        if w > l:
            sea.append(face)
    return sea
