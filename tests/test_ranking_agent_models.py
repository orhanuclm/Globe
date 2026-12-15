"""Exercise the configured local model on temporary copies of real search results."""

import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from globe.database import create_database
from globe.ranking_agent import Matches, rank_routes, read_inputs
from globe.route_agent import TripRequest, read_request, search
from globe.search_files import write_json
from globe.timetable_api import TimetableAPI
from tests.test_route_agent import EXAMPLE


class RankingModelTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.run = root / "example"
        self.run.mkdir()
        self.api = TimetableAPI(root / "test.sqlite3")
        create_database(self.api.database_path, date(2026, 12, 13), days=2)

    def check_model(self, **changes):
        path = self.run / "request.json"
        write_json(path, {**EXAMPLE, "run_id": self.run.name, **changes})
        search(read_request(path), self.run, self.api)
        trip, matches = read_inputs(self.run)
        self.assertGreater(len(matches.qualifying_journeys), 1)
        result = rank_routes(trip, matches)
        self.assertEqual(len(result["ranked_journeys"]), len(matches.qualifying_journeys))
        return result

    def test_cheapest_train(self):
        result = self.check_model()
        self.assertEqual(result["ranked_journeys"][0]["total_cents"], 4000)

    def test_many_options(self):
        self.check_model(restrictions={}, time_constraints=[], preferences=["lowest_fare", "shortest_duration"])

    def test_fewest_transfers(self):
        self.check_model(restrictions={}, time_constraints=[], preferences=["fewest_transfers"])

    def test_best_is_not_the_first_price(self):
        trip = TripRequest(run_id="example", **EXAMPLE)
        matches = Matches(
            run_id="example", currency="EUR", diagnostics=[], message="", rejected_journeys=[],
            qualifying_journeys=[
                {"option_id": name, "route_id": name, "total_cents": fare, "duration_minutes": 180,
                 "legs": [{}] * (changes + 1)}
                for name, fare, changes in [("A", 4000, 5), ("B", 4100, 3), ("C", 4300, 0)]
            ],
        )
        self.assertEqual(rank_routes(trip, matches)["best_option_id"], "B")
