#!/usr/bin/env python3
"""List Delhi's traffic jams, with GPS coordinates, from live bus positions.

Watches Delhi's buses for a few minutes and lists the stretches of road where
several buses are crawling.

Data: Delhi Transport Stack (live bus positions), OpenStreetMap (roads.json).
Settings: config.json. Key: delhi_key.txt, or DELHI_KEY in the environment.
Output: output/latest.csv (this check), output/history/ (every jam, one file a day),
        output/checks.csv (one line a check), output/speeds/ (the speed measured
        on every piece of road, for later analysis) and output/map/ (the website's data).
"""
import csv
import gzip
import http.client
import json
import math
import os
import struct
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

FOLDER = Path(__file__).resolve().parent
FEED_URL = ("https://dts-backend.transportstack.in/api/dataset/otd/get-file"
            "?agency=delhi-buses&category=realtime_gtfs&filename=VehiclePositions.pb")
IST = timezone(timedelta(hours=5, minutes=30))

M_PER_DEG = 111_320            # metres in one degree of latitude
LNG_SCALE = math.cos(math.radians(28.65))  # a degree of longitude at Delhi
CELL_M = 200                   # roads are measured in 200 m pieces
SNAP_M = 40                    # a bus further than this from a road is ignored
MAX_GAP_S = 120                # don't join two positions further apart than this
MAX_KMH = 100                  # faster than this is a GPS error
PARKED_S, PARKED_M = 240, 40   # under 40 m in 4 minutes counts as parked
IDLE_S = 60                    # standing still this long as we start or stop watching
MIN_TRIP_M = 150               # a bus must travel this far to be counted
MIN_JAM_M = 150                # shorter than this is usually a bus stop or a signal

COLUMNS = ["time_ist", "road", "area", "heading", "speed_kmh", "length_m",
           "minutes_to_cross", "buses", "lat", "lng", "start_lat", "start_lng",
           "end_lat", "end_lng", "near_bus_station"]
HISTORY_COLUMNS = COLUMNS + ["spot", "path"]     # bus_map.py fills these two in


class JamError(Exception):
    """A problem to explain to the user in plain words."""


class BadKey(JamError):
    """The feed refused the key, so trying again won't help."""


# ---------- reading the feed (GTFS-Realtime, a protobuf format) ----------

def fields(buf):
    """Yield (field number, value) for each field in a protobuf message."""
    i, n = 0, len(buf)

    def varint():
        nonlocal i
        value = shift = 0
        while True:
            byte = buf[i]
            i += 1
            value |= (byte & 0x7F) << shift
            if byte < 0x80:
                return value
            shift += 7

    while i < n:
        tag = varint()
        kind = tag & 7
        if kind == 0:
            value = varint()
        elif kind in (1, 5):
            size = 8 if kind == 1 else 4
            value, i = buf[i:i + size], i + size
        elif kind == 2:
            size = varint()
            value, i = buf[i:i + size], i + size
        else:
            raise ValueError("unknown field type")
        if i > n:
            raise ValueError("message is cut short")
        yield tag >> 3, value


def read_feed(raw):
    """Return [(bus id, time, lat, lng)] from a VehiclePositions message."""
    buses = []
    try:
        for number, entity in fields(raw):
            if number != 2:
                continue
            entity = dict(fields(entity))
            if 4 not in entity:
                continue
            vehicle = dict(fields(entity[4]))
            if 2 not in vehicle or 5 not in vehicle:
                continue
            position = dict(fields(vehicle[2]))
            descriptor = dict(fields(vehicle.get(8, b"")))
            bus = descriptor.get(1) or descriptor.get(2) or entity.get(1, b"")
            lat, lng = (struct.unpack("<f", position[k])[0] for k in (1, 2))
            buses.append((bytes(bus), vehicle[5], lat, lng))
    except (IndexError, KeyError, ValueError, TypeError, struct.error):
        raise JamError("Delhi's feed sent a reply that couldn't be read.") from None
    return buses


def fetch(key):
    request = urllib.request.Request(FEED_URL, headers={
        "x-api-key": key, "User-Agent": "hourly-traffic-jams-script/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return read_feed(response.read())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise BadKey("Delhi Transport Stack didn't accept the key. "
                           "Check delhi_key.txt.") from None
        raise JamError(f"Delhi's feed returned error {e.code}.") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException):
        raise JamError("Couldn't reach Delhi's feed. Check the internet connection.") from None


def collect(key, minutes, every, sleep=time.sleep, clock=time.time):
    """Poll the feed and return {bus id: {time: (lat, lng)}}."""
    tracks, good, problem = defaultdict(dict), 0, None
    polls = max(2, round(minutes * 60 / every) + 1)
    begin = clock()

    def check_awake(n):
        # Buses can't be followed across a long gap, so the check would look jam-free.
        if clock() - (begin + n * every) > MAX_GAP_S:
            raise JamError("The computer went to sleep during the check, "
                           "so this check was thrown away.")

    for n in range(polls):
        sleep(max(0, begin + n * every - clock()))
        check_awake(n)
        try:
            buses = fetch(key)
        except BadKey:
            raise
        except JamError as e:
            problem = e  # one bad reply is normal, so keep going
            if n == 2 and not good:
                raise  # but three out of three means something is wrong
            continue
        good += bool(buses)
        for bus, when, lat, lng in buses:
            if abs(clock() - when) < 600:  # ignore buses that stopped reporting
                tracks[bus][when] = (lat, lng)
    check_awake(polls - 1)
    if good < polls / 2:
        raise problem or JamError("Delhi's feed had no buses in it. Try again later.")
    return tracks


# ---------- matching buses to roads ----------

def xy(lat, lng):
    return lng * M_PER_DEG * LNG_SCALE, lat * M_PER_DEG


def distance(a, b):
    (ax, ay), (bx, by) = xy(*a), xy(*b)
    return math.hypot(ax - bx, ay - by)


def bearing(a, b):
    (ax, ay), (bx, by) = xy(*a), xy(*b)
    return math.degrees(math.atan2(bx - ax, by - ay)) % 360


def angle_between(a, b):
    return abs((a - b + 180) % 360 - 180)


class RoadMap:
    BOX = 100  # metres; roads are looked up in 100 m boxes

    def __init__(self, data):
        self.names, self.pieces, self.places = [], defaultdict(list), data["places"]
        self.corners = []
        self.stations = [xy(*p) for p in data["bus_stations"]]
        for name, points in data["roads"]:
            road = len(self.names)
            self.names.append(name)
            flat = [xy(*p) for p in points]
            self.corners.append(set(flat))
            for a, b in zip(flat, flat[1:]):
                steps = max(1, math.ceil(math.dist(a, b) / self.BOX))
                boxes = {(int((a[0] + (b[0] - a[0]) * s / steps) // self.BOX),
                          int((a[1] + (b[1] - a[1]) * s / steps) // self.BOX))
                         for s in range(steps + 1)}
                for box in boxes:
                    self.pieces[box].append((a, b, road))

    def snap(self, point, heading):
        """Nearest road running along the bus's heading: (name, road bearing)."""
        x, y = xy(*point)
        bx, by = int(x // self.BOX), int(y // self.BOX)
        best, best_cost = None, SNAP_M
        for i in (bx - 1, bx, bx + 1):
            for j in (by - 1, by, by + 1):
                for (ax, ay), (cx, cy), road in self.pieces.get((i, j), ()):
                    dx, dy = cx - ax, cy - ay
                    size = dx * dx + dy * dy
                    if not size:
                        continue
                    t = max(0, min(1, ((x - ax) * dx + (y - ay) * dy) / size))
                    away = math.hypot(ax + t * dx - x, ay + t * dy - y)
                    if away >= best_cost:
                        continue
                    along = math.degrees(math.atan2(dx, dy)) % 360
                    if angle_between(along, heading) > 90:
                        along = (along + 180) % 360
                    if angle_between(along, heading) <= 40:  # not a road it is crossing
                        best, best_cost = (self.names[road], along), away
        return best

    def lines_near(self, point, name, heading, reach):
        """Lines of the named road near a point: {line: (metres away, nearest point)}."""
        x, y = xy(*point)
        bx, by = int(x // self.BOX), int(y // self.BOX)
        found = {}
        for i in (bx - 1, bx, bx + 1):
            for j in (by - 1, by, by + 1):
                for (ax, ay), (cx, cy), road in self.pieces.get((i, j), ()):
                    dx, dy = cx - ax, cy - ay
                    size = dx * dx + dy * dy
                    if self.names[road] != name or not size:
                        continue
                    along = math.degrees(math.atan2(dx, dy))
                    if 50 < angle_between(along, heading) < 130:  # crosses the jam
                        continue
                    t = max(0, min(1, ((x - ax) * dx + (y - ay) * dy) / size))
                    near = ax + t * dx, ay + t * dy
                    away = math.dist(near, (x, y))
                    if away <= reach and away < found.get(road, (reach + 1,))[0]:
                        found[road] = away, near
        return found

    def touching(self, a, b):
        """Whether two lines are the same one or share a point."""
        return a == b or None not in (a, b) and not self.corners[a].isdisjoint(self.corners[b])

    def area(self, point):
        nearest = min(self.places, key=lambda p: distance(point, p[1:]), default=None)
        return nearest[0] if nearest and distance(point, nearest[1:]) < 3000 else ""

    def near_station(self, point):
        x, y = xy(*point)
        return any(math.hypot(x - sx, y - sy) < 200 for sx, sy in self.stations)


# ---------- finding the jams ----------

def moving_parts(track):
    """Split one bus's positions into trips, leaving out GPS errors and parking."""
    fixes = sorted(track.items())
    parts, part = [], fixes[:1]
    for fix in fixes[1:]:
        gap = fix[0] - part[-1][0]
        if gap > MAX_GAP_S:
            parts.append(part)
            part = [fix]
        elif distance(part[-1][1], fix[1]) / gap * 3.6 <= MAX_KMH:
            part.append(fix)
    parts.append(part)

    trips = []
    for part in parts:
        parked = [False] * len(part)
        end = 0
        for start in range(len(part)):
            end = max(end, start)
            while end + 1 < len(part) and distance(part[start][1], part[end + 1][1]) < PARKED_M:
                end += 1
            # At either end of the watch we can't see the whole wait, so be stricter.
            at_edge = start == 0 or end == len(part) - 1
            if part[end][0] - part[start][0] >= (IDLE_S if at_edge else PARKED_S):
                parked[start:end + 1] = [True] * (end + 1 - start)
        trip = []
        for fix, is_parked in zip(part, parked):
            if is_parked:
                trips.append(trip)
                trip = []
            else:
                trip.append(fix)
        trips.append(trip)
    return [t for t in trips if len(t) > 1 and
            max(distance(t[0][1], p) for _, p in t) >= MIN_TRIP_M]


def heading_at(trip, i):
    """Direction of travel, measured over at least 60 m so GPS wobble can't fool it."""
    a = b = i
    while distance(trip[a][1], trip[b][1]) < 60 and (a > 0 or b < len(trip) - 1):
        a, b = max(0, a - 1), min(len(trip) - 1, b + 1)
    return bearing(trip[a][1], trip[b][1])


def measure(tracks, roads):
    """Total distance and time of all buses on each 200 m piece of road."""
    pieces = {}
    for bus, track in tracks.items():
        for trip in moving_parts(track):
            for i in range(len(trip) - 1):
                (t1, p1), (t2, p2) = trip[i], trip[i + 1]
                middle = ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)
                match = roads.snap(middle, heading_at(trip, i))
                if not match:
                    continue
                name, along = match
                x, y = xy(*middle)
                key = (name, int(x // CELL_M), int(y // CELL_M), round(along / 90) % 4)
                piece = pieces.setdefault(key, {"buses": defaultdict(lambda: [0, 0]),
                                                "points": [], "dx": 0, "dy": 0})
                piece["buses"][bus][0] += distance(p1, p2)
                piece["buses"][bus][1] += t2 - t1
                piece["points"].append(middle)
                piece["dx"] += math.sin(math.radians(along))
                piece["dy"] += math.cos(math.radians(along))
    return pieces


def bus_speeds(group):
    """Each bus's own average speed over a group of pieces, and the overall one."""
    totals = defaultdict(lambda: [0, 0])
    for piece in group:
        for bus, (metres, seconds) in piece["buses"].items():
            totals[bus][0] += metres
            totals[bus][1] += seconds
    overall = sum(m for m, _ in totals.values()) / sum(s for _, s in totals.values()) * 3.6
    return {bus: m / s * 3.6 for bus, (m, s) in totals.items()}, overall


def find_jams(pieces, roads, max_kmh, min_buses, when):
    slow = {}
    for key, piece in pieces.items():
        speeds, overall = bus_speeds([piece])
        # The typical bus must be slow, not just one that waited at a stop.
        if len(speeds) >= 2 and max(overall, median(speeds.values())) <= max_kmh:
            slow[key] = piece

    def direction(piece):
        return math.degrees(math.atan2(piece["dx"], piece["dy"])) % 360

    rows, seen = [], set()
    for first in slow:
        if first in seen:
            continue
        # Join slow pieces that touch, on the same road, in the same direction.
        group, queue = [], [first]
        seen.add(first)
        while queue:
            key = queue.pop()
            group.append(slow[key])
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for side in range(4):
                        near = (key[0], key[1] + dx, key[2] + dy, side)
                        if (near in slow and near not in seen and
                                angle_between(direction(slow[key]), direction(slow[near])) < 60):
                            seen.add(near)
                            queue.append(near)
        speeds, speed = bus_speeds(group)
        if sum(v <= max_kmh for v in speeds.values()) < min_buses:
            continue
        points = [p for piece in group for p in piece["points"]]
        centre = tuple(sum(p[i] for p in points) / len(points) for i in (0, 1))
        middle = min(points, key=lambda p: distance(p, centre))  # stays on the road
        ux, uy = sum(p["dx"] for p in group), sum(p["dy"] for p in group)
        order = sorted(points, key=lambda p: xy(*p)[0] * ux + xy(*p)[1] * uy)
        start, end = order[0], order[-1]
        length, speed = distance(start, end), max(0.5, speed)
        if length < MIN_JAM_M:
            continue
        names = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
        rows.append({
            "time_ist": when.astimezone(IST).strftime("%Y-%m-%d %H:%M"),
            "road": safe_text(first[0]), "area": safe_text(roads.area(middle)),
            "heading": names[round(math.degrees(math.atan2(ux, uy)) / 45) % 8],
            "speed_kmh": round(speed, 1), "length_m": round(length),
            "minutes_to_cross": round(length / (speed / 3.6) / 60, 1), "buses": len(speeds),
            "lat": round(middle[0], 5), "lng": round(middle[1], 5),
            "start_lat": round(start[0], 5), "start_lng": round(start[1], 5),
            "end_lat": round(end[0], 5), "end_lng": round(end[1], 5),
            "near_bus_station": "yes" if roads.near_station(middle) else "no",
        })
    return sorted(rows, key=lambda r: -r["minutes_to_cross"])


def safe_text(text):
    """Stop spreadsheet apps from treating a name as a formula."""
    text = " ".join(str(text).split())
    return "'" + text if text and text[0] in "=+-@" else text


# ---------- running a check ----------

def read_key(folder):
    if os.environ.get("DELHI_KEY"):
        return os.environ["DELHI_KEY"].strip()
    path = folder / "delhi_key.txt"
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []
    keys = [s.strip() for s in lines if s.strip() and not s.strip().startswith("#")]
    if not keys:
        raise JamError("No key yet. Paste it into delhi_key.txt and save the file.")
    if len(keys) > 1 or not keys[0].isascii() or not keys[0].isprintable() or " " in keys[0]:
        raise JamError("The key in delhi_key.txt doesn't look right. "
                       "It should be one line with no spaces.")
    return keys[0]


def read_config(folder):
    try:
        return json.loads((folder / "config.json").read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise JamError(f"config.json has a typing mistake on line {e.lineno}.") from None


def save(output, rows):
    temp = output / "latest.tmp"
    with temp.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(temp, output / "latest.csv")
    if not rows:
        return
    # One file a day, because GitHub refuses files over 100 MB.
    history = output / "history" / f"{rows[0]['time_ist'][:10]}.csv"
    history.parent.mkdir(exist_ok=True)
    is_new = not history.exists()
    with history.open("a", encoding="utf-8-sig" if is_new else "utf-8", newline="") as f:
        writer = csv.DictWriter(f, HISTORY_COLUMNS, restval="")
        if is_new:
            writer.writeheader()
        writer.writerows(rows)


def save_check(output, when, buses, pieces, jams):
    """Record the check itself, so hours with no jams still count as checked."""
    path = output / "checks.csv"
    is_new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        if is_new:
            writer.writerow(["time_ist", "buses_seen", "pieces_measured", "jams"])
        writer.writerow([f"{when.astimezone(IST):%Y-%m-%d %H:%M}", buses, len(pieces), jams])

    folder = output / "speeds"
    folder.mkdir(exist_ok=True)
    with gzip.open(folder / f"{when.astimezone(IST):%Y-%m-%d_%H%M}.csv.gz", "wt",
                   encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["road", "lat", "lng", "direction", "metres", "seconds", "buses"])
        for (name, *_), piece in pieces.items():
            points, totals = piece["points"], list(piece["buses"].values())
            writer.writerow([
                name, *(round(sum(p[i] for p in points) / len(points), 5) for i in (0, 1)),
                round(math.degrees(math.atan2(piece["dx"], piece["dy"])) % 360),
                round(sum(m for m, _ in totals)), round(sum(s for _, s in totals)),
                len(totals)])


def load_roads(folder):
    return RoadMap(json.loads((folder / "roads.json").read_text(encoding="utf-8")))


def update_map(output, roads):
    """Refresh the website's data. A problem here must never lose a finished check."""
    try:
        import bus_map
        bus_map.write_map(output, roads)
    except Exception as e:
        say(f"The jams were saved, but the website's data wasn't updated ({type(e).__name__}: {e}).")


def run(folder=FOLDER):
    config, key = read_config(folder), read_key(folder)
    output = folder / "output"
    output.mkdir(exist_ok=True)
    roads = load_roads(folder)
    minutes = config["watch_minutes"]
    say(f"Watching Delhi's buses for {minutes} minutes...")
    tracks = collect(key, minutes, config["seconds_between_checks"])
    pieces = measure(tracks, roads)
    if not pieces:
        raise JamError("No bus moved during the check, so Delhi's feed was probably stuck. "
                       "This check was thrown away.")
    now = datetime.now(timezone.utc)
    rows = find_jams(pieces, roads, config["jam_speed_kmh"], config["min_buses"], now)
    save(output, rows)
    save_check(output, now, len(tracks), pieces, len(rows))
    say(f"{len(rows)} jams saved to output/latest.csv "
        f"({len(tracks)} buses seen, {len(pieces)} pieces of road measured)")
    update_map(output, roads)
    return rows


def say(text):
    print(f"{datetime.now(IST):%d %b %Y, %I:%M %p}: {text}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    if "--log" in sys.argv:  # the hourly check: messages go to output/log.txt
        (FOLDER / "output").mkdir(exist_ok=True)
        sys.stderr = open(FOLDER / "output" / "log.txt", "a", encoding="utf-8", buffering=1)
    try:
        run()
    except JamError as problem:
        say(problem)
        sys.exit(1)
