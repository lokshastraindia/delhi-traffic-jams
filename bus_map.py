#!/usr/bin/env python3
"""Turn every check so far into the data behind the website.

Reads output/history/ and output/checks.csv, gives jams at the same place the
same spot number, and writes output/map/:
  index.json      the days checked so far
  days/DATE.json  every check on one date, with its jams
  week.json       which spots are jammed at each hour of each day of the week
  spots.json      where each spot is
Runs by itself after each check. To run it by hand: python3 bus_map.py
"""
import csv
import json
import math
import os
import shutil
from collections import defaultdict
from datetime import date as Date
from pathlib import Path
from statistics import mean, median

import bus_jams as bj

SAME_SPOT_M = 300     # jams this close, on one road going one way, are the same spot
RARE_AFTER = 10       # once an hour of the week has this many checks, leave out spots...
RARE_SHARE = 0.1      # ...that were jammed in fewer than this share of them
STEP_M = 20           # jams are traced along their road in steps this long
TRACE_M = 60          # how far from the road a traced point may be
HEADINGS = {name: i * 45 for i, name in enumerate(["N", "NE", "E", "SE", "S", "SW", "W", "NW"])}
COMPASS = list(HEADINGS)


class Spots:
    """Every place that has been jammed. A spot's number is its place in the list."""

    def __init__(self):
        self.all = []                          # (road, area, heading, station, middle)
        self.by_road = defaultdict(list)       # road -> [number]

    def add(self, number, row):
        while len(self.all) <= number:
            self.all.append(None)
        if self.all[number] is None:
            self.all[number] = (row["road"], row["area"], row["heading"],
                                row["near_bus_station"] == "yes", point(row))
            self.by_road[row["road"]].append(number)

    def place(self, rows):
        """Number the jams of one check that don't have a spot yet."""
        waiting = [r for r in rows if r["spot"] == ""]
        taken = {int(r["spot"]) for r in rows if r["spot"] != ""}
        pairs = []
        for i, row in enumerate(waiting):
            for number in self.by_road[row["road"]]:
                _, _, heading, _, middle = self.all[number]
                away = bj.distance(point(row), middle)
                turn = bj.angle_between(HEADINGS[row["heading"]], HEADINGS[heading])
                if away <= SAME_SPOT_M and turn <= 45:
                    pairs.append((away, i, number))
        # Closest pairs first. Two jams in one check are never the same spot.
        placed = {}
        for _, i, number in sorted(pairs):
            if i not in placed and number not in taken:
                placed[i] = number
                taken.add(number)
        for i, row in enumerate(waiting):
            row["spot"] = placed.get(i, len(self.all))
            self.add(row["spot"], row)


def point(row, which=""):
    return float(row[which + "lat"]), float(row[which + "lng"])


def read_csv(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read_day(path, spots, roads):
    """One day's jams as {time: [row]}, numbering and tracing any that are new."""
    rows, checks = read_csv(path), defaultdict(list)
    for row in rows:
        checks[row["time_ist"]].append(row)
        if row["spot"] != "":
            spots.add(int(row["spot"]), row)
    new = [r for r in rows if r["spot"] == ""]
    for time in sorted({r["time_ist"] for r in new}):
        spots.place(checks[time])
    for row in new:
        row["path"] = encode(trace({"road": row["road"], "start": point(row, "start_"),
                                    "middle": point(row), "end": point(row, "end_")}, roads))
    if new:
        temp = path.with_suffix(".tmp")
        with temp.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, bj.HISTORY_COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temp, path)
    return checks


def encode(line):
    """A line of [lng, lat] points as short text (Google's polyline format)."""
    text, last = [], (0, 0)
    for lng, lat in line:
        now = round(lat * 1e5), round(lng * 1e5)
        for a, b in zip(now, last):
            n = (a - b) << 1
            n = ~n if n < 0 else n
            while n >= 32:
                text.append(chr((32 | n & 31) + 63))
                n >>= 5
            text.append(chr(n + 63))
        last = now
    return "".join(text)


def trace(jam, roads):
    """The jam's line along its road, in the direction of travel, as [lng, lat] points."""
    ends = [jam["start"], jam["middle"], jam["end"]]
    samples = [ends[0]]
    for a, b in zip(ends, ends[1:]):
        steps = max(1, round(bj.distance(a, b) / STEP_M))
        samples += [(a[0] + (b[0] - a[0]) * s / steps, a[1] + (b[1] - a[1]) * s / steps)
                    for s in range(1, steps + 1)]
    heading = bj.bearing(jam["start"], jam["end"])

    # Follow one carriageway: changing to a line that doesn't touch it costs extra.
    best = {None: (0, [])}                     # line -> (cost so far, points so far)
    for sample in samples:
        options = roads.lines_near(sample, jam["road"], heading, TRACE_M)
        options[None] = (TRACE_M, bj.xy(*sample))
        after = {}
        for line, (away, point) in options.items():
            cost, points = min(
                ((c + (0 if roads.touching(line, old) else TRACE_M), p)
                 for old, (c, p) in best.items()), key=lambda x: x[0])
            after[line] = cost + away, points + [point]
        best = after
    points = min(best.values(), key=lambda x: x[0])[1]

    ux, uy = math.sin(math.radians(heading)), math.cos(math.radians(heading))
    line = points[:1]
    for x, y in points[1:]:
        if (x - line[-1][0]) * ux + (y - line[-1][1]) * uy > 5:   # never double back
            if len(line) > 1 and is_straight(line[-2], line[-1], (x, y)):
                line.pop()
            line.append((x, y))
    if len(line) < 2:
        line = [bj.xy(*jam["start"]), bj.xy(*jam["end"])]
    return [[round(x / bj.M_PER_DEG / bj.LNG_SCALE, 5), round(y / bj.M_PER_DEG, 5)]
            for x, y in line]


def is_straight(a, b, c):
    """Whether b lies within a metre of the line from a to c, so it can be left out."""
    across = (c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0])
    return abs(across) / math.dist(a, c) < 1


class Week:
    """What was found at each hour of each day of the week."""

    def __init__(self):
        self.checks = defaultdict(list)        # (weekday, hour) -> [(date, jams found)]
        self.jams = defaultdict(lambda: defaultdict(list))   # same -> spot -> [(date, minutes, kmh)]

    def add(self, time, rows):
        date, hour = time[:10], int(time[11:13])
        cell = Date.fromisoformat(date).weekday(), hour
        self.checks[cell].append((date, len(rows)))
        for r in rows:
            self.jams[cell][int(r["spot"])].append(
                (date, float(r["minutes_to_cross"]), float(r["speed_kmh"])))

    def cell(self, weekday, hour):
        checks = self.checks.get((weekday, hour))
        if not checks:
            return None
        least = RARE_SHARE * len(checks) if len(checks) >= RARE_AFTER else 0
        spots = [[spot, len(jams), len({date for date, _, _ in jams}),
                  round(median(m for _, m, _ in jams), 1), round(median(k for _, _, k in jams), 1)]
                 for spot, jams in self.jams[weekday, hour].items() if len(jams) >= least]
        return {"checks": len(checks), "days": len({date for date, _ in checks}),
                "jams": round(mean(n for _, n in checks), 1),
                "spots": sorted(spots, key=lambda s: -s[1] * s[3])}   # often and slow comes first


def write_map(output, roads):
    checks = defaultdict(dict)                 # date -> {time: buses seen}
    for r in read_csv(output / "checks.csv"):
        checks[r["time_ist"][:10]][r["time_ist"]] = int(r["buses_seen"])
    history = {p.stem: p for p in (output / "history").glob("*.csv")}

    temp, folder = output / "map.tmp", output / "map"
    shutil.rmtree(temp, ignore_errors=True)
    (temp / "days").mkdir(parents=True)

    def write(name, data):
        (temp / name).write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                                 encoding="utf-8")

    spots, week, days, shapes = Spots(), Week(), [], defaultdict(list)
    for date in sorted(checks.keys() | history.keys()):
        found = read_day(history[date], spots, roads) if date in history else {}
        day = []
        for time in sorted(checks[date].keys() | found.keys()):
            rows = sorted(found.get(time, []), key=lambda r: -float(r["minutes_to_cross"]))
            week.add(time, rows)
            for r in rows:
                shapes[int(r["spot"])].append((int(r["length_m"]), r["path"]))
            day.append({"time": time[11:], "buses": checks[date].get(time), "jams": [
                [int(r["spot"]), float(r["minutes_to_cross"]), float(r["speed_kmh"]),
                 int(r["length_m"]), int(r["buses"]), r["path"]] for r in rows]})
        write(f"days/{date}.json", day)
        days.append([date, len(day), round(mean(len(c["jams"]) for c in day), 1)])

    def shape(number):                         # a jam of typical length stands for the spot
        lengths = sorted(shapes[number])
        return lengths[len(lengths) // 2][1]

    write("index.json", {"checks": sum(d[1] for d in days), "days": days})
    write("spots.json", [spot and [spot[0], spot[1], COMPASS.index(spot[2]), int(spot[3]), *spot[4], shape(i)]
                         for i, spot in enumerate(spots.all)])
    write("week.json", [[week.cell(weekday, hour) for hour in range(24)] for weekday in range(7)])
    shutil.rmtree(folder, ignore_errors=True)
    os.replace(temp, folder)


if __name__ == "__main__":
    write_map(bj.FOLDER / "output", bj.load_roads(bj.FOLDER))
    print("The map's data is up to date.")
