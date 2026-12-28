# mapposter

Print-ready map posters of any place, from OpenStreetMap data. Pick a spot (or a
place name), say what you want on the map (forest, ski slopes, sea, roads, ...)
and it writes a 300 dpi PNG and a vector PDF. Send the PDF to the printer.

Two ways to use it:

- **A web page** on your own computer: search for a place and arrange the poster on a
  live map. Start it with `poster-web`.
- **A command**: `poster "Hainzenberg, Tirol, Österreich" --theme ski`.

## Setup

You need **Python 3.11 or newer** (3.13 recommended) and **git**. Everything else
is installed into a folder inside the project (`.venv`), so nothing touches the rest
of your computer.

No GitHub account is needed to download it. If you'd rather not use git at all,
click **Code → Download ZIP** on the GitHub page, unzip it, and run the commands
below from inside the unzipped folder (skipping `git clone` and `cd mapposter`).

### macOS

1. Install Python and git, if you don't have them. With [Homebrew](https://brew.sh):

   ```bash
   brew install python git
   ```

   (Or the installer from [python.org](https://www.python.org/downloads/macos/).)

2. Get the code and install (in Terminal):

   ```bash
   git clone https://github.com/MadsHogenhaug/mapposter.git
   cd mapposter
   python3 -m venv .venv
   .venv/bin/pip install -e .
   ```

3. Start the web page and open it:

   ```bash
   .venv/bin/poster-web
   open http://localhost:8765
   ```

   Stop it with `Ctrl+C`. The command line tool is `.venv/bin/poster`.

### Windows

1. Install Python and git, if you don't have them (in PowerShell):

   ```powershell
   winget install Python.Python.3.13 Git.Git
   ```

   Then close and reopen PowerShell so it finds them. (Or use the installer from
   [python.org](https://www.python.org/downloads/windows/) and tick
   *Add python.exe to PATH*.)

2. Get the code and install:

   ```powershell
   git clone https://github.com/MadsHogenhaug/mapposter.git
   cd mapposter
   py -m venv .venv
   .venv\Scripts\pip install -e .
   ```

3. Start the web page, then open http://localhost:8765 in your browser:

   ```powershell
   .venv\Scripts\poster-web
   ```

   Stop it with `Ctrl+C`. The command line tool is `.venv\Scripts\poster`.

### Linux / WSL

```bash
git clone https://github.com/MadsHogenhaug/mapposter.git
cd mapposter
python3 -m venv .venv            # on Ubuntu you may first need: sudo apt install python3-venv
.venv/bin/pip install -e .
.venv/bin/poster-web             # then open http://localhost:8765
```

On WSL, a browser in Windows reaches the page at http://localhost:8765 too.

### Updating later

```bash
git pull
.venv/bin/pip install -e .        # Windows: .venv\Scripts\pip install -e .
```

(If you activate the environment first, with `source .venv/bin/activate` on
macOS/Linux or `.venv\Scripts\Activate.ps1` on Windows, you can type just `poster`
and `poster-web`.)

## The web page

```bash
poster-web            # then open http://localhost:8765
```

The poster itself is a live map: search for a place, drag and zoom it, pick a style,
colours and a font, and change the texts. It speaks English and Danish. **Create poster** draws the real one, and then you can download it as a
print-ready PDF or PNG. Files are also kept in `out/web/` in the project folder.

- Place search, the greyed-out areas without data, and ski slopes on the live map need
  your own map data (see `MAPPOSTER_DATA`). Without it, drag the map to a place.
- The live map's background comes from [OpenFreeMap](https://openfreemap.org), so your
  browser asks their server for the area you look at.
- **Frame** shows the poster in a wood, metal or painted frame, or on a hanger, to scale. It is
  only for looking at: the downloads are the poster without a frame.
- The address holds the whole design, so a bookmark or **Copy link** brings it back. The
  page also remembers your last design.
- It listens on 127.0.0.1 only, so other machines can't reach it. `--port` changes
  the port.
- Posters are made one at a time; a second request waits its turn.

## The command line

```bash
poster "Hainzenberg, Tirol, Österreich" --theme ski --legend
poster "Ribe, Danmark" --theme city --hide rail --size 50x70
poster "Skagen, Danmark" --theme coast --show rail
poster --center 47.2182 11.9000 --radius 3000 --theme ski --title Hainzenberg
poster "Ribe, Danmark" --preview        # fast 100 dpi PNG for trying things out
poster --list-themes
poster --list-layers
poster --help
```

### What goes on the map

Pick a **theme**, then adjust with `--show` and `--hide` (comma-separated,
repeatable). The map shows the theme's layers, plus `--show`, minus `--hide`.

| Theme     | Layers |
|-----------|--------|
| `default` | sea, forest, meadow, water, waterways, roads, buildings |
| `ski`     | forest, meadow, water, waterways, roads, buildings, rock, glacier, paths, pistes, lifts |
| `city`    | sea, parks, water, waterways, roads, rail, buildings |
| `hiking`  | sea, forest, meadow, rock, glacier, water, waterways, paths (drawn heavier), roads |
| `coast`   | sea, beach, forest, meadow, water, waterways, roads, buildings |
| `minimal` | roads, sea, water, waterways |

Layers: `sea`, `meadow`, `farmland`, `parks`, `forest`, `wetland`, `beach`,
`rock`, `glacier`, `water`, `waterways`, `paths`, `roads`, `rail`, `pistes`
(coloured by difficulty), `buildings`, `lifts` (with stations), `boundary`
(dashed outline of the area). `poster --list-layers` describes each.

`--legend` adds a key for pistes and lifts.

Contour lines need [your own map data](#your-own-map-data) with heights (`osm-pipeline heights`).
They are drawn by themselves where the map rises more than 200 m. `--contours on` or `off`
decides it yourself, and `--contour-step 50` puts a line every 50 m.

### Framing

- Given a place name, the map is fitted to the place's **official boundary**
  (municipality, island...), with 8% padding (`--pad`), stretched to the poster's
  proportions. The surroundings are still drawn.
- `--orientation auto` (default) turns the poster to landscape when the boundary is
  clearly wider than tall.
- `--center LAT LON` and/or `--radius M` override this: the map is that point plus
  that half-width. Places with no boundary (many towns, a hamlet, an address) or a
  tiny one (a square) fall back to the point + 3000 m.
- The lookup prints what it matched and an OpenStreetMap link. If it matched the
  wrong place, be more specific (`"Ribe, Danmark"`) or pick another match with
  `--result N`.
- A map can be up to 150 km on its longest side, between 80° S and 84° N, and can't cross
  the 180° line in the Pacific.
- Frames over 25 km wide leave out buildings and paths (they get dense and slow);
  name them in `--show` to keep them. (The web page always leaves them out.)

### Text and page

Title defaults to the place name, subtitle to region · country from the lookup
(in English). Override with `--title` / `--subtitle`; `--no-coords` drops the
coordinates line. Sizes: `A4`, `A3`, `30x40` (default), `40x50`, `50x70`.
`--font` picks an installed font. A title the font can't draw (Japanese in the default
font, for example) is refused, so nothing prints as empty boxes. Every poster carries
a small OpenStreetMap credit at the bottom; the map data's licence requires it. Files go to `out/<title>_<size>.png|pdf`
unless `--out` says otherwise.

## Speed and map data servers

All layers are fetched in one request to a public Overpass server (OpenStreetMap's
query service). A new area usually takes from under a minute to a few minutes.

The tool tries several servers in turn: the main one (overpass-api.de, freshest
data) first, then mirrors. A busy or broken server is skipped at once; only when
all of them fail does it wait (20 s, then 60 s) and try again, and after three
rounds it gives up with the reasons. The log says which server answered and how
current its data is: some mirrors lag by months.

To use other servers, set `MAPPOSTER_OVERPASS` to a comma-separated list before
starting:

```bash
export MAPPOSTER_OVERPASS="https://a.example/api,https://b.example/api"     # macOS / Linux
```

```powershell
$env:MAPPOSTER_OVERPASS = "https://a.example/api,https://b.example/api"     # Windows
```

Responses are cached in `.cache/mapposter` in your home folder, whichever server
they came from. Re-running with the same place, layers, size and orientation (e.g.
to change the title, font, legend or marker) skips the download. Changing layers,
size, orientation, padding or radius asks for a different area or different data,
so it downloads again. Use preview quality while trying things out.

## Your own map data

Instead of asking the public servers, mapposter can read a data file on your own
computer, made by the separate `osm-pipeline` project. Install the extra it needs once,
then say where that project keeps its data:

```bash
.venv/bin/pip install -e '.[local]'
export MAPPOSTER_DATA=~/osm-pipeline/data
```

The commands stay the same, and the log says which version of the data was used. Place
names are still looked up online. It uses every country
osm-pipeline has published (it knows Denmark and Austria). A map that is mostly outside
them is refused, and one that is partly outside gets a note in the log, because that part
is blank or looks like sea. Unset `MAPPOSTER_DATA` to go back to the servers.

## Tests

```bash
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```

`requirements.lock` lists the exact versions the tests pass with (Python 3.12 or newer).
If a newer library breaks something, go back to them with
`.venv/bin/pip install -r requirements.lock`. GitHub runs the tests with those versions on
every push.

Tests cover whole posters drawn from a made-up map, and the pure logic (framing, layer selection, text defaults, tag
splitting, sea cutting, server fallback, web request checks) and never touch the
network.

Map data © OpenStreetMap contributors, available under the
[Open Database License](https://www.openstreetmap.org/copyright).
