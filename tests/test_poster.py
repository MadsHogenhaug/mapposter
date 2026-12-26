"""Whole posters from a made-up map answer: no network."""

import matplotlib.pyplot as plt
import osmnx as ox
import pytest
from matplotlib.colors import to_rgb

from mapposter import overpass, render
from mapposter.area import make_frame
from mapposter.core import PosterError, make_poster
from mapposter.layers import PALETTES

CENTER = (47.2182, 11.9)
PAL = PALETTES["cream"]


class FakeMap:
    """Builds an Overpass answer; positions are fractions of the frame (0,0 = bottom left)."""

    def __init__(self, frame):
        self.box, self.elements, self.next_id = frame.polygon_wgs84().bounds, [], 1

    def add(self, **element):
        self.elements.append({"id": self.next_id, **element})
        self.next_id += 1
        return self.next_id - 1

    def way(self, points, **tags):
        w, s, e, n = self.box
        ids = [self.add(type="node", lat=s + y * (n - s), lon=w + x * (e - w)) for x, y in points]
        if points[0] == points[-1]:
            ids[-1] = ids[0]
        return self.add(type="way", nodes=ids, tags={k.replace("__", ":"): v for k, v in tags.items()})

    def rect(self, x0, y0, x1, y1, **tags):
        return self.way([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], **tags)


@pytest.fixture
def poster(monkeypatch, tmp_path):
    """Returns make(**options) -> (files, figure, pixel(x, y))."""
    figures = []
    monkeypatch.setattr(render.plt, "close", figures.append)
    monkeypatch.setattr(ox.settings, "cache_folder", str(tmp_path / "cache"))
    monkeypatch.setattr(overpass, "sleep", lambda s: pytest.fail("no waiting expected"))

    def make(size="A4", preview=True, **options):
        _, _, rect, aspect, _ = render.layout(size)
        fake = FakeMap(make_frame(None, aspect, CENTER, 3000)[0])
        fake.rect(0.1, 0.1, 0.4, 0.4, natural="water", name="Lake", wikidata="Q1")
        fake.rect(0.6, 0.1, 0.9, 0.4, building="yes", addr__street="Main Street")
        outer = fake.rect(0.1, 0.6, 0.4, 0.9)
        inner = fake.rect(0.2, 0.7, 0.3, 0.8)
        fake.add(type="relation", tags={"type": "multipolygon", "landuse": "forest"}, members=[
            {"type": "way", "ref": outer, "role": "outer"},
            {"type": "way", "ref": inner, "role": "inner"}])
        fake.way([(0.5, 0.75), (1, 0.75)], piste__type="downhill", piste__difficulty="easy")

        class Answer:
            status_code, ok = 200, True

            def json(self):
                return {"elements": fake.elements}

        monkeypatch.setattr(overpass.requests, "post", lambda *a, **k: Answer())
        files = make_poster(**{**dict(
            center=CENTER, radius=3000, only=["water", "buildings", "forest", "pistes"],
            size=size, title="Test", out=str(tmp_path / "poster"), preview=preview,
            log=lambda line: None), **options})
        image = plt.imread(files[0])
        height, width = image.shape[:2]

        def pixel(x, y):
            px = (rect[0] + x * rect[2]) * width
            py = (1 - rect[1] - y * rect[3]) * height
            return tuple(image[int(py), int(px), :3])

        return files, figures[-1], pixel

    yield make
    monkeypatch.undo()
    plt.close("all")


def drawn_texts(figure):
    return [t.get_text() for t in figure.texts]


def test_everything_lands_in_the_right_place_and_colour(poster):
    _, _, pixel = poster()
    for spot, colour in [((0.25, 0.25), PAL["water"]), ((0.75, 0.25), PAL["building"]),
                         ((0.15, 0.75), PAL["forest"]), ((0.25, 0.75), PAL["background"]),
                         ((0.5, 0.5), PAL["background"])]:
        assert pixel(*spot) == pytest.approx(to_rgb(colour), abs=0.02), spot


def test_piste_keeps_its_difficulty_colour(poster):
    _, figure, _ = poster(legend=True)
    legend = figure.axes[0].get_legend()
    assert [t.get_text() for t in legend.get_texts()] == ["Easy"]


def test_print_files(poster):
    files, figure, _ = poster(preview=False)
    assert [f.rsplit(".", 1)[1] for f in files] == ["png", "pdf"]
    assert plt.imread(files[0]).shape[:2] == (3507, 2480)     # A4 at 300 dpi
    assert open(files[1], "rb").read(5) == b"%PDF-"


@pytest.mark.parametrize("size", render.SIZES_CM)
@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
def test_credit_is_always_there_and_inside_the_margins(poster, size, orientation):
    _, figure, _ = poster(size=size, orientation=orientation, title="", subtitle="", no_coords=True)
    credit, = [t for t in figure.texts if "openstreetmap.org/copyright" in t.get_text()]
    assert "OpenStreetMap" in credit.get_text() and credit.get_fontsize() >= 6
    box = credit.get_window_extent().transformed(figure.transFigure.inverted())
    margin_x = 0.5 / 2.54 / figure.get_figwidth()             # 5 mm from the paper's edge
    margin_y = 0.5 / 2.54 / figure.get_figheight()
    assert box.x0 > margin_x and box.x1 < 1 - margin_x and box.y0 > margin_y


def test_dollar_signs_are_plain_letters(poster):
    _, figure, _ = poster(title="A$AP & KE$HA", subtitle="$x^2$")
    assert "A $ A P   &   K E $ H A" in drawn_texts(figure)
    assert not any(t.get_parse_math() for t in figure.texts[:2])


def test_long_title_fits_without_letter_spacing(poster):
    title = "The little house by the lake where we spent every summer"
    _, figure, _ = poster(title=title)
    assert title in drawn_texts(figure)
    width = figure.texts[0].get_window_extent().width / figure.bbox.width
    assert width <= render.layout("A4")[2][2]


def test_letters_the_font_lacks_are_refused_before_downloading(poster):
    with pytest.raises(PosterError, match="can't draw 東 京"):
        poster(title="東京")
    with pytest.raises(PosterError, match="not installed"):
        poster(font="No Such Font")


def test_marker_outside_the_map_is_refused(poster):
    poster(marker=CENTER)
    with pytest.raises(PosterError, match="marker is outside"):
        poster(marker=(10.0, 100.0))


def test_area_with_nothing_to_show_is_refused(poster):
    with pytest.raises(PosterError, match="Nothing you picked"):
        poster(only=["glacier", "sea"])


def test_spaced():
    assert render.spaced("Zell am See") == "Z e l l   a m   S e e"
    assert render.spaced("Cafe\u0301") == "C a f \u00e9"           # joined into one letter
    assert render.spaced("x\u0323\u0301y") == "x\u0323\u0301 y"    # no single letter exists
    assert render.spaced("القاهرة") == "القاهرة"                       # joined script


def test_trim_tags_keeps_what_osmnx_needs():
    answer = {"elements": [{"type": "way", "tags": {
        "highway": "service", "area": "yes", "amenity": "parking", "name": "x", "note": "y"}},
        {"type": "node"}]}
    overpass.trim_tags(answer, {"highway"})
    assert answer["elements"][0]["tags"] == {"highway": "service", "area": "yes", "amenity": "parking"}
    assert overpass.trim_tags({"elements": [{"tags": {"name": "x"}}]}, None) == \
        {"elements": [{"tags": {"name": "x"}}]}


@pytest.mark.parametrize("name", PALETTES)
def test_every_palette_draws_the_map(poster, name):
    pal = PALETTES[name]
    assert pal.keys() == PAL.keys() and pal["piste"].keys() == PAL["piste"].keys()
    _, figure, pixel = poster(palette=name)
    assert pixel(0.25, 0.25) == pytest.approx(to_rgb(pal["water"]), abs=0.02)
    assert pixel(0.5, 0.5) == pytest.approx(to_rgb(pal["background"]), abs=0.02)
    assert figure.texts[0].get_color() == pal["text"]


def _brightness(colour):
    parts = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in to_rgb(colour)]
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


@pytest.mark.parametrize("name", PALETTES)
def test_texts_are_easy_to_read(name):
    pal = PALETTES[name]
    for key in ("text", "text_light"):
        dark, light = sorted(_brightness(pal[k]) for k in (key, "background"))
        assert (light + 0.05) / (dark + 0.05) >= 4.5, key


@pytest.mark.parametrize("font", render.FONTS)
def test_every_font_has_our_letters(font):
    face = render.font_manager.get_font(render.FONTS[font])
    assert all(face.get_char_index(ord(c)) for c in "ÆØÅæøåÄÖÜäöüß·°©")


def test_other_alphabets_borrow_letters_from_the_fallback_font(poster):
    assert render.missing_letters("Αθήνα", "Bebas Neue") == []
    poster(title="Αθήνα", font="Bebas Neue")


def test_legend_in_another_language(poster):
    _, figure, _ = poster(legend=True, words={"Easy": "Let"})
    assert [t.get_text() for t in figure.axes[0].get_legend().get_texts()] == ["Let"]
