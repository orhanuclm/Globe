"""Verify the SQLite timetable independently of Ollama, the GUI and future agents."""

import json
import sqlite3
import unittest
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from globe.database import DEFAULT_DAYS, DEFAULT_START, connect, create_database


class DatabaseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.folder / "globe.sqlite3"
        create_database(self.path, date(2026, 12, 13), days=1)
        self.db = self.enterContext(closing(connect(self.path)))

    def test_default_timetable_has_185_days_of_departures(self) -> None:
        path = self.folder / "default.sqlite3"
        self.assertEqual(create_database(path), 101_010)
        with closing(connect(path, read_only=True)) as db:
            daily_counts = db.execute("""
                SELECT substr(departure_local, 1, 10) AS day, count(*)
                FROM services GROUP BY day ORDER BY day
            """).fetchall()
        self.assertEqual(len(daily_counts), 185)
        self.assertEqual(daily_counts[0][0], "2026-12-12")
        self.assertEqual(daily_counts[-1][0], "2027-06-14")
        self.assertEqual({count for _, count in daily_counts}, {546})

    def test_network_and_ordered_legs(self) -> None:
        self.assertEqual(self.db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])
        paths = self.db.execute("SELECT route_id, origin_id, destination_id FROM routes").fetchall()
        self.assertEqual(len(paths), 200)
        self.assertEqual(sum(path.count("-") == 1 for path, _, _ in paths), 120)
        for path, origin, destination in paths:
            cities = path.split("-")
            self.assertEqual((cities[0], cities[-1]), (origin, destination))
            legs = self.db.execute("""
                SELECT position, c.origin_id, c.destination_id
                FROM route_legs JOIN connections AS c USING (connection_id)
                WHERE route_id = ? ORDER BY position
            """, (path,)).fetchall()
            self.assertEqual(legs, [(i, a, b) for i, (a, b) in enumerate(zip(cities, cities[1:]), 1)])

    def test_each_pre_made_path_has_a_possible_sequence_of_departures(self) -> None:
        # A reachable leg can be extended only after the actual stop-to-stop minimum.
        missing = self.db.execute("""
            WITH RECURSIVE reachable(route_id, position, stop, arrival) AS (
                SELECT route_id, position, arrival_stop_id, arrival_utc
                FROM route_legs JOIN services USING (connection_id) WHERE position = 1
                UNION
                SELECT l.route_id, l.position, s.arrival_stop_id, s.arrival_utc
                FROM reachable AS r
                JOIN route_legs AS l ON l.route_id = r.route_id AND l.position = r.position + 1
                JOIN services AS s ON s.connection_id = l.connection_id
                JOIN transfers AS t ON t.arrival_stop_id = r.stop AND t.onward_stop_id = s.departure_stop_id
                WHERE unixepoch(s.departure_utc) >= unixepoch(r.arrival) + t.minimum_minutes * 60
            )
            SELECT route_id, max(position) FROM route_legs GROUP BY route_id
            EXCEPT SELECT route_id, position FROM reachable
        """).fetchall()
        self.assertEqual(missing, [])

    def test_aliases_and_existing_requests_are_covered(self) -> None:
        aliases = dict(self.db.execute("SELECT alias, city_id FROM city_aliases"))
        for alias in ("prag", "praha", "prague"):
            self.assertEqual(aliases[alias], "PRG")
        self.assertEqual(aliases["bcn"], aliases["barça"])
        fixtures = Path(__file__).parent / "fixtures" / "request_agent"
        for file in fixtures.glob("*/expected_request.json"):
            req = json.loads(file.read_text(encoding="utf-8"))
            day = datetime.strptime(req["travel_date"], "%d-%m-%Y").date()
            self.assertTrue(DEFAULT_START <= day < DEFAULT_START + timedelta(days=DEFAULT_DAYS))
            endpoints = []
            for key in ("origin", "destination"):
                place = req[key]
                code = aliases[place["city"].casefold()]
                endpoints.append(code)
                if "stop" in place:
                    self.assertIsNotNone(self.db.execute(
                        "SELECT 1 FROM stops WHERE city_id = ? AND name = ?", (code, place["stop"])
                    ).fetchone())
            self.assertIsNotNone(self.db.execute(
                "SELECT 1 FROM routes WHERE origin_id = ? AND destination_id = ?", endpoints
            ).fetchone(), file)

    def test_demonstration_paths_and_transfer_deadline(self) -> None:
        routes = self.db.execute("""
            SELECT route_id FROM routes WHERE origin_id = 'CIR' AND destination_id = 'BCN'
            ORDER BY route_id
        """).fetchall()
        self.assertEqual(routes, [("CIR-BCN",), ("CIR-MAD-BCN",)])
        counts = self.db.execute("""
            SELECT mode, count(*) FROM services
            WHERE connection_id IN (SELECT connection_id FROM route_legs
                                    WHERE route_id IN ('CIR-BCN', 'CIR-MAD-BCN'))
            GROUP BY mode
        """).fetchall()
        self.assertEqual(dict(counts), {"train": 6, "bus": 2, "flight": 1})
        direct = self.db.execute("""
            SELECT mode, fare_cents FROM services WHERE connection_id = 'CIR-BCN' ORDER BY mode
        """).fetchall()
        self.assertEqual(direct, [("bus", 3000), ("train", 5500)])
        changes = self.db.execute("""
            SELECT substr(b.departure_local, 12, 5), t.minimum_minutes,
                   unixepoch(b.departure_utc) - unixepoch(a.arrival_utc) >= 60 * t.minimum_minutes,
                   substr(b.arrival_local, 12, 5), a.fare_cents + b.fare_cents
            FROM services AS a
            JOIN transfers AS t ON a.arrival_stop_id = t.arrival_stop_id
            JOIN services AS b ON b.departure_stop_id = t.onward_stop_id
            WHERE a.connection_id = 'CIR-MAD' AND b.connection_id = 'MAD-BCN'
              AND b.departure_utc >= a.arrival_utc AND b.arrival_local <= '2026-12-13T18:00:00+01:00'
            ORDER BY b.departure_utc
        """).fetchall()
        self.assertEqual(changes, [("15:10", 20, 0, "17:40", 3300), ("15:30", 20, 1, "18:00", 4000)])
        self.assertEqual(self.db.execute("""
            SELECT minimum_minutes FROM transfers
            WHERE arrival_stop_id = 'MAD-train' AND onward_stop_id = 'MAD-flight'
        """).fetchone(), (90,))

    def test_overnight_ferry_during_clock_change(self) -> None:
        spring = self.folder / "spring.sqlite3"
        create_database(spring, date(2027, 3, 27), days=1)
        with closing(connect(spring)) as db:
            start, end = db.execute("""
                SELECT departure_local, arrival_local FROM services
                WHERE service_id = '2027-03-27-BCN-PMI-ferry-2230'
            """).fetchone()
        self.assertEqual(start, "2027-03-27T22:30:00+01:00")
        self.assertEqual(end, "2027-03-28T07:00:00+02:00")
        self.assertEqual(datetime.fromisoformat(end) - datetime.fromisoformat(start), timedelta(minutes=450))

    def test_regeneration_and_no_overwrite(self) -> None:
        with self.assertRaises(FileExistsError):
            create_database(self.path, days=1)
        other = self.folder / "other.sqlite3"
        with self.assertRaises(ValueError):
            create_database(other, days=0)
        create_database(other, date(2026, 12, 12), days=2)
        sql = "SELECT * FROM services WHERE departure_local LIKE '2026-12-13%' ORDER BY service_id"
        with closing(connect(other)) as db:
            self.assertEqual(self.db.execute(sql).fetchall(), db.execute(sql).fetchall())

    def test_database_rejects_bad_fares_duplicate_paths_and_missing_connections(self) -> None:
        for sql in (
            "UPDATE services SET fare_cents = -1",
            "INSERT INTO routes VALUES ('CIR-BCN', 'CIR', 'BCN')",
            "INSERT INTO route_legs VALUES ('CIR-BCN', 2, 'missing')",
        ):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(sql)

    def test_dashboard_counts_distinct_departures_per_search(self) -> None:
        db = self.db
        self.assertEqual(db.execute("SELECT count(*) FROM search_runs").fetchone(), (0,))
        for run in ("first", "second"):
            db.execute("INSERT INTO search_runs (run_id, travel_date, status) VALUES (?, '2026-12-13', 'running')",
                       (run,))
            db.execute("""
                INSERT INTO search_services SELECT ?, service_id, fare_cents FROM services
                WHERE connection_id IN ('CIR-BCN', 'CIR-MAD', 'MAD-BCN')
            """, (run,))
        # Two journeys to Paris share the 06:30 train. Only one gets a rank.
        db.execute("""
            INSERT INTO search_services SELECT 'first', service_id, fare_cents FROM services
            WHERE connection_id = 'BCN-PAR'
        """)
        for option, hour, rank in (("early", "13", 1), ("late", "17", None)):
            onward = db.execute("""
                SELECT service_id FROM services
                WHERE connection_id = 'BCN-PAR' AND substr(departure_local, 12, 2) = ?
            """, (hour,)).fetchone()[0]
            db.execute("""
                INSERT INTO journey_results
                SELECT 'first', ?, 'MAD-BCN-PAR', a.departure_utc, b.arrival_utc,
                       (unixepoch(b.arrival_utc) - unixepoch(a.departure_utc)) / 60,
                       a.fare_cents + b.fare_cents, ?
                FROM services a, services b WHERE a.service_id = '2026-12-13-MAD-BCN-train-0630'
                  AND b.service_id = ?
            """, (option, rank, onward))
            db.execute("INSERT INTO journey_legs VALUES ('first', ?, 1, '2026-12-13-MAD-BCN-train-0630')", (option,))
            db.execute("INSERT INTO journey_legs VALUES ('first', ?, 2, ?)", (option, onward))
        rows = db.execute("""
            SELECT run_id, count(*), sum(used_in_feasible), sum(used_in_ranked)
            FROM search_service_usage GROUP BY run_id ORDER BY run_id
        """).fetchall()
        self.assertEqual(rows, [("first", 13, 3, 2), ("second", 9, 0, 0)])
        db.execute("UPDATE services SET fare_cents = 3500 WHERE connection_id = 'CIR-BCN' AND mode = 'train'")
        self.assertEqual(db.execute("""
            SELECT fare_cents, departure_hour FROM search_service_usage
            WHERE run_id = 'first' AND service_id = '2026-12-13-CIR-BCN-train-1400'
        """).fetchone(), (5500, "14"))
