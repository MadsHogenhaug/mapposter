"""Layer registry, themes and palette.

A layer is one kind of thing on the map (forest, roads, pistes, ...): which OSM
tags to fetch and how to draw them. A theme is a named list of layers. The
poster shows the theme's layers, plus --show, minus --hide.

To add a layer: add a Layer to LAYERS (and a colour to PALETTES if needed).
"""

from dataclasses import dataclass, field, replace
from typing import Callable

import pandas as pd
from matplotlib.lines import Line2D

PALETTES = {
    "cream": {
        "background": "#F3EFE7",
        "meadow": "#E8E5D3",
        "farmland": "#ECE6D2",
        "forest": "#C3CDB0",
        "park": "#CAD4B4",
        "wetland": "#D3DCCD",
        "rock": "#DDD9D1",
        "glacier": "#EEF2F3",
        "contour": "#A08A6C",
        "beach": "#EADFC4",
        "water": "#9CBDD1",
        "road_major": "#3F3B36",
        "road_minor": "#5E5953",
        "path": "#A39D94",
        "rail": "#4A4642",
        "building": "#2E2B27",
        "lift": "#1C1A18",
        "boundary": "#2B2925",
        "text": "#2B2925",
        "text_light": "#6E6A64",
        "piste": {
            "easy": "#3D6FB6",
            "intermediate": "#C4453A",
            "advanced": "#1E1E1E",
            "other": "#7D7A74",
        },
    },
    "night": {
        "background": "#151A21",
        "meadow": "#1B232A",
        "farmland": "#1E2429",
        "forest": "#1D2F2B",
        "park": "#20362F",
        "wetland": "#1B2D33",
        "rock": "#2A2F37",
        "glacier": "#38434E",
        "contour": "#7A735E",
        "beach": "#322F29",
        "water": "#2C4C66",
        "road_major": "#F2E3BE",
        "road_minor": "#B5A98C",
        "path": "#6E6A60",
        "rail": "#8F8B84",
        "building": "#5B5F66",
        "lift": "#F4F1EA",
        "boundary": "#F2E3BE",
        "text": "#F2E3BE",
        "text_light": "#A39C8A",
        "piste": {
            "easy": "#5C9DE8",
            "intermediate": "#EB6152",
            "advanced": "#F4F1EA",
            "other": "#9A978F",
        },
    },
    "blue": {
        "background": "#1F4E79",
        "meadow": "#24557F",
        "farmland": "#245380",
        "forest": "#2B6089",
        "park": "#2F668F",
        "wetland": "#275C88",
        "rock": "#33658D",
        "glacier": "#4B7BA0",
        "contour": "#7FA6C6",
        "beach": "#3B6A8F",
        "water": "#143658",
        "road_major": "#FFFFFF",
        "road_minor": "#C6DAEB",
        "path": "#7FA3C2",
        "rail": "#A9C5DD",
        "building": "#8FB3D1",
        "lift": "#FFFFFF",
        "boundary": "#FFFFFF",
        "text": "#FFFFFF",
        "text_light": "#C6DAEB",
        "piste": {
            "easy": "#8FD0FF",
            "intermediate": "#FF9A8A",
            "advanced": "#FFFFFF",
            "other": "#B8C7D4",
        },
    },
    "ink": {
        "background": "#FFFFFF",
        "meadow": "#F6F6F6",
        "farmland": "#F4F4F4",
        "forest": "#E4E4E4",
        "park": "#E9E9E9",
        "wetland": "#EDEDED",
        "rock": "#EEEEEE",
        "glacier": "#F7F7F7",
        "contour": "#8C8C8C",
        "beach": "#F1F1F1",
        "water": "#C4C4C4",
        "road_major": "#000000",
        "road_minor": "#3A3A3A",
        "path": "#9A9A9A",
        "rail": "#4A4A4A",
        "building": "#111111",
        "lift": "#000000",
        "boundary": "#000000",
        "text": "#000000",
        "text_light": "#5E5E5E",
        # slopes keep their colours: they say how hard a slope is
        "piste": {
            "easy": "#2F66B5",
            "intermediate": "#C93A2E",
            "advanced": "#000000",
            "other": "#7D7D7D",
        },
    },
}

PISTE_LEVEL = {
    "novice": "easy", "easy": "easy",
    "intermediate": "intermediate",
    "advanced": "advanced", "expert": "advanced",
    "freeride": "advanced", "extreme": "advanced",
}
PISTE_LABELS = {"easy": "Easy", "intermediate": "Intermediate", "advanced": "Advanced"}

LIFT_TYPES = [
    "cable_car", "gondola", "mixed_lift", "chair_lift", "drag_lift",
    "t-bar", "j-bar", "platter", "rope_tow", "magic_carpet",
]

MAJOR_ROADS = {
    "motorway", "trunk", "primary", "secondary",
    "motorway_link", "trunk_link", "primary_link", "secondary_link",
}
MINOR_ROADS = {
    "tertiary", "tertiary_link", "residential", "unclassified",
    "living_street", "road", "pedestrian",
}
# Drawing sizes the web page's live map uses too. Line widths are at 30 cm poster width.
WATERWAY_WIDTHS = {"stream": 0.5, "canal": 0.8, "river": 1.8}
ROAD_STYLES = {"service": ("road_minor", 0.45), "minor": ("road_minor", 0.75),
               "major": ("road_major", 1.4)}
PATH_TYPES = ["footway", "path", "track", "cycleway", "bridleway", "steps"]


# --- geometry helpers ------------------------------------------------------

def polygons(gdf):
    return gdf[gdf.geometry.geom_type.isin(["Polygon", "MultiPolygon"])]


def lines(gdf):
    return gdf[gdf.geometry.geom_type.isin(["LineString", "MultiLineString"])]


def first(value):
    return value[0] if isinstance(value, list) else value


def plot_if_any(gdf, ax, **kwargs):
    if len(gdf):
        gdf.plot(ax=ax, **kwargs)


# --- the Layer type and default drawing -------------------------------------

@dataclass(frozen=True)
class Layer:
    name: str
    description: str
    tags: dict | None          # OSM tags to fetch; None = not fetched by tag
    kind: str                  # "area" or "line" (default drawing)
    color: str = ""            # palette key
    width: float = 0.5         # line width at 30 cm poster width
    zorder: float = 1
    alpha: float = 1.0
    dashes: tuple | None = None
    dense: bool = False        # dropped on very large frames unless --show
    draw: Callable | None = None     # custom drawing: draw(ax, gdf, layer, pal, s)
    legend: Callable | None = None   # legend(gdf, layer, pal, s) -> [(handle, label)]
    large_tags: dict | None = None   # lighter tags to fetch on very large frames
    draw_tags: tuple = ()            # other tag names the drawing reads (not fetched by)


def draw_default(ax, gdf, layer, pal, s):
    if layer.kind == "area":
        plot_if_any(polygons(gdf), ax, color=pal[layer.color], alpha=layer.alpha,
                    linewidth=0, zorder=layer.zorder)
    else:
        kwargs = {"linestyle": (0, layer.dashes)} if layer.dashes else {}
        plot_if_any(lines(gdf), ax, color=pal[layer.color], alpha=layer.alpha,
                    linewidth=layer.width * s, zorder=layer.zorder, **kwargs)


def draw_layer(ax, gdf, layer, pal, s):
    (layer.draw or draw_default)(ax, gdf, layer, pal, s)


# --- custom drawing (moved from hainzenberg_poster.draw_map) -----------------

def draw_waterways(ax, gdf, layer, pal, s):
    ww = lines(gdf)
    if not len(ww) or "waterway" not in ww.columns:
        return
    for kind, width in WATERWAY_WIDTHS.items():
        plot_if_any(ww[ww["waterway"] == kind], ax, color=pal[layer.color],
                    linewidth=width * s, zorder=layer.zorder)


def piste_levels(gdf):
    if "piste:difficulty" in gdf.columns:
        return gdf["piste:difficulty"].map(PISTE_LEVEL).fillna("other")
    return pd.Series("other", index=gdf.index)


def draw_pistes(ax, gdf, layer, pal, s):
    if not len(gdf):
        return
    levels = piste_levels(gdf)
    for level, color in pal["piste"].items():
        subset = gdf[levels == level]
        plot_if_any(polygons(subset), ax, color=color, alpha=0.12, linewidth=0,
                    zorder=layer.zorder - 2)
        plot_if_any(lines(subset), ax, color=color, alpha=0.85,
                    linewidth=layer.width * s, zorder=layer.zorder)


def legend_pistes(gdf, layer, pal, s):
    present = set(piste_levels(lines(gdf)))
    return [(Line2D([], [], color=pal["piste"][lvl], linewidth=layer.width * s), label)
            for lvl, label in PISTE_LABELS.items() if lvl in present]


def draw_roads(ax, gdf, layer, pal, s):
    roads = lines(gdf)
    if not len(roads) or "highway" not in roads.columns:
        return
    hw = roads["highway"].map(first)
    masks = {"service": hw == "service", "minor": hw.isin(MINOR_ROADS), "major": hw.isin(MAJOR_ROADS)}
    for kind, mask in masks.items():
        color, width = ROAD_STYLES[kind]
        plot_if_any(roads[mask], ax, color=pal[color], linewidth=width * s,
                    zorder=layer.zorder)


def draw_lifts(ax, gdf, layer, pal, s):
    lifts = lines(gdf)
    plot_if_any(lifts, ax, color=pal[layer.color], linewidth=layer.width * s,
                zorder=layer.zorder)
    for geom in lifts.geometry:
        parts = geom.geoms if geom.geom_type == "MultiLineString" else [geom]
        for part in parts:
            (x0, y0), (x1, y1) = part.coords[0], part.coords[-1]
            ax.plot([x0, x1], [y0, y1], "o", color=pal[layer.color],
                    markersize=2.2 * s, linestyle="none", zorder=layer.zorder + 1)


def legend_lifts(gdf, layer, pal, s):
    if not len(lines(gdf)):
        return []
    handle = Line2D([], [], color=pal[layer.color], linewidth=layer.width * s,
                    marker="o", markersize=2.2 * s)
    return [(handle, "Lift")]


# --- the registry -----------------------------------------------------------

_LAYER_LIST = [
    Layer("sea", "Sea, built from the coastline", None, "area", "water", zorder=0.5),
    Layer("meadow", "Meadows, grassland, heath, scrub",
          {"landuse": ["meadow", "grass"], "natural": ["grassland", "heath", "scrub"]},
          "area", "meadow", zorder=1),
    Layer("farmland", "Fields, orchards, vineyards",
          {"landuse": ["farmland", "orchard", "vineyard"]}, "area", "farmland", zorder=1.1),
    Layer("parks", "Parks, gardens, cemeteries, recreation grounds",
          {"leisure": ["park", "garden"], "landuse": ["recreation_ground", "cemetery"]},
          "area", "park", zorder=1.5),
    Layer("forest", "Forest and woodland",
          {"landuse": "forest", "natural": "wood"}, "area", "forest", zorder=2),
    Layer("wetland", "Wetland, marsh, bog", {"natural": "wetland"}, "area", "wetland", zorder=2.2),
    Layer("beach", "Beaches and sand", {"natural": ["beach", "sand"]}, "area", "beach", zorder=2.4),
    Layer("rock", "Bare rock and scree", {"natural": ["bare_rock", "scree"]}, "area", "rock", zorder=3),
    Layer("glacier", "Glaciers", {"natural": "glacier"}, "area", "glacier", zorder=3.2),
    Layer("water", "Lakes and reservoirs",
          {"natural": "water", "landuse": "reservoir"}, "area", "water", zorder=4),
    Layer("waterways", "Rivers, streams and canals",
          {"waterway": ["river", "stream", "canal"]}, "line", "water", zorder=5,
          draw=draw_waterways, large_tags={"waterway": ["river", "canal"]}),
    Layer("paths", "Footpaths, tracks, cycleways", {"highway": PATH_TYPES},
          "line", "path", width=0.3, zorder=7, dense=True),
    Layer("roads", "Roads, sized by importance",
          {"highway": sorted(MAJOR_ROADS | MINOR_ROADS | {"service"})},
          "line", "road_minor", zorder=7.2, draw=draw_roads,
          large_tags={"highway": sorted(MAJOR_ROADS | MINOR_ROADS)}),
    Layer("rail", "Railways and trams",
          {"railway": ["rail", "light_rail", "narrow_gauge", "tram"]},
          "line", "rail", width=0.7, zorder=7.4),
    Layer("pistes", "Ski pistes, coloured by difficulty", {"piste:type": "downhill"},
          "line", "piste", width=1.5, zorder=8, draw=draw_pistes, legend=legend_pistes,
          draw_tags=("piste:difficulty",)),
    Layer("buildings", "Buildings", {"building": True}, "area", "building",
          zorder=9, dense=True),
    Layer("lifts", "Ski lifts and cable cars, with stations",
          {"aerialway": LIFT_TYPES}, "line", "lift", width=0.9, zorder=10,
          draw=draw_lifts, legend=legend_lifts),
    Layer("boundary", "Dashed outline of the area", None, "line", "boundary",
          width=0.8, zorder=11, dashes=(4, 3)),
]
LAYERS = {layer.name: layer for layer in _LAYER_LIST}


# --- themes -----------------------------------------------------------------

@dataclass(frozen=True)
class Theme:
    description: str
    layers: tuple
    overrides: dict = field(default_factory=dict)  # layer name -> Layer field changes


_BASE = ("forest", "meadow", "water", "waterways", "roads", "buildings")

THEMES = {
    "default": Theme("Land cover, water, roads and buildings", ("sea",) + _BASE),
    "ski": Theme("Mountains with pistes and lifts",
                 _BASE + ("rock", "glacier", "paths", "pistes", "lifts")),
    "city": Theme("Streets, rail, parks and buildings",
                  ("sea", "parks", "water", "waterways", "roads", "rail", "buildings")),
    "hiking": Theme("Trails first: paths drawn heavier",
                    ("sea", "forest", "meadow", "rock", "glacier", "water", "waterways",
                     "paths", "roads"),
                    overrides={"paths": {"width": 0.6, "color": "road_minor"}}),
    "coast": Theme("Sea, beaches and the land behind",
                   ("sea", "beach", "forest", "meadow", "water", "waterways",
                    "roads", "buildings")),
    "minimal": Theme("Just roads and water", ("roads", "sea", "water", "waterways")),
}


def parse_names(values):
    """['a,b', 'c'] -> ['a', 'b', 'c'] (for repeatable comma-separated flags)."""
    names = []
    for value in values or []:
        names.extend(n.strip() for n in value.split(",") if n.strip())
    return names


def select_layers(theme="default", show=(), hide=()):
    """Return the Layer objects to draw: theme + show - hide, theme overrides applied.

    Raises ValueError with the valid names when a theme or layer is unknown.
    """
    if theme not in THEMES:
        raise ValueError(f"Unknown theme {theme!r}. Valid themes: {', '.join(THEMES)}")
    unknown = [n for n in [*show, *hide] if n not in LAYERS]
    if unknown:
        raise ValueError(f"Unknown layer(s): {', '.join(unknown)}. "
                         f"Valid layers: {', '.join(LAYERS)}")
    t = THEMES[theme]
    names = [n for n in dict.fromkeys([*t.layers, *show]) if n not in set(hide)]
    return [replace(LAYERS[n], **t.overrides.get(n, {})) for n in names]
