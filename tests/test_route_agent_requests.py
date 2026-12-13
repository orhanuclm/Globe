"""Run 50 saved requests through Globe's local search API, without a model or a live database."""

import json
import shutil
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import ANY, patch

from globe.database import connect, create_database
from globe.timetable_api import TimetableAPI
from tests.test_timetable_api import LOOKUP, LocalApiTest, local_server


FIXTURES = Path(__file__).parent / "fixtures" / "route_agent"

# Each tuple identifies one expected journey by its dated services, in travel order.
BARCELONA = ["CIR-BCN", "CIR-MAD-BCN"]
BUS = ("2026-12-13-CIR-BCN-bus-1000",)
DIRECT = ("2026-12-13-CIR-BCN-train-1400",)
FEEDER = "2026-12-13-CIR-MAD-train-1400"
VIA = (FEEDER, "2026-12-13-MAD-BCN-train-1530")
NEXT_TRAINS = [(FEEDER, f"2026-12-14-MAD-BCN-train-{clock}") for clock in ("0630", "1030", "1510", "1530")]
NEXT_BUS = (FEEDER, "2026-12-14-MAD-BCN-bus-0815")
NEXT_FLIGHT = (FEEDER, "2026-12-14-MAD-BCN-flight-0900")
PARIS = (FEEDER, "2026-12-13-MAD-PAR-flight-1740")
AMSTERDAM = ["BCN-AMS", "BCN-LYS-PAR-BRU-AMS", "BCN-PAR-AMS"]
FOUR_LEGS = (
    "2026-12-15-BCN-LYS-train-0600", "2026-12-15-LYS-PAR-train-1320",
    "2026-12-15-PAR-BRU-train-1735", "2026-12-15-BRU-AMS-bus-2225",
)
THREE_LEGS = (
    "2026-12-15-CIR-MAD-train-1400", "2026-12-15-MAD-PAR-flight-1740", "2026-12-15-PAR-BRU-bus-2205",
)


def service_ids(journey):
    return tuple(leg["service_id"] for leg in journey["legs"])


class RouteRequestTest(LocalApiTest):
    @classmethod
    def setUpClass(cls):
        # Reuse the server, but never let a fare edit or a saved search leak into another test.
        root = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.path = root / "timetable.sqlite3"
        cls.runs = root / "runs"
        cls.winter = root / "winter.sqlite3"
        cls.spring = root / "spring.sqlite3"
        create_database(cls.winter, date(2026, 12, 13), days=3)
        create_database(cls.spring, date(2027, 3, 27), days=3)
        cls.port = cls.enterClassContext(local_server(cls.runs, cls.path))

    def setUp(self):
        self.run_id = self._testMethodName.removeprefix("test_")
        self.folder = self.runs / self.run_id
        self.folder.mkdir(parents=True)
        self.original = (FIXTURES / self.run_id / "request.json").read_bytes()
        (self.folder / "request.json").write_bytes(self.original)
        self.trip = json.loads(self.original)
        day = self.trip["travel_date"]
        self.day = datetime.strptime(day, "%Y-%m-%d" if day[4] == "-" else "%d-%m-%Y").date()
        shutil.copyfile(self.spring if self.day.month == 3 else self.winter, self.path)
        self.db = self.enterContext(closing(connect(self.path)))

    def read(self, filename):
        return json.loads((self.folder / filename).read_bytes())

    def search(self, paths=None, *, tomorrow=False, reason=None, status=200, invalid=False):
        """Observe the registered handlers during the HTTP search. Both still execute real SQL."""
        self.db.commit()
        selected = self.folder / "selected_routes.json"
        matched = self.folder / "matching_routes.json"
        real_lookup = TimetableAPI.timetable
        snapshots = []
        responses = []

        def observe_lookup(api, lookup):
            snapshots.append((self.read(selected.name), matched.exists()))
            table = real_lookup(api, lookup)
            responses.append(table.model_dump(mode="json"))
            return table

        with (patch.object(TimetableAPI, "routes", autospec=True, side_effect=TimetableAPI.routes) as routes,
              patch.object(TimetableAPI, "timetable", autospec=True, side_effect=observe_lookup) as timetable):
            result = self.request(f"/api/runs/{self.run_id}/search", {}, status=status)

        self.assertEqual((self.folder / "request.json").read_bytes(), self.original)
        self.assertFalse((self.folder / "routes_list.json").exists())
        self.assertEqual(matched.exists(), status == 200)
        self.assertEqual(selected.exists(), paths is not None)
        if status == 200:
            self.assertEqual(self.read(matched.name), result)
        records = self.db.execute("SELECT run_id, travel_date, status FROM search_runs").fetchall()
        state = "complete" if status == 200 else "failed"
        self.assertEqual(records, [] if invalid else [(self.run_id, self.day.isoformat(), state)])

        origin = self.trip["origin"]["city"].strip()
        destination = self.trip["destination"]["city"].strip()
        if invalid:
            routes.assert_not_called()
        else:
            routes.assert_called_once_with(ANY, origin, destination, self.day)
        start = self.day.strftime("%d-%m-%Y")
        end_day = self.day + timedelta(days=int(tomorrow))
        end = end_day.strftime("%d-%m-%Y")
        if paths is not None:
            preview = self.routes(origin, destination, start)
            saved = {"run_id": self.run_id, **preview}
            self.assertEqual(self.read(selected.name), saved)
            self.assertEqual((saved["date"], saved["reason"]), (start, reason))
            self.assertEqual([r["route_id"] for r in saved["routes"]], paths)
            self.check_paths(saved)

        if paths:
            timetable.assert_called_once()
            self.assertEqual(snapshots, [(saved, False)])
            query = {"connection_ids": saved["connection_ids"], "start_date": start, "end_date": end}
            lookup = timetable.call_args.args[1]
            self.assertEqual(lookup.model_dump(mode="json"), {"run_id": self.run_id, **query})
            preview = self.request(LOOKUP, query)
            self.assertEqual(responses, [{**preview, "run_id": self.run_id}])
            self.check_services(query, end_day, preview["services"])
        else:
            timetable.assert_not_called()
            self.services = {}

        retrieved = self.db.execute("SELECT service_id, fare_cents FROM search_services").fetchall()
        self.assertCountEqual(retrieved, [(key, s["fare_cents"]) for key, s in self.services.items()])
        if status == 200:
            self.assertEqual((result["run_id"], result["candidate_route_count"]), (self.run_id, len(paths)))
            self.assertEqual((result["start_date"], result["end_date"]), (start, end))
            self.assertEqual((result["services_retrieved"], result["currency"]), (len(self.services), "EUR"))
        else:
            self.assertEqual(self.db.execute("SELECT count(*) FROM journey_results").fetchone()[0], 0)
        return result

    def check_paths(self, saved):
        """Check city order and local departure counts independently of the routes endpoint."""
        self.aliases = dict(self.db.execute("SELECT alias, name FROM city_aliases JOIN cities USING (city_id)"))
        for key in ("origin", "destination"):
            alias = " ".join(self.trip[key]["city"].split()).casefold()
            self.assertEqual(saved[key], self.aliases[alias])
        names = dict(self.db.execute("SELECT city_id, name FROM cities"))
        counts = dict(self.db.execute("""
            SELECT connection_id, count(*) FROM services
            WHERE substr(departure_local, 1, 10) = ? GROUP BY connection_id
        """, (self.day.isoformat(),)))
        connections = []
        self.path_ids = {}
        for route in saved["routes"]:
            cities = route["route_id"].split("-")
            self.assertEqual((saved["origin"], saved["destination"]), (names[cities[0]], names[cities[-1]]))
            legs = []
            for position, (a, b) in enumerate(pairwise(cities), 1):
                link = f"{a}-{b}"
                connections.append(link)
                legs.append({"position": position, "connection_id": link, "origin": names[a],
                             "destination": names[b], "departures_on_date": counts.get(link, 0)})
            self.assertEqual(route["legs"], legs)
            self.path_ids[tuple(leg["connection_id"] for leg in legs)] = route["route_id"]
        self.assertEqual(saved["connection_ids"], list(dict.fromkeys(connections)))

    def check_services(self, query, end_day, services):
        """Check all retrieved services against SQLite, including unused departures."""
        rows = self.db.execute("""
            SELECT s.*, a.name AS departure_stop, b.name AS arrival_stop,
                   x.name AS origin, y.name AS destination
            FROM services s JOIN stops a ON a.stop_id = s.departure_stop_id
            JOIN stops b ON b.stop_id = s.arrival_stop_id
            JOIN cities x ON x.city_id = a.city_id JOIN cities y ON y.city_id = b.city_id
            WHERE substr(departure_local, 1, 10) BETWEEN ? AND ?
        """, (self.day.isoformat(), end_day.isoformat()))
        fields = [col[0] for col in rows.description]
        self.services = {}
        for row in rows:
            leg = dict(zip(fields, row))
            if leg["connection_id"] in query["connection_ids"]:
                for key in ("departure_utc", "arrival_utc"):
                    leg[key] = leg[key].replace("+00:00", "Z")
                self.services[leg["service_id"]] = leg
        self.assertCountEqual([s["service_id"] for s in services], self.services.keys())
        for service in services:
            leg = self.services[service["service_id"]]
            extra = {"departure_stop", "arrival_stop", "origin", "destination"}
            self.assertEqual(service, {key: value for key, value in leg.items() if key not in extra})

    def check_journey(self, journey, rules=()):
        legs = [self.services[key] for key in service_ids(journey)]
        self.assertEqual(journey["legs"], legs)
        connections = tuple(leg["connection_id"] for leg in legs)
        self.assertEqual(journey["route_id"], self.path_ids[connections])
        self.assertEqual(journey["total_cents"], sum(leg["fare_cents"] for leg in legs))
        duration = datetime.fromisoformat(legs[-1]["arrival_utc"]) - datetime.fromisoformat(legs[0]["departure_utc"])
        self.assertEqual(journey["duration_minutes"], duration.total_seconds() / 60)
        self.assertTrue(journey["option_id"])
        self.assertNotIn("rank", journey)
        if not rules:
            self.assertNotIn("rejection_reasons", journey)
            return
        expected = []
        for rule in rules:
            required = self.trip["restrictions"][rule]
            if rule == "via":
                required = [self.aliases[name.casefold()] for name in required]
                actual = [leg["destination"] for leg in legs[:-1]]
            else:
                actual = [leg["mode"] for leg in legs]
            expected.append({"rule": rule, "required": required, "actual": actual})
        self.assertCountEqual(journey["rejection_reasons"], expected)

    def check(self, paths, qualifies=(), rejected=None, *, tomorrow=False, reason=None, suggestion=None, **counts):
        """The tests specify the complete sets of service sequences and failed rules by hand."""
        result = self.search(paths, tomorrow=tomorrow, reason=reason)
        rejected = rejected or {}
        good, bad = result["qualifying_journeys"], result["rejected_journeys"]
        self.assertCountEqual([service_ids(j) for j in good], qualifies)
        self.assertCountEqual([service_ids(j) for j in bad], rejected.keys())
        self.assertEqual(Counter(d["reason"] for d in result["diagnostics"]), counts)
        self.assertTrue(result["message"].strip())
        for journey in good + bad:
            self.check_journey(journey, rejected.get(service_ids(journey), ()))
        ids = [j["option_id"] for j in good + bad]
        self.assertEqual(len(ids), len(set(ids)))
        records = self.db.execute("""
            SELECT option_id, route_id, total_cents, duration_minutes, rank FROM journey_results
        """)
        self.assertCountEqual(records, [(j["option_id"], j["route_id"], j["total_cents"], j["duration_minutes"], None)
                                        for j in good + bad])
        reasons, = self.db.execute("SELECT rejection_reasons FROM search_runs").fetchone()
        self.assertEqual(json.loads(reasons), {
            "by_option_id": {j["option_id"]: j["rejection_reasons"] for j in bad},
            "diagnostics": result["diagnostics"],
        })
        if suggestion is None:
            self.assertIsNone(result["suggestion"])
        else:
            expected, minutes = suggestion
            alternative = result["suggestion"]
            journey = alternative["journey"]
            self.assertEqual(service_ids(journey), expected)
            self.assertNotIn(journey["option_id"], ids)
            self.check_journey(journey)
            clock = self.trip["time_constraints"][0]
            legs = journey["legs"]
            actual = legs[0]["departure_local"] if clock["event"] == "departure" else legs[-1]["arrival_local"]
            self.assertEqual(alternative, {
                **clock, "difference_minutes": minutes, "actual": actual, "journey": journey,
            })
            self.assertIn(actual[11:16], result["message"])
        return result

    def test_01_train_by_six(self):
        result = self.check(BARCELONA, [DIRECT, VIA], {BUS: ["allowed_modes"]}, insufficient_transfer=5)
        self.assertEqual(result["services_retrieved"], 9)
        self.assertEqual({service_ids(j): (j["total_cents"], j["duration_minutes"])
                          for j in result["qualifying_journeys"]}, {DIRECT: (5500, 180), VIA: (4000, 240)})
        self.assertIn({"reason": "insufficient_transfer", "route_id": "CIR-MAD-BCN",
                       "arrival_service_id": FEEDER, "onward_service_id": "2026-12-13-MAD-BCN-train-1510",
                       "available_minutes": 10, "minimum_minutes": 20}, result["diagnostics"])

    def test_02_fare_change_in_cents(self):
        before = self.check(BARCELONA, [DIRECT, VIA], {BUS: ["allowed_modes"]}, insufficient_transfer=5)
        with self.db:
            self.db.execute("UPDATE services SET fare_cents=3401 WHERE service_id=?", DIRECT)
        # A second search on the same database must see the new fare and preserve the option IDs.
        other = self.runs / "new_fare"
        other.mkdir()
        (other / "request.json").write_text(json.dumps({**self.trip, "run_id": other.name}), encoding="utf-8")
        after = self.request(f"/api/runs/{other.name}/search", {})
        self.assertEqual(json.loads((other / "matching_routes.json").read_bytes()), after)
        old = {service_ids(j): j["option_id"] for j in before["qualifying_journeys"]}
        self.assertEqual({service_ids(j): (j["option_id"], j["total_cents"]) for j in after["qualifying_journeys"]},
                         {DIRECT: (old[DIRECT], 3401), VIA: (old[VIA], 4000)})
        self.assertEqual(self.read("matching_routes.json"), before)

    def test_03_all_modes_next_day(self):
        self.check(BARCELONA, [BUS, DIRECT, VIA, *NEXT_TRAINS, NEXT_BUS, NEXT_FLIGHT],
                   tomorrow=True, insufficient_transfer=5)

    def test_04_last_day_legacy_date(self):
        via = ("2026-12-15-CIR-MAD-train-1400", "2026-12-15-MAD-BCN-train-1530")
        self.check(BARCELONA, [via], {("2026-12-15-CIR-BCN-train-1400",): ["via"],
                                     ("2026-12-15-CIR-BCN-bus-1000",): ["excluded_modes", "via"]},
                   insufficient_transfer=5)

    def test_05_reverse_direction(self):
        direct = ("2026-12-13-BCN-CIR-train-0620",)
        via = ("2026-12-13-BCN-MAD-train-0620", "2026-12-13-MAD-CIR-train-0915")
        self.check(["BCN-CIR", "BCN-MAD-CIR"], [direct, via], insufficient_transfer=15, time_mismatch=13)

    def test_06_spring_departure(self):
        self.check(BARCELONA, [("2027-03-27-CIR-BCN-train-1300",)], insufficient_transfer=5, time_mismatch=2)

    def test_07_depart_before(self):
        self.check(BARCELONA, [BUS], insufficient_transfer=5, time_mismatch=2)

    def test_08_depart_after_and_by(self):
        self.check(BARCELONA, [DIRECT, VIA], insufficient_transfer=5, time_mismatch=1)

    def test_09_inclusive_lower_bound(self):
        self.check(["MUC-VIE"], [("2026-12-13-MUC-VIE-train-0920",), ("2026-12-13-MUC-VIE-train-1320",)],
                   time_mismatch=3)

    def test_10_strict_arrival_window(self):
        self.check(BARCELONA, [BUS], insufficient_transfer=5, time_mismatch=2)

    def test_11_inclusive_arrival_window(self):
        self.check(BARCELONA, [BUS, VIA], insufficient_transfer=5, time_mismatch=1)

    def test_12_two_exact_clocks(self):
        result = self.check(BARCELONA, [VIA], insufficient_transfer=5, time_mismatch=2)
        self.assertIn({"reason": "time_mismatch", "service_ids": list(BUS), "conditions": [
            {"event": "departure", "relation": "at", "time": "14:00",
             "actual": "2026-12-13T10:00:00+01:00", "difference_minutes": -240},
            {"event": "arrival", "relation": "at", "time": "18:00",
             "actual": "2026-12-13T17:30:00+01:00", "difference_minutes": -30},
        ]}, result["diagnostics"])

    def test_13_equidistant_departures(self):
        self.check(BARCELONA, suggestion=(BUS, -120), insufficient_transfer=5, time_mismatch=3)

    def test_14_nearest_later_arrival(self):
        self.check(BARCELONA, suggestion=(VIA, 4), insufficient_transfer=5, time_mismatch=3)

    def test_15_nearer_bus_forbidden(self):
        self.check(BARCELONA, suggestion=(DIRECT, -29), insufficient_transfer=5, time_mismatch=3)

    def test_16_suggestion_requires_via(self):
        self.check(BARCELONA, rejected={BUS: ["allowed_modes", "via"]}, suggestion=(VIA, 240),
                   insufficient_transfer=5, time_mismatch=2)

    def test_17_no_two_clock_changes(self):
        self.check(BARCELONA, insufficient_transfer=5, time_mismatch=3)

    def test_18_deadline_blocks_suggestion(self):
        self.check(BARCELONA, insufficient_transfer=5, time_mismatch=3)

    def test_19_stop_and_city_normalization(self):
        self.check(BARCELONA, [DIRECT, VIA], insufficient_transfer=5, origin_stop=1)

    def test_20_wrong_origin_station(self):
        result = self.check(["CIR-MAD-PAR"], origin_stop=1)
        self.assertEqual(result["diagnostics"], [{"reason": "origin_stop", "service_id": FEEDER,
                                                  "required": "Ciudad Real Coach Station",
                                                  "actual": "Ciudad Real Central"}])

    def test_21_coach_destination_only(self):
        self.check(BARCELONA, [BUS], insufficient_transfer=5, destination_stop=2)

    def test_22_named_airports(self):
        self.check(["MAD-PRG"], [("2026-12-13-MAD-PRG-flight-1310",), ("2026-12-13-MAD-PRG-flight-1740",)],
                   time_mismatch=2)

    def test_23_rail_to_airport(self):
        self.check(["CIR-MAD-PAR"], [PARIS], insufficient_transfer=3)

    def test_24_both_modes_required(self):
        rejected = {key: ["required_modes"] for key in [DIRECT, VIA, *NEXT_TRAINS, NEXT_FLIGHT]}
        self.check(BARCELONA, [NEXT_BUS], rejected, tomorrow=True, insufficient_transfer=5, time_mismatch=1)

    def test_25_excluded_onward_flight(self):
        self.check(BARCELONA, rejected={NEXT_FLIGHT: ["excluded_modes"]}, tomorrow=True,
                   insufficient_transfer=5, destination_stop=8)

    def test_26_allowed_on_every_leg(self):
        self.check(["CIR-MAD-PAR"], rejected={PARIS: ["allowed_modes"]}, insufficient_transfer=3)

    def test_27_four_reasons_one_option(self):
        self.check(BARCELONA, rejected={
            BUS: ["allowed_modes", "excluded_modes", "required_modes", "via"],
            DIRECT: ["required_modes", "via"], VIA: ["required_modes", "via"],
        }, insufficient_transfer=5)

    def test_28_endpoint_is_not_via(self):
        self.check(["PRG-VIE"], rejected={("2026-12-13-PRG-VIE-train-0610",): ["via"]}, time_mismatch=4)

    def test_29_repeated_via(self):
        self.check(BARCELONA, rejected={BUS: ["via"], DIRECT: ["via"], VIA: ["via"]}, insufficient_transfer=5)

    def test_30_ordered_via_with_gap(self):
        self.check(AMSTERDAM, [FOUR_LEGS], insufficient_transfer=78, time_mismatch=10)

    def test_31_reversed_via(self):
        self.check(AMSTERDAM, rejected={FOUR_LEGS: ["via"]}, insufficient_transfer=78, time_mismatch=10)

    def test_32_three_modes_three_legs(self):
        self.check(["CIR-MAD-PAR-BRU"], [THREE_LEGS], insufficient_transfer=7)

    def test_33_missing_final_transfer_rule(self):
        self.db.execute("DELETE FROM transfers WHERE arrival_stop_id='PAR-flight' AND onward_stop_id='PAR-bus'")
        result = self.check(["CIR-MAD-PAR-BRU"], insufficient_transfer=7, missing_transfer_rule=1)
        self.assertIn({"reason": "missing_transfer_rule", "route_id": "CIR-MAD-PAR-BRU",
                       "arrival_service_id": THREE_LEGS[1], "onward_service_id": THREE_LEGS[2],
                       "available_minutes": 140, "minimum_minutes": None}, result["diagnostics"])

    def test_34_exact_station_minimum(self):
        self.db.execute("UPDATE transfers SET minimum_minutes=30 WHERE arrival_stop_id=onward_stop_id "
                        "AND arrival_stop_id='MAD-train'")
        self.check(BARCELONA, [VIA], {BUS: ["via"], DIRECT: ["via"]}, insufficient_transfer=5)

    def test_35_one_minute_short(self):
        self.db.execute("UPDATE transfers SET minimum_minutes=31 WHERE arrival_stop_id=onward_stop_id "
                        "AND arrival_stop_id='MAD-train'")
        self.check(BARCELONA, rejected={BUS: ["via"], DIRECT: ["via"]}, insufficient_transfer=6)

    def test_36_airport_change_boundary(self):
        # The train arrives at 15:00. Add otherwise identical flights 89 and 90 minutes later.
        for minute in (29, 30):
            self.db.execute("""
                INSERT INTO services VALUES (?, 'MAD-PAR', 'flight', 'MAD-flight', 'PAR-flight', ?, ?, ?, ?, 9000)
            """, (f"2026-12-13-MAD-PAR-flight-16{minute}", f"2026-12-13T15:{minute}:00+00:00",
                  f"2026-12-13T17:{minute + 5}:00+00:00", f"2026-12-13T16:{minute}:00+01:00",
                  f"2026-12-13T18:{minute + 5}:00+01:00"))
        result = self.check(["CIR-MAD-PAR"], [(FEEDER, "2026-12-13-MAD-PAR-flight-1630")],
                            insufficient_transfer=4, time_mismatch=1)
        self.assertIn({"reason": "insufficient_transfer", "route_id": "CIR-MAD-PAR",
                       "arrival_service_id": FEEDER, "onward_service_id": "2026-12-13-MAD-PAR-flight-1629",
                       "available_minutes": 89, "minimum_minutes": 90}, result["diagnostics"])

    def test_37_missing_onward_departures(self):
        self.db.execute("DELETE FROM services WHERE service_id LIKE '2026-12-13-MAD-VAL-%'")
        result = self.check(["CIR-MAD-VAL"], missing_services=1)
        self.assertEqual(result["diagnostics"], [{"reason": "missing_services", "connection_id": "MAD-VAL"}])

    def test_38_next_day_onward_only(self):
        self.db.execute("DELETE FROM services WHERE service_id LIKE '2026-12-13-MAD-VAL-%'")
        trains = [(FEEDER, f"2026-12-14-MAD-VAL-train-{clock}") for clock in ("0610", "0910", "1310", "1740")]
        self.check(["CIR-MAD-VAL"], trains, {(FEEDER, "2026-12-14-MAD-VAL-bus-2210"): ["excluded_modes"]},
                   tomorrow=True)

    def test_39_only_connecting_path_starts(self):
        self.db.execute("DELETE FROM services WHERE service_id LIKE '2026-12-13-CIR-BCN-%'")
        self.check(["CIR-MAD-BCN"], [VIA], insufficient_transfer=5)

    def test_40_no_departures_on_date(self):
        self.db.execute("DELETE FROM services WHERE service_id LIKE '2026-12-13-CIR-%'")
        self.check([], reason="no_departures", no_departures=1)

    def test_41_no_saved_path(self):
        self.check([], reason="no_pre_made_path", no_pre_made_path=1)

    def test_42_spring_clock_change_ferry(self):
        result = self.check(["BCN-PMI"], [("2027-03-27-BCN-PMI-ferry-2230",)], time_mismatch=1)
        ferry, = result["qualifying_journeys"]
        self.assertEqual(ferry["legs"][0]["arrival_local"], "2027-03-28T07:00:00+02:00")
        self.assertEqual(ferry["duration_minutes"], 450)

    def test_43_tomorrow_is_not_today(self):
        result = self.check(["BCN-PMI"], time_mismatch=2)
        self.assertIn({"reason": "time_mismatch", "service_ids": ["2026-12-13-BCN-PMI-ferry-2230"],
                       "conditions": [{"event": "arrival", "relation": "at", "time": "06:00",
                                       "actual": "2026-12-14T06:00:00+01:00", "difference_minutes": 1440}]},
                      result["diagnostics"])

    def test_44_overnight_misses_deadline(self):
        self.check(["PMI-VAL"], [("2026-12-13-PMI-VAL-ferry-0800",)], time_mismatch=1)

    def test_45_bus_connects_after_midnight(self):
        trains = [("2026-12-13-CIR-COR-bus-2215", f"2026-12-14-COR-SVQ-train-{clock}")
                  for clock in ("0605", "0905", "1305", "1735")]
        self.check(["CIR-COR-SVQ"], trains, tomorrow=True, origin_stop=4, destination_stop=1, insufficient_transfer=5)

    def test_46_unknown_intermediate_city(self):
        result = self.search(BARCELONA, status=404)
        self.assertIn("Atlantis", result["detail"])

    def test_47_aliases_for_same_city(self):
        self.assertIn("different cities", self.search(status=422)["detail"])

    def test_48_uncovered_date(self):
        self.assertIn("15-12-2026", self.search(status=422)["detail"])

    def test_49_unsupported_restriction(self):
        self.assertIn("restrictions.fare_limit", self.search(status=422, invalid=True)["detail"])

    def test_50_wrong_run_id(self):
        self.assertIn("folder", self.search(status=422, invalid=True)["detail"])
