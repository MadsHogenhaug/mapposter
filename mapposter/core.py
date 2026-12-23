"""The poster pipeline, shared by the command line and the web page:
lookup -> orientation -> frame -> layer selection -> fetch -> render."""

from pathlib import Path

from . import area as area_mod
from .layers import LAYERS, select_layers
from .overpass import ServersBusy
from .render import Texts, coords_text, fetch_layers, layout, missing_letters, render


class PosterError(ValueError):
    """A problem with the request that the user can fix (bad name, bad value)."""


def layers_for(theme="default", show=(), hide=(), only=None):
    """Theme + show - hide, or exactly the layers in `only` when it is given."""
    try:
        if only is not None:
            unknown = [n for n in only if n not in LAYERS]
            if unknown:
                raise ValueError(f"Unknown layer(s): {', '.join(unknown)}. "
                                 f"Valid layers: {', '.join(LAYERS)}")
            return [LAYERS[n] for n in dict.fromkeys(only)]
        return select_layers(theme, show, hide)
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
                          "Use other letters, or a font that has them.")


def make_poster(*, place=None, center=None, radius=None, theme="default", show=(),
                hide=(), only=None, result=None, pad=0.08, orientation="auto",
                size="30x40", title=None, subtitle=None, no_coords=False, legend=False,
                marker=None, font="DejaVu Sans", out=None, preview=False, log=print):
    """Make one poster. Returns the list of files written.

    Give a place, a center (lat, lon), or both. `only` picks exact layers
    instead of theme/show/hide. `log` receives progress lines.
    """
    if not place and not center:
        raise PosterError("Give a place or a centre point.")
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

    if orientation == "auto":
        use_boundary = area is not None and not (center or radius)
        landscape = use_boundary and area_mod.boundary_shape(area) == "landscape"
    else:
        landscape = orientation == "landscape"
    _, _, _, aspect, _ = layout(size, landscape)

    frame, how = area_mod.make_frame(area, aspect, center, radius, pad)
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
    except ServersBusy as e:
        raise PosterError(str(e)) from e

    log("Drawing ...")
    suffix = f"_{size}" + ("_landscape" if landscape else "")
    out_base = out or str(Path("out") / (area_mod.slug(texts.title or place or "poster") + suffix))
    files = render(layers, data, frame, texts, out_base, size=size, landscape=landscape,
                   marker=marker, legend=legend, font=font, preview=preview)
    log("Done: " + "  ".join(files))
    return files
