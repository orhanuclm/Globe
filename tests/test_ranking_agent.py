"""Reproduce the nine weight examples and verify the saved ranking through FastAPI."""

import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from fractions import Fraction
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from globe.database import connect
from globe.greeting import GreetingResult, Intent
from globe.ollama import OllamaError
from globe.ranking_agent import Matches, Weights, _choose_best, priority_order, rank_routes
from globe.route_agent import TripRequest
from globe.search_files import write_json
from tests.test_prompt_agent import decision, writer_reply
from tests.test_request_agent import model_reply
from tests.test_route_agent import EXAMPLE
from tests.test_timetable_api import LocalApiTest


LEGACY_WEIGHTS = Weights(first=4.5, second=2.1, third=1.3, euros_per_point=2, minutes_per_point=10,
                         transfer_growth=0.1)


def answer(refs, winner):
    return {"message": {"content": json.dumps({"ordered_option_ids": refs, "best_option_id": winner})}}


def choose_lowest(endpoint, payload):
    data = json.loads(payload["messages"][-1]["content"])
    return answer(data["ordered_option_ids"], min(data["scores"], key=lambda row: row["points"])["id"])


class ScoringTest(unittest.TestCase):
    def setUp(self):
        # Pin the examples so editing the user's TOML later won't change the expected math.
        self.weights = Weights(**LEGACY_WEIGHTS.model_dump(exclude_none=True), fare_first_minutes_per_point=18.75)
        self.enterContext(patch("globe.ranking_agent.load_weights", return_value=self.weights))
        self.model = self.enterContext(patch("globe.ranking_agent.post_json", side_effect=choose_lowest))

    def rank(self, preferences, rows):
        trip = TripRequest(**{**EXAMPLE, "run_id": "example", "preferences": preferences})
        matches = Matches(
            run_id=trip.run_id, currency="EUR", diagnostics=[], message="", rejected_journeys=[],
            qualifying_journeys=[
                {"option_id": chr(65 + i), "route_id": "shared", "duration_minutes": minutes,
                 "total_cents": round(euros * 100), "legs": [{}] * (changes + 1)}
                for i, (euros, minutes, changes) in enumerate(rows)
            ],
        )
        return rank_routes(trip, matches)

    def test_selected_weights_on_all_nine_examples(self):
        examples = [
            ("fewest_transfers", [(40, 180, 0), (40, 160, 1), (40, 150, 2)], [68.3, 68.6, 71], "A", "ABC"),
            ("fewest_transfers", [(40, 180, 0), (34, 180, 1), (29, 180, 2)], [68.3, 68.9, 70.15], "A", "ABC"),
            ("fewest_transfers", [(40, 200, 2), (40, 183, 3), (40, 166, 4)], [81.5, 82.88, 84.71], "A", "ABC"),
            ("lowest_fare", [(40, 180, 5), (41, 180, 3), (43, 180, 0)], [118.74, 117.74, 118.21], "B", "ABC"),
            ("lowest_fare", [(40, 180, 1), (43, 180, 0)], [112.76, 118.21], "A", "AB"),
            ("lowest_fare", [(40, 240, 1), (48, 180, 0), (55, 175, 0)], [119.48, 129.46, 144.65], "A", "ABC"),
            ("shortest_duration", [(40, 180, 4), (40, 185, 2), (40, 199, 1)], [118.13, 115.55, 119.75], "B", "ABC"),
            ("shortest_duration", [(40, 180, 5), (43, 179, 3)], [120.86, 117.11], "B", "BA"),
            ("shortest_duration", [(49, 150, 0), (40, 165, 0)], [101.45, 102.35], "A", "AB"),
        ]
        for preference, rows, scores, winner, order in examples:
            with self.subTest(rows=rows):
                result = self.rank([preference], rows)
                journeys = result["ranked_journeys"]
                self.assertEqual([j["score"] for j in sorted(journeys, key=lambda j: j["option_id"])], scores)
                self.assertEqual("".join(j["option_id"] for j in journeys), order)
                self.assertEqual(result["best_option_id"], winner)
                self.assertEqual([j["rank"] for j in journeys], list(range(1, len(rows) + 1)))

    def test_priority_ties_and_stable_order(self):
        self.assertEqual(priority_order([]), ["shortest_duration", "fewest_transfers", "lowest_fare"])
        self.assertEqual(priority_order(["lowest_fare", "fewest_transfers", "lowest_fare"]),
                         ["lowest_fare", "fewest_transfers", "shortest_duration"])
        rows = [(33, 180, 1), (40, 180, 0), (40, 180, 0)]
        for preferences, expected in [([], "BCA"), (["shortest_duration", "lowest_fare"], "ABC")]:
            result = self.rank(preferences, rows)
            self.assertEqual("".join(j["option_id"] for j in result["ranked_journeys"]), expected)
        # 225 minutes saved at 0.112 points each exactly offsets €11.20 more at 2.25 points per euro.
        result = self.rank(["lowest_fare"], [(40, 330, 0), (51.20, 105, 0)])
        self.assertEqual(result["ranked_journeys"][0]["score"], result["ranked_journeys"][1]["score"])
        self.assertEqual(result["best_option_id"], "A")

    def test_only_fare_first_changes_the_time_cost(self):
        journey = {"total_cents": 3000, "duration_minutes": 450, "legs": [{}]}
        for preferences in ([], ["shortest_duration", "lowest_fare"], ["fewest_transfers", "lowest_fare"]):
            order = priority_order(preferences)
            self.assertEqual(self.weights.score(journey, order), LEGACY_WEIGHTS.score(journey, order))
        order = priority_order(["lowest_fare", "fewest_transfers"])
        self.assertEqual(self.weights.score(journey, order), Fraction("100.8"))
        # A three-minute increase can still tip this close comparison toward the train.
        self.assertEqual(self.rank(["lowest_fare"], [(30, 453, 0), (40, 240, 1)])["best_option_id"], "B")

    def test_two_option_trade_off_and_no_cap(self):
        result = self.rank(["lowest_fare"], [(40, 180, 5), (43, 180, 0)])
        self.assertEqual(result["best_option_id"], "B")
        self.assertEqual(result["recommendation"]["difference"],
                         {"total_cents": 300, "duration_minutes": 0, "transfer_count": -5})
        result = self.rank(["fewest_transfers"], [(40, 180, 0), (40, 120, 2)])
        self.assertEqual(result["best_option_id"], "B")
        self.assertEqual(self.rank([], [(40, 180, 7)])["best_option_id"], "A")

    def test_large_search_checks_every_group_and_preserves_tie_breaks(self):
        scores = [Fraction(100 - i) for i in range(90)]
        scores[85] = scores[51] = Fraction(1, 3)
        self.assertEqual(_choose_best(scores), 51)
        calls = [json.loads(c.args[1]["messages"][1]["content"]) for c in self.model.call_args_list]
        self.assertEqual([len(c["scores"]) for c in calls], [9] * 10 + [9, 1, 2])
        self.assertEqual([row["points"] for c in calls[:10] for row in c["scores"]], list(map(float, scores)))


class RankingApiTest(LocalApiTest):
    def setUp(self):
        super().setUp()
        self.model = self.enterContext(patch("globe.ranking_agent.post_json", side_effect=choose_lowest))

    def search(self, **overrides):
        run = self.runs / uuid4().hex
        run.mkdir(parents=True)
        write_json(run / "request.json", {**EXAMPLE, **overrides, "run_id": run.name})
        self.request(f"/api/runs/{run.name}/search", {})
        return run

    def rank(self, run, status=200):
        return self.request(f"/api/runs/{run.name}/rank", {}, status=status)

    def ranks(self, run):
        with closing(connect(self.path)) as db:
            return dict(db.execute("SELECT option_id, rank FROM journey_results WHERE run_id=?", (run.name,)))

    def test_cheapest_bus_narrowly_wins_and_old_run_keeps_the_train(self):
        old_run = self.search(restrictions={}, time_constraints=[])
        with patch("globe.ranking_agent.load_weights", return_value=LEGACY_WEIGHTS):
            old = self.rank(old_run)
        self.assertNotIn("fare_first_minutes_per_point", old["weights"])
        self.assertEqual(old["best_option_id"], old["ranked_journeys"][3]["option_id"])
        run = self.search(restrictions={}, time_constraints=[])
        result = self.rank(run)
        journeys = result["ranked_journeys"]
        self.assertEqual(len(journeys), 9)
        self.assertEqual([j["option_id"] for j in journeys], [j["option_id"] for j in old["ranked_journeys"]])
        bus, via = journeys[0], journeys[3]
        self.assertEqual((bus["total_cents"], bus["duration_minutes"], bus["transfer_count"]), (3000, 450, 0))
        self.assertEqual((via["total_cents"], via["duration_minutes"], via["transfer_count"]), (4000, 240, 1))
        self.assertEqual((bus["score"], via["score"]), (119.20, 119.48))
        self.assertEqual(result["best_option_id"], bus["option_id"])
        self.assertEqual(self.rank(old_run), old)
        self.assertEqual(self.rank(run), result)
        self.assertEqual(self.model.call_count, 2)

    def test_course_handoff_and_repriced_search(self):
        run = self.search()
        original = {p: p.read_bytes() for p in run.iterdir()}
        matches = json.loads(original[run / "matching_routes.json"])
        direct, via = matches["qualifying_journeys"]
        bus, = matches["rejected_journeys"]
        result = self.rank(run)
        self.assertEqual(result, json.loads((run / "routes_list.json").read_bytes()))
        self.assertEqual(result["best_option_id"], via["option_id"])
        self.assertEqual(self.ranks(run), {via["option_id"]: 1, direct["option_id"]: 2, bus["option_id"]: None})
        for ranked, journey in zip(result["ranked_journeys"], [via, direct], strict=True):
            self.assertEqual({key: ranked[key] for key in journey}, journey)
        self.assertNotIn(bus["option_id"], str(self.model.call_args))
        self.assertNotIn("rejected_journeys", str(self.model.call_args))
        self.assertEqual(self.rank(run), result)
        self.assertEqual(self.model.call_count, 1)
        with closing(connect(self.path)) as db, db:
            db.execute("UPDATE services SET fare_cents=3500 WHERE service_id=?", (direct["legs"][0]["service_id"],))
        after = self.rank(self.search())
        self.assertEqual(after["best_option_id"], direct["option_id"])
        self.assertEqual(after["ranked_journeys"][0]["total_cents"], 3500)
        self.assertEqual(self.rank(run), result)
        for path, data in original.items():
            self.assertEqual(path.read_bytes(), data)

    def test_no_matches_retains_all_reasons_and_skips_model(self):
        run = self.search(restrictions={"allowed_modes": ["flight"], "via": ["Lyon"]})
        matches = json.loads((run / "matching_routes.json").read_bytes())
        result = self.rank(run)
        self.assertEqual(result["ranked_journeys"], [])
        self.assertIsNone(result["best_option_id"])
        self.assertEqual(result["no_match"]["by_option_id"],
                         {j["option_id"]: j["rejection_reasons"] for j in matches["rejected_journeys"]})
        self.assertEqual(result["no_match"]["diagnostics"], matches["diagnostics"])
        self.assertEqual(set(self.ranks(run).values()), {None})
        self.model.assert_not_called()

    def test_invalid_decisions_do_not_publish_or_research(self):
        run = self.search()
        self.model.side_effect = [
            OllamaError("Offline"), {}, answer([1], 1), answer([1, 1], 1), answer([2, 1], 1),
            answer([1, 2], 2), answer([1, 3], 1), answer([1, 2], True), answer([1, 2], 1),
        ]
        for _ in range(8):
            self.rank(run, 503)
            self.assertFalse((run / "routes_list.json").exists())
            self.assertEqual(set(self.ranks(run).values()), {None})
        self.assertTrue(self.rank(run)["best_option_id"])

    def test_changed_files_and_edited_cache_are_rejected(self):
        run = self.search()
        path = run / "matching_routes.json"
        data = json.loads(path.read_bytes())
        write_json(path, {**data, "run_id": "other"})
        self.rank(run, 422)
        write_json(path, {**data, "qualifying_journeys": data["qualifying_journeys"] * 2})
        self.rank(run, 422)
        data["qualifying_journeys"][0]["total_cents"] += 1
        write_json(path, data)
        self.rank(run, 409)
        self.model.assert_not_called()
        run = self.search()
        result = self.rank(run)
        write_json(run / "routes_list.json", {**result, "best_option_id": "missing"})
        self.rank(run, 409)

    def test_no_trains_and_unchanged_request_required(self):
        run = self.search(restrictions={"excluded_modes": ["train"]})
        result = self.rank(run)
        bus, = result["ranked_journeys"]
        self.assertEqual([leg["mode"] for leg in bus["legs"]], ["bus"])
        self.assertEqual(bus["option_id"], result["best_option_id"])
        write_json(run / "request.json", {**EXAMPLE, "run_id": run.name})
        self.rank(run, 422)
        self.assertEqual(self.model.call_count, 1)

    def test_overlapping_calls_cannot_publish_two_rankings(self):
        started, finish = Event(), Event()

        def delayed_model(endpoint, payload):
            started.set()
            finish.wait(3)
            return choose_lowest(endpoint, payload)

        run = self.search()
        self.model.side_effect = delayed_model
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(self.rank, run)
            try:
                self.assertTrue(started.wait(2))
                self.rank(run, 409)
            finally:
                finish.set()
            self.assertEqual(first.result(), self.rank(run))
        self.model.assert_called_once()

    def test_write_failure_rolls_back_and_retry_uses_the_same_run(self):
        run = self.search()
        with patch("globe.search_api.write_json", side_effect=OSError("could not write")):
            self.rank(run, 500)
        self.assertEqual(set(self.ranks(run).values()), {None})
        result = self.rank(run)
        with closing(connect(self.path)) as db, db:
            db.execute("UPDATE journey_results SET rank=NULL WHERE run_id=?", (run.name,))
        self.assertEqual(self.rank(run), result)
        self.assertEqual(set(self.ranks(run).values()), {None, 1, 2})
        self.assertEqual(self.model.call_count, 2)

    def test_manual_weights_apply_to_new_runs_only(self):
        path = self.runs / "test-weights.toml"
        first = self.search()
        with patch("globe.ranking_agent.WEIGHTS_PATH", path):
            path.write_text("first=0", encoding="utf-8")
            self.rank(first, 422)
            self.model.assert_not_called()
            settings = ("first=4.5\nsecond=2.1\nthird=1.3\neuros_per_point=2\n"
                        "minutes_per_point=10\ntransfer_growth=0.1\n")
            path.write_text(settings, encoding="utf-8")
            before = self.rank(first)
            path.write_text(settings.replace("minutes_per_point=10", "minutes_per_point=2"), encoding="utf-8")
            after = self.rank(self.search())
            self.assertNotEqual(before["best_option_id"], after["best_option_id"])
            self.assertEqual([j["option_id"] for j in before["ranked_journeys"]],
                             [j["option_id"] for j in after["ranked_journeys"]])
            self.assertEqual(self.rank(first), before)

    def test_gui_retry_highlights_second_rank_once_and_preserves_alternatives(self):
        from streamlit.testing.v1 import AppTest

        message = "Cheapest route from Ciudad Real to Barcelona on 13 December 2026 arriving by 18:00."
        extraction = model_reply(
            travel_date=EXAMPLE["travel_date"],
            restrictions={"allowed_modes": [], "excluded_modes": [], "required_modes": [], "via": []},
        )
        self.model.side_effect = OllamaError("Model stopped")
        # Preserve coverage of a winner outside rank one with the original time weight.
        with (patch("globe.ranking_agent.load_weights", return_value=LEGACY_WEIGHTS),
              patch.dict(os.environ, GLOBE_API_PORT=str(self.port)),
              patch("globe.prompt_agent.classify_prompt", return_value=GreetingResult(
                  Intent.ROUTING_REQUEST, prompt_for_agent=message)),
              patch("globe.prompt_agent.post_json", return_value=decision()),
              patch("globe.prompt_answers.post_json", side_effect=writer_reply),
              patch("globe.request_agent.post_json", return_value=extraction)):
            app = AppTest.from_file(str(Path(__file__).parents[1] / "streamlit_app.py"), default_timeout=15).run()
            app.chat_input[0].set_value(message).run()
            self.assertFalse(app.exception)
            self.assertIn("Model stopped", app.warning[0].value)
            self.assertFalse(app.get("bidi_component"))
            run = app.session_state["history"][-1]["run_id"]
            self.model.side_effect = choose_lowest
            app.button(key=f"retry-{run}").click().run()
            self.assertFalse(app.exception or app.warning)
            result = app.session_state["history"][-1]["ranking"]
            self.assertEqual(result["run_id"], run)
            self.assertEqual(result["best_option_id"], result["ranked_journeys"][1]["option_id"])
            self.assertEqual([j["total_cents"] for j in result["ranked_journeys"]], [3000, 4000, 5500])
            animation, = app.get("bidi_component")
            scene = json.loads(animation.proto.json)
            self.assertEqual(scene["cities"], ["Ciudad Real", "Madrid", "Barcelona"])
            self.assertEqual(scene["modes"], ["train", "train"])
            self.assertEqual(set(scene["images"]), {"train", "cloud"})
            text = " ".join(line.value for line in app.get("html"))
            self.assertEqual(text.count("€40.00"), 1)
            self.assertLess(text.index("€40.00"), text.index("€30.00"))
            self.assertLess(text.index("€30.00"), text.index("€55.00"))
