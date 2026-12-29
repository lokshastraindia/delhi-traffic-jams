"""Tests for bus_map.py: turning many checks into the website's data."""
import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bus_jams as bj
import bus_map as bm

LAT, LNG = 28.60, 77.20
N, E = 1 / bj.M_PER_DEG, 1 / (bj.M_PER_DEG * bj.LNG_SCALE)   # one metre, in degrees


def at(north, east=0):
    return round(LAT + north * N, 6), round(LNG + east * E, 6)


# A divided road running north, 24 m apart, then bending east; and a road beside it.
ROADS = bj.RoadMap({
    "roads": [["Ring Road", [at(0), at(1000), at(1500, 500)]],
              ["Ring Road", [at(0, 24), at(1000, 24)]],
              ["Service Lane", [at(0, 12), at(1000, 12)]]],
    "places": [], "bus_stations": []})


def row(time, north, road="Ring Road", heading="N", minutes=3, length=200, east=0):
    half = length / 2 if heading == "N" else -length / 2
    points = at(north, east), at(north - half, east), at(north + half, east)
    return dict(zip(bj.COLUMNS, [time, road, "Test Nagar", heading, 4, length, minutes, 5,
                                 *points[0], *points[1], *points[2], "no"]))


def save(output, rows, checks=()):
    (output / "history").mkdir(exist_ok=True)
    for date in sorted({r["time_ist"][:10] for r in rows}):
        with (output / "history" / f"{date}.csv").open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, bj.HISTORY_COLUMNS, restval="")
            writer.writeheader()
            writer.writerows(r for r in rows if r["time_ist"].startswith(date))
    with (output / "checks.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, ["time_ist", "buses_seen", "pieces_measured", "jams"])
        writer.writeheader()
        writer.writerows(checks)


def load(output):
    data = {f.stem: json.loads(f.read_text(encoding="utf-8")) for f in (output / "map").glob("**/*.json")}
    for spot in data["spots"]:
        spot[-1] = decode(spot[-1])
    return data


def build(rows, checks=()):
    with tempfile.TemporaryDirectory() as temp:
        save(Path(temp), rows, checks)
        bm.write_map(Path(temp), ROADS)
        return load(Path(temp))


def decode(text):
    """The reverse of bm.encode, as [lng, lat] points."""
    numbers, n, shift = [], 0, 0
    for c in text:
        n |= (ord(c) - 63 & 31) << shift
        shift += 5
        if ord(c) - 63 < 32:
            numbers.append(~(n >> 1) if n & 1 else n >> 1)
            n = shift = 0
    line, lat, lng = [], 0, 0
    for a, b in zip(numbers[::2], numbers[1::2]):
        lat, lng = lat + a, lng + b
        line.append([lng / 1e5, lat / 1e5])
    return line


def check(time, buses=100):
    return {"time_ist": time, "buses_seen": buses, "pieces_measured": 1, "jams": 0}


THURSDAY, FRIDAY = 3, 4                        # 1 and 2 January 2026


class MapTests(unittest.TestCase):
    def test_counts_how_often_a_spot_is_jammed_at_each_hour_of_the_week(self):
        data = build([row("2026-01-01 18:10", 300, minutes=2), row("2026-01-08 18:10", 380, minutes=6),
                      row("2026-01-02 18:10", 320)],
                     [check(f"2026-01-{d} 18:10") for d in ("01", "08", "15")])
        thursday, friday = data["week"][THURSDAY][18], data["week"][FRIDAY][18]
        self.assertEqual((thursday["checks"], thursday["days"], thursday["jams"]), (3, 3, .7))
        self.assertEqual(thursday["spots"], [[0, 2, 2, 4, 4]])       # spot, hits, days, minutes, km/h
        self.assertEqual(friday["spots"][0][0], 0)                   # the same spot
        self.assertIsNone(data["week"][THURSDAY][12])
        self.assertIsNone(data["week"][0][18])

    def test_two_checks_in_one_hour_are_one_day(self):
        rows = [row(f"2026-01-01 18:{minute}", 300) for minute in (17, 47)]
        self.assertEqual(build(rows)["week"][THURSDAY][18]["spots"][0][1:3], [2, 1])
        rows.append(row("2026-01-08 18:17", 300))
        self.assertEqual(build(rows)["week"][THURSDAY][18]["spots"][0][1:3], [3, 2])

    def test_a_check_with_no_jams_still_counts(self):
        data = build([], [check("2026-01-01 03:10", 40)])
        self.assertEqual(data["week"][THURSDAY][3], {"checks": 1, "days": 1, "jams": 0, "spots": []})
        self.assertEqual(data["2026-01-01"], [{"time": "03:10", "buses": 40, "jams": []}])
        self.assertEqual(data["index"], {"checks": 1, "days": [["2026-01-01", 1, 0]]})

    def test_no_checks_at_all(self):
        data = build([])
        self.assertEqual((data["index"], data["spots"]), ({"checks": 0, "days": []}, []))
        self.assertEqual(data["week"], [[None] * 24] * 7)

    def test_different_places_stay_apart(self):
        day1, day2 = "2026-01-01 18:10", "2026-01-02 18:10"
        for other in (row(day2, 700), row(day2, 300, heading="S"), row(day2, 300, road="Service Lane")):
            self.assertEqual(len(build([row(day1, 300), other])["spots"]), 2)
        # Two jams in one check are two spots, however close.
        self.assertEqual(len(build([row(day1, 300), row(day1, 500)])["spots"]), 2)

    def test_frequent_jams_rank_above_a_long_one_off(self):
        rows = [row(f"2026-01-{d:02} 18:10", 300, minutes=4) for d in range(1, 30, 7)]
        rows.append(row("2026-01-01 18:10", 900, minutes=15))
        self.assertEqual([s[1] for s in build(rows)["week"][THURSDAY][18]["spots"]], [5, 1])

    def test_rare_spots_are_dropped_once_there_is_plenty_of_data(self):
        rows = [row(f"2026-01-01 18:{m:02}", 300) for m in range(12)]
        rows.append(row("2026-01-01 18:00", 900))
        self.assertEqual([s[1] for s in build(rows)["week"][THURSDAY][18]["spots"]], [12])

    def test_a_day_lists_each_check_with_its_worst_jam_first(self):
        data = build([row("2026-01-02 09:10", 300, minutes=2), row("2026-01-02 09:10", 900, minutes=9),
                      row("2026-01-02 08:40", 300)])
        self.assertEqual([c["time"] for c in data["2026-01-02"]], ["08:40", "09:10"])
        self.assertEqual([j[:5] for j in data["2026-01-02"][1]["jams"]],
                         [[1, 9, 4, 200, 5], [0, 2, 4, 200, 5]])

    def test_a_jam_of_typical_length_stands_for_the_spot(self):
        rows = [row(f"2026-01-0{d} 18:10", 500, length=metres) for d, metres in ((1, 200), (2, 400), (3, 900))]
        (_, south), (_, north) = build(rows)["spots"][0][-1]
        self.assertAlmostEqual((north - south) / N, 400, delta=3)

    def test_adding_a_check_gives_the_same_result_as_starting_again(self):
        first = [row("2026-01-01 18:10", 300), row("2026-01-01 18:10", 700)]
        second = [row("2026-01-01 18:40", 690), row("2026-01-02 18:40", 290), row("2026-01-02 18:40", 950, heading="S")]
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            save(output, first)
            bm.write_map(output, ROADS)
            bj.save(output, second[:1])            # as the next checks would
            bj.save(output, second[1:])
            bm.write_map(output, ROADS)
            before = {f: f.read_bytes() for f in (output / "history").iterdir()}
            bm.write_map(output, ROADS)            # nothing new, so nothing is rewritten
            self.assertEqual(before, {f: f.read_bytes() for f in (output / "history").iterdir()})
            self.assertEqual(load(output), build(first + second))


class EncodeTests(unittest.TestCase):
    def test_matches_the_published_example(self):
        self.assertEqual(bm.encode([[-120.2, 38.5], [-120.95, 40.7], [-126.453, 43.252]]),
                         "_p~iF~ps|U_ulLnnqC_mqNvxq`@")

    def test_can_be_read_back(self):
        line = [[77.20012, 28.60001], [77.19999, 28.61], [77.2, 28.6]]
        self.assertEqual(decode(bm.encode(line)), line)


class TraceTests(unittest.TestCase):
    def trace(self, start, middle, end):
        line = bm.trace({"road": "Ring Road", "start": start, "middle": middle, "end": end}, ROADS)
        return [((lat - LAT) / N, (lng - LNG) / E) for lng, lat in line]

    def test_follows_the_bend(self):
        line = self.trace(at(800), at(1000), at(1150, 150))
        self.assertAlmostEqual(min(abs(n - 1000) + abs(e) for n, e in line), 0, delta=15)
        self.assertEqual(line, sorted(line))

    def test_stays_on_one_side_of_a_divided_road(self):
        # The middle position has strayed towards the other carriageway.
        for east, wobble in ((0, 14), (24, 10)):
            line = self.trace(at(300, east), at(500, wobble), at(700, east))
            self.assertTrue(all(abs(e - east) < 2 for _, e in line), line)

    def test_far_from_the_road_falls_back_to_a_straight_line(self):
        line = self.trace(at(300, 400), at(400, 400), at(500, 400))
        self.assertAlmostEqual(line[0][0], 300, delta=2)
        self.assertAlmostEqual(line[-1][0], 500, delta=2)
        self.assertTrue(all(abs(e - 400) < 2 for _, e in line))

    def test_runs_the_way_the_traffic_goes(self):
        line = self.trace(at(700), at(500), at(300))
        self.assertGreater(line[0][0], line[-1][0])


class HourlyCheckTests(unittest.TestCase):
    def test_a_check_is_recorded_with_its_road_speeds(self):
        import gzip
        tracks = {b: {t: at(100 + t) for t in range(0, 200, 20)} for b in "ab"}
        when = bj.datetime(2026, 1, 1, 12, 40, tzinfo=bj.timezone.utc)
        with tempfile.TemporaryDirectory() as temp:
            for _ in range(2):
                bj.save_check(Path(temp), when, 2, bj.measure(tracks, ROADS), 0)
            self.assertEqual((Path(temp) / "checks.csv").read_text().splitlines()[1:],
                             ["2026-01-01 18:10,2,2,0"] * 2)
            with gzip.open(Path(temp) / "speeds/2026-01-01_1810.csv.gz", "rt") as f:
                pieces = list(csv.DictReader(f))
        self.assertEqual(sum(int(p["metres"]) for p in pieces), 360)
        self.assertEqual({(p["road"], p["direction"], p["buses"]) for p in pieces}, {("Ring Road", "0", "2")})

    def test_a_map_problem_does_not_lose_the_check(self):
        with mock.patch.object(bm, "write_map", side_effect=ValueError("boom")), \
                mock.patch.object(bj, "say") as say:
            bj.update_map(Path("nowhere"), ROADS)
        self.assertIn("jams were saved", say.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
