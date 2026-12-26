"""Place name -> boundary -> map frame.

The frame is the rectangle the map shows, in metres. By default it is
the area's boundary, padded and stretched to the poster's map proportions.
A centre point and radius override that, and are the fallback for places
with no boundary (a hamlet, an address).
"""

import re
import unicodedata
from dataclasses import dataclass

import geopandas as gpd
import osmnx as ox
from osmnx._errors import InsufficientResponseError
from pyproj import CRS
from shapely.geometry import Point, box

DEFAULT_RADIUS = 3000      # metres, half the map width, when there is no boundary
LARGE_FRAME_M = 25_000     # wider than this: dense layers are dropped
MAX_FRAME_M = 150_000      # longest side; bigger maps take too much data and memory
MIN_LAT, MAX_LAT = -80, 84 # closer to the poles there is little to draw
MIN_BOUNDARY_M = 1_000     # boundaries smaller than this get centre + radius instead


class UnsupportedPlace(ValueError):
    """A place or size this tool can't draw."""


@dataclass
class Area:
    query: str
    display_name: str
    lat: float
    lon: float
    boundary: gpd.GeoDataFrame | None   # EPSG:4326, or None for a point result

    @property
    def osm_link(self):
        return f"https://www.openstreetmap.org/#map=13/{self.lat:.5f}/{self.lon:.5f}"


def lookup(query, result=None):
    """Geocode a place. result=None picks the best match that has a boundary."""
    try:
        gdf = ox.geocode_to_gdf(query, which_result=result)
    except TypeError:
        # Nominatim found the place but no boundary for it: use the top match's point
        gdf = ox.geocode_to_gdf(query, which_result=1)
    except InsufficientResponseError as e:
        raise LookupError(f"Could not find {query!r}: {e}") from e
    row = gdf.iloc[0]
    has_boundary = gdf.geometry.iloc[0].geom_type in ("Polygon", "MultiPolygon")
    return Area(
        query=query,
        display_name=row.get("display_name", query),
        lat=float(row["lat"]),
        lon=float(row["lon"]),
        boundary=gdf[["geometry"]] if has_boundary else None,
    )


def default_texts(display_name):
    """'Ribe, Esbjerg Kommune, Region of Southern Denmark, 6760, Denmark'
    -> ('RIBE', 'REGION OF SOUTHERN DENMARK · DENMARK')."""
    parts = [p.strip() for p in display_name.split(",")]
    parts = [p for p in parts if p and not re.fullmatch(r"[\d\s-]+", p)]
    title = parts[0].upper() if parts else ""
    rest = parts[1:][-2:]
    subtitle = " · ".join(rest).upper()
    return title, subtitle


def slug(text):
    """'Hainzenberg, Tirol' -> 'hainzenberg-tirol' (safe file name)."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-") or "poster"


@dataclass
class Frame:
    crs: object         # projection in metres, see local_crs
    xmin: float
    ymin: float
    xmax: float
    ymax: float

    @property
    def width(self):
        return self.xmax - self.xmin

    @property
    def height(self):
        return self.ymax - self.ymin

    @property
    def center_xy(self):
        return (self.xmin + self.xmax) / 2, (self.ymin + self.ymax) / 2

    def box(self):
        return box(self.xmin, self.ymin, self.xmax, self.ymax)

    def polygon_wgs84(self):
        return gpd.GeoSeries([self.box()], crs=self.crs).to_crs("EPSG:4326").iloc[0]

    def center_latlon(self):
        p = gpd.GeoSeries([Point(*self.center_xy)], crs=self.crs).to_crs("EPSG:4326").iloc[0]
        return p.y, p.x

    @property
    def is_large(self):
        return self.width > LARGE_FRAME_M


def fit_bounds(bounds, aspect, pad=0.08):
    """Pad (minx, miny, maxx, maxy) by `pad` of its size on each side, then grow
    the short direction until height/width == aspect. Centre is kept."""
    minx, miny, maxx, maxy = bounds
    cx, cy = (minx + maxx) / 2, (miny + maxy) / 2
    w = (maxx - minx) * (1 + 2 * pad)
    h = (maxy - miny) * (1 + 2 * pad)
    if h / w < aspect:
        h = w * aspect
    else:
        w = h / aspect
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2


def center_bounds(cx, cy, radius, aspect):
    """Rectangle of half width `radius` around a point, at the given aspect."""
    return cx - radius, cy - radius * aspect, cx + radius, cy + radius * aspect


def local_crs(lat, lon):
    """A map projection centred on the poster, so north is straight up. (The usual fixed
    zones tilt it by up to 3 degrees near their edges.)"""
    if not MIN_LAT <= lat <= MAX_LAT:
        raise UnsupportedPlace(f"That is too close to the pole: the latitude must be "
                               f"between {MIN_LAT} and {MAX_LAT}.")
    return CRS.from_proj4(f"+proj=tmerc +lat_0={lat:.6f} +lon_0={lon:.6f} +ellps=WGS84 +units=m")


def boundary_shape(area):
    """'landscape' if the boundary is clearly wider than tall, else 'portrait'."""
    if area is None or area.boundary is None:
        return "portrait"
    b = area.boundary.to_crs(local_crs(area.lat, area.lon)).total_bounds
    return "landscape" if (b[2] - b[0]) > 1.15 * (b[3] - b[1]) else "portrait"


def check_frame(frame):
    """Raise UnsupportedPlace for a frame that can't be fetched sensibly."""
    longest = max(frame.width, frame.height)
    if longest > MAX_FRAME_M:
        raise UnsupportedPlace(f"The map would be {longest / 1000:.0f} km on its longest side; "
                               f"the limit is {MAX_FRAME_M / 1000:.0f} km. Use a smaller radius, "
                               "or a centre point and a radius.")
    west, _, east, _ = frame.polygon_wgs84().bounds
    if east - west > 180:   # it wraps, and would ask for a strip around the whole world
        raise UnsupportedPlace("The map crosses the 180° line in the Pacific, which isn't "
                               "supported. Move the centre or use a smaller radius.")


def make_frame(area, aspect, center=None, radius=None, pad=0.08):
    """Choose the map rectangle.

    center/radius given -> centre + radius. Else fit to the boundary.
    No boundary -> the area's point + DEFAULT_RADIUS.
    Returns (frame, how) where how describes the choice for the user.
    """
    lat, lon = center if center else (area.lat, area.lon)
    crs = local_crs(lat, lon)
    if center or radius or area is None or area.boundary is None:
        r = radius or DEFAULT_RADIUS
        c = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326").to_crs(crs).iloc[0]
        if area is not None and area.boundary is None and not (center or radius):
            how = f"no boundary found, using centre + {r:.0f} m radius"
        else:
            how = f"centre + {r:.0f} m radius"
        return Frame(crs, *center_bounds(c.x, c.y, r, aspect)), how
    west, south, east, north = area.boundary.total_bounds
    if east - west <= 180:
        crs = local_crs((south + north) / 2, (west + east) / 2)
    bounds = area.boundary.to_crs(crs).total_bounds
    if max(bounds[2] - bounds[0], bounds[3] - bounds[1]) < MIN_BOUNDARY_M:
        # a square, a building: fitting it would give a uselessly tiny map
        c = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326").to_crs(crs).iloc[0]
        how = (f"boundary under {MIN_BOUNDARY_M / 1000:g} km, "
               f"using centre + {DEFAULT_RADIUS} m radius")
        return Frame(crs, *center_bounds(c.x, c.y, DEFAULT_RADIUS, aspect)), how
    return Frame(crs, *fit_bounds(bounds, aspect, pad)), f"fitted to boundary, {pad:.0%} padding"
