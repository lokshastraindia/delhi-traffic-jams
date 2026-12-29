"""Tests for bus_jams.py. They use a fake local feed, never Delhi's real one."""
import json
import struct
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import bus_jams as bj

T0 = 1_798_160_400
LAT, LNG = 28.60, 77.20
DEG_N = 1 / bj.M_PER_DEG                       # one metre north, in degrees
DEG_E = 1 / (bj.M_PER_DEG * bj.LNG_SCALE)      # one metre east, in degrees


def varint(n):
    out = b""
    while n > 0x7F:
        out, n = out + bytes([n & 0x7F | 0x80]), n >> 7
    return out + bytes([n])


def part(number, body):
    return varint(number << 3 | 2) + varint(len(body)) + body


def feed(buses):
    raw = part(1, part(1, b"2.0") + varint(3 << 3) + varint(T0))
    for bus, when, lat, lng in buses:
        position = b"\x0d" + struct.pack("<f", lat) + b"\x15" + struct.pack("<f", lng)
        vehicle = (part(1, part(5, b"route")) + part(2, position) +
                   varint(5 << 3) + varint(when) + part(8, part(1, bus)))
        raw += part(2, part(1, b"e" + bus) + part(4, vehicle))
    return raw


def drive(kmh, start_m=0, seconds=600, step=20, north=True, off_m=0):
    """A bus driving along the straight north-south test road."""
    sign = 1 if north else -1
    return {T0 + s: (LAT + (start_m + sign * kmh / 3.6 * s) * DEG_N, LNG + off_m * DEG_E)
            for s in range(0, seconds + 1, step)}


ROADS = bj.RoadMap({
    "roads": [["Test Road", [[LAT - 5000 * DEG_N, LNG], [LAT + 9000 * DEG_N, LNG]]],
              ["Cross Road", [[LAT + 300 * DEG_N, LNG - .02], [LAT + 300 * DEG_N, LNG + .02]]]],
    "places": [["Test Nagar", LAT, LNG + .002], ["Far Away", LAT + 1, LNG]],
    "bus_stations": [[LAT + 5000 * DEG_N, LNG]]})


def jams(tracks, kmh=8, buses=3):
    when = bj.datetime.fromtimestamp(T0, bj.timezone.utc)
    return bj.find_jams(bj.measure(tracks, ROADS), ROADS, kmh, buses, when)


class FeedTests(unittest.TestCase):
    def test_reads_positions(self):
        got = bj.read_feed(feed([(b"A", T0, LAT, LNG), (b"B", T0 + 5, 28.7, 77.1)]))
        self.assertEqual([(b, t) for b, t, *_ in got], [(b"A", T0), (b"B", T0 + 5)])
        self.assertAlmostEqual(got[0][2], LAT, 4)
        self.assertAlmostEqual(got[1][3], 77.1, 4)

    def test_empty_and_broken_replies(self):
        self.assertEqual(bj.read_feed(b""), [])
        raw = feed([(b"A", T0, LAT, LNG)])
        for bad in (b"<!doctype html><html></html>", raw[:-3], b"\xff" * 20):
            with self.assertRaises(bj.JamError):
                bj.read_feed(bad)

    def test_bus_without_position_is_skipped(self):
        self.assertEqual(bj.read_feed(part(2, part(1, b"x"))), [])


class JamTests(unittest.TestCase):
    def test_slow_buses_make_one_jam(self):
        rows = jams({i: drive(5, i * 20) for i in range(4)})
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["road"], row["area"], row["heading"], row["buses"]),
                         ("Test Road", "Test Nagar", "N", 4))
        self.assertAlmostEqual(row["speed_kmh"], 5, delta=.3)
        self.assertAlmostEqual(row["length_m"], 890, delta=60)
        self.assertAlmostEqual(row["minutes_to_cross"], 10.7, delta=1)
        self.assertLess(row["start_lat"], row["lat"])
        self.assertLess(row["lat"], row["end_lat"])

    def test_normal_traffic_is_not_a_jam(self):
        self.assertEqual(jams({i: drive(20, i * 20) for i in range(5)}), [])

    def test_only_the_jammed_direction_is_listed(self):
        tracks = {f"n{i}": drive(5, i * 20) for i in range(4)}
        tracks |= {f"s{i}": drive(30, 2000 + i * 50, north=False) for i in range(6)}
        self.assertEqual([r["heading"] for r in jams(tracks)], ["N"])
        tracks = {k: t for k, t in tracks.items() if k[0] == "n"}
        tracks |= {f"t{i}": drive(5, 800 + i * 20, north=False) for i in range(4)}
        self.assertEqual(sorted(r["heading"] for r in jams(tracks)), ["N", "S"])

    def test_too_few_buses(self):
        self.assertEqual(jams({i: drive(5, i * 20) for i in range(2)}), [])

    def test_parked_buses_are_ignored(self):
        self.assertEqual(jams({i: drive(0, i * 20) for i in range(9)}), [])
        waits = {}  # drives in at a normal speed, then parks for 8 minutes
        for i in range(4):
            waits[i] = drive(25, i * 20, seconds=120)
            last = waits[i][T0 + 120]
            waits[i] |= {T0 + s: last for s in range(140, 601, 20)}
        self.assertEqual(jams(waits), [])

    def test_gps_error_and_long_gap_are_ignored(self):
        track = drive(30)
        track[T0 + 200] = (LAT + .2, LNG)
        self.assertEqual(len(bj.moving_parts(track)), 1)
        gappy = {t: p for t, p in drive(30).items() if not T0 + 100 < t < T0 + 300}
        self.assertEqual(len(bj.moving_parts(gappy)), 2)

    def test_bus_away_from_roads_is_ignored(self):
        self.assertEqual(jams({i: drive(5, 1000 + i * 20, off_m=60) for i in range(5)}), [])

    def test_crossing_road_is_not_blamed(self):
        self.assertEqual({k[0] for k in bj.measure({1: drive(10)}, ROADS)}, {"Test Road"})

    def test_bus_station_note_and_formula_name(self):
        rows = jams({i: drive(3, 4800 + i * 10) for i in range(4)})
        self.assertEqual(rows[0]["near_bus_station"], "yes")
        self.assertEqual(bj.safe_text("=1+1"), "'=1+1")


class Fake(BaseHTTPRequestHandler):
    replies, keys = [], []

    def do_GET(self):
        Fake.keys.append(self.headers.get("x-api-key"))
        status, body = Fake.replies[min(len(Fake.keys), len(Fake.replies)) - 1]
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class RunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        bj.FEED_URL = f"http://127.0.0.1:{cls.server.server_port}/"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def collect(self, replies, minutes=1):
        Fake.replies, Fake.keys, self.now = replies, [], T0
        def sleep(s):
            self.now += s
        return bj.collect("secret-key", minutes, 20, sleep, lambda: self.now)

    def test_collects_and_sends_key(self):
        ok = [(200, feed([(b"A", T0 + n * 20, LAT, LNG), (b"old", T0 - 9999, LAT, LNG)]))
              for n in range(4)]
        self.assertEqual({b: len(t) for b, t in self.collect(ok).items()}, {b"A": 4})
        self.assertEqual(Fake.keys, ["secret-key"] * 4)

    def test_one_bad_reply_is_survived(self):
        ok = (200, feed([(b"A", T0, LAT, LNG)]))
        self.assertEqual(len(self.collect([ok, (500, b""), ok, ok])), 1)

    def test_failures_are_quick_and_plain(self):
        for replies, text, tries in [([(401, b"")], "didn't accept the key", 1),
                                     ([(500, b"")], "error 500", 3),
                                     ([(200, b"<html>")], "couldn't be read", 3),
                                     ([(200, b"")], "no buses", 31)]:
            with self.assertRaises(bj.JamError) as caught:
                self.collect(replies, minutes=10)
            self.assertIn(text, str(caught.exception))
            self.assertNotIn("secret-key", str(caught.exception))
            self.assertEqual(len(Fake.keys), tries)

    def test_check_interrupted_by_sleep_is_thrown_away(self):
        ok = (200, feed([(b"A", T0, LAT, LNG)]))
        for nap_at in (1, 3):                      # part-way through, and on the last poll
            Fake.replies, Fake.keys, self.now, naps = [ok] * 4, [], T0, []
            def sleep(s):
                naps.append(s)
                self.now += s + (3000 if len(naps) == nap_at + 1 else 0)
            with self.assertRaisesRegex(bj.JamError, "went to sleep"):
                bj.collect("secret-key", 1, 20, sleep, lambda: self.now)

    def test_stuck_feed_is_not_saved_as_a_clear_road(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(bj, "collect", return_value={b"A": {T0: (LAT, LNG)}}), \
                mock.patch.object(bj, "load_roads", return_value=ROADS), \
                mock.patch.object(bj, "read_config", return_value={
                    "watch_minutes": 1, "seconds_between_checks": 20}), \
                mock.patch.dict(bj.os.environ, {"DELHI_KEY": "k"}), \
                mock.patch.object(bj, "say"):
            with self.assertRaisesRegex(bj.JamError, "probably stuck"):
                bj.run(Path(temp))
            self.assertEqual(list((Path(temp) / "output").iterdir()), [])

    def test_key_from_environment_comes_first(self):
        with mock.patch.dict(bj.os.environ, {"DELHI_KEY": " abc-123\n"}):
            self.assertEqual(bj.read_key(Path("/nowhere")), "abc-123")

    def test_key_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "delhi_key.txt"
            for text, ok in [("# note\n", False), ("# note\nabc-123\n", True),
                             ("two words\n", False), ("a\nb\n", False)]:
                path.write_text(text)
                if ok:
                    self.assertEqual(bj.read_key(Path(temp)), "abc-123")
                else:
                    self.assertRaises(bj.JamError, bj.read_key, Path(temp))

    def test_history_grows_and_latest_is_replaced(self):
        rows = jams({i: drive(5, i * 20) for i in range(4)})
        with tempfile.TemporaryDirectory() as temp:
            for _ in range(2):
                bj.save(Path(temp), rows)
            bj.save(Path(temp), [])               # a check that found no jams
            history = Path(temp) / "history" / f"{rows[0]['time_ist'][:10]}.csv"
            count = [len(f.read_text("utf-8-sig").splitlines()) - 1
                     for f in (Path(temp) / "latest.csv", history)]
        self.assertEqual(count, [0, 2])


if __name__ == "__main__":
    unittest.main()
