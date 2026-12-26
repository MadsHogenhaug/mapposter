"""Pure-logic tests: no network."""

import math

import geopandas as gpd
import pytest
from shapely.geometry import LineString, Point, box

from mapposter.area import center_bounds, default_texts, fit_bounds, make_frame, slug
from mapposter.layers import LAYERS, THEMES, parse_names, select_layers
from mapposter.render import layout, match_tags, merge_tags
from mapposter.sea import sea_polygons


# --- framing ----------------------------------------------------------------

def _aspect(b):
    return (b[3] - b[1]) / (b[2] - b[0])


def test_fit_bounds_pads_and_keeps_centre():
    b = fit_bounds((0, 0, 100, 100), aspect=1.0, pad=0.1)
    assert b == pytest.approx((-10, -10, 110, 110))


@pytest.mark.parametrize("bounds", [(0, 0, 1000, 100), (0, 0, 100, 1000), (5, 5, 6, 6)])
@pytest.mark.parametrize("aspect", [0.75, 1.0, 1.4])
def test_fit_bounds_hits_aspect_and_contains_input(bounds, aspect):
    b = fit_bounds(bounds, aspect, pad=0.08)
    assert _aspect(b) == pytest.approx(aspect)
    assert b[0] <= bounds[0] and b[1] <= bounds[1] and b[2] >= bounds[2] and b[3] >= bounds[3]
    assert (b[0] + b[2]) / 2 == pytest.approx((bounds[0] + bounds[2]) / 2)


def _area_with_boundary(half_deg):
    from mapposter.area import Area
    b = gpd.GeoDataFrame(geometry=[box(11.9 - half_deg, 47.2 - half_deg,
                                       11.9 + half_deg, 47.2 + half_deg)], crs="EPSG:4326")
    return Area("x", "X", 47.2, 11.9, b)


def test_tiny_boundary_falls_back_to_radius():
    from mapposter.area import DEFAULT_RADIUS, make_frame
    frame, how = make_frame(_area_with_boundary(0.0002), aspect=1.0)  # ~30 m square
    assert frame.width == pytest.approx(2 * DEFAULT_RADIUS)
    assert "radius" in how


def test_normal_boundary_is_fitted():
    from mapposter.area import make_frame
    frame, how = make_frame(_area_with_boundary(0.03), aspect=1.0)  # ~4.5 x 6.7 km
    # the 6.7 km height plus 8% padding each side sets the size: ~7.7 km square
    assert "fitted" in how and 7000 < frame.width < 8500


def test_center_bounds():
    assert center_bounds(0, 0, 3000, 1.5) == (-3000, -4500, 3000, 4500)


def test_layout_portrait_and_landscape():
    w, h, rect, ratio, band = layout("30x40")
    assert (w, h) == (30, 40) and ratio > 1
    assert band == pytest.approx(0.21) and rect[0] == pytest.approx(0.07)
    w, h, rect, ratio, band_l = layout("30x40", landscape=True)
    assert (w, h) == (40, 30) and ratio < 1
    # the text band has the same physical height in both orientations
    assert band_l * 30 == pytest.approx(band * 40)
    # and the side margins are the same physical width
    assert rect[0] * 40 == pytest.approx(0.07 * 30)


@pytest.mark.parametrize("lat, lon, radius, message", [
    (85, 20, 3000, "too close to the pole"), (-90, 0, 3000, "too close to the pole"),
    (-16.8, 179.99, 3000, "180° line"), (56, 10, 80_000, "the limit is 150 km"),
])
def test_unsupported_places(lat, lon, radius, message):
    from mapposter.core import PosterError, make_poster
    with pytest.raises(PosterError, match=message):
        make_poster(center=(lat, lon), radius=radius, title="x", log=lambda line: None)


# --- layer selection ----------------------------------------------------------

def names(layers):
    return [lyr.name for lyr in layers]


def test_theme_show_hide():
    got = names(select_layers("city", show=["pistes"], hide=["rail"]))
    assert "pistes" in got and "rail" not in got and "buildings" in got


def test_show_existing_layer_is_not_duplicated():
    got = names(select_layers("default", show=["roads"]))
    assert got.count("roads") == 1


def test_unknown_layer_lists_valid_ones():
    with pytest.raises(ValueError, match="Valid layers: .*forest"):
        select_layers("default", show=["nonsense"])


def test_unknown_theme():
    with pytest.raises(ValueError, match="Valid themes"):
        select_layers("nope")


def test_themes_with_water_include_the_sea():
    # OSM has the open sea only as coastline: without it a harbour stays blank
    for name, theme in THEMES.items():
        assert "sea" in theme.layers or name == "ski"


def test_theme_override_applies():
    paths = {lyr.name: lyr for lyr in select_layers("hiking")}["paths"]
    assert paths.width == 0.6 and paths.width != LAYERS["paths"].width


def test_all_theme_layers_exist():
    for theme in THEMES.values():
        assert all(n in LAYERS for n in theme.layers)


def test_parse_names():
    assert parse_names(["a, b", "c", ""]) == ["a", "b", "c"]
    assert parse_names(None) == []


# --- one combined request, split locally -----------------------------------------

def test_merge_tags():
    merged = merge_tags([{"natural": "wood", "landuse": "forest"},
                         {"natural": ["scree", "wood"]},
                         {"building": True}, {"building": ["house"]}])
    assert merged == {"natural": ["scree", "wood"], "landuse": ["forest"], "building": True}


def test_merge_tags_ignores_layer_order():
    a, b = LAYERS["roads"].tags, LAYERS["water"].tags
    assert list(merge_tags([a, b]).items()) == list(merge_tags([b, a]).items())


def test_match_tags_splits_like_osmnx():
    gdf = gpd.GeoDataFrame(
        {"natural": ["wood", "scree", None, None],
         "building": [None, None, "yes", None],
         "highway": [None, None, None, "footway"]},
        geometry=[Point(i, 0) for i in range(4)])
    assert list(match_tags(gdf, LAYERS["forest"].tags)) == [True, False, False, False]
    assert list(match_tags(gdf, LAYERS["buildings"].tags)) == [False, False, True, False]
    assert list(match_tags(gdf, LAYERS["paths"].tags)) == [False, False, False, True]
    assert not match_tags(gdf, {"piste:type": "downhill"}).any()  # missing column


# --- text defaults -------------------------------------------------------------

def test_default_texts_skips_postcode():
    t, s = default_texts("Ribe, Esbjerg Municipality, Region of Southern Denmark, 6760, Denmark")
    assert t == "RIBE"
    assert s == "REGION OF SOUTHERN DENMARK · DENMARK"


def test_default_texts_short_name():
    assert default_texts("Denmark") == ("DENMARK", "")


def test_slug():
    assert slug("Hainzenberg, Österreich") == "hainzenberg-osterreich"
    assert slug("!!!") == "poster"


# --- sea -------------------------------------------------------------------------

FRAME = box(0, 0, 10, 10)


def sea_area(lines):
    return sum(p.area for p in sea_polygons(lines, FRAME))


def test_straight_coast_water_on_the_right():
    # heading east: right-hand side is south, so the lower half is sea
    sea = sea_polygons([LineString([(-1, 5), (11, 5)])], FRAME)
    assert sum(p.area for p in sea) == pytest.approx(50)
    assert all(p.centroid.y < 5 for p in sea)


def test_reversed_coast_flips_side():
    sea = sea_polygons([LineString([(11, 5), (-1, 5)])], FRAME)
    assert all(p.centroid.y > 5 for p in sea)


def test_island_is_land_in_open_sea():
    # OSM islands run counter-clockwise (land on the left)
    ring = [(5 + math.cos(a) * 2, 5 + math.sin(a) * 2)
            for a in [i * 2 * math.pi / 32 for i in range(32)]]
    ring.append(ring[0])  # OSM closed ways end on the exact start node
    sea = sea_polygons([LineString(ring)], FRAME)
    total = sum(p.area for p in sea)
    island = Point(5, 5).buffer(2, quad_segs=8).area
    assert total == pytest.approx(100 - island, rel=0.02)
    assert not any(p.contains(Point(5, 5)) for p in sea)


def test_island_with_a_second_tag_is_land_too():
    # osmnx turns a closed coastline that is also place=island into a Polygon
    island = box(4, 4, 6, 6)                          # counter-clockwise, as in OSM
    coast = LineString([(-1, 9), (11, 9)])            # sea below, land above
    assert sea_area([coast, island]) == pytest.approx(90 - 4)


def test_coast_in_several_pieces():
    # one coastline split into two OSM ways still works
    lines = [LineString([(-1, 5), (4, 5)]), LineString([(4, 5), (11, 5)])]
    assert sea_area(lines) == pytest.approx(50)


def test_no_coast_no_sea():
    assert sea_polygons([], FRAME) == []
    assert sea_polygons([LineString([(20, 20), (30, 30)])], FRAME) == []


def test_north_is_straight_up():
    """At the edge of a standard map zone, north used to lean over by about 2 degrees."""
    frame, _ = make_frame(None, 1.3, center=(47.2, 11.9), radius=3000)
    points = gpd.GeoSeries(gpd.points_from_xy([11.9, 11.9], [47.19, 47.21]), crs="EPSG:4326").to_crs(frame.crs)
    assert abs(points.iloc[0].x - points.iloc[1].x) < 0.01
    lat, lon = frame.center_latlon()
    assert (round(lat, 6), round(lon, 6)) == (47.2, 11.9)
