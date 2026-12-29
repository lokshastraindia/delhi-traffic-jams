// Finding places, fetching driving routes, and working out which jams are on a route.
// Place names are searched on this page itself; only a route's two ends are sent anywhere.

const ROUTERS = ["https://routing.openstreetmap.de/routed-car/route/v1/driving/",
                 "https://router.project-osrm.org/route/v1/driving/"];
const LAT_M = 111320, LNG_M = LAT_M * Math.cos(28.65 * Math.PI / 180);
const ON_ROUTE_M = 30;       // a jam this close to the route, going the same way, is on it
const CELL = 200;

const load = name => fetch(name).then(r => r.ok ? r.json() : Promise.reject(new Error(name)));
let places = null, cover = null;

// ---------- places ----------

// Indian names have many spellings: Laxmi or Lakshmi, Vihar or Wihar, Pitampura or Peetampura.
const plain = text => text.toLowerCase().replace(/&/g, " and ").replace(/[^a-z0-9 ]+/g, " ").replace(/x/g, "ksh")
  .replace(/w/g, "v").replace(/ee|ea|e/g, "i").replace(/oo|ou/g, "u").replace(/sh/g, "s").replace(/([a-z])\1+/g, "$1")
  .replace(/([kgcjtdbp])h/g, "$1").trim();

export async function loadPlaces() {
  places ??= load("places.json").then(list => list.map(([name, kind, area, lat, lng]) =>
    ({name, kind, area, lat, lng, words: plain(name).split(/ +/), all: plain(`${name} ${kind} ${area}`).split(/ +/)})));
  return places;
}

export async function search(text) {
  const wanted = plain(text).split(/ +/).filter(Boolean), whole = wanted.join(" ");
  if (!wanted.length) return [];
  const found = [];
  for (const [order, p] of (await loadPlaces()).entries()) {
    if (!wanted.every(w => p.all.some(x => x.startsWith(w)))) continue;
    const name = p.words.join(" ");
    const score = name === whole ? 0 : name.startsWith(whole) ? 1 : wanted.every(w => p.words.some(x => x.startsWith(w))) ? 2 : 3;
    found.push([score, order, p]);
  }
  return found.sort((a, b) => a[0] - b[0] || a[1] - b[1]).slice(0, 7).map(f => f[2]);
}

export async function nameOf(lat, lng) {
  let best = null, least = Infinity;
  for (const p of await loadPlaces()) {
    const away = Math.hypot((p.lat - lat) * LAT_M, (p.lng - lng) * LNG_M);
    if (p.kind === "Area" && away < least) [best, least] = [p, away];
  }
  return best ? `Near ${best.name}` : "Chosen point";
}

// ---------- routes ----------

export async function fetchRoutes(from, to) {
  const ends = [from, to].map(p => `${p.lng.toFixed(5)},${p.lat.toFixed(5)}`).join(";");
  for (const router of ROUTERS) {
    try {
      const reply = await fetch(`${router}${ends}?alternatives=3&steps=true&overview=full&geometries=geojson`,
                                {signal: AbortSignal.timeout(12000)});
      const answer = await reply.json();
      if (answer.code === "NoRoute" || answer.code === "NoSegment") return [];
      if (answer.code === "Ok") return answer.routes.map(r => ({
        line: r.geometry.coordinates, km: r.distance / 1000, minutes: r.duration / 60, via: mainRoads(r.legs[0])}));
    } catch { /* try the next one */ }
  }
  throw new Error("no router answered");
}

function mainRoads(leg) {
  const metres = new Map();
  for (const s of leg.steps) if (s.name) metres.set(s.name, (metres.get(s.name) ?? 0) + s.distance);
  return [...metres].sort((a, b) => b[1] - a[1]).slice(0, 2).map(m => m[0]).join(" and ");
}

const xy = ([lng, lat]) => [lng * LNG_M, lat * LAT_M];

/** The route cut into short pieces that can be looked up by position. */
function pieces(line) {
  const grid = new Map(), points = line.map(xy);
  let along = 0;
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1], b = points[i], long = Math.hypot(b[0] - a[0], b[1] - a[1]);
    if (!long) continue;
    const piece = {a, b, long, along};
    along += long;
    const seen = new Set();
    for (let d = 0; d <= long + 50; d += 50) {
      const t = Math.min(1, d / long), key = `${Math.floor((a[0] + (b[0] - a[0]) * t) / CELL)},${Math.floor((a[1] + (b[1] - a[1]) * t) / CELL)}`;
      if (seen.has(key)) continue;
      seen.add(key);
      grid.has(key) ? grid.get(key).push(piece) : grid.set(key, [piece]);
    }
  }
  return {grid, length: along};
}

/** How far along the route a point is, if it is on it and going the same way. */
function place(grid, [x, y], [ux, uy], reach) {
  const cx = Math.floor(x / CELL), cy = Math.floor(y / CELL);
  let best = null, least = reach;
  for (let i = cx - 1; i <= cx + 1; i++) for (let j = cy - 1; j <= cy + 1; j++) for (const p of grid.get(`${i},${j}`) ?? []) {
    const dx = (p.b[0] - p.a[0]) / p.long, dy = (p.b[1] - p.a[1]) / p.long;
    if (dx * ux + dy * uy < .64) continue;                      // more than 50 degrees apart
    const t = Math.max(0, Math.min(p.long, (x - p.a[0]) * dx + (y - p.a[1]) * dy));
    const away = Math.hypot(p.a[0] + dx * t - x, p.a[1] + dy * t - y);
    if (away <= least) [best, least] = [p.along + t, away];
  }
  return best;
}

/** Marks which spots are on the route: Map of spot number to {share, along}. */
export function match(line, spots) {
  const {grid} = pieces(line), on = new Map();
  for (const s of spots) {
    let hits = 0, total = 0, first = Infinity;
    const points = s.path.map(xy);
    for (let i = 1; i < points.length; i++) {
      const [a, b] = [points[i - 1], points[i]], long = Math.hypot(b[0] - a[0], b[1] - a[1]);
      if (!long) continue;
      const u = [(b[0] - a[0]) / long, (b[1] - a[1]) / long], steps = Math.max(1, Math.round(long / 25));
      for (let k = 0; k < steps; k++) {
        const d = (k + .5) / steps * long, at = place(grid, [a[0] + u[0] * d, a[1] + u[1] * d], u, ON_ROUTE_M);
        total++;
        if (at !== null) { hits++; first = Math.min(first, at); }
      }
    }
    if (hits * 25 >= 100 || hits / total >= .5) on.set(s.id, {share: hits / total, along: first});
  }
  return on;
}

/** The share of the route that is on roads where buses are regularly measured, 0 to 1. */
export async function covered(line) {
  cover ??= load("cover.json").then(flat => {
    const cells = new Map();
    for (let i = 0, key = 0; i < flat.length; i += 2) cells.set(key += flat[i], flat[i + 1]);
    return cells;
  });
  const cells = await cover;
  let on = 0, total = 0;
  const points = line.map(xy);
  for (let i = 1; i < points.length; i++) {
    const [a, b] = [points[i - 1], points[i]], long = Math.hypot(b[0] - a[0], b[1] - a[1]);
    if (!long) continue;
    const heading = Math.round(Math.atan2(b[0] - a[0], b[1] - a[1]) / (Math.PI / 4)) & 7;
    const row = Math.round((a[1] + b[1]) / 2 / LAT_M * 1000), column = Math.round((a[0] + b[0]) / 2 / LNG_M * 1000);
    let hit = false;
    for (let r = -1; r <= 1 && !hit; r++) for (let c = -1; c <= 1 && !hit; c++) {
      const ways = cells.get((row + r) * 100000 + column + c) ?? 0;
      hit = [-1, 0, 1].some(turn => ways >> ((heading + turn) & 7) & 1);
    }
    total += long;
    if (hit) on += long;
  }
  return total ? on / total : 0;
}
