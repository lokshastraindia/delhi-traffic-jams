// The map, the magnifying glass, and the traffic crawling through each jam.

export const JAM_COLOURS = ["#f2a33a", "#e4594e", "#8a1c2c"];
export const step = jam => jam.minutes < 2 ? 0 : jam.minutes <= 4 ? 1 : 2;
const STYLE = "https://tiles.openfreemap.org/styles/positron";
const BLUE = "#2a5475", TEAL = "#005f58", INK = "#353535";
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const small = matchMedia("(max-width: 860px)");
const $ = id => document.getElementById(id);
const none = {type: "FeatureCollection", features: []};

let map = null, glass = null, ready = false, glassReady = false;
let shown = {jams: [], checks: 1}, chosen = null, route = null, pins = [], on = {}, picking = false;

// ---------- the base map, in the logo's colours ----------

const TINTS = {background: "#f3f0d9", park: "#dde6c3", water: "#b7d2da", waterway: "#b7d2da", landcover_wood: "#d9e3bf",
  landuse_residential: "#eeeace", building: "#e8e3c4", road_area_pier: "#f3f0d9", road_pier: "#f3f0d9"};
function recolour(style) {
  for (const layer of style.layers) {
    const paint = layer.paint ??= {}, key = `${layer.type}-color`;
    if (TINTS[layer.id]) paint[key] = TINTS[layer.id];
    else if (layer.type === "line" && /casing/.test(layer.id)) paint[key] = "#d8d0a8";
    else if (layer.type === "line" && /minor|path|subtle|taxiway|tunnel_motorway_inner/.test(layer.id)) paint[key] = "#e2dcba";
    if (layer.id === "building") paint["fill-outline-color"] = "#dcd5ae";
    if (layer.type === "symbol") {
      paint["text-color"] = /water/.test(layer.id) ? BLUE : /city|town/.test(layer.id) ? "#2f2e2b" : "#5b5546";
      paint["text-halo-color"] = "#fbf9e6";
      paint["text-halo-width"] ??= 1.2;
    }
  }
  return style;
}

const side = ["interpolate", ["linear"], ["zoom"], 12, -2, 17, -6];  // India drives on the left
const sideAt = zoom => -2 - 4 * Math.max(0, Math.min(1, (zoom - 12) / 5));
const colour = ["match", ["get", "step"], 0, JAM_COLOURS[0], 1, JAM_COLOURS[1], JAM_COLOURS[2]];
const width = extra => ["interpolate", ["linear"], ["zoom"],
  12, ["+", extra, 3, ["*", 3, ["get", "size"]]], 17, ["+", extra, 9, ["*", 8, ["get", "size"]]]];

function addJams(m, from) {
  m.addSource("lines", {type: "geojson", data: none});
  const below = m.getStyle().layers.find(l => l.type === "symbol")?.id;     // keep road names readable
  const line = (id, source, paint, more = {}) => m.addLayer({id, type: "line", source,
    layout: {"line-cap": "round", "line-join": "round"}, paint, ...more}, below);
  if (m === map) {
    m.addSource("dots", {type: "geojson", data: none});
    m.addSource("route", {type: "geojson", data: none});
    line("route-others", "route", {"line-color": "#7f9bb0", "line-width": 4}, {filter: ["!", ["get", "picked"]]});
    line("route-edge", "route", {"line-color": "#fff", "line-width": 10}, {filter: ["get", "picked"]});
    line("route", "route", {"line-color": BLUE, "line-width": 6}, {filter: ["get", "picked"]});
  }
  const sorted = {layout: {"line-cap": "round", "line-join": "round", "line-sort-key": ["get", "rank"]}, minzoom: from};
  line("jam-edge", "lines", {"line-color": "#fffef4", "line-width": width(3), "line-offset": side}, sorted);
  line("jam-lines", "lines", {"line-color": colour, "line-width": width(0), "line-offset": side}, sorted);
}

export async function start(handlers) {
  on = handlers;
  if (!window.maplibregl) throw new Error("no map library");
  const style = recolour(await (await fetch(STYLE)).json());
  map = new maplibregl.Map({container: "map", style, bounds: [[76.98, 28.47], [77.36, 28.78]], minZoom: 8.5,
    dragRotate: false, pitchWithRotate: false, cooperativeGestures: small.matches, attributionControl: {compact: true}});
  map.touchZoomRotate.disableRotation();
  map.addControl(new maplibregl.NavigationControl({showCompass: false}), "top-right");
  map.on("move", follow);
  map.on("resize", () => { fitCanvas($("traffic")); follow(); });
  map.on("click", e => {
    if (picking) return on.point(e.lngLat);
    on.choose(near(e.point));
  });
  map.on("mousemove", e => {
    const jam = picking ? null : near(e.point);
    map.getCanvas().style.cursor = jam ? "pointer" : "";
    map.getCanvas().title = jam ? `${jam.road}, going ${jam.going}` : "";
  });
  await map.once("load");
  addJams(map, 12);
  map.addLayer({id: "jam-dots", type: "circle", source: "dots", maxzoom: 13.2,
    layout: {"circle-sort-key": ["get", "rank"]}, paint: {"circle-color": colour, "circle-stroke-color": "#fffef4"}});
  ready = true;
  fitCanvas($("traffic"));
  draw(true);
  drawRoute();
  requestAnimationFrame(tick);

  glass = new maplibregl.Map({container: "lens-map", style, center: [77.2, 28.6], zoom: 15, interactive: false, attributionControl: false});
  await glass.once("load");
  addJams(glass, 0);
  glassReady = true;
  glass.getSource("lines").setData(shapes().lines);
  focusGlass();
}

function near(at) {            // the closest jam within a fingertip
  if (!ready) return null;
  const layers = map.getZoom() < 12.6 ? ["jam-dots"] : ["jam-lines"];
  for (const r of [2, 7, 14]) {
    const [hit] = map.queryRenderedFeatures([[at.x - r, at.y - r], [at.x + r, at.y + r]], {layers});
    if (hit) return shown.jams.find(j => j.id === hit.properties.id) ?? null;
  }
  return null;
}

// ---------- jams ----------

function shapes() {
  const properties = j => ({id: j.id, step: step(j), rank: j.hits * j.minutes,
    // In one check, size shows how slow. Over many, how often.
    size: shown.checks > 1 ? j.hits / shown.checks : Math.max(.2, Math.min(1, j.minutes / 10))});
  const collect = geometry => ({type: "FeatureCollection", features: shown.jams.map(j =>
    ({type: "Feature", properties: properties(j), geometry: geometry(j)}))});
  return {lines: collect(j => ({type: "LineString", coordinates: j.path})),
          dots: collect(j => ({type: "Point", coordinates: [j.lng, j.lat]}))};
}

export function show(view) {
  shown = view;
  if (ready) draw(!calm.matches);
}

let growing = 0;
function draw(grow) {
  const {lines, dots} = shapes();
  map.getSource("lines").setData(lines);
  map.getSource("dots").setData(dots);
  if (glassReady) glass.getSource("lines").setData(lines);
  const began = performance.now(), run = ++growing;
  const strength = shown.guess ? .55 : 1;
  map.setPaintProperty("jam-lines", "line-opacity", ["interpolate", ["linear"], ["zoom"], 12, 0, 12.6, strength]);
  map.setPaintProperty("jam-edge", "line-opacity", ["interpolate", ["linear"], ["zoom"], 12, 0, 12.6, 1]);
  map.setPaintProperty("jam-dots", "circle-opacity", ["interpolate", ["linear"], ["zoom"], 12.6, strength, 13.2, 0]);
  const frame = now => {
    if (run !== growing) return;
    const t = grow ? Math.min(1, (now - began) / 550) : 1, k = 1 - (1 - t) ** 3 * .85;
    map.setPaintProperty("jam-dots", "circle-radius", ["interpolate", ["linear"], ["zoom"],
      9, ["*", k, ["+", 2, ["*", 4, ["get", "size"]]]], 12.5, ["*", k, ["+", 4, ["*", 7, ["get", "size"]]]]]);
    map.setPaintProperty("jam-dots", "circle-stroke-width", ["interpolate", ["linear"], ["zoom"], 9, .8, 12.6, 1.6 * k, 13.2, 0]);
    if (t < 1) requestAnimationFrame(frame);
  };
  frame(began);
}

// ---------- the magnifying glass ----------

let flight = null;
const area = () => ({w: $("map-area").clientWidth, h: $("map-area").clientHeight});

export function choose(jam) {
  const wasOpen = !!chosen;
  chosen = jam;
  (small.matches ? document.body : $("map-area")).append($("card"));   // on a phone it sits below the map
  $("lens").hidden = $("card").hidden = !jam;
  if (!jam || !map) return;
  const {w, h} = area(), half = $("lens").offsetWidth / 2, at = map.project([jam.lng, jam.lat]);
  const phone = small.matches;
  const fits = phone ? at.x > half && at.x < w - half - 30 && at.y > half + 6 && at.y < h - half - 40
    : at.x > half + 20 && at.x < w - half - 70 && at.y > half + 20 && at.y < h - half - 60 && (at.x > half + 350 || at.x < w - half - 360);
  const duration = calm.matches ? 0 : 800;
  if (!fits) map.easeTo({center: [jam.lng, jam.lat], offset: phone ? [-10, 0] : [w > 760 ? 140 : 0, 0], duration});
  const logo = document.querySelector(".masthead img").getBoundingClientRect(), box = $("map-area").getBoundingClientRect();
  flight = {began: performance.now(), duration,
    from: wasOpen && flight ? flight.last : {x: logo.left + logo.width * .2 - box.left, y: logo.top + logo.height * .66 - box.top}, first: !wasOpen};
  focusGlass();
  follow();
}

function focusGlass() {
  if (!glassReady || !chosen) return;
  glass.resize();
  fitCanvas($("lens-traffic"));
  glass.jumpTo({center: [chosen.lng, chosen.lat], zoom: Math.max(15, Math.min(17, map.getZoom() + 1.5))});
}

function follow() {
  if (!chosen || !map || !flight) return;
  const to = map.project([chosen.lng, chosen.lat]);
  const t = flight.duration ? Math.min(1, (performance.now() - flight.began) / flight.duration) : 1, e = 1 - (1 - t) ** 3;
  const x = flight.from.x + (to.x - flight.from.x) * e, y = flight.from.y + (to.y - flight.from.y) * e;
  flight.last = {x, y};
  const grow = flight.first ? .3 + .7 * e : 1;
  $("lens").style.transform = `translate(${x}px, ${y}px) scale(${grow})`;
  const card = $("card"), {w, h} = area(), half = $("lens").offsetWidth / 2;
  if (!small.matches) {
    const left = to.x - half - 18 - card.offsetWidth;
    card.style.left = `${left > 8 ? left : to.x + half + 34}px`;
    card.style.top = `${Math.max(8, Math.min(h - card.offsetHeight - 8, to.y - card.offsetHeight / 2))}px`;
  }
  card.style.opacity = t < .55 ? 0 : (t - .55) / .45;
  if (t < 1) requestAnimationFrame(follow);
}

// ---------- traffic crawling through the jams ----------

function fitCanvas(canvas) {
  const scale = devicePixelRatio || 1;
  canvas.width = canvas.clientWidth * scale;
  canvas.height = canvas.clientHeight * scale;
}

let last = 0;
function tick(now) {
  requestAnimationFrame(tick);
  if (document.hidden || (now - last < 32 && !map.isMoving())) return;
  last = now;
  const time = calm.matches ? 0 : now / 1000;
  paint(map, $("traffic"), map.getZoom() >= 13.2 ? shown.jams : [], time);
  if (chosen && glassReady) paint(glass, $("lens-traffic"), shown.jams, time);
}

function paint(m, canvas, jams, time) {
  const g = canvas.getContext("2d"), scale = devicePixelRatio || 1, w = canvas.width / scale, h = canvas.height / scale;
  if (!jams.length && !canvas.used) return;
  canvas.used = jams.length > 0;
  g.setTransform(scale, 0, 0, scale, 0, 0);
  g.clearRect(0, 0, w, h);
  const zoom = m.getZoom(), metre = 2 ** zoom / 68720, big = Math.max(.62, Math.min(1.7, 1.15 * 2 ** ((zoom - 15.5) * .6)));
  const gap = 19 * big, away = -sideAt(zoom);
  for (const jam of jams) {
    const line = jam.path.map(p => m.project(p));
    if (!line.some(p => p.x > -60 && p.y > -60 && p.x < w + 60 && p.y < h + 60)) continue;
    let long = 0;
    const runs = [];
    for (let i = 1; i < line.length; i++) {
      const [a, b] = [line[i - 1], line[i]], d = Math.hypot(b.x - a.x, b.y - a.y);
      if (d) runs.push({a, d, from: long, dx: (b.x - a.x) / d, dy: (b.y - a.y) / d});
      long += d;
    }
    const speed = jam.kmh / 3.6 * metre * 5, count = Math.floor(long / gap);
    for (let i = 0; i < count; i++) {
      // Traffic stops and starts, in a wave that runs back through the queue.
      const s = (i * gap + time * speed + speed * .9 * Math.sin(time + i * .7)) % (count * gap);
      const run = runs.findLast(r => r.from <= s) ?? runs[0], d = Math.max(0, s) - run.from;
      const fade = Math.min(1, s / gap, (count * gap - s) / gap);
      vehicle(g, run.a.x + run.dx * d + run.dy * away, run.a.y + run.dy * d - run.dx * away, Math.atan2(run.dy, run.dx), big, (i * 7 + jam.id) % 5, fade);
    }
  }
}

function vehicle(g, x, y, turn, big, kind, fade) {
  const bus = kind === 0, auto = kind === 1 || kind === 3, long = bus ? 15 : auto ? 7.5 : 10, wide = bus ? 6 : auto ? 5 : 5.4;
  g.save();
  g.translate(x, y);
  g.rotate(turn);
  g.scale(big, big);
  g.globalAlpha = Math.max(0, fade);
  g.fillStyle = "#00000038";
  g.fillRect(-long / 2 + .6, -wide / 2 + .9, long, wide);
  g.fillStyle = bus ? TEAL : auto ? "#3f7d2c" : kind === 2 ? "#fffef4" : INK;
  g.beginPath();
  g.roundRect(-long / 2, -wide / 2, long, wide, auto ? 2.4 : 1.6);
  g.fill();
  g.fillStyle = bus ? "#f9f7dc" : auto ? "#f6c945" : kind === 2 ? "#6f8894" : "#a9bdc6";
  bus ? g.fillRect(-long / 2 + 2, -.7, long - 6, 1.4) : auto ? g.fillRect(-long / 2 + 1.2, -wide / 2 + .8, long - 3.4, wide - 1.6) : g.fillRect(.6, -wide / 2 + .8, 2, wide - 1.6);
  if (bus) { g.fillStyle = "#bfe0e8"; g.fillRect(long / 2 - 2, -wide / 2 + .8, 1.3, wide - 1.6); }
  g.restore();
}

// ---------- the route ----------

export function setRoute(options, picked, ends) {
  route = options.length ? {options, picked, ends} : null;
  drawRoute();
}
export function fitRoute() {
  if (!route || !ready) return;
  const box = new maplibregl.LngLatBounds();
  for (const p of route.options[route.picked].line) box.extend(p);
  map.fitBounds(box, {padding: small.matches ? 40 : {top: 70, bottom: 60, left: 180, right: 70}, maxZoom: 15, duration: calm.matches ? 0 : 900});
}
function drawRoute() {
  if (!ready) return;
  for (const p of pins) p.remove();
  pins = [];
  map.getSource("route").setData(!route ? none : {type: "FeatureCollection", features: route.options.map((o, i) =>
    ({type: "Feature", properties: {picked: i === route.picked}, geometry: {type: "LineString", coordinates: o.line}}))});
  if (route) pins = route.ends.map((p, i) => {
    const pin = document.createElement("div"), shape = document.createElement("div");
    shape.className = i ? "pin end" : "pin";
    pin.append(shape);
    return new maplibregl.Marker({element: pin, anchor: "bottom", offset: [0, 4]}).setLngLat([p.lng, p.lat]).addTo(map);
  });
}

export function pickPoint(active) {
  picking = active;
  $("map-area").classList.toggle("picking", active);
}
