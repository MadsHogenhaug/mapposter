"""The `poster` command."""

import argparse
import sys

from . import area as area_mod
from .contours import AUTO_RELIEF, SHOW
from .core import PosterError, make_poster
from .layers import LAYERS, PALETTES, THEMES, parse_names
from .render import FALLBACK_FONT, FONTS, SIZES_CM

EXAMPLES = """\
examples:
  poster "Hainzenberg, Tirol, Österreich" --theme ski --legend
  poster "Ribe, Danmark" --theme city --hide paths --size 50x70
  poster "Skagen, Danmark" --theme coast --show rail
  poster "Zell am Ziller" --show pistes,lifts --radius 4000 --marker 47.2311 11.8995
  poster "Ribe" --preview          fast 100 dpi PNG for trying things out
"""


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        prog="poster",
        description="Make a print-ready map poster of a place from OpenStreetMap data.",
        epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("place", nargs="?", help='Place to look up, e.g. "Ribe, Danmark"')

    what = p.add_argument_group("what to show")
    what.add_argument("--theme", default="default", help="Theme (see --list-themes)")
    what.add_argument("--show", action="append", metavar="LAYERS",
                      help="Add layers, comma-separated (see --list-layers)")
    what.add_argument("--hide", action="append", metavar="LAYERS",
                      help="Remove layers, comma-separated")
    what.add_argument("--list-layers", action="store_true", help="List layers and exit")
    what.add_argument("--list-themes", action="store_true", help="List themes and exit")
    what.add_argument("--legend", action="store_true", help="Add a key for pistes and lifts")
    what.add_argument("--contours", choices=SHOW, default="auto",
                      help=f"Contour lines: auto draws them where the map rises more than "
                           f"{AUTO_RELIEF} m (needs local data with heights)")
    what.add_argument("--contour-step", type=float, metavar="M",
                      help="Metres between contour lines (default: picked to suit the area)")
    what.add_argument("--marker", type=float, nargs=2, metavar=("LAT", "LON"),
                      help="Put a dot on the map, e.g. at a hotel")

    where = p.add_argument_group("framing")
    where.add_argument("--result", type=int, metavar="N",
                       help="Use the N-th search match instead of the best one with a boundary")
    where.add_argument("--center", type=float, nargs=2, metavar=("LAT", "LON"),
                       help="Centre the map here instead of fitting the boundary")
    where.add_argument("--radius", type=float, metavar="M",
                       help=f"Half the map width in metres (default {area_mod.DEFAULT_RADIUS} "
                            "when not fitting a boundary)")
    where.add_argument("--pad", type=float, default=0.08,
                       help="Padding around the boundary, as a fraction (default 0.08)")
    where.add_argument("--orientation", choices=["auto", "portrait", "landscape"],
                       default="auto", help="auto follows the boundary's shape")

    look = p.add_argument_group("page and text")
    look.add_argument("--size", choices=SIZES_CM.keys(), default="30x40", help="Poster size in cm")
    look.add_argument("--title", help="Default: the place name")
    look.add_argument("--subtitle", help="Default: region · country")
    look.add_argument("--no-coords", action="store_true", help="Leave out the coordinates line")
    look.add_argument("--font", default=FALLBACK_FONT,
                      help=f"Font for title and subtitle: {', '.join(FONTS)}, or any installed font")
    look.add_argument("--palette", choices=PALETTES, default="cream", help="Colours")
    look.add_argument("--out", help="Output path without extension (default: out/<place>_<size>)")
    look.add_argument("--preview", action="store_true", help="Fast 100 dpi PNG only")
    return p, p.parse_args(argv)


def list_layers():
    width = max(map(len, LAYERS))
    for name, layer in LAYERS.items():
        print(f"  {name:<{width}}  {layer.description}")


def list_themes():
    width = max(map(len, THEMES))
    for name, theme in THEMES.items():
        print(f"  {name:<{width}}  {theme.description}")
        print(f"  {'':<{width}}  {', '.join(theme.layers)}")


def main(argv=None):
    sys.stdout.reconfigure(line_buffering=True)  # show progress even when piped
    parser, args = parse_args(argv)
    if args.list_layers:
        return list_layers()
    if args.list_themes:
        return list_themes()
    if not args.place and not args.center:
        parser.error("give a place, or --center LAT LON")
    if not args.place and args.title is None:
        parser.error("--title is needed when there is no place")
    if args.contour_step is not None and not 1 <= args.contour_step <= 1000:
        parser.error("--contour-step must be between 1 and 1000")
    try:
        make_poster(
            place=args.place, center=args.center, radius=args.radius, theme=args.theme,
            show=parse_names(args.show), hide=parse_names(args.hide), result=args.result,
            pad=args.pad, orientation=args.orientation, size=args.size, title=args.title,
            subtitle=args.subtitle, no_coords=args.no_coords, legend=args.legend,
            contours=args.contours, contour_step=args.contour_step,
            marker=args.marker, font=args.font, palette=args.palette, out=args.out, preview=args.preview)
    except PosterError as e:
        parser.error(str(e))


if __name__ == "__main__":
    sys.exit(main())
