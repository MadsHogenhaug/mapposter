"""The poster pipeline, shared by the command line and the web page:
lookup -> orientation -> frame -> layer selection -> fetch -> render."""

from dataclasses import replace
from pathlib import Path

import geopandas as gpd

from . import area as area_mod
from . import contours as contours_mod
from . import local_data
from .layers import LAYERS, PALETTES, THEMES, select_layers
from .local_data import LocalDataError
from .overpass import ServersBusy
from .render import FALLBACK_FONT, Texts, coords_text, fetch_layers, layout, missing_letters, render


class PosterError(ValueError):
    """A problem with the request that the user can fix (bad name, bad value).
    `code` and `values` let the web page say it in the reader's language."""

    def __init__(self, message, code="other", **values):
        super().__init__(message)
        self.code, self.values = code, values


def layers_for(theme="default", show=(), hide=(), only=None):
    """Theme + show - hide, or exactly the layers in `only` when it is given.
    Either way the theme decides how a layer looks (hiking draws paths heavier)."""
    try:
        themed = select_layers(theme, show, hide)
        if only is not None:
            unknown = [n for n in only if n not in LAYERS]
            if unknown:
                raise ValueError(f"Unknown layer(s): {', '.join(unknown)}. "
                                 f"Valid layers: {', '.join(LAYERS)}")
            looks = THEMES[theme].overrides
            return [replace(LAYERS[n], **looks.get(n, {})) for n in dict.fromkeys(only)]
        return themed
    except ValueError as e:
        raise PosterError(str(e)) from e


def check_font(texts, font):
    """Refuse text the font can't draw: it would print as empty boxes."""
    try:
        missing = missing_letters(texts.title + texts.subtitle, font)
    except ValueError as e:
        raise PosterError(f"The font {font!r} is not installed.") from e
    if missing:
        raise PosterError(f"The font {font!r} can't draw {' '.join(missing)}. "
                          "Use other letters, or a font that has them.",
                          "letters", letters=" ".join(missing))


def check_marker(marker, frame):
    lat, lon = marker
    point = gpd.GeoSeries(gpd.points_from_xy([lon], [lat]), crs="EPSG:4326").to_crs(frame.crs)
    if not point.iloc[0].within(frame.box()):
        raise PosterError("The marker is outside the map. Move it, or use a bigger radius.",
                          "marker")


def contours_for(frame, show, step, log):
    """The contour lines for the frame, or None."""
    if show == "off":
        return None
    try:
        found = contours_mod.make(local_data.folder(), frame.polygon_wgs84().bounds, show, step)
    except LocalDataError as e:
        raise PosterError(str(e), e.code) from e
    if found is None:
        if show == "on":
            raise PosterError("There are no heights for this area, so no contour lines. They need "
                              "MAPPOSTER_DATA and `osm-pipeline heights`.", "heights")
        return None
    if found.shown:
        log(f"  contour lines every {found.step:g} m ({found.relief:.0f} m from lowest to highest)")
    return found


def make_poster(*, place=None, center=None, radius=None, theme="default", show=(),
                hide=(), only=None, result=None, pad=0.08, orientation="auto",
                size="30x40", title=None, subtitle=None, no_coords=False, legend=False,
                marker=None, font=FALLBACK_FONT, palette="cream", words=None, out=None,
                contours="auto", contour_step=None, preview=False, log=print):
    """Make one poster. Returns the list of files written.

    Give a place, a center (lat, lon), or both. `only` picks exact layers
    instead of theme/show/hide. `contours` is "auto" (only where the ground rises more than
    200 m), "on" or "off"; `contour_step` is the metres between lines. `log` receives progress lines.
    """
    if not place and not center:
        raise PosterError("Give a place or a centre point.")
    if palette not in PALETTES:
        raise PosterError(f"Unknown palette {palette!r}. Valid palettes: {', '.join(PALETTES)}")
    layers = layers_for(theme, show, hide, only)
    explicit = set(only or show)

    area = None
    if place:
        log(f"Looking up {place!r} ...")
        try:
            area = area_mod.lookup(place, result)
        except LookupError as e:
            raise PosterError(str(e)) from e
        kind = "boundary" if area.boundary is not None else "point only, no boundary"
        log(f"  matched: {area.display_name}  ({kind})")
        log(f"  check:   {area.osm_link}")

    try:
        if orientation == "auto":
            use_boundary = area is not None and not (center or radius)
            landscape = use_boundary and area_mod.boundary_shape(area) == "landscape"
        else:
            landscape = orientation == "landscape"
        _, _, _, aspect, _ = layout(size, landscape)
        frame, how = area_mod.make_frame(area, aspect, center, radius, pad)
        area_mod.check_frame(frame)
    except area_mod.UnsupportedPlace as e:
        raise PosterError(str(e), "place") from e
    if marker:
        check_marker(marker, frame)
    log(f"Map frame: {frame.width / 1000:.1f} x {frame.height / 1000:.1f} km, "
        f"{'landscape' if landscape else 'portrait'}, {how}")

    if frame.is_large:
        dropped = [lyr.name for lyr in layers if lyr.dense and lyr.name not in explicit]
        if dropped:
            log(f"  large frame: leaving out {', '.join(dropped)} "
                f"(add with --show {','.join(dropped)})")
        layers = [lyr for lyr in layers if lyr.name not in dropped]

    if any(lyr.name == "boundary" for lyr in layers) and (area is None or area.boundary is None):
        log("  no boundary to outline; skipping the boundary layer")
        layers = [lyr for lyr in layers if lyr.name != "boundary"]

    default_title, default_sub = area_mod.default_texts(area.display_name) if area else ("", "")
    lat, lon = frame.center_latlon()
    texts = Texts(
        title=title if title is not None else default_title,
        subtitle=subtitle if subtitle is not None else default_sub,
        coords=None if no_coords else coords_text(lat, lon),
    )

    check_font(texts, font)

    log("Fetching OpenStreetMap data ...")
    try:
        data = fetch_layers(layers, frame, area.boundary if area else None, log=log)
    except (ServersBusy, LocalDataError) as e:
        raise PosterError(str(e), e.code) from e

    heights = contours_for(frame, contours, contour_step, log)
    if not any(len(found) for found in data.values()):
        raise PosterError("Nothing you picked was found in this area. "
                          "Pick more to show, or use a bigger radius.", "nothing")

    log("Drawing ...")
    suffix = f"_{size}" + ("_landscape" if landscape else "")
    out_base = out or str(Path("out") / (area_mod.slug(texts.title or place or "poster") + suffix))
    files = render(layers, data, frame, texts, out_base, size=size, landscape=landscape,
                   marker=marker, legend=legend, font=font, preview=preview,
                   palette=palette, words=words, contours=heights)
    log("Done: " + "  ".join(files))
    return files
