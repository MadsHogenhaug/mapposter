"""Fetching OSM data for a frame, drawing the map, the text block and saving."""

import unicodedata
from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import geopandas as gpd  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import osmnx as ox  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402
from osmnx._errors import InsufficientResponseError  # noqa: E402

from . import contours as contours_mod  # noqa: E402
from . import local_data, overpass  # noqa: E402
from .layers import PALETTES, draw_layer, plot_if_any  # noqa: E402
from .sea import sea_polygons  # noqa: E402

ox.settings.use_cache = True
ox.settings.cache_folder = str(Path.home() / ".cache" / "mapposter")
ox.settings.requests_timeout = 300   # also the [timeout:...] sent in the Overpass query
overpass.install()

SIZES_CM = {
    "A4": (21.0, 29.7),
    "A3": (29.7, 42.0),
    "30x40": (30.0, 40.0),
    "40x50": (40.0, 50.0),
    "50x70": (50.0, 70.0),
}

FALLBACK_FONT = "DejaVu Sans"     # comes with matplotlib, and has most of the world's letters
FONTS = {FALLBACK_FONT: Path(matplotlib.get_data_path()) / "fonts/ttf/DejaVuSans.ttf"}
for _file in sorted((Path(__file__).parent / "fonts").glob("*.ttf")):
    font_manager.fontManager.addfont(_file)
    FONTS[font_manager.get_font(_file).family_name] = _file

# Poster layout
SIDE_MARGIN = 0.07   # of the short side, on all four sides
TEXT_BAND = 0.21     # height of the text band below the map, as a fraction of the
                     # long side, so landscape pages get the same room for text

# The text band: how high in the band (0-1), and font size in points per cm of short side.
TEXT_LINES = {"title": (0.62, 1.75), "subtitle": (0.36, 0.55), "coords": (0.23, 0.42),
              "credit": (0.13, 0.3)}
DIVIDER_AT, DIVIDER_HALF = 0.47, 0.06     # height in the band; half length, of the short side

# Required on every poster by the map data's licence (ODbL), address included.
CREDIT_GAP = "   ·   "
CREDIT = f"© OpenStreetMap contributors{CREDIT_GAP}openstreetmap.org/copyright"


def layout(size, landscape=False):
    """Return page size (cm), map axes rect, the map's height/width ratio and the
    text band's height as a fraction of the page height."""
    w_cm, h_cm = SIZES_CM[size]
    if landscape:
        w_cm, h_cm = h_cm, w_cm
    margin_cm = SIDE_MARGIN * min(w_cm, h_cm)
    band = TEXT_BAND * max(w_cm, h_cm) / h_cm
    mx, my = margin_cm / w_cm, margin_cm / h_cm
    rect = [mx, band, 1 - 2 * mx, 1 - my - band]
    map_w_cm = w_cm * rect[2]
    map_h_cm = h_cm * rect[3]
    return w_cm, h_cm, rect, map_h_cm / map_w_cm, band


def spaced(text):
    """Letter-spacing: 'TIROL' -> 'T I R O L', with wider gaps between words.

    Accents stay on their letter, and joined scripts (Arabic) are left alone."""
    text = unicodedata.normalize("NFC", text)
    if any(unicodedata.bidirectional(c) == "AL" for c in text):
        return " ".join(text.split())
    words = []
    for word in text.split():
        letters = []
        for c in word:
            if letters and unicodedata.category(c).startswith("M"):
                letters[-1] += c
            else:
                letters.append(c)
        words.append(" ".join(letters))
    return "   ".join(words)


def missing_letters(text, font):
    """The characters of `text` that neither `font` nor the fallback font can draw, in
    order. Raises ValueError when the font isn't installed."""
    faces = [font_manager.get_font(font_manager.findfont(
        font_manager.FontProperties(family=name), fallback_to_default=False))
        for name in (font, FALLBACK_FONT)]
    letters = dict.fromkeys(unicodedata.normalize("NFC", text))
    return [c for c in letters if not c.isspace() and unicodedata.category(c) != "Cf"
            and not any(face.get_char_index(ord(c)) for face in faces)]


def fit_text(fig, text_artist, text, max_width_frac):
    """Shrink a text artist until it fits within max_width_frac of the figure width.
    A text far too long first loses its letter-spacing, to stay readable."""
    renderer = fig.canvas.get_renderer()
    if text_artist.get_window_extent(renderer=renderer).width > 2 * max_width_frac * fig.bbox.width:
        text_artist.set_text(" ".join(unicodedata.normalize("NFC", text).split()))
    for _ in range(10):
        bbox = text_artist.get_window_extent(renderer=renderer)
        width_frac = bbox.width / fig.bbox.width
        if width_frac <= max_width_frac:
            return
        text_artist.set_fontsize(text_artist.get_fontsize() * max_width_frac / width_frac * 0.98)


# --- fetching ---------------------------------------------------------------

def _empty(crs="EPSG:4326"):
    return gpd.GeoDataFrame(geometry=[], crs=crs)


def fetch_features(polygon, tags, draw_tags=(), log=print):
    data = local_data.folder()
    if data:
        return local_data.fetch(data, polygon, tags, draw_tags, log)
    overpass.keep_tags = {*tags, *draw_tags}
    try:
        return ox.features_from_polygon(polygon, tags=tags)
    except InsufficientResponseError:
        return _empty()


COASTLINE_TAGS = {"natural": "coastline"}


def merge_tags(tag_dicts):
    """OR-combine osmnx tag dicts: {'natural': 'wood'} + {'natural': ['scree']}
    -> {'natural': ['scree', 'wood']}. True (any value) wins over a value list."""
    merged = {}
    for tags in tag_dicts:
        for key, value in tags.items():
            if value is True or merged.get(key) is True:
                merged[key] = True
                continue
            values = [value] if isinstance(value, str) else list(value)
            merged[key] = sorted(set(merged.get(key, [])) | set(values))
    # sorted keys: the same layers in any order give the same query (and cache hit)
    return dict(sorted(merged.items()))


def match_tags(gdf, tags):
    """Boolean mask of rows that match any of the tags (same rules as osmnx)."""
    mask = pd.Series(False, index=gdf.index)
    for key, value in tags.items():
        if key not in gdf.columns:
            continue
        if value is True:
            mask |= gdf[key].notna()
        else:
            mask |= gdf[key].isin([value] if isinstance(value, str) else value)
    return mask


def fetch_layers(layers, frame, boundary=None, log=print):
    """Fetch all layers for the frame in one request, then split the
    result per layer. Returns {name: GeoDataFrame in frame.crs}."""
    tag_sets = {}
    for layer in layers:
        if layer.name == "sea":
            tag_sets["sea"] = COASTLINE_TAGS
        elif layer.tags is not None:
            tag_sets[layer.name] = (layer.large_tags if frame.is_large and layer.large_tags
                                    else layer.tags)

    everything = _empty(frame.crs)
    overpass.log = log
    if tag_sets:
        wait = "" if local_data.folder() else " (can take a few minutes)"
        log(f"  one request for: {', '.join(tag_sets)}{wait} ...")
        everything = fetch_features(frame.polygon_wgs84(), merge_tags(tag_sets.values()),
                                    [t for layer in layers for t in layer.draw_tags], log)
        if len(everything):
            everything = everything.to_crs(frame.crs)
        log(f"  got {len(everything):,} features")

    data = {}
    for layer in layers:
        if layer.name == "boundary":
            data["boundary"] = (boundary.boundary.to_frame("geometry").to_crs(frame.crs)
                                if boundary is not None else _empty(frame.crs))
            continue
        subset = everything[match_tags(everything, tag_sets[layer.name])] if len(everything) \
            else _empty(frame.crs)
        if layer.name == "sea":
            if len(subset):   # relations are built from ways and lose the coast's direction
                subset = subset[subset.index.get_level_values("element") != "relation"]
            sea = sea_polygons(list(subset.geometry), frame.box())
            subset = gpd.GeoDataFrame(geometry=sea, crs=frame.crs)
        data[layer.name] = subset
    return data


# --- drawing ----------------------------------------------------------------

@dataclass
class Texts:
    title: str
    subtitle: str
    coords: str | None


def render(layers, data, frame, texts, out_base, size="30x40", landscape=False,
           marker=None, legend=False, font=FALLBACK_FONT, preview=False,
           palette="cream", words=None, contours=None):
    """Draw and save the poster. Returns the list of files written.
    `words` translates the legend: {"Easy": "Let", ...}."""
    pal = PALETTES[palette]
    w_cm, h_cm, rect, ratio, band = layout(size, landscape)
    short_cm = min(w_cm, h_cm)
    s = short_cm / 30.0  # scale line widths and fonts with poster size
    plt.rcParams["font.family"] = FALLBACK_FONT      # the small lines must stay readable
    lettering = list(dict.fromkeys([font, FALLBACK_FONT]))

    fig = plt.figure(figsize=(w_cm / 2.54, h_cm / 2.54), facecolor=pal["background"])
    ax = fig.add_axes(rect)
    ax.set_facecolor(pal["background"])

    for layer in sorted(layers, key=lambda lyr: lyr.zorder):
        draw_layer(ax, data[layer.name], layer, pal, s)

    credit = CREDIT
    if contours and contours.lines:
        look = contours_mod.STYLE
        lines = gpd.GeoDataFrame({"heavy": [heavy for heavy, _ in contours.lines]},
                                 geometry=[line for _, line in contours.lines],
                                 crs="EPSG:4326").to_crs(frame.crs)
        for heavy, width in ((False, look["width"]), (True, look["heavy"])):
            plot_if_any(lines[lines["heavy"] == heavy], ax, color=pal[look["color"]],
                        linewidth=width * s, alpha=look["opacity"], zorder=look["zorder"])
        credit += CREDIT_GAP + contours_mod.CREDIT

    if marker:
        m = gpd.GeoSeries(gpd.points_from_xy([marker[1]], [marker[0]]),
                          crs="EPSG:4326").to_crs(frame.crs).iloc[0]
        ax.plot(m.x, m.y, "o", color=pal["piste"]["intermediate"], markersize=8 * s,
                markeredgecolor="white", markeredgewidth=1.2 * s, zorder=12)

    ax.set_xlim(frame.xmin, frame.xmax)
    ax.set_ylim(frame.ymin, frame.ymax)
    ax.set_aspect("equal", adjustable="box")
    ax.axis("off")
    ax.add_patch(Rectangle((frame.xmin, frame.ymin), frame.width, frame.height,
                           fill=False, linewidth=0.8 * s, edgecolor=pal["text"], zorder=20,
                           clip_on=False))

    if legend:
        entries = []
        for layer in layers:
            if layer.legend:
                entries += layer.legend(data[layer.name], layer, pal, s)
        if entries:
            handles, labels = zip(*entries)
            labels = [(words or {}).get(label, label) for label in labels]
            leg = ax.legend(handles, labels, loc="lower left", fontsize=0.3 * short_cm,
                            frameon=True, facecolor=pal["background"],
                            edgecolor=pal["text"], framealpha=0.95, borderpad=0.8)
            leg.get_frame().set_linewidth(0.5 * s)
            leg.set_zorder(21)
            for t in leg.get_texts():
                t.set_color(pal["text"])

    # Text block under the map
    max_w = rect[2]
    divider_half = DIVIDER_HALF * short_cm / w_cm  # same physical length on any page
    at = {line: band * height for line, (height, _) in TEXT_LINES.items()}
    points = {line: size * short_cm for line, (_, size) in TEXT_LINES.items()}
    if texts.title:
        title = fig.text(0.5, at["title"], spaced(texts.title), ha="center",
                         va="center", fontsize=points["title"], color=pal["text"],
                         family=lettering, parse_math=False)   # "$" is a letter here, not maths
        fit_text(fig, title, texts.title, max_w)
    fig.add_artist(Line2D([0.5 - divider_half, 0.5 + divider_half], [band * DIVIDER_AT] * 2,
                          transform=fig.transFigure, color=pal["text"], linewidth=0.6 * s))
    if texts.subtitle:
        sub = fig.text(0.5, at["subtitle"], spaced(texts.subtitle), ha="center",
                       va="center", fontsize=points["subtitle"], color=pal["text"],
                       family=lettering, parse_math=False)
        fit_text(fig, sub, texts.subtitle, max_w)
    if texts.coords:
        fig.text(0.5, at["coords"], texts.coords, ha="center", va="center",
                 fontsize=points["coords"], color=pal["text_light"])
    fig.text(0.5, at["credit"], credit, ha="center", va="center",
             fontsize=points["credit"], color=pal["text_light"])

    Path(out_base).parent.mkdir(parents=True, exist_ok=True)
    if preview:
        files = [f"{out_base}_preview.png"]
        fig.savefig(files[0], dpi=100, facecolor=pal["background"])
    else:
        files = [f"{out_base}.png", f"{out_base}.pdf"]
        fig.savefig(files[0], dpi=300, facecolor=pal["background"])
        fig.savefig(files[1], facecolor=pal["background"])
    plt.close(fig)
    return files


def coords_text(lat, lon):
    ns, ew = ("N" if lat >= 0 else "S"), ("E" if lon >= 0 else "W")
    return f"{abs(lat):.4f}° {ns}   /   {abs(lon):.4f}° {ew}"
