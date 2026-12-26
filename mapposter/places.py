"""Place search in your own data, fast enough to suggest while someone types.

Reads places.parquet from every country in the local data (see local_data.py) once, and
keeps it in memory. Spelling is forgiving: "kobenhavn", "København" and "Copenhagen" all
find the same city.
"""

import math
import re
import unicodedata
from dataclasses import dataclass

from . import local_data

# kind -> (people to assume when the data doesn't say, map radius in metres that suits it)
KINDS = {
    "city": (100_000, 5000), "town": (8_000, 3000), "suburb": (4_000, 1500),
    "village": (800, 1500), "quarter": (1_000, 1200), "island": (500, 4000),
    "hamlet": (50, 1000), "islet": (5, 1000),
}
MAX_QUERY = 80


@dataclass(frozen=True)
class Place:
    name: str
    kind: str
    district: str
    region: str
    country: str      # folder name of its data, e.g. "denmark"
    lat: float
    lon: float
    weight: float     # how likely someone means this one: log10 of its people
    words: str        # its own name, folded, with a space before every word
    others: str       # the same for its other names
    where: str        # and for its district, region and country


_loaded = {}          # {versions in use: places}


def fold(text):
    """Lower case without accents, with æ/ae/aa, ø/oe and ü/ue written alike."""
    text = unicodedata.normalize("NFKD", text.lower().replace("ø", "o").replace("æ", "a")
                                 .replace("ß", "ss"))
    text = "".join(c for c in text if not unicodedata.combining(c))
    for pair, letter in (("aa", "a"), ("ae", "a"), ("oe", "o"), ("ue", "u")):
        text = text.replace(pair, letter)
    return " ".join(re.findall(r"\w+", text))


def tidy(area):
    """'Region Midtjylland' -> 'Midtjylland', 'Aarhus Kommune' -> 'Aarhus'."""
    return re.sub(r"^(Region|Bezirk) | (Kommune|Regionskommune)$", "", area or "")


def _read(country):
    import duckdb

    path = country.path.parent / "places.parquet"
    if not path.exists():
        return []
    con = duckdb.connect()
    try:
        rows = con.execute(
            "SELECT name, other_names, kind, population, district, region, lat, lon "
            "FROM read_parquet(?)", [str(path)]).fetchall()
    finally:
        con.close()
    found = []
    for name, others, kind, people, district, region, lat, lon in rows:
        if kind in KINDS:
            district, region = tidy(district), tidy(region)
            found.append(Place(
                name, kind, district, region, country.key, lat, lon,
                math.log10(max(people or KINDS[kind][0], 1)),
                " " + fold(name), "".join(f" | {fold(o)}" for o in others or []),
                " " + fold(f"{district} {region} {country.key}")))
    return found


def load():
    """Every place in the published versions, most likely first."""
    data = local_data.folder()
    if not data:
        return []
    available = local_data.countries(data)
    key = tuple(str(c.path) for c in available)
    if key not in _loaded:
        places = [place for country in available for place in _read(country)]
        _loaded.clear()
        _loaded[key] = sorted(places, key=lambda place: -place.weight)
    return _loaded[key]


def _score(place, query, words):
    """None when it doesn't match, else higher = better."""
    if place.words == f" {query}":
        return place.weight + 1.5
    if place.words.startswith(f" {query}"):
        return place.weight
    if f"| {query}" in place.others:
        return place.weight - 0.3
    if f" {query}" in place.words:
        return place.weight - 1
    # "skjern ringkøbing": the first word is the place, the rest say where it is
    if len(words) > 1 and (place.words.startswith(f" {words[0]}") or f"| {words[0]}" in place.others):
        if all(f" {w}" in place.words + place.others + place.where for w in words[1:]):
            return place.weight - 0.5
    return None


def search(text, limit=8):
    """The best matches for what someone has typed so far."""
    query = fold(text[:MAX_QUERY])
    if not query:
        return []
    words = query.split()
    scored = [(score, place) for place in load()
              if (score := _score(place, query, words)) is not None]
    scored.sort(key=lambda pair: -pair[0])
    best, seen = [], set()
    for _, place in scored:
        same = (place.name, place.district, place.region)
        if same not in seen:            # a town is often also there as a district
            seen.add(same)
            best.append({"name": place.name, "kind": place.kind, "district": place.district,
                         "region": place.region, "country": place.country,
                         "lat": place.lat, "lon": place.lon, "radius": KINDS[place.kind][1]})
        if len(best) == limit:
            break
    return best
