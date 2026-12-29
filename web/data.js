// Loads what bus_map.py wrote, and answers "what was it like at this time?"

export const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const GOING = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"];
const isWeekend = day => day > 4;

export let index = null, week = null;
let spots = [];
const days = new Map();                        // date -> its checks

async function get(name) {
  const reply = await fetch(`data/${name}`, {cache: "no-cache"});
  if (!reply.ok) throw new Error(`${name}: ${reply.status}`);
  return reply.json();
}

/** Loads everything but the past days. Returns whether there is anything new. */
export async function load() {
  const fresh = await get("index.json");
  if (index && fresh.checks === index.checks) return false;
  const last = fresh.days.at(-1)?.[0];
  const [newSpots, newWeek, day] = await Promise.all([get("spots.json"), get("week.json"), last && get(`days/${last}.json`)]);
  spots = newSpots;
  week = newWeek;
  if (last) days.set(last, day);
  index = fresh;
  return true;
}

export async function loadDay(date) {
  if (!days.has(date)) days.set(date, await get(`days/${date}.json`));
  return days.get(date);
}
export const loadedDay = date => days.get(date);
export const lastDate = () => index?.days.at(-1)?.[0];

const paths = new Map();
export function decode(text) {
  if (paths.has(text)) return paths.get(text);
  const line = [];
  let i = 0, lat = 0, lng = 0;
  const next = () => {
    let n = 0, shift = 0, c;
    do { c = text.charCodeAt(i++) - 63; n |= (c & 31) << shift; shift += 5; } while (c >= 32);
    return n & 1 ? ~(n >> 1) : n >> 1;
  };
  while (i < text.length) { lat += next(); lng += next(); line.push([lng / 1e5, lat / 1e5]); }
  paths.set(text, line);
  return line;
}

export const spotCount = () => spots.length;
export function spot(id) {
  const s = spots[id];
  if (!s) return null;
  const [road, area, heading, station, lat, lng, path] = s;
  return {id, road: road === "Unnamed road" && area ? `Road in ${area}` : road, unnamed: road === "Unnamed road",
          area, going: GOING[heading], station: !!station, lat, lng, path: decode(path)};
}

/** One check, as {jams, checks: 1}. */
export function fromCheck(check) {
  const jams = check.jams.map(([id, minutes, kmh, metres, buses, path]) => {
    const s = spot(id);
    return s && {...s, minutes, kmh, metres, buses, path: decode(path), hits: 1, days: 1};
  }).filter(Boolean);
  return {jams, checks: 1, days: 1};
}

// With three or more checks, a one-off jam doesn't count as a regular one. Two checks in
// one hour can catch the same accident, so it must be jammed on two different days.
const isRegular = (jam, cell) => cell.checks < 3 ||
  (jam.hits > 1 && jam.hits / cell.checks >= .3 && (cell.days < 2 || jam.days > 1));

function merge(cells) {
  if (cells.length === 1) return cells[0];
  const total = {checks: 0, days: 0, jams: 0, spots: new Map()};
  for (const c of cells) {
    total.checks += c.checks;
    total.days += c.days;
    total.jams += c.jams * c.checks;
    for (const [id, hits, days, minutes, kmh] of c.spots) {
      const t = total.spots.get(id) ?? [id, 0, 0, 0, 0];
      t[3] = (t[3] * t[1] + minutes * hits) / (t[1] + hits);
      t[4] = (t[4] * t[1] + kmh * hits) / (t[1] + hits);
      t[1] += hits;
      t[2] += days;
      total.spots.set(id, t);
    }
  }
  const round = n => Math.round(n * 10) / 10;
  return {...total, jams: round(total.jams / total.checks),
          spots: [...total.spots.values()].map(([id, h, d, m, k]) => [id, h, d, round(m), round(k)])};
}

/** What's known about an hour of the week: its own checks if it has any, or the closest thing to them. */
export function usual(day, hour) {
  const all = [0, 1, 2, 3, 4, 5, 6], alike = all.filter(d => isWeekend(d) === isWeekend(day));
  const near = by => [(hour - by + 24) % 24, (hour + by) % 24];
  for (const [basis, whichDays, hours] of [["own", [day], [hour]], ["alike", alike, [hour]], ["any", all, [hour]],
       ["near", [day], near(1)], ["near", alike, near(1)], ["near", all, near(1)], ["near", all, near(2)]]) {
    const cells = whichDays.flatMap(d => hours.map(h => week[d][h] && {...week[d][h], h})).filter(Boolean);
    if (cells.length) return {...merge(cells), basis, hours: [...new Set(cells.map(c => c.h))]};
  }
  return null;
}

/** The jams of an hour of the week. `rare` keeps the one-offs. */
export function usualJams(found, rare) {
  const jams = found.spots.map(([id, hits, days, minutes, kmh]) => {
    const s = spot(id);
    return s && {...s, hits, days, minutes, kmh, metres: Math.round(minutes * kmh * 1000 / 60 / 10) * 10};
  }).filter(Boolean);
  const shown = rare ? jams : jams.filter(j => isRegular(j, found));
  return shown.sort((a, b) => b.hits * b.minutes - a.hits * a.minutes);
}

/** How many jams a check typically finds. Adding up different days would count too many. */
export function typical(jams, checks) {
  const sum = jams.reduce((n, j) => n + j.hits / checks, 0);
  return sum && Math.max(1, Math.round(sum));
}

/** A spot's record at one hour of the week: undefined if unchecked, 0 if clear, else minutes. */
export function spotAt(id, day, hour) {
  const cell = week[day][hour];
  if (!cell) return undefined;
  const hit = cell.spots.find(s => s[0] === id);
  return hit ? hit[3] : 0;
}
