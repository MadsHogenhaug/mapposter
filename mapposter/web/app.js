// The page: keeps the design in `state`, draws the sheet, talks to the server.
const $ = id => document.getElementById(id);
const getJson = async url => {
  const res = await fetch(url), data = await res.json();
  if (!res.ok) throw new Error(data.error);
  return data;
};
const wait = ms => new Promise(done => setTimeout(done, ms));

const [options, coverage, words] = await Promise.all(
  ["/api/options", "/api/coverage", "/i18n/en.json"].map(getJson));
const t = (key, values = {}) =>
  (words[key] ?? key).replace(/\{(\w+)\}/g, (_, name) => values[name] ?? "");
const countries = coverage.countries.map(c => t(`country.${c}`)).join(` ${t("and")} `);

const THEME_ORDER = ["default", "city", "hiking", "ski", "coast", "minimal"];
const state = {
  lat: 55.6815, lon: 12.5777, radius: 4000, theme: "city", layers: options.themes.city.layers,
  title: "KØBENHAVN", subtitle: "DENMARK", size: "30x40", orientation: "portrait",
  coords: true, legend: false, marker: null,
};
restore();

// --- the design is kept after the # in the address, which is never sent to a server ---
function save() {
  const { lat, lon, radius, ...rest } = state;
  const kept = { ...rest, lat: +lat.toFixed(5), lon: +lon.toFixed(5), radius: Math.round(radius) };
  history.replaceState(null, "", "#" + new URLSearchParams(
    Object.entries(kept).filter(([, v]) => v !== null).map(([k, v]) => [k, String(v)])));
}
function restore() {
  const saved = new URLSearchParams(location.hash.slice(1));
  const number = (key, lo, hi) => {
    const value = parseFloat(saved.get(key));
    if (value >= lo && value <= hi) state[key] = value;
  };
  number("lat", -80, 84); number("lon", -180, 180); number("radius", ...options.radius);
  const pick = (key, allowed) => { if (allowed.includes(saved.get(key))) state[key] = saved.get(key); };
  pick("theme", Object.keys(options.themes)); pick("size", Object.keys(options.sizes));
  pick("orientation", ["portrait", "landscape"]);
  const known = options.groups.flatMap(g => g.layers);
  if (saved.has("layers")) state.layers = saved.get("layers").split(",").filter(n => known.includes(n));
  if (saved.has("title")) state.title = saved.get("title").slice(0, 60);
  if (saved.has("subtitle")) state.subtitle = saved.get("subtitle").slice(0, 80);
  for (const key of ["coords", "legend"]) if (saved.has(key)) state[key] = saved.get(key) === "true";
  const dot = (saved.get("marker") ?? "").split(",").map(Number);
  if (dot.length === 2 && dot.every(Number.isFinite)) state.marker = dot;
}

// --- texts and controls -------------------------------------------------------------
document.querySelectorAll("[data-t]").forEach(el => el.textContent = t(el.dataset.t));
document.querySelectorAll("[data-t-placeholder]").forEach(el => el.placeholder = t(el.dataset.tPlaceholder));
document.querySelectorAll("[data-t-label]").forEach(el => el.ariaLabel = t(el.dataset.tLabel));
document.title = t("app");

function button(value, label, onClick) {
  const el = document.createElement("button");
  el.type = "button"; el.textContent = label; el.dataset.value = value;
  el.addEventListener("click", onClick);
  return el;
}
$("themes").append(...THEME_ORDER.map(name => button(name, t(`theme.${name}`), () =>
  change({ theme: name, layers: options.themes[name].layers, legend: name === "ski" }))));
$("orientations").append(...["portrait", "landscape"].map(name =>
  button(name, t(name), () => change({ orientation: name }))));
$("size").append(...Object.keys(options.sizes).map(name => new Option(name.replace("x", " × "), name)));
for (const group of options.groups) {
  const name = document.createElement("div"), checks = document.createElement("div");
  name.className = "sub"; name.textContent = t(`group.${group.name}`);
  checks.className = "checks";
  for (const layer of group.layers) {
    const label = document.createElement("label"), box = document.createElement("input");
    label.className = "check"; box.type = "checkbox"; box.value = layer;
    box.addEventListener("change", () => change({ layers: box.checked
      ? [...state.layers, layer] : state.layers.filter(n => n !== layer) }));
    label.append(box, t(`layer.${layer}`));
    checks.append(label);
  }
  $("layers").append(name, checks);
}
$("size").addEventListener("change", () => change({ size: $("size").value }));
for (const id of ["title", "subtitle"]) $(id).addEventListener("input", () => change({ [id]: $(id).value }));
for (const id of ["coords", "legend"]) $(id).addEventListener("change", () => change({ [id]: $(id).checked }));
$("marker").addEventListener("change", () => change({ marker: $("marker").checked ? [state.lat, state.lon] : null }));
$("controls").addEventListener("submit", e => e.preventDefault());

// --- the sheet ----------------------------------------------------------------------
const isLarge = () => 2 * state.radius > options.large;
const shownLayers = () => state.layers.filter(n => !(isLarge() && options.layers[n].dense));
const colors = options.palettes.cream;
let map = null, share = 0, skiLevels = [], skiFor = "", mapFailed = false;

/** Letter-spacing the way the poster does it: see spaced() in render.py. */
function spaced(text) {
  text = text.normalize("NFC");
  if (/\p{Script=Arabic}/u.test(text)) return text.trim().split(/\s+/).join(" ");
  return text.trim().split(/\s+/).map(w => (w.match(/\P{M}\p{M}*/gu) ?? []).join(" ")).join("   ");
}
function coordsText() {
  const side = (v, plus, minus) => `${Math.abs(v).toFixed(4)}° ${v >= 0 ? plus : minus}`;
  return `${side(state.lat, "N", "S")}   /   ${side(state.lon, "E", "W")}`;
}

function draw() {
  let [w, h] = options.sizes[state.size];
  if (state.orientation === "landscape") [w, h] = [h, w];
  const room = $("room").getBoundingClientRect();
  const perCm = Math.min(room.width / w, room.height / h);
  const W = w * perCm, H = h * perCm, short = Math.min(w, h);
  const { margin, band, lines, divider, credit } = options.sheet;
  const edge = margin * short * perCm, foot = band * Math.max(w, h) * perCm;
  const pt = perCm * 2.54 / 72;                 // screen pixels per printed point
  const s = short / 30;                         // widths are given for 30 cm posters

  const sheet = $("sheet");
  for (const el of [sheet, $("result")]) Object.assign(el.style, { width: `${W}px`, height: `${H}px` });
  sheet.style.background = colors.background;
  Object.assign($("window").style, { left: `${edge}px`, top: `${edge}px`,
    width: `${W - 2 * edge}px`, height: `${H - edge - foot}px`, color: colors.text });

  const texts = { title: state.title, subtitle: state.subtitle,
                  coords: state.coords ? coordsText() : "", credit };
  for (const [name, [at, size]] of Object.entries(lines)) {
    const el = $("line" + name[0].toUpperCase() + name.slice(1));
    const letters = name === "title" || name === "subtitle";
    el.textContent = letters ? spaced(texts[name]) : texts[name];
    let px = size * short * pt;
    Object.assign(el.style, { bottom: "auto", top: `${H - foot * at}px`, fontSize: `${px}px`,
      color: letters ? colors.text : colors.text_light });
    if (!letters) continue;
    const most = W - 2 * edge;
    if (el.offsetWidth > 2 * most) el.textContent = texts[name].trim().split(/\s+/).join(" ");
    if (el.offsetWidth > most) el.style.fontSize = `${px * most / el.offsetWidth * 0.98}px`;
  }
  Object.assign($("divider").style, { top: `${H - foot * divider[0]}px`, height: `${Math.max(0.6 * s * pt, 0.5)}px`,
    width: `${2 * divider[1] * short * perCm}px`, background: colors.text });
  drawKey(short, s, pt);

  map?.update(W - 2 * edge, H - edge - foot, { colors, layers: shownLayers(), scale: s * pt,
    overrides: options.themes[state.theme].overrides });
}

function drawKey(short, s, pt) {
  const shown = shownLayers(), key = $("key");
  const levels = ["easy", "intermediate", "advanced", "lift"].filter(l =>
    skiLevels.includes(l) && shown.includes(l === "lift" ? "lifts" : "pistes"));
  key.hidden = !state.legend || !levels.length;
  const em = 0.3 * short * pt;
  Object.assign(key.style, { left: `${em * .5}px`, bottom: `${em * .5}px`, padding: `${em * .5}px ${em * .8}px`,
    background: colors.background, borderColor: colors.text, color: colors.text, fontSize: `${em}px`, lineHeight: 1.55 });
  key.replaceChildren(...levels.map(level => {
    const row = document.createElement("div"), mark = document.createElement("i");
    Object.assign(mark.style, { width: "2em", marginRight: ".8em",
      borderTop: `${(level === "lift" ? 0.9 : 1.5) * s * pt}px solid ${colors.piste[level] ?? colors.lift}` });
    row.append(mark, t(`level.${level}`));
    return row;
  }));
}

function drawControls() {
  for (const [id, value] of [["themes", state.theme], ["orientations", state.orientation]])
    for (const el of $(id).children) el.ariaPressed = String(el.dataset.value === value);
  for (const box of $("layers").querySelectorAll("input")) box.checked = state.layers.includes(box.value);
  for (const id of ["title", "subtitle", "size"]) if ($(id).value !== state[id]) $(id).value = state[id];
  $("coords").checked = state.coords; $("legend").checked = state.legend;
  $("marker").checked = !!state.marker; $("markerHint").hidden = !state.marker;
}

function problem() {
  if (share > options.maxOutside) return t("errOutside", { countries });
  return state.layers.length ? "" : t("errNothing");
}
function drawNotes() {
  const km = 2 * state.radius / 1000;
  const notes = [t("wide", { km: km < 10 ? km.toFixed(1) : Math.round(km) })];
  const left = state.layers.filter(n => !shownLayers().includes(n)).map(n => t(`layer.${n}`).toLowerCase());
  const rough = map && !mapFailed && !map.detailed(), shown = shownLayers();
  if (left.length) notes.push(t("noteLarge", { layers: left.join(` ${t("and")} `) }));
  if (rough && shown.includes("buildings")) notes.push(t("noteLater"));
  else if (rough && shown.includes("roads")) notes.push(t("noteRoads"));
  if (share > 0.01 && share <= options.maxOutside) notes.push(t("noteOutside"));
  $("mapNote").textContent = $("result").hidden ? notes.join(" · ").replaceAll(". ·", " ·") : notes[0];
  if (busy || !$("done").hidden) return;
  $("create").ariaDisabled = String(!!problem());
  say(problem() || (mapFailed ? t("errMap") : ""), !!problem());
}
function say(text, isError = false) {
  if ($("message").textContent !== text) $("message").textContent = text;
  $("message").classList.toggle("error", isError);
}

/** Every change of the design goes through here. */
function change(changes) {
  Object.assign(state, changes);
  if ("marker" in changes) map?.setMarker(state.marker);
  if (!$("result").hidden || !$("done").hidden) edit();
  draw(); drawControls(); drawNotes(); loadSki(); save();
}

// --- slopes and lifts come from our own data -------------------------------------------
let skiTimer = null;
function loadSki() {
  clearTimeout(skiTimer);
  if (!map || !options.local || !state.layers.some(n => n === "pistes" || n === "lifts")) return;
  const bbox = map.bounds().map(v => v.toFixed(4)).join(",");
  if (bbox === skiFor) return;
  skiTimer = setTimeout(async () => {
    skiFor = bbox;
    try {
      const data = await getJson(`/api/ski?bbox=${bbox}`);
      if (skiFor !== bbox) return;
      map.setSki(data);
      skiLevels = [...new Set(data.features.map(f => f.properties.level))];
      draw();
    } catch { skiFor = ""; }
  }, 250);
}

// --- place search ------------------------------------------------------------------------
let found = [], active = -1, asked = 0;
if (!options.local) { $("search").disabled = true; $("searchNote").textContent = t("searchOff"); }

function showFound(list) {
  found = list; active = list.length ? 0 : -1;
  $("suggestions").replaceChildren(...list.map((place, n) => {
    const item = document.createElement("li"), where = document.createElement("small");
    item.id = `suggestion${n}`; item.role = "option";
    where.textContent = [...new Set([place.district, place.region].filter(d => d && d !== place.name)),
                         t(`country.${place.country}`)].join(", ");
    item.append(place.name, where);
    item.addEventListener("pointerdown", e => { e.preventDefault(); choose(n); });
    item.addEventListener("pointermove", () => mark(n));
    return item;
  }));
  $("suggestions").hidden = !list.length;
  $("search").ariaExpanded = String(!!list.length);
  mark(active);
}
function mark(n) {
  active = n;
  [...$("suggestions").children].forEach((el, i) => el.ariaSelected = String(i === n));
  if (n >= 0) $("search").setAttribute("aria-activedescendant", `suggestion${n}`);
  else $("search").removeAttribute("aria-activedescendant");
}
function choose(n) {
  const place = found[n];
  if (!place) return;
  $("search").value = place.name;
  $("searchNote").textContent = "";
  showFound([]);
  asked++;
  // the marker belongs to the old place
  const changes = { lat: place.lat, lon: place.lon, radius: place.radius, marker: null,
    title: place.name.toUpperCase(),
    subtitle: [...new Set([place.region].filter(r => r && r !== place.name)),
               t(`country.${place.country}`)].join(" · ").toUpperCase() };
  Object.assign(state, changes);
  map?.go(place.lat, place.lon, place.radius);
  share = map ? map.outside() : 0;
  change(changes);
}
$("search").addEventListener("input", async () => {
  const text = $("search").value.trim(), mine = ++asked;
  if (!text) { showFound([]); $("searchNote").textContent = ""; return; }
  try {
    const { places } = await getJson(`/api/places?q=${encodeURIComponent(text)}`);
    if (mine !== asked) return;              // something newer has been typed
    showFound(places);
    $("searchNote").textContent = places.length ? "" : t("searchNone", { countries });
  } catch { if (mine === asked) say(t("errServer"), true); }
});
$("search").addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); choose(active); }
  else if (e.key === "Escape") showFound([]);
  else if (found.length && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
    e.preventDefault();
    mark((active + (e.key === "ArrowDown" ? 1 : -1) + found.length) % found.length);
  }
});
$("search").addEventListener("focus", () => $("search").select());
$("search").addEventListener("blur", () => showFound([]));

// --- create and download ---------------------------------------------------------------------
let busy = false, printed = null;

function request(quality) {
  const { marker, layers, ...rest } = state;
  return { ...rest, layers: shownLayers(), quality, radius: Math.round(state.radius),
           marker_lat: marker?.[0] ?? "", marker_lon: marker?.[1] ?? "" };
}
async function make(quality, doing) {
  const res = await fetch("/api/render", { method: "POST", headers: { "Content-Type": "application/json" },
                                           body: JSON.stringify(request(quality)) });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error);
  for (;;) {
    const job = await getJson(`/api/jobs/${data.job}`);
    if (job.status === "done") return job.files;
    if (job.status === "error") throw new Error(job.error);
    say(job.ahead ? t("waiting", { n: job.ahead }) : doing);
    await wait(400);
  }
}
async function working(task) {
  if (busy) return;
  busy = true;
  $("sheet").classList.add("busy"); $("controls").inert = true; $("window").inert = true;
  for (const id of ["create", "pdf", "png", "edit"]) $(id).disabled = true;
  let failure = "";
  try { await task(); } catch (e) { failure = e instanceof TypeError ? t("errServer") : e.message; }
  busy = false;
  $("sheet").classList.remove("busy"); $("controls").inert = false; $("window").inert = false;
  for (const id of ["create", "pdf", "png", "edit"]) $(id).disabled = false;
  if (failure) say(failure, true);
}
$("create").addEventListener("click", () => {
  if (problem()) return;
  working(async () => {
    say(t("drawing"));
    const [file] = await make("preview", t("drawing"));
    $("result").src = file.url;
    await $("result").decode();
    printed = null;
    $("result").alt = `${state.title} ${state.subtitle}`;
    $("result").hidden = false; $("sheet").style.visibility = "hidden";
    $("create").hidden = true; $("done").hidden = false;
    drawNotes();
    say(`${t("ready")} ${t("readyNote")}`);
  });
});
for (const kind of ["pdf", "png"]) $(kind).addEventListener("click", () => working(async () => {
  say(t("printing"));
  printed ??= await make("print", t("printing"));
  const link = document.createElement("a");
  link.href = printed.find(f => f.name.endsWith(kind)).url + "?download";
  link.download = "";
  link.click();
  say(t("saved"));
}));
function edit() {
  $("result").hidden = true; $("sheet").style.visibility = "";
  $("create").hidden = false; $("done").hidden = true;
  say(""); drawNotes();
}
$("edit").addEventListener("click", () => { edit(); $("create").focus(); });

// --- start -----------------------------------------------------------------------------------
await document.fonts.load('16px "Poster"');
draw(); drawControls();
try {
  const { createMap } = await import("/map.js");
  map = createMap(options, coverage, state, {
    onMove() {
      Object.assign(state, map.view());
      share = map.outside();
      change({});
    },
    onClick(lat, lon) { if (state.marker) change({ marker: [lat, lon] }); },
    onError(error) {
      console.warn(error);
      if (!mapFailed) { mapFailed = true; drawNotes(); }
    },
  });
  draw();
  map.raw().getCanvas().ariaLabel = t("mapLabel");
  map.setMarker(state.marker);
  share = map.outside();
} catch (error) {
  console.warn(error);
  map = null; mapFailed = true;
}
drawNotes(); loadSki();
$("zoomIn").addEventListener("click", () => map?.zoom(0.5));
$("zoomOut").addEventListener("click", () => map?.zoom(-0.5));
new ResizeObserver(() => draw()).observe($("room"));
window.poster = { state, map: () => map };      // for tests and the browser's console
