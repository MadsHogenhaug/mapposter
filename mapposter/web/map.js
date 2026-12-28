// The live map inside the poster: MapLibre with a background map from OpenFreeMap, drawn
// in the poster's own colours and line widths (from /api/options).
import * as maplibregl from "/vendor/maplibre-gl.mjs";

const TILES = "https://tiles.openfreemap.org/planet";
// A poster shows far more detail than a screen map of the same size. So the map is laid
// out about this many pixels wide and shrunk with CSS, which makes it load finer tiles.
const LAID_OUT = 2600;
const DETAILED_ZOOM = 13;        // from here the tiles have buildings and small roads
const EARTH = 40075016.7;        // metres around the equator

const EMPTY = { type: "FeatureCollection", features: [] };
const is = (field, ...values) => ["in", ["get", field], ["literal", values]];
const land = (...kinds) => ({ from: "landcover", filter: is("subclass", ...kinds) });

// Which part of the background map each of our layers is.
const PARTS = {
  sea: [{ from: "water", filter: is("class", "ocean") }],
  water: [{ from: "water", filter: ["!", is("class", "ocean", "swimming_pool")] }],
  meadow: [land("grass", "meadow", "grassland", "heath", "scrub")],
  farmland: [{ from: "landcover", filter: is("class", "farmland") }],
  parks: [land("park", "garden", "recreation_ground"),
          { from: "landuse", filter: is("class", "cemetery") }],
  forest: [{ from: "landcover", filter: is("class", "wood") }],
  wetland: [{ from: "landcover", filter: is("class", "wetland") }],
  beach: [land("beach", "sand")],
  rock: [{ from: "landcover", filter: is("class", "rock") }],
  glacier: [land("glacier")],
  buildings: [{ from: "building" }],
  paths: [{ from: "transportation", filter: ["all", is("class", "path", "track"),
            ["!=", ["get", "subclass"], "pedestrian"]] }],
  rail: [{ from: "transportation", filter: is("subclass", "rail", "light_rail", "narrow_gauge", "tram") }],
};
const ROADS = {
  service: is("class", "service"),
  minor: ["any", is("class", "minor", "tertiary"), is("subclass", "pedestrian")],
  major: is("class", "motorway", "trunk", "primary", "secondary"),
};

function styleLayers(options, look) {
  const { colors, layers, overrides, scale } = look;
  const made = [];
  const add = (id, zorder, layer) => made.push({ zorder, layer: { id, ...layer } });
  const fill = (id, zorder, source, color, opacity = 1) => add(id, zorder, {
    type: "fill", ...source, paint: { "fill-color": color, "fill-opacity": opacity } });
  const line = (id, zorder, source, color, width) => add(id, zorder, {
    type: "line", ...source, layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": color, "line-width": width * scale } });
  const tiles = part => ({ source: "tiles", "source-layer": part.from,
                           ...(part.filter && { filter: part.filter }) });

  for (const name of layers) {
    const it = { ...options.layers[name], ...overrides[name] };
    if (name === "roads") {
      Object.entries(options.roads).forEach(([kind, [color, width]], n) =>
        line(`roads-${kind}`, it.zorder + n / 100, tiles({ from: "transportation", filter: ROADS[kind] }),
             colors[color], width));
    } else if (name === "waterways") {
      for (const [kind, width] of Object.entries(options.waterways))
        line(`waterways-${kind}`, it.zorder, tiles({ from: "waterway", filter: is("class", kind) }),
             colors[it.color], width);
    } else if (name === "pistes") {
      for (const [level, color] of Object.entries(colors.piste)) {
        const filter = ["==", ["get", "level"], level];
        fill(`pistes-area-${level}`, it.zorder - 2, { source: "ski",
             filter: ["all", filter, ["==", ["geometry-type"], "Polygon"]] }, color, 0.12);
        line(`pistes-${level}`, it.zorder, { source: "ski",
             filter: ["all", filter, ["==", ["geometry-type"], "LineString"]] }, color, it.width);
      }
    } else if (name === "lifts") {
      line("lifts", it.zorder, { source: "ski", filter: ["==", ["get", "level"], "lift"] },
           colors[it.color], it.width);
      add("lift-ends", it.zorder + 1, { type: "circle", source: "ski",
        filter: ["==", ["get", "level"], "end"],
        paint: { "circle-color": colors[it.color], "circle-radius": 1.1 * scale } });
    } else {
      PARTS[name].forEach((part, n) => options.layers[name].width && ["paths", "rail"].includes(name)
        ? line(`${name}-${n}`, it.zorder, tiles(part), colors[it.color], it.width)
        : fill(`${name}-${n}`, it.zorder, tiles(part), colors[it.color]));
    }
  }
  const { color, width, heavy, opacity, zorder } = options.contours;
  add("contours", zorder, { type: "line", source: "contours", layout: { "line-join": "round" },
    paint: { "line-color": colors[color], "line-opacity": opacity,
             "line-width": ["case", ["get", "heavy"], heavy * scale, width * scale] } });
  made.sort((a, b) => a.zorder - b.zorder);
  return [
    { id: "paper", type: "background", paint: { "background-color": colors.background } },
    ...made.map(m => m.layer),
    { id: "outside", type: "fill", source: "outside",
      paint: { "fill-color": "#77736C", "fill-opacity": 0.6 } },
    { id: "marker", type: "circle", source: "marker",
      paint: { "circle-color": colors.piste.intermediate, "circle-radius": 4 * scale,
               "circle-stroke-color": "#fff", "circle-stroke-width": 1.2 * scale } },
  ];
}

const rings = border => (border.type === "Polygon" ? [border.coordinates] : border.coordinates)
  .map(polygon => polygon[0]);

function insideRing(x, y, ring) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i], [xj, yj] = ring[j];
    if ((yi > y) !== (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

export function createMap(options, coverage, view, { onMove, onClick, onError, onTile }) {
  const box = document.getElementById("map");
  const covered = coverage.borders.flatMap(rings);
  const world = [[-180, -85], [180, -85], [180, 85], [-180, 85], [-180, -85]];
  const outside = covered.length
    ? { type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [world, ...covered] } }
    : EMPTY;
  let map = null, look = null, detail = 1, radius = view.radius, ski = EMPTY, contours = EMPTY, marker = EMPTY, placing = false;

  const style = () => ({
    version: 8,
    sources: {
      tiles: { type: "vector", url: TILES },
      outside: { type: "geojson", data: outside },
      ski: { type: "geojson", data: ski },
      contours: { type: "geojson", data: contours },
      marker: { type: "geojson", data: marker },
    },
    layers: styleLayers(options, look),
  });
  const zoomFor = (metres, lat) =>
    Math.log2(Math.cos(lat * Math.PI / 180) * EARTH * box.clientWidth / (1024 * metres));
  const radiusNow = () =>
    Math.cos(map.getCenter().lat * Math.PI / 180) * EARTH * box.clientWidth / (1024 * 2 ** map.getZoom());

  function limits() {
    // the longest side may be 150 km, so a tall page allows less width
    const most = Math.min(options.radius[1], 74000 * box.clientWidth / Math.max(box.clientHeight, box.clientWidth));
    const lat = map.getCenter().lat;
    map.setMinZoom(null); map.setMaxZoom(null);
    map.setMinZoom(zoomFor(most, lat)); map.setMaxZoom(zoomFor(options.radius[0] * 1.02, lat));
  }
  function hold(change) {        // move without reporting it as the user's doing
    placing = true;
    try { change(); } finally { placing = false; }
  }

  return {
    /** Size on screen, and what to draw. pxPerPt: screen pixels per printed point. */
    update(width, height, nextLook) {
      detail = Math.max(LAID_OUT / width, 3);
      const resized = box.clientWidth !== Math.round(width * detail) || box.clientHeight !== Math.round(height * detail);
      look = { ...nextLook, scale: nextLook.scale * detail };
      if (resized) {
        box.style.width = `${Math.round(width * detail)}px`;
        box.style.height = `${Math.round(height * detail)}px`;
        box.style.transform = `scale(${1 / detail})`;
      }
      if (!map) {
        map = new maplibregl.Map({
          container: box, style: style(), center: [view.lon, view.lat], zoom: zoomFor(radius, view.lat),
          pixelRatio: Math.max(devicePixelRatio, 1.5) / detail, attributionControl: false,
          dragRotate: false, pitchWithRotate: false, maxPitch: 0, touchPitch: false,
          fadeDuration: 0, renderWorldCopies: false,
        });
        map.touchZoomRotate.disableRotation();
        map.keyboard.disableRotation();
        limits();
        map.on("moveend", () => {
          if (placing) return;
          radius = radiusNow();
          limits();
          onMove();
        });
        map.on("click", e => onClick(e.lngLat.lat, e.lngLat.lng));
        let anyTile = false;      // one missing tile is fine, none at all is not
        map.on("data", e => { if (!anyTile && e.sourceId === "tiles" && e.tile) { anyTile = true; onTile(); } });
        map.on("error", e => { if (!anyTile) onError(e.error); });
        return;
      }
      if (resized) hold(() => {
        map.setPixelRatio(Math.max(devicePixelRatio, 1.5) / detail);
        map.resize();
        limits();
        map.jumpTo({ zoom: zoomFor(radius, map.getCenter().lat) });
      });
      map.setStyle(style(), { diff: true });
    },
    go(lat, lon, metres) {
      radius = metres;
      map.setMinZoom(null); map.setMaxZoom(null);
      map.jumpTo({ center: [lon, lat], zoom: zoomFor(metres, lat) });
    },
    zoom(steps) { map.zoomTo(map.getZoom() + steps, { duration: 200 }); },
    view() {
      const { lat, lng } = map.getCenter();
      return { lat, lon: lng, radius };
    },
    bounds() {
      const b = map.getBounds();
      return [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()];
    },
    shows([lat, lon]) {
      const [west, south, east, north] = this.bounds();
      return lon > west && lon < east && lat > south && lat < north;
    },
    detailed: () => map.getZoom() >= DETAILED_ZOOM,
    /** How much of the map lies outside our data, 0 to 1. */
    outside() {
      if (!covered.length) return 0;
      const [west, south, east, north] = this.bounds(), n = 14;
      let out = 0;
      for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) {
        const x = west + (east - west) * (i + .5) / n, y = south + (north - south) * (j + .5) / n;
        if (!covered.some(ring => insideRing(x, y, ring))) out++;
      }
      return out / (n * n);
    },
    setSki(data) {
      const ends = data.features.filter(f => f.properties.level === "lift" && f.geometry.type === "LineString")
        .map(f => ({ type: "Feature", properties: { level: "end" }, geometry: { type: "MultiPoint",
          coordinates: [f.geometry.coordinates[0], f.geometry.coordinates.at(-1)] } }));
      ski = { type: "FeatureCollection", features: [...data.features, ...ends] };
      map.getSource("ski")?.setData(ski);
    },
    setContours(data) {
      contours = data;
      map.getSource("contours")?.setData(data);
    },
    setMarker(at) {
      marker = at ? { type: "Feature", properties: {}, geometry: { type: "Point", coordinates: [at[1], at[0]] } } : EMPTY;
      map?.getSource("marker")?.setData(marker);
    },
    raw: () => map,
  };
}
