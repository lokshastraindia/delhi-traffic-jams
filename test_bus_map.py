"""Tests for bus_map.py: turning many checks into bottlenecks by time of day."""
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


def build(rows, checks=()):
    with tempfile.TemporaryDirectory() as temp:
        output = Path(temp)
        for name, columns, lines in [
                ("history.csv", bj.COLUMNS, rows),
                ("checks.csv", ["time_ist", "buses_seen", "pieces_measured", "jams"], checks)]:
            with (output / name).open("w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, columns)
                writer.writeheader()
                writer.writerows(lines)
        bm.write_map(output, ROADS)
        text = (output / "map_data.js").read_text(encoding="utf-8")
    return json.loads(text.removeprefix("window.JAM_DATA=").removesuffix(";\n"))


def check(time, buses=100):
    return {"time_ist": time, "buses_seen": buses, "pieces_measured": 1, "jams": 0}


class MapTests(unittest.TestCase):
    def test_counts_how_often_a_spot_is_jammed_at_each_hour(self):
        data = build([row("2026-01-01 18:10", 300, minutes=2), row("2026-01-02 18:10", 380, minutes=6),
                      row("2026-01-02 09:10", 320)],
                     [check(f"2026-01-0{d} 18:10") for d in (1, 2, 3)])
        evening, morning = data["hours"][18], data["hours"][9]
        self.assertEqual((evening["checks"], evening["days"], evening["jams"]), (3, 3, .7))
        self.assertEqual([(s["hits"], s["minutes"]) for s in evening["spots"]], [(2, 4)])
        self.assertEqual(evening["spots"][0]["spot"], morning["spots"][0]["spot"])
        self.assertIsNone(data["hours"][12])

    def test_two_checks_in_one_hour_are_one_day(self):
        rows = [row(f"2026-01-01 18:{minute}", 300) for minute in (17, 47)]
        spot = build(rows)["hours"][18]["spots"][0]
        self.assertEqual((spot["hits"], spot["days"]), (2, 1))
        spot = build(rows + [row("2026-01-02 18:17", 300)])["hours"][18]["spots"][0]
        self.assertEqual((spot["hits"], spot["days"]), (3, 2))

    def test_a_check_with_no_jams_still_counts(self):
        data = build([], [check("2026-01-01 03:10", 40)])
        self.assertEqual((data["hours"][3]["checks"], data["hours"][3]["spots"]), (1, []))
        self.assertEqual((data["latest"]["buses"], data["latest"]["spots"]), (40, []))

    def test_no_checks_at_all(self):
        data = build([])
        self.assertEqual((data["checks"], data["latest"], data["hours"]), (0, None, [None] * 24))

    def test_different_places_stay_apart(self):
        day1, day2 = "2026-01-01 18:10", "2026-01-02 18:10"
        for other in (row(day2, 700), row(day2, 300, heading="S"), row(day2, 300, road="Service Lane")):
            self.assertEqual(len(build([row(day1, 300), other])["hours"][18]["spots"]), 2)
        # Two jams in one check are two spots, however close.
        self.assertEqual(len(build([row(day1, 300), row(day1, 500)])["hours"][18]["spots"]), 2)

    def test_frequent_jams_rank_above_a_long_one_off(self):
        rows = [row(f"2026-01-0{d} 18:10", 300, minutes=4) for d in range(1, 6)]
        rows.append(row("2026-01-01 18:10", 900, minutes=15))
        self.assertEqual([s["hits"] for s in build(rows)["hours"][18]["spots"]], [5, 1])

    def test_rare_spots_are_dropped_once_there_is_plenty_of_data(self):
        rows = [row(f"2026-01-{d:02} 18:10", 300) for d in range(1, 13)]
        rows.append(row("2026-01-01 18:10", 900))
        self.assertEqual([s["hits"] for s in build(rows)["hours"][18]["spots"]], [12])

    def test_latest_is_the_last_check_only(self):
        data = build([row("2026-01-02 09:10", 300, minutes=2), row("2026-01-02 09:10", 900, minutes=9),
                      row("2026-01-01 18:10", 300)])
        self.assertEqual(data["latest"]["time"], "2026-01-02 09:10")
        self.assertEqual([s["minutes"] for s in data["latest"]["spots"]], [9, 2])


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
