// Tests for the website's own logic. To run them: node --test
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";

const N = 1 / 111320, E = N / Math.cos(28.65 * Math.PI / 180);       // one metre, in degrees
const at = (north, east = 0) => [77.2 + east * E, 28.6 + north * N];  // [lng, lat]

function encode(line) {
  let text = "", last = [0, 0];
  for (const [lng, lat] of line) {
    const now = [Math.round(lat * 1e5), Math.round(lng * 1e5)];
    now.forEach((v, i) => {
      let n = (v - last[i]) << 1;
      if (n < 0) n = ~n;
      for (; n >= 32; n >>= 5) text += String.fromCharCode((32 | n & 31) + 63);
      text += String.fromCharCode(n + 63);
    });
    last = now;
  }
  return text;
}

const spots = [["Ring Road", "Test Nagar", 0, 0, 28.6, 77.2, encode([at(0), at(400)])], ["Unnamed road", "Saket", 4, 1, 28.61, 77.2, encode([at(400), at(0)])]];
const week = Array.from({length: 7}, () => Array(24).fill(null));
week[0][14] = {checks: 1, days: 1, jams: 2, spots: [[0, 1, 1, 3, 4], [1, 1, 1, 5, 2]]};     // Monday 2 PM
week[1][14] = {checks: 3, days: 3, jams: 1, spots: [[0, 3, 3, 7, 6]]};                      // Tuesday 2 PM
week[5][20] = {checks: 2, days: 1, jams: 0, spots: []};                                     // Saturday 8 PM
const files = {"index.json": {checks: 6, days: [["2026-01-05", 1, 2]]}, "spots.json": spots, "week.json": week,
  "days/2026-01-05.json": [{time: "14:10", buses: 90, jams: [[1, 5, 2, 400, 8, encode([at(400), at(0)])], [9, 1, 1, 200, 3, encode([at(0), at(9)])]]}]};
globalThis.fetch = async name => {
  const own = files[name.replace("data/", "")];
  const text = own ? JSON.stringify(own) : await readFile(new URL(`web/${name}`, import.meta.url), "utf8");
  return {ok: true, json: async () => JSON.parse(text)};
};
const data = await import("./web/data.js"), route = await import("./web/route.js");
await data.load();

test("a checked hour uses its own checks", () => {
  const found = data.usual(0, 14);
  assert.deepEqual([found.basis, found.checks, found.jams], ["own", 1, 2]);
  assert.deepEqual(data.usualJams(found).map(j => j.id), [1, 0]);           // slowest first
});

test("an unchecked weekday borrows from other weekdays, not the weekend", () => {
  const found = data.usual(2, 14);
  assert.deepEqual([found.basis, found.checks, found.days, found.jams], ["alike", 4, 4, 1.3]);
  assert.deepEqual(found.spots.find(s => s[0] === 0), [0, 4, 4, 6, 5.5]);   // (1x3 + 3x7) / 4 minutes
  assert.equal(data.usual(6, 20).basis, "alike");
  assert.equal(data.usual(6, 14).basis, "any");
});

test("an unchecked hour borrows from the hours beside it, across midnight too", () => {
  const found = data.usual(0, 15);
  assert.deepEqual([found.basis, found.hours], ["near", [14]]);
  assert.equal(data.usual(0, 5), null);
});

test("one-off jams are left out once there are three checks", () => {
  const found = {checks: 4, days: 4, spots: [[0, 3, 3, 5, 5], [1, 1, 1, 9, 5]], hours: [1]};
  assert.deepEqual(data.usualJams(found, false).map(j => j.id), [0]);
  assert.deepEqual(data.usualJams(found, true).map(j => j.id), [0, 1]);
  // Two checks in one hour can catch the same accident.
  assert.deepEqual(data.usualJams({checks: 4, days: 2, spots: [[0, 2, 1, 5, 5]]}, false), []);
});

test("the headline is what one check typically finds, not every day added up", () => {
  assert.equal(data.typical([{hits: 1}, {hits: 1}, {hits: 1}, {hits: 1}], 2), 2);
  assert.equal(data.typical([{hits: 1}], 4), 1);
  assert.equal(data.typical([], 2), 0);
});

test("a check lists its jams, leaving out any whose spot hasn't loaded", () => {
  const {jams} = data.fromCheck(data.loadedDay("2026-01-05")[0]);
  assert.deepEqual(jams.map(j => [j.road, j.going, j.minutes, j.station]), [["Road in Saket", "south", 5, true]]);
  assert.ok(Math.abs(jams[0].path[0][1] - at(400)[1]) < 1e-5);
});

const jam = (id, ...line) => ({id, path: line});
test("a jam is on the route only if it is close and going the same way", () => {
  const line = [at(0), at(2000), at(2000, 2000)];
  const on = route.match(line, [jam(1, at(500, 10), at(900, 10)), jam(2, at(900, 10), at(500, 10)), jam(3, at(500, 60), at(900, 60)),
    jam(4, at(2000, 300), at(2000, 700)), jam(5, at(1000, -200), at(1000, 200)), jam(6, at(1800), at(2200))]);
  assert.deepEqual([...on.keys()], [1, 4, 6]);
  assert.ok(Math.abs(on.get(1).along - 500) < 30 && Math.abs(on.get(4).along - 2300) < 30);
  assert.ok(on.get(1).share === 1 && Math.abs(on.get(6).share - .5) < .1);   // half of it is past the turn
});

test("places are found by part of a name and by other spellings", async () => {
  for (const [typed, name] of [["laxmi nag", "Laxmi Nagar"], ["lakshmi nagar", "Laxmi Nagar"], ["nehru place", "Nehru Place"], ["connaught", "Connaught Place"], ["hauz khas metro", "Hauz Khas"], ["kashmiri gate", "Kashmere Gate"]]) {
    const found = (await route.search(typed)).map(p => p.name);
    assert.ok(found.some(n => n.startsWith(name.slice(0, 9))), `${typed}: ${found}`);
  }
  assert.deepEqual(await route.search("zzqx"), []);
  assert.deepEqual(await route.search("  "), []);
});

test("coverage is high on a main bus road and zero in open country", async () => {
  assert.equal(await route.covered([[76.83, 28.9], [76.84, 28.9]]), 0);
  const mathuraRoad = [[77.28328, 28.5386], [77.28257, 28.53962], [77.28208, 28.5403], [77.28103, 28.54163], [77.27946, 28.5436], [77.27698, 28.54764], [77.27382, 28.55146], [77.27316, 28.55235], [77.27008, 28.55647], [77.2686, 28.55849], [77.26727, 28.56021]];
  assert.ok(await route.covered(mathuraRoad) > .9);
});
