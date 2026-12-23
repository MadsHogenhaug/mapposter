"""Web request validation: no network, no server."""

import pytest

from mapposter.core import PosterError, layers_for
from mapposter.layers import LAYERS
from mapposter.web import GROUPS, NOT_ON_PAGE, SAFE_NAME, options, poster_args

GOOD = {"lat": "47.2182", "lon": "11.9", "radius": "3000", "layers": ["forest", "pistes"],
        "title": "Hainzenberg", "subtitle": "", "size": "30x40", "orientation": "portrait",
        "coords": True, "legend": True, "quality": "preview"}


def test_good_request():
    args = poster_args(GOOD)
    assert args["center"] == (47.2182, 11.9)
    assert args["radius"] == 3000
    assert args["only"] == ["forest", "pistes"]
    assert args["preview"] is True and args["legend"] is True and args["no_coords"] is False
    assert args["marker"] is None


def test_print_quality_and_marker():
    args = poster_args({**GOOD, "quality": "print", "marker_lat": "47.23", "marker_lon": "11.89"})
    assert args["preview"] is False
    assert args["marker"] == (47.23, 11.89)


@pytest.mark.parametrize("change, message", [
    ({"lat": "95"}, "lat must be between"),
    ({"lon": ""}, "lon is missing"),
    ({"radius": "abc"}, "radius must be a number"),
    ({"radius": "100"}, "radius must be between"),
    ({"layers": []}, "at least one"),
    ({"layers": ["forest", "lava"]}, "Unknown layer"),
    ({"layers": ["boundary"]}, "Unknown layer"),
    ({"radius": "20000", "layers": ["roads", "buildings", "paths"]}, "too big to show buildings and paths"),
    ({"theme": "nope"}, "theme must be one of"),
    ({"theme": ["ski"]}, "theme must be one of"),
    ({"size": "1x1"}, "size must be one of"),
    ({"orientation": "sideways"}, "orientation"),
    ({"marker_lat": "47.2", "marker_lon": ""}, "marker_lon is missing"),
])
def test_bad_requests(change, message):
    with pytest.raises(PosterError, match=message):
        poster_args({**GOOD, **change})


def test_big_map_without_dense_layers_is_fine():
    assert poster_args({**GOOD, "radius": "20000", "layers": ["roads"]})["radius"] == 20000


def test_theme_look_reaches_the_poster():
    args = poster_args({**GOOD, "layers": ["paths"], "theme": "hiking"})
    assert layers_for(theme=args["theme"], only=args["only"])[0].width == 0.6
    assert layers_for(only=["paths"])[0].width == LAYERS["paths"].width


def test_every_layer_is_on_the_page_once():
    grouped = [n for _, names in GROUPS for n in names]
    assert sorted([*grouped, *NOT_ON_PAGE]) == sorted(LAYERS)
    assert len(options()["groups"]) == len(GROUPS)


@pytest.mark.parametrize("name, ok", [
    ("hainzenberg_30x40_ab12.png", True), ("x.pdf", True),
    ("../secret.png", False), ("a/b.png", False), ("x.txt", False), ("", False),
])
def test_file_names(name, ok):
    assert bool(SAFE_NAME.match(name)) is ok


def test_layers_for_only_keeps_order_and_dedupes():
    assert [lyr.name for lyr in layers_for(only=["roads", "forest", "roads"])] == ["roads", "forest"]
    with pytest.raises(PosterError):
        layers_for(only=["nope"])
