#!/usr/bin/env python3
"""Turn every check so far into the data behind map.html.

Reads output/history.csv and output/checks.csv, works out which spots are jammed
at each hour of the day, and writes output/map_data.js.
Runs by itself after each check. To run it by hand: python3 bus_map.py
"""
import csv
import json
import math
import os
from collections import defaultdict
from pathlib import Path
from statistics import mean, median

import bus_jams as bj

SAME_SPOT_M = 300     # jams this close, on one road going one way, are the same spot
RARE_AFTER = 10       # once an hour has this many checks, leave out spots...
RARE_SHARE = 0.1      # ...that were jammed in fewer than this share of them
STEP_M = 20           # jams are traced along their road in steps this long
TRACE_M = 60          # how far from the road a traced point may be
HEADINGS = {name: i * 45 for i, name in enumerate(["N", "NE", "E", "SE", "S", "SW", "W", "NW"])}


def read_csv(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read_checks(output):
    """Return {time: {"buses": count or None, "jams": [...]}}, oldest first."""
    checks = {r["time_ist"]: {"buses": int(r["buses_seen"]), "jams": []}
              for r in read_csv(output / "checks.csv")}
    for r in read_csv(output / "history.csv"):
        jam = {"day": r["time_ist"][:10], "road": r["road"], "area": r["area"], "heading": r["heading"],
               "kmh": float(r["speed_kmh"]), "metres": int(r["length_m"]),
               "minutes": float(r["minutes_to_cross"]), "buses": int(r["buses"]),
               "station": r["near_bus_station"] == "yes"}
        for name in ("start", "middle", "end"):
            prefix = "" if name == "middle" else name + "_"
            jam[name] = float(r[prefix + "lat"]), float(r[prefix + "lng"])
        checks.setdefault(r["time_ist"], {"buses": None, "jams": []})["jams"].append(jam)
    return dict(sorted(checks.items()))


def number_spots(checks):
    """Give jams at the same place in different checks the same spot number."""
    spots, total = defaultdict(list), 0       # road -> [(number, middle, heading)]
    for check in checks.values():
        pairs = []
        for i, jam in enumerate(check["jams"]):
            for number, middle, heading in spots[jam["road"]]:
                away = bj.distance(jam["middle"], middle)
                turn = bj.angle_between(HEADINGS[jam["heading"]], HEADINGS[heading])
                if away <= SAME_SPOT_M and turn <= 45:
                    pairs.append((away, i, number))
        # Closest pairs first. Two jams in one check are never the same spot.
        placed, taken = {}, set()
        for _, i, number in sorted(pairs):
            if i not in placed and number not in taken:
                placed[i] = number
                taken.add(number)
        for i, jam in enumerate(check["jams"]):
            if i not in placed:
                placed[i] = total
                spots[jam["road"]].append((total, jam["middle"], jam["heading"]))
                total += 1
            jam["spot"] = placed[i]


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


def describe(jams, roads):
    """One spot, summed up over the checks that found it jammed."""
    length = median(j["metres"] for j in jams)
    typical = min(jams, key=lambda j: abs(j["metres"] - length))
    return {"spot": typical["spot"], "road": typical["road"], "area": typical["area"],
            "heading": typical["heading"], "station": typical["station"],
            "minutes": round(median(j["minutes"] for j in jams), 1),
            "kmh": round(median(j["kmh"] for j in jams), 1), "metres": round(length),
            "buses": round(median(j["buses"] for j in jams)), "hits": len(jams),
            "days": len({j["day"] for j in jams}),
            "lat": typical["middle"][0], "lng": typical["middle"][1],
            "path": trace(typical, roads)}


def summarise(checks, roads):
    number_spots(checks)
    by_hour = defaultdict(list)
    for time, check in checks.items():
        by_hour[int(time[11:13])].append((time[:10], check))

    hours = []
    for hour in range(24):
        found = by_hour.get(hour)
        if not found:
            hours.append(None)
            continue
        spots = defaultdict(list)
        for _, check in found:
            for jam in check["jams"]:
                spots[jam["spot"]].append(jam)
        least = RARE_SHARE * len(found) if len(found) >= RARE_AFTER else 0
        rows = [describe(jams, roads) for jams in spots.values() if len(jams) >= least]
        buses = [c["buses"] for _, c in found if c["buses"] is not None]
        hours.append({"checks": len(found), "days": len({day for day, _ in found}),
                      "buses": round(mean(buses)) if buses else None,
                      "jams": round(mean(len(c["jams"]) for _, c in found), 1),
                      # Jammed often and slow to cross comes first.
                      "spots": sorted(rows, key=lambda r: -r["hits"] * r["minutes"])})

    latest = None
    if checks:
        time, check = list(checks.items())[-1]
        rows = [describe([jam], roads) for jam in check["jams"]]
        latest = {"time": time, "buses": check["buses"],
                  "spots": sorted(rows, key=lambda r: -r["minutes"])}
    return {"checks": len(checks), "days": len({t[:10] for t in checks}),
            "latest": latest, "hours": hours}


def write_map(output, roads):
    data = summarise(read_checks(output), roads)
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    temp = output / "map_data.tmp"
    temp.write_text(f"window.JAM_DATA={text};\n", encoding="utf-8")
    os.replace(temp, output / "map_data.js")
    return data


if __name__ == "__main__":
    write_map(bj.FOLDER / "output", bj.load_roads(bj.FOLDER))
    print("The map is up to date.")
