// The page itself: which of the three views is open, what it says, and every control.
import * as data from "./data.js";
import * as map from "./map.js";
import * as routes from "./route.js";

const {DAYS} = data;
const REFRESH_MS = 300_000;    // how often to look for a new check
const PLAY_MS = 1100;
const LIST_FIRST = 40;
const HEAT = [["#fae6b1", "#2f2e2b"], ["#f8c56a", "#2f2e2b"], ["#f0953c", "#2f2e2b"], ["#dd4f45", "#fff"], ["#8a1c2c", "#fff"]];
const CLEAR = ["#d5e3c4", "#2f2e2b"];
const calm = matchMedia("(prefers-reduced-motion: reduce)");

const $ = id => document.getElementById(id);
const make = (tag, text, cls) => {
  const e = document.createElement(tag);
  if (text != null) e.textContent = text;
  if (cls) e.className = cls;
  return e;
};
const plural = (n, word, words = word + "s") => `${n.toLocaleString("en-IN")} ${n === 1 ? word : words}`;
const hourName = h => `${h % 12 || 12} ${h < 12 ? "AM" : "PM"}`;
const clock = time => `${+time.slice(0, 2) % 12 || 12}:${time.slice(3)} ${+time.slice(0, 2) < 12 ? "AM" : "PM"}`;
const minutesOf = time => +time.slice(0, 2) * 60 + +time.slice(3);
const mins = m => m < 1 ? "under 1 min" : `${m < 10 ? Math.round(m * 10) / 10 : Math.round(m)} min`;
const utc = date => new Date(date + "T00:00:00Z");
const dateName = (date, weekday = "long") => utc(date).toLocaleDateString("en-GB", {weekday, day: "numeric", month: weekday === "long" ? "long" : "short", timeZone: "UTC"}).replace(",", "");
const weekdayOf = date => (utc(date).getUTCDay() + 6) % 7;
const now = () => {
  const [date, time] = new Date().toLocaleString("sv-SE", {timeZone: "Asia/Kolkata"}).split(" ");
  return {date, time: time.slice(0, 5), hour: +time.slice(0, 2)};
};
const heat = (value, most) => value <= 0 ? CLEAR : HEAT[Math.min(4, Math.floor(value / Math.max(most, 1e-9) * 5))];

const state = {mode: "now", date: null, check: 0, day: weekdayOf(now().date), hour: now().hour, month: null, all: false,
               ends: [null, null], options: [], picked: 0, chosen: null};
const loaded = data.load();
let view = null, playing = null, asked = 0;

// ---------- what to show ----------

const onRoute = () => state.options[state.picked] ?? null;
const checksShown = () => data.loadedDay(state.mode === "now" ? data.lastDate() : state.date) ?? [];

function currentView() {
  if (state.mode === "week") {
    const found = data.usual(state.day, state.hour);
    return found ? {...found, jams: data.usualJams(found, $("rare").checked), every: data.usualJams(found, true), guess: found.basis !== "own"}
                 : {jams: [], every: [], checks: 0};
  }
  const checks = checksShown(), check = state.mode === "now" ? checks.at(-1) : checks[state.check];
  if (!check) return {jams: [], every: [], checks: 0};
  const {jams} = data.fromCheck(check);
  return {jams, every: jams, checks: 1, check};
}

/** Minutes spent in jams on the chosen route, allowing for how often each one happens. */
const routeMinutes = (jams, checks) => jams.reduce((sum, j) => {
  const on = onRoute()?.jams.get(j.id);
  return on ? sum + j.minutes * on.share * j.hits / checks : sum;
}, 0);

function render() {
  if (!data.index) return;
  view = currentView();
  const route = onRoute();
  view.listed = !route ? view.jams : view.jams.filter(j => route.jams.has(j.id))
    .sort((a, b) => route.jams.get(a.id).along - route.jams.get(b.id).along);
  for (const b of $("modes").children) b.setAttribute("aria-pressed", b.dataset.mode === state.mode);
  drawAnswer();
  drawPicker();
  drawOptions();
  drawList();
  drawDay();
  map.show({...view, jams: route ? view.listed : view.jams});
  const still = view.jams.find(j => j.id === state.chosen);
  if (still) drawCard(still); else choose(null);
  const where = state.mode === "week" ? `week-${state.day}-${state.hour}`
    : state.mode === "date" && view.check ? `${state.date}-${view.check.time.replace(":", "")}` : "";
  history.replaceState(null, "", where ? `#${where}` : location.pathname);
}

const onlyRegular = () => view.checks >= 3 && !$("rare").checked;
const countOf = jams => view.checks > 1 && !onlyRegular() ? data.typical(jams, view.checks) : jams.length;

function drawAnswer() {
  const route = onRoute(), {check} = view;
  const regular = onlyRegular(), average = view.checks > 1 && !regular, n = countOf(view.listed);
  const what = `${n && average ? "About " : ""}${n || "No"} ${regular ? "regular " : ""}${n === 1 ? "jam" : "jams"}`;
  let when = "", basis = "";
  const day = DAYS[state.day], hour = hourName(state.hour);
  if (!view.checks) {
    $("answer").textContent = "No checks yet";
    when = "The map fills in after the first check.";
  } else if (state.mode === "week") {
    $("answer").textContent = route ? `${what} on your route` : what;
    when = `On a ${day} around ${hour}.`;
    const seen = plural(view.checks, "check");
    basis = view.basis === "own" ? `From ${seen} on ${plural(view.days, day)} so far.`
      : view.basis === "alike" ? `No ${day} has been checked around ${hour} yet, so this shows ${state.day > 4 ? "the other weekend day" : "other weekdays"} (${seen}).`
      : view.basis === "any" ? `No ${state.day > 4 ? "weekend day" : "weekday"} has been checked around ${hour} yet, so this shows ${state.day > 4 ? "weekdays" : "weekends"} (${seen}).`
      : `Not checked around ${hour} yet, so this shows ${view.hours.map(hourName).join(" and ")} (${seen}).`;
  } else {
    const date = state.mode === "now" ? data.lastDate() : state.date, buses = check.buses ? `${check.buses.toLocaleString("en-IN")} buses watched.` : "";
    const old = Math.round((Date.now() - Date.parse(`${date}T${check.time}:00+05:30`)) / 60000);
    const fresh = state.mode === "now" && old < 75;
    $("answer").textContent = `${what}${route ? " on your route" : ""}${fresh ? " right now" : ""}`;
    when = state.mode === "date" ? `${dateName(date)}, ${clock(check.time)}. ${buses}`
      : `Checked at ${clock(check.time)}, ${old < 2 ? "just now" : old < 90 ? `${old} minutes ago` : date === now().date ? `${Math.round(old / 60)} hours ago` : `on ${dateName(date)}`}. ${buses}`;
    if (state.mode === "now" && old >= 90) basis = "The next check is late, so the roads may have changed since.";
  }
  if (route && view.checks) {
    const total = routeMinutes(view.every, view.checks);
    if (total >= .5) when = `About ${Math.round(total)} min in jams. ${when}`;
    if (route.cover < .9) basis = `${basis} Buses cover about ${Math.round(route.cover * 100)}% of this route, so jams on the rest won't show.`.trim();
  }
  $("when").textContent = when;
  $("basis").textContent = basis;
}

// ---------- choosing a date or an hour of the week ----------

function drawPicker() {
  const holder = $("picker"), key = [state.mode, state.month, state.picked, data.index.checks, state.options.length && state.ends.map(e => e.name)].join();
  if (state.mode === "now") return holder.replaceChildren(), void (holder.dataset.key = key);
  if (holder.dataset.key !== key) holder.replaceChildren(state.mode === "date" ? calendar() : weekGrid());
  holder.dataset.key = key;
  for (const e of holder.querySelectorAll("[data-date]")) e.setAttribute("aria-pressed", e.dataset.date === state.date);
  for (const e of holder.querySelectorAll("[data-day]")) e.setAttribute("aria-pressed", +e.dataset.day === state.day);
  for (const e of holder.querySelectorAll(".hours i")) e.classList.toggle("on", e.dataset.cell === `${state.day}-${state.hour}`);
}

function calendar() {
  const box = make("div"), head = make("div", null, "month"), grid = make("div", null, "dates");
  const known = new Map(data.index.days.map(d => [d[0], d])), most = Math.max(...data.index.days.map(d => d[2]));
  const first = data.index.days[0][0].slice(0, 7), last = data.lastDate().slice(0, 7), [y, m] = state.month.split("-").map(Number);
  const move = (by, name, sign) => {
    const b = make("button", sign), to = new Date(Date.UTC(y, m - 1 + by, 1)).toISOString().slice(0, 7);
    b.type = "button";
    b.setAttribute("aria-label", name);
    b.disabled = to < first || to > last;
    b.onclick = () => { state.month = to; drawPicker(); };
    return b;
  };
  head.append(move(-1, "Earlier month", "‹"), make("strong", utc(`${state.month}-01`).toLocaleDateString("en-GB", {month: "long", year: "numeric", timeZone: "UTC"})), move(1, "Later month", "›"));
  for (const d of DAYS) grid.append(make("span", d.slice(0, 2)));
  const total = new Date(Date.UTC(y, m, 0)).getUTCDate();
  for (let d = 1; d <= total; d++) {
    const date = `${state.month}-${String(d).padStart(2, "0")}`, found = known.get(date), b = make("button", d);
    b.type = "button";
    b.disabled = !found;
    b.dataset.date = date;
    if (d === 1) b.style.gridColumnStart = weekdayOf(date) + 1;
    if (found) {
      const [back, front] = heat(found[2], most);
      b.style.setProperty("--heat", back);
      b.style.setProperty("--on", front);
      b.title = `${plural(found[1], "check")}, ${Math.round(found[2])} jams on average`;
      b.setAttribute("aria-label", `${dateName(date)}, ${b.title}`);
      b.onclick = () => openDate(date);
    }
    grid.append(b);
  }
  box.append(head, grid, make("p", `Coloured dates have checks. ${plural(data.index.days.length, "day")} so far.`, "hint"));
  return box;
}

function weekGrid() {
  const box = make("div"), grid = make("div", null, "week"), route = onRoute();
  const value = cell => !cell ? null : route ? routeMinutes(data.usualJams(cell, true), cell.checks) : cell.jams;
  const values = data.week.map(day => day.map(value)), most = Math.max(...values.flat());
  DAYS.forEach((name, day) => {
    const b = make("button", name.slice(0, 3)), hours = make("div", null, "hours");
    b.type = "button";
    b.dataset.day = day;
    b.setAttribute("aria-label", name);
    b.onclick = () => { stop(); state.day = day; render(); };
    hours.setAttribute("aria-hidden", "true");
    values[day].forEach((v, hour) => {
      const cell = make("i", null, v === null ? "none" : "");
      cell.dataset.cell = `${day}-${hour}`;
      cell.title = `${name}, ${hourName(hour)}: ${v === null ? "not checked yet" : route ? `${Math.round(v)} min in jams` : `${Math.round(v)} jams`}`;
      if (v !== null) cell.style.setProperty("--heat", heat(v, most)[0]);
      hours.append(cell);
    });
    hours.onclick = e => {
      const [d, h] = (e.target.dataset.cell ?? "").split("-");
      if (h) { stop(); [state.day, state.hour] = [+d, +h]; render(); }
    };
    grid.append(b, hours);
  });
  const ticks = make("div", null, "week-ticks");
  for (const h of [0, 6, 12, 18]) ticks.append(make("span", hourName(h)));
  grid.append(ticks);
  box.append(grid, make("p", `Darker means ${route ? "longer in jams on your route" : "more jams"}. Dotted hours haven't been checked yet.`, "hint"));
  return box;
}

async function openDate(date, time) {
  stop();
  let checks;
  try { checks = await data.loadDay(date); }
  catch { return say("Couldn't load that date. Check your connection and try again."); }
  // Keep the same time of day when moving between dates.
  const from = time ?? (state.mode === "date" && checksShown()[state.check]?.time) ?? checks.at(-1).time;
  Object.assign(state, {mode: "date", date, month: date.slice(0, 7), check: closest(checks, minutesOf(from || checks.at(-1).time))});
  render();
}
const closest = (checks, at) => checks.reduce((best, c, i) => Math.abs(minutesOf(c.time) - at) < Math.abs(minutesOf(checks[best].time) - at) ? i : best, 0);

function openMode(mode) {
  stop();
  if (!data.index?.days.length) return;
  if (mode === "date") return openDate(state.date ?? data.lastDate());
  state.mode = mode;
  render();
}
for (const b of $("modes").children) b.onclick = () => openMode(b.dataset.mode);

// ---------- the list and the card ----------

function drawList() {
  const jams = view.listed, route = onRoute(), few = state.all ? jams : jams.slice(0, LIST_FIRST);
  $("rare-label").hidden = !(state.mode === "week" && view.checks >= 3);
  $("order").textContent = !jams.length ? "" : route ? "In the order you'll reach them" : view.checks > 1 ? "Jammed most and longest first" : "Slowest to get through first";
  const rows = few.map(j => {
    const li = make("li"), b = make("button"), what = make("span"), cost = make("span", null, "cost"), key = make("span", null, "key");
    key.style.background = map.JAM_COLOURS[map.step(j)];
    what.append(make("strong", j.road), make("small", [j.unnamed ? "" : j.area, `going ${j.going}`].filter(Boolean).join(", ")));
    if (view.checks > 1) what.append(make("small", `Jammed in ${j.hits} of ${view.checks} checks`));
    if (j.station) what.append(make("small", "Near a bus station"));
    cost.append(make("strong", mins(j.minutes)), make("small", `${j.kmh} km/h`));
    b.append(key, what, cost);
    b.dataset.id = j.id;
    b.setAttribute("aria-pressed", j.id === state.chosen);
    b.onclick = () => { stop(); choose(j, true); };
    li.append(b);
    return li;
  });
  if (!rows.length && view.checks) rows.push(make("li", route ? "No jams found on this route at this time." : view.checks >= 3 ? "Nowhere is jammed regularly at this hour." : "No jams found in this check.", "empty"));
  $("list").replaceChildren(...rows);
  $("more").hidden = jams.length <= few.length;
  $("more").textContent = `Show all ${jams.length} jams`;
}
$("more").onclick = () => { state.all = true; drawList(); };
$("rare").onchange = render;

function choose(jam, fromList) {
  state.chosen = jam?.id ?? null;
  for (const b of $("list").querySelectorAll("button")) {
    const mine = +b.dataset.id === state.chosen && !!jam;
    b.setAttribute("aria-pressed", mine);
    if (mine && !fromList && innerWidth > 860) b.scrollIntoView({block: "nearest"});
  }
  if (jam) drawCard(jam);
  if (jam && fromList && innerWidth <= 860) $("map-area").scrollIntoView({block: "center", behavior: calm.matches ? "auto" : "smooth"});
  map.choose(jam);
}

function drawCard(j) {
  const card = $("card"), close = make("button", "×", "close"), big = make("p", null, "big");
  close.setAttribute("aria-label", "Close");
  close.onclick = () => choose(null);
  big.append(make("b", mins(j.minutes)), make("span", `to go ${j.metres.toLocaleString("en-IN")} m`));
  big.style.setProperty("--c", ["#a35c00", "#c23a30", "#8a1c2c"][map.step(j)]);
  card.replaceChildren(close, make("h3", j.road), make("p", [j.unnamed ? "" : j.area, `going ${j.going}`].filter(Boolean).join(", "), "soft"), big,
    make("p", `Buses moving at ${j.kmh} km/h${j.buses ? `, ${j.buses} measured` : ""}.`));
  if (view.checks > 1) card.append(make("p", `Jammed in ${j.hits} of ${view.checks} checks around ${view.hours.map(hourName).join(" and ")}.`));
  if (j.station) card.append(make("p", "Near a bus station, so buses may be waiting rather than stuck."));

  const mini = make("div", null, "mini"), day = state.mode === "week" ? state.day : weekdayOf(state.mode === "now" ? data.lastDate() : state.date);
  const hour = state.mode === "week" ? state.hour : +view.check.time.slice(0, 2);
  DAYS.forEach((name, d) => {
    const row = make("div");
    for (let h = 0; h < 24; h++) {
      const found = data.spotAt(j.id, d, h), cell = make("i", null, found === undefined ? "none" : "");
      if (found) cell.style.background = map.JAM_COLOURS[map.step({minutes: found})];
      if (d === day && h === hour) cell.classList.add("on");
      cell.title = `${name}, ${hourName(h)}: ${found === undefined ? "not checked yet" : found ? `jammed, ${mins(found)}` : "clear"}`;
      row.append(cell);
    }
    mini.append(make("span", name.slice(0, 2)), row);
  });
  const ends = make("div", null, "ends-row");
  for (const t of ["12 AM", "Noon", "12 AM"]) ends.append(make("span", t));
  mini.append(ends);
  const link = make("a", "See live traffic in Google Maps");
  link.href = `https://www.google.com/maps/@?api=1&map_action=map&center=${j.lat}%2C${j.lng}&zoom=17&layer=traffic`;
  link.target = "_blank";
  link.rel = "noopener";
  const foot = make("p");
  foot.append(link, make("br"), make("span", `GPS ${j.lat}, ${j.lng}`, "soft"));
  card.append(make("p", "Jammed hours found so far", "soft"), mini, foot);
}
addEventListener("keydown", e => { if (e.key === "Escape") { if (picking !== null) endPick(); else if (state.chosen !== null) choose(null); } });

// ---------- the day ----------

/** The bars: [{at: share of the day, wide, value, label, guess}] and which one is chosen. */
function bars() {
  const route = onRoute(), unit = v => route ? `${Math.round(v)} min in jams` : plural(Math.round(v), "jam");
  if (state.mode === "week") return {chosen: state.hour, list: Array.from({length: 24}, (_, h) => {
    const found = data.usual(state.day, h), near = !found || found.basis === "near";
    const value = near ? null : route ? routeMinutes(data.usualJams(found, true), found.checks) : found.jams;
    return {at: (h + .5) / 24, wide: .034, value, guess: found?.basis !== "own", name: hourName(h),
            label: value === null ? `${hourName(h)}: not checked yet` : `${hourName(h)}: ${unit(value)}${found.basis === "own" ? "" : ", going by other days"}`};
  })};
  const checks = checksShown();
  return {chosen: state.mode === "now" ? checks.length - 1 : state.check, list: checks.map(c => {
    const value = route ? routeMinutes(data.fromCheck(c).jams, 1) : c.jams.length;
    return {at: minutesOf(c.time) / 1440, wide: .0145, value, name: clock(c.time), label: `${clock(c.time)}: ${unit(value)}`};
  })};
}

let strip = {list: [], chosen: 0}, busAt = null;
function drawDay() {
  strip = bars();
  const most = Math.max(1, ...strip.list.map(b => b.value ?? 0)), towers = $("towers");
  while (towers.children.length > strip.list.length) towers.lastChild.remove();
  strip.list.forEach((b, i) => {
    const tower = towers.children[i] ?? towers.appendChild(make("i"));
    tower.style.left = `${(b.at - b.wide / 2) * 100}%`;
    tower.style.width = `${b.wide * 100}%`;
    tower.style.height = b.value === null ? 0 : `${Math.max(3, b.value / most * 88)}%`;
    tower.className = [b.guess && "guess", i === strip.chosen && "on"].filter(Boolean).join(" ");
  });
  const chosen = strip.list[strip.chosen];
  $("time").max = Math.max(0, strip.list.length - 1);
  $("time").value = strip.chosen;
  $("time").setAttribute("aria-valuetext", chosen?.label ?? "");
  $("day-title").textContent = dayTitle();
  if (!chosen) return;
  $("bus-time").textContent = chosen.name;
  moveBus(chosen.at);
}

function dayTitle() {
  const route = onRoute(), of = route ? "Minutes in jams on your route" : "Jams";
  if (state.mode === "week") return `${of} through a ${DAYS[state.day]}. Drag the bus to change the hour.`;
  if (state.mode === "date") return `${of} through ${dateName(state.date)}. Drag the bus to change the time.`;
  const peak = strip.list.reduce((a, b) => b.value > (a?.value ?? -1) ? b : a, null);
  const day = data.lastDate() === now().date ? "today" : `on ${dateName(data.lastDate())}`;
  return !peak ? "" : peak.value ? `Worst so far ${day}: ${peak.label.replace(": ", ", ")}.` : `No jams found ${day}.`;
}

let rolling = 0;
function moveBus(at) {
  const bus = $("bus"), wide = $("scene").clientWidth, x = Math.max(0, Math.min(wide - bus.offsetWidth, at * wide - bus.offsetWidth / 2));
  if (busAt !== null && Math.abs(at - busAt) > .001) {
    bus.classList.toggle("back", at < busAt);
    bus.classList.add("moving");
    clearTimeout(rolling);
    rolling = setTimeout(() => bus.classList.remove("moving"), 600);
  }
  busAt = at;
  bus.style.transform = `translateX(${x}px)`;
  const hour = at * 24, sun = hour >= 6 && hour < 18, t = ((hour - (sun ? 6 : 18) + 24) % 24) / 12;
  $("orb").classList.toggle("moon", !sun);
  $("orb").style.left = `${at * 100}%`;
  $("orb").style.top = `${52 - Math.sin(Math.PI * t) * 42}%`;
}
new ResizeObserver(() => { if (busAt !== null) moveBus(busAt); }).observe($("scene"));

function pickTime(i) {
  if (state.mode === "week") state.hour = i;
  else if (state.mode === "date") state.check = i;
  else return openDate(data.lastDate(), checksShown()[i].time);   // an earlier check today
  render();
}
function barAt(e) {
  const box = $("scene").getBoundingClientRect(), at = (e.clientX - box.left) / box.width;
  return strip.list.reduce((best, b, i) => Math.abs(b.at - at) < Math.abs(strip.list[best].at - at) ? i : best, 0);
}
const scene = $("scene");
let dragging = false;
scene.onpointerdown = e => {
  if (!strip.list.length) return;
  e.preventDefault();
  stop();
  dragging = true;
  scene.setPointerCapture(e.pointerId);
  $("time").focus({preventScroll: true, focusVisible: false});
  const i = barAt(e);
  if (i !== strip.chosen) pickTime(i);
};
scene.onpointermove = e => {
  if (!strip.list.length) return;
  const i = barAt(e);
  if (dragging) { if (i !== strip.chosen) pickTime(i); return; }
  [...$("towers").children].forEach((t, k) => t.classList.toggle("hover", k === i && k !== strip.chosen));
  $("day-title").textContent = strip.list[i].label;
};
scene.onpointerup = scene.onpointercancel = () => { dragging = false; };
scene.onpointerleave = () => {
  for (const t of $("towers").children) t.classList.remove("hover");
  $("day-title").textContent = dayTitle();
};
$("time").oninput = e => { stop(); pickTime(+e.target.value); };
for (const h of [0, 3, 6, 9, 12, 15, 18, 21, 24]) {
  const tick = make("span", h === 12 ? "Noon" : hourName(h % 24));
  tick.style.left = `${h / 24 * 100}%`;
  if (h % 6) tick.className = "minor";
  $("ticks").append(tick);
}

function stop() {
  clearInterval(playing);
  playing = null;
  $("play").textContent = "Play the day";
}
async function play() {
  if (state.mode === "now") await openDate(data.lastDate(), "00:00");
  choose(null);
  $("play").textContent = "Pause";
  const next = () => {
    let i = strip.chosen;
    do i = (i + 1) % strip.list.length; while (strip.list[i].value === null && i !== strip.chosen);   // skip unchecked hours
    pickTime(i);
  };
  playing = setInterval(next, PLAY_MS);
  if (state.mode === "week") next();
}
$("play").onclick = () => playing ? stop() : play();

// ---------- the route ----------

const inputs = [$("from"), $("to")];
let picking = null;
const say = text => { $("route-note").textContent = text; };

function setEnd(i, place) {
  state.ends[i] = place;
  inputs[i].value = place?.name ?? "";
  try { localStorage.setItem("route", JSON.stringify(state.ends)); } catch { /* private window */ }
  findRoute();
}

async function findRoute() {
  const [from, to] = state.ends, run = ++asked;
  state.options = [];
  state.picked = 0;
  say("");
  if (from && to) {
    say("Finding the way…");
    try {
      const [found] = await Promise.all([routes.fetchRoutes(from, to), loaded]);
      const options = await Promise.all(found.map(async r => ({...r, jams: new Map(), cover: await routes.covered(r.line)})));
      if (run !== asked) return;
      state.options = options;
      matchJams();
      say(options.length ? "" : "No driving route found between these two places.");
    } catch {
      if (run !== asked) return;
      say("Couldn't get the route, because the free route service isn't answering. Try again in a minute.");
    }
  }
  map.setRoute(state.options, state.picked, state.ends);
  render();
  if (state.options.length) map.fitRoute();
}
function matchJams() {
  const spots = Array.from({length: data.spotCount()}, (_, id) => data.spot(id)).filter(Boolean);
  for (const o of state.options) o.jams = routes.match(o.line, spots);
}

function drawOptions() {
  const buttons = state.options.map((o, i) => {
    const b = make("button"), jams = view.jams.filter(j => o.jams.has(j.id));
    const total = view.every.reduce((sum, j) => sum + (o.jams.has(j.id) ? j.minutes * o.jams.get(j.id).share * j.hits / view.checks : 0), 0);
    b.type = "button";
    b.setAttribute("aria-pressed", i === state.picked);
    b.append(make("strong", o.via ? `Via ${o.via}` : `Route ${i + 1}`), make("strong", total >= .5 ? `${Math.round(total)} min in jams` : "Clear"),
      make("small", `${o.km.toFixed(1)} km, ${Math.round(o.minutes)} min on empty roads, ${plural(countOf(jams), "jam")}`));
    b.onclick = () => { state.picked = i; map.setRoute(state.options, i, state.ends); render(); };
    return b;
  });
  if (state.ends.some(Boolean)) {
    const clear = make("button", "Clear route", "clear");
    clear.type = "button";
    clear.onclick = () => {
      state.ends = [null, null];
      for (const i of inputs) i.value = "";
      try { localStorage.removeItem("route"); } catch { /* private window */ }
      findRoute();
    };
    buttons.push(clear);
  }
  $("options").replaceChildren(...buttons);
}

$("swap").onclick = () => {
  state.ends.reverse();
  inputs.forEach((input, i) => { input.value = state.ends[i]?.name ?? ""; });
  setEnd(0, state.ends[0]);
};
$("route").onsubmit = e => e.preventDefault();

inputs.forEach((input, i) => {
  const list = $(`${input.id}-list`);
  let items = [], at = -1, run = 0;
  const close = () => { list.hidden = true; input.setAttribute("aria-expanded", "false"); input.removeAttribute("aria-activedescendant"); };
  const mark = n => {
    at = n;
    [...list.children].forEach((li, k) => li.setAttribute("aria-selected", k === n));
    if (n >= 0) { input.setAttribute("aria-activedescendant", list.children[n].id); list.children[n].scrollIntoView({block: "nearest"}); }
  };
  const open = async () => {
    const mine = ++run, text = input.value.trim(), known = state.ends[i]?.name === input.value;
    let found = [];
    try { if (text && !known) found = await routes.search(text); } catch { /* the choices below still work */ }
    if (mine !== run || document.activeElement !== input) return;
    items = [...found.map(p => ({name: p.name, more: [p.kind, p.area].filter(Boolean).join(" in "), go: () => setEnd(i, {name: p.name, lat: p.lat, lng: p.lng})})),
      {name: "Choose on the map", act: true, go: () => startPick(i)}, {name: "Use where I am now", act: true, go: () => locate(i)}];
    list.replaceChildren(...items.map((item, k) => {
      const li = make("li", item.name, item.act ? "act" : "");
      if (item.more) li.append(make("small", item.more));
      li.id = `${list.id}-${k}`;
      li.setAttribute("role", "option");
      li.onpointerdown = e => { e.preventDefault(); close(); input.blur(); item.go(); };
      li.onpointermove = () => mark(k);
      return li;
    }));
    if (text && !known && !found.length) list.prepend(make("li", "No place by that name. Try a nearby area or metro station.", "none"));
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
    if (list.children.length > items.length) at = -1; else mark(found.length ? 0 : -1);
  };
  input.onfocus = () => { input.select(); open(); };
  input.oninput = open;
  input.onblur = () => { close(); input.value = state.ends[i]?.name ?? (input.value && !state.ends[i] ? input.value : ""); };
  input.onkeydown = e => {
    if (e.key === "Escape") return close();
    if (list.hidden) return;
    const lead = list.children.length - items.length;      // the "no place" line can't be chosen
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const n = items.length, k = at < 0 ? (e.key === "ArrowDown" ? 0 : n - 1) : (at - lead + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
      mark(k + lead);
    } else if (e.key === "Enter" && at >= lead) { e.preventDefault(); const item = items[at - lead]; close(); input.blur(); item.go(); }
  };
});

function startPick(i) {
  picking = i;
  choose(null);
  $("pick-text").textContent = i ? "Tap where you're going" : "Tap where you start";
  $("pick").hidden = false;
  map.pickPoint(true);
  if (innerWidth <= 860) $("map-area").scrollIntoView({block: "center"});
}
function endPick() { picking = null; $("pick").hidden = true; map.pickPoint(false); }
$("pick-cancel").onclick = endPick;

async function pointChosen({lat, lng}, i = picking) {
  endPick();
  if (lat < 28.33 || lat > 28.95 || lng < 76.8 || lng > 77.6) return say("That's outside the area this map covers.");
  setEnd(i, {name: await routes.nameOf(lat, lng).catch(() => "Chosen point"), lat, lng});
}
function locate(i) {
  if (!navigator.geolocation) return say("This browser can't share your location.");
  say("Finding where you are…");
  navigator.geolocation.getCurrentPosition(p => { say(""); pointChosen({lat: p.coords.latitude, lng: p.coords.longitude}, i); },
    () => say("Your location isn't available. Allow it in the browser, or type a place."), {timeout: 10000, maximumAge: 60000});
}

// ---------- starting up ----------

async function openLink() {
  const week = location.hash.match(/^#week-([0-6])-(\d{1,2})$/), date = location.hash.match(/^#(\d{4}-\d\d-\d\d)-(\d\d)(\d\d)$/);
  if (week && +week[2] < 24) Object.assign(state, {mode: "week", day: +week[1], hour: +week[2]});
  else if (date && data.index.days.some(d => d[0] === date[1])) await openDate(date[1], `${date[2]}:${date[3]}`);
}

async function refresh() {
  try {
    if (await data.load()) { if (state.options.length) matchJams(); render(); }
    else if (state.mode === "now" && !playing) drawAnswer();
  } catch { /* try again next time */ }
}

(async () => {
  const mapStarted = map.start({choose: jam => { stop(); choose(jam); }, point: pointChosen}).then(() => true, () => {
    $("map").append(make("p", "The map couldn't load. Check your connection, then reload the page.", "offline"));
    $("legend").hidden = true;
  });
  try { await loaded; } catch {
    $("answer").textContent = "Couldn't load the jams";
    $("when").textContent = "Check your connection, then reload the page.";
    return;
  }
  setInterval(refresh, REFRESH_MS);
  if (!data.index.days.length) return render();
  state.month = data.lastDate().slice(0, 7);
  await openLink();
  render();
  try {
    const kept = JSON.parse(localStorage.getItem("route"));
    if (kept?.some(Boolean)) {
      state.ends = kept;
      inputs.forEach((input, i) => { input.value = kept[i]?.name ?? ""; });
      findRoute();
    }
  } catch { /* nothing kept */ }
  // The one flourish: the logo's magnifying glass flies to the worst jam right now.
  if (await mapStarted && state.mode === "now" && !state.ends.some(Boolean) && state.chosen === null &&
      innerWidth > 860 && !calm.matches && view.jams.length) choose(view.jams[0]);
})();
