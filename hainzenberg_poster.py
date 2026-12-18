#!/usr/bin/env python3
"""
Kortplakat over Hainzenberg (Zillertal) med OpenStreetMap-data:
veje, bygninger, skov, vand, pister (farvet efter sværhedsgrad) og lifte.

Installation (fx i WSL):
    python3 -m venv .venv && source .venv/bin/activate
    pip install osmnx matplotlib

Kørsel:
    python hainzenberg_poster.py                          # 30x40 cm, 3 km radius
    python hainzenberg_poster.py --size 50x70 --radius 3500
    python hainzenberg_poster.py --lat 47.2311 --lon 11.8995 --marker 47.2311 11.8995

Output: <navn>.png (300 dpi) og <navn>.pdf (vektor) - begge klar til tryk.
Første kørsel henter data fra OpenStreetMap og kan tage et par minutter;
data caches i ./cache, så efterfølgende kørsler med samme udsnit er hurtige.
"""

import argparse
import math
import warnings

import geopandas as gpd
import matplotlib.pyplot as plt
import osmnx as ox
import pandas as pd
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle
from osmnx._errors import InsufficientResponseError
from shapely.geometry import Point

warnings.filterwarnings("ignore", category=UserWarning)
ox.settings.use_cache = True
ox.settings.requests_timeout = 300

SIZES_CM = {
    "A4": (21.0, 29.7),
    "A3": (29.7, 42.0),
    "30x40": (30.0, 40.0),
    "40x50": (40.0, 50.0),
    "50x70": (50.0, 70.0),
}

PALETTE = {
    "background": "#F3EFE7",
    "meadow": "#E8E5D3",
    "forest": "#C3CDB0",
    "rock": "#DDD9D1",
    "water": "#9CBDD1",
    "road_major": "#3F3B36",
    "road_minor": "#5E5953",
    "path": "#A39D94",
    "building": "#2E2B27",
    "lift": "#1C1A18",
    "text": "#2B2925",
    "text_light": "#6E6A64",
    "piste": {
        "easy": "#3D6FB6",
        "intermediate": "#C4453A",
        "advanced": "#1E1E1E",
        "other": "#7D7A74",
    },
}

PISTE_LEVEL = {
    "novice": "easy", "easy": "easy",
    "intermediate": "intermediate",
    "advanced": "advanced", "expert": "advanced",
    "freeride": "advanced", "extreme": "advanced",
}

LIFT_TYPES = [
    "cable_car", "gondola", "mixed_lift", "chair_lift", "drag_lift",
    "t-bar", "j-bar", "platter", "rope_tow", "magic_carpet",
]

# OSM tags per layer (a dict of tags is OR-combined by osmnx)
LAYER_TAGS = {
    "meadow": {"landuse": ["meadow", "grass"], "natural": ["grassland", "heath", "scrub"]},
    "forest": {"landuse": "forest", "natural": "wood"},
    "rock": {"natural": ["bare_rock", "scree"]},
    "water": {"natural": "water", "landuse": "reservoir"},
    "waterways": {"waterway": ["river", "stream", "canal"]},
    "pistes": {"piste:type": "downhill"},
    "lifts": {"aerialway": LIFT_TYPES},
    "buildings": {"building": True},
}

MAJOR_ROADS = {
    "motorway", "trunk", "primary", "secondary",
    "motorway_link", "trunk_link", "primary_link", "secondary_link",
}
MINOR_ROADS = {
    "tertiary", "tertiary_link", "residential", "unclassified",
    "living_street", "road",
}

# Poster layout as fractions of the page
SIDE_MARGIN = 0.07   # of page width
TEXT_BAND = 0.21     # of page height, below the map


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Kortplakat over et sted, med pister og lifte.")
    p.add_argument("--place", default="Hainzenberg, Tirol, Österreich",
                   help="Stednavn der slås op (ignoreres hvis --lat/--lon er givet)")
    p.add_argument("--lat", type=float, help="Midtpunktets breddegrad")
    p.add_argument("--lon", type=float, help="Midtpunktets længdegrad")
    p.add_argument("--radius", type=float, default=3000,
                   help="Halv bredde af kortudsnittet i meter (default 3000)")
    p.add_argument("--size", choices=SIZES_CM.keys(), default="30x40", help="Plakatstørrelse i cm")
    p.add_argument("--title", default="HAINZENBERG")
    p.add_argument("--subtitle", default="ZILLERTAL · TIROL")
    p.add_argument("--marker", type=float, nargs=2, metavar=("LAT", "LON"),
                   help="Sæt en prik, fx ved hotellet")
    p.add_argument("--font", default="DejaVu Sans", help="Skrifttype, hvis installeret")
    p.add_argument("--out", help="Filnavn uden endelse (default: hainzenberg_<size>)")
    return p.parse_args(argv)


def layout(size):
    """Return page size (cm), map axes rect and the map's height/width ratio."""
    w_cm, h_cm = SIZES_CM[size]
    top_margin = SIDE_MARGIN * w_cm / h_cm  # same physical margin as the sides
    rect = [SIDE_MARGIN, TEXT_BAND, 1 - 2 * SIDE_MARGIN, 1 - top_margin - TEXT_BAND]
    map_w_cm = w_cm * rect[2]
    map_h_cm = h_cm * rect[3]
    return w_cm, h_cm, rect, map_h_cm / map_w_cm


def fetch_features(center, tags, dist):
    try:
        return ox.features_from_point(center, tags=tags, dist=dist)
    except InsufficientResponseError:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")


def fetch_roads(center, dist):
    try:
        G = ox.graph_from_point(center, dist=dist, network_type="all",
                                retain_all=True, truncate_by_edge=True)
    except (InsufficientResponseError, ValueError):
        return gpd.GeoDataFrame({"highway": []}, geometry=[], crs="EPSG:4326")
    edges = ox.graph_to_gdfs(ox.convert.to_undirected(G), nodes=False)
    return edges[["highway", "geometry"]].reset_index(drop=True)


def fetch_layers(center, dist):
    layers = {}
    for name, tags in LAYER_TAGS.items():
        print(f"  henter {name} ...")
        layers[name] = fetch_features(center, tags, dist)
    print("  henter veje ...")
    layers["roads"] = fetch_roads(center, dist)
    return layers


def polygons(gdf):
    return gdf[gdf.geometry.geom_type.isin(["Polygon", "MultiPolygon"])]


def lines(gdf):
    return gdf[gdf.geometry.geom_type.isin(["LineString", "MultiLineString"])]


def first(value):
    return value[0] if isinstance(value, list) else value


def spaced(text):
    """Letter-spacing: 'TIROL' -> 'T I R O L', with wider gaps between words."""
    return "   ".join(" ".join(word) for word in text.split())


def plot_if_any(gdf, ax, **kwargs):
    if len(gdf):
        gdf.plot(ax=ax, **kwargs)


def draw_map(ax, layers, s):
    P = PALETTE

    plot_if_any(polygons(layers["meadow"]), ax, color=P["meadow"], linewidth=0, zorder=1)
    plot_if_any(polygons(layers["forest"]), ax, color=P["forest"], linewidth=0, zorder=2)
    plot_if_any(polygons(layers["rock"]), ax, color=P["rock"], linewidth=0, zorder=3)
    plot_if_any(polygons(layers["water"]), ax, color=P["water"], linewidth=0, zorder=4)

    ww = lines(layers["waterways"])
    if len(ww) and "waterway" in ww.columns:
        for kind, width in (("stream", 0.5), ("canal", 0.8), ("river", 1.8)):
            plot_if_any(ww[ww["waterway"] == kind], ax, color=P["water"],
                        linewidth=width * s, zorder=5)

    # Pistes: faint areas, coloured lines by difficulty
    pistes = layers["pistes"]
    if len(pistes):
        level_col = pistes["piste:difficulty"] if "piste:difficulty" in pistes.columns else None
        levels = (level_col.map(PISTE_LEVEL).fillna("other") if level_col is not None
                  else pd.Series("other", index=pistes.index))
        for level, color in P["piste"].items():
            subset = pistes[levels == level]
            plot_if_any(polygons(subset), ax, color=color, alpha=0.12, linewidth=0, zorder=6)
            plot_if_any(lines(subset), ax, color=color, alpha=0.85,
                        linewidth=1.5 * s, zorder=8)

    roads = lines(layers["roads"])
    if len(roads):
        hw = roads["highway"].map(first)
        is_major = hw.isin(MAJOR_ROADS)
        is_minor = hw.isin(MINOR_ROADS)
        is_service = hw == "service"
        is_path = ~(is_major | is_minor | is_service)
        plot_if_any(roads[is_path], ax, color=P["path"], linewidth=0.3 * s, zorder=7)
        plot_if_any(roads[is_service], ax, color=P["road_minor"], linewidth=0.45 * s, zorder=7)
        plot_if_any(roads[is_minor], ax, color=P["road_minor"], linewidth=0.75 * s, zorder=7)
        plot_if_any(roads[is_major], ax, color=P["road_major"], linewidth=1.4 * s, zorder=7)

    plot_if_any(polygons(layers["buildings"]), ax, color=P["building"], linewidth=0, zorder=9)

    # Lifts: thin dark line with a dot at each station
    lifts = lines(layers["lifts"])
    plot_if_any(lifts, ax, color=P["lift"], linewidth=0.9 * s, zorder=10)
    for geom in lifts.geometry:
        parts = geom.geoms if geom.geom_type == "MultiLineString" else [geom]
        for part in parts:
            (x0, y0), (x1, y1) = part.coords[0], part.coords[-1]
            ax.plot([x0, x1], [y0, y1], "o", color=P["lift"],
                    markersize=2.2 * s, linestyle="none", zorder=11)


def fit_text(fig, text_artist, max_width_frac):
    """Shrink a text artist until it fits within max_width_frac of the figure width."""
    renderer = fig.canvas.get_renderer()
    for _ in range(10):
        bbox = text_artist.get_window_extent(renderer=renderer)
        width_frac = bbox.width / fig.bbox.width
        if width_frac <= max_width_frac:
            return
        text_artist.set_fontsize(text_artist.get_fontsize() * max_width_frac / width_frac * 0.98)


def render(layers, center, args):
    lat, lon = center
    w_cm, h_cm, rect, ratio = layout(args.size)
    s = w_cm / 30.0  # scale line widths and fonts with poster size
    P = PALETTE
    plt.rcParams["font.family"] = args.font

    crs = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326").estimate_utm_crs()
    c = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326").to_crs(crs).iloc[0]
    projected = {k: (v.to_crs(crs) if len(v) else v) for k, v in layers.items()}

    fig = plt.figure(figsize=(w_cm / 2.54, h_cm / 2.54), facecolor=P["background"])
    ax = fig.add_axes(rect)
    ax.set_facecolor(P["background"])

    draw_map(ax, projected, s)

    if args.marker:
        m = gpd.GeoSeries([Point(args.marker[1], args.marker[0])], crs="EPSG:4326").to_crs(crs).iloc[0]
        ax.plot(m.x, m.y, "o", color=P["piste"]["intermediate"], markersize=8 * s,
                markeredgecolor="white", markeredgewidth=1.2 * s, zorder=12)

    half_w = args.radius
    half_h = args.radius * ratio
    ax.set_xlim(c.x - half_w, c.x + half_w)
    ax.set_ylim(c.y - half_h, c.y + half_h)
    ax.set_aspect("equal", adjustable="box")
    ax.axis("off")
    ax.add_patch(Rectangle((c.x - half_w, c.y - half_h), 2 * half_w, 2 * half_h,
                           fill=False, linewidth=0.8 * s, edgecolor=P["text"], zorder=20))

    # Text block under the map
    max_w = 1 - 2 * SIDE_MARGIN
    title = fig.text(0.5, TEXT_BAND * 0.62, spaced(args.title), ha="center", va="center",
                     fontsize=1.75 * w_cm, color=P["text"])
    fit_text(fig, title, max_w)
    fig.add_artist(Line2D([0.44, 0.56], [TEXT_BAND * 0.47] * 2, transform=fig.transFigure,
                          color=P["text"], linewidth=0.6 * s))
    sub = fig.text(0.5, TEXT_BAND * 0.36, spaced(args.subtitle), ha="center", va="center",
                   fontsize=0.55 * w_cm, color=P["text"])
    fit_text(fig, sub, max_w)
    ns, ew = ("N" if lat >= 0 else "S"), ("E" if lon >= 0 else "W")
    fig.text(0.5, TEXT_BAND * 0.23, f"{abs(lat):.4f}° {ns}   /   {abs(lon):.4f}° {ew}",
             ha="center", va="center", fontsize=0.42 * w_cm, color=P["text_light"])

    base = args.out or f"hainzenberg_{args.size}"
    fig.savefig(f"{base}.png", dpi=300, facecolor=P["background"])
    fig.savefig(f"{base}.pdf", facecolor=P["background"])
    plt.close(fig)
    return f"{base}.png", f"{base}.pdf"


def main(argv=None):
    args = parse_args(argv)
    if args.lat is not None and args.lon is not None:
        center = (args.lat, args.lon)
    else:
        print(f"Slår '{args.place}' op ...")
        center = ox.geocode(args.place)
    lat, lon = center
    print(f"Midtpunkt: {lat:.5f}, {lon:.5f}  (tjek: https://www.openstreetmap.org/#map=14/{lat:.5f}/{lon:.5f})")

    _, _, _, ratio = layout(args.size)
    dist = math.ceil(max(args.radius, args.radius * ratio) * 1.05)
    print(f"Henter OpenStreetMap-data inden for {dist} m ...")
    layers = fetch_layers(center, dist)

    png, pdf = render(layers, center, args)
    print(f"Færdig: {png} og {pdf}")


if __name__ == "__main__":
    main()