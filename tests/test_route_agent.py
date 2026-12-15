"""Exercise the Route Agent through Globe's local FastAPI server and temporary SQLite."""

import json
import os
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from globe.database import connect
from globe.greeting import GreetingResult, Intent
from globe.route_agent import read_request
from globe.search_files import write_json
from tests.test_prompt_agent import writer_reply
from tests.test_request_agent import model_reply
from tests.test_timetable_api import DAY, LocalApiTest


PROMPT = "Find the cheapest train from Ciudad Real to Barcelona on 13 December 2026 arriving by 18:00."
DEADLINE = {"event": "arrival", "relation": "by", "time": "18:00"}
EXAMPLE = {
    "origin": {"city": "Ciudad Real"}, "destination": {"city": "Barcelona"},
    "travel_date": DAY, "time_constraints": [DEADLINE],
    "restrictions": {"allowed_modes": ["train"]}, "preferences": ["lowest_fare"],
}


class RouteAgentTest(LocalApiTest):
    def save(self, **changes):
        run_id = uuid4().hex
        folder = self.runs / run_id
        folder.mkdir(parents=True)
        write_json(folder / "request.json", {"run_id": run_id, **EXAMPLE, **changes})
        return run_id

    def search(self, run_id=None, *, status=200, **changes):
        run_id = run_id or self.save(**changes)
        return self.request(f"/api/runs/{run_id}/search", {}, status=status)

    def test_barcelona_handoff_and_dashboard_records(self):
        run_id = self.save()
        folder = self.runs / run_id
        original = (folder / "request.json").read_bytes()
        result = self.search(run_id)
        self.assertEqual(original, (folder / "request.json").read_bytes())
        paths = json.loads((folder / "selected_routes.json").read_text("utf-8"))
        self.assertEqual(paths["run_id"], run_id)
        self.assertEqual(paths["date"], "13-12-2026")
        self.assertEqual([r["route_id"] for r in paths["routes"]], ["CIR-BCN", "CIR-MAD-BCN"])
        self.assertEqual(json.loads((folder / "matching_routes.json").read_text("utf-8")), result)
        self.assertFalse((folder / "routes_list.json").exists())
        self.assertEqual(result["services_retrieved"], 9)
        self.assertEqual(result["start_date"], result["end_date"])
        direct, via = result["qualifying_journeys"]
        self.assertEqual((direct["total_cents"], direct["duration_minutes"]), (5500, 180))
        self.assertEqual((via["total_cents"], via["duration_minutes"]), (4000, 240))
        self.assertEqual(via["legs"][-1]["arrival_local"], DAY + "T18:00:00+01:00")
        self.assertEqual([s["fare_cents"] for s in via["legs"]], [1500, 2500])
        self.assertEqual(via["legs"][0]["arrival_stop"], "Madrid Atocha")
        missed = next(d for d in result["diagnostics"] if d.get("onward_service_id", "").endswith("1510"))
        self.assertEqual((missed["available_minutes"], missed["minimum_minutes"]), (10, 20))
        bus, = result["rejected_journeys"]
        self.assertEqual(bus["total_cents"], 3000)
        self.assertEqual(bus["rejection_reasons"], [
            {"rule": "allowed_modes", "required": ["train"], "actual": ["bus"]},
        ])
        self.assertIsNone(result["suggestion"])
        with closing(connect(self.path)) as db:
            status, count, reasons = db.execute(
                "SELECT status, candidate_route_count, rejection_reasons FROM search_runs"
            ).fetchone()
            self.assertEqual((status, count), ("complete", 2))
            self.assertEqual(json.loads(reasons)["by_option_id"], {bus["option_id"]: bus["rejection_reasons"]})
            self.assertEqual(db.execute("SELECT count(*), count(rank) FROM journey_results").fetchone(), (3, 0))
            self.assertEqual(db.execute("SELECT count(*) FROM journey_legs").fetchone(), (4,))
            self.assertEqual(db.execute(
                "SELECT count(*), sum(used_in_feasible), sum(used_in_ranked) FROM search_service_usage"
            ).fetchone(), (9, 4, 0))
        self.search(run_id, status=409)

    def test_stable_ids_and_fares_across_runs(self):
        before = self.search()
        with closing(connect(self.path)) as db, db:
            db.execute("UPDATE services SET fare_cents=3500 WHERE connection_id='CIR-BCN' AND mode='train'")
        after = self.search(preferences=["shortest_duration"])
        self.assertEqual([j["option_id"] for j in before["qualifying_journeys"]],
                         [j["option_id"] for j in after["qualifying_journeys"]])
        self.assertEqual(after["qualifying_journeys"][0]["total_cents"], 3500)
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute(
                "SELECT total_cents FROM journey_results WHERE run_id=? AND option_id=?",
                (before["run_id"], before["qualifying_journeys"][0]["option_id"])
            ).fetchone(), (5500,))

    def test_all_failed_rules_count_one_rejection_per_option(self):
        result = self.search(restrictions={"allowed_modes": ["flight"], "excluded_modes": ["bus"],
                                           "required_modes": ["train"], "via": ["Madrid"]})
        self.assertFalse(result["qualifying_journeys"])
        self.assertEqual(len(result["rejected_journeys"]), 3)
        bus = next(j for j in result["rejected_journeys"] if j["total_cents"] == 3000)
        self.assertEqual({r["rule"] for r in bus["rejection_reasons"]},
                         {"allowed_modes", "excluded_modes", "required_modes", "via"})
        self.assertIsNone(result["suggestion"])

    def test_exact_time_is_strict_and_closest_alternative_respects_all_other_rules(self):
        exact = {"event": "departure", "relation": "at", "time": "10:00"}
        # A bus runs at exactly 10:00. Only a train via Madrid is allowed.
        result = self.search(time_constraints=[exact, DEADLINE],
                             restrictions={"allowed_modes": ["train"], "via": ["Madrd"]})
        self.assertFalse(result["qualifying_journeys"])
        self.assertEqual(len(result["rejected_journeys"]), 1)
        suggestion = result["suggestion"]
        self.assertEqual(suggestion["difference_minutes"], 240)
        self.assertEqual(suggestion["journey"]["route_id"], "CIR-MAD-BCN")
        self.assertIn("14:00", result["message"])
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM journey_results").fetchone(), (1,))
        exact["time"] = "14:00"
        result = self.search(time_constraints=[exact, DEADLINE])
        self.assertEqual(len(result["qualifying_journeys"]), 2)
        self.assertIsNone(result["suggestion"])
        exact["time"] = "13:59"
        result = self.search(time_constraints=[exact, {**DEADLINE, "time": "16:59"}])
        self.assertIsNone(result["suggestion"])

    def test_nearest_arrival_on_either_side_and_no_next_day_substitution(self):
        for clock, minutes in [("17:05", -5), ("17:58", 2)]:
            result = self.search(time_constraints=[{**DEADLINE, "relation": "at", "time": clock}])
            self.assertEqual(result["suggestion"]["difference_minutes"], minutes)
            self.assertFalse(result["qualifying_journeys"])
        ferry = self.search(origin={"city": "Barcelona"}, destination={"city": "Palma"}, restrictions={},
                            time_constraints=[{"event": "departure", "relation": "after", "time": "20:00"},
                                              {**DEADLINE, "relation": "at", "time": "06:00"}])
        self.assertIsNone(ferry["suggestion"])
        self.assertFalse(ferry["qualifying_journeys"])

    def test_time_boundaries_and_named_stops(self):
        for relation, count in [("before", 0), ("by", 2), ("after", 0), ("at_or_after", 2)]:
            leave = {"event": "departure", "relation": relation, "time": "14:00"}
            result = self.search(time_constraints=[leave, DEADLINE],
                                 origin={"city": "Ciudad Real", "stop": "Ciudad Real Central"},
                                 destination={"city": "Barcelona", "stop": "barcelona sants"})
            self.assertEqual(len(result["qualifying_journeys"]), count)
            self.assertFalse(result["rejected_journeys"])
        result = self.search(time_constraints=[{**DEADLINE, "relation": "before"}])
        self.assertEqual(len(result["qualifying_journeys"]), 1)
        result = self.search(destination={"city": "Barcelona", "stop": "Barcelona Airport"})
        self.assertFalse(result["qualifying_journeys"])
        self.assertIn("destination_stop", [d["reason"] for d in result["diagnostics"]])

    def test_overnight_transfer_includes_distinct_stops_and_modes(self):
        result = self.search(time_constraints=[], restrictions={"required_modes": ["bus", "train"]})
        self.assertEqual(result["end_date"], "14-12-2026")
        mixed, = result["qualifying_journeys"]
        self.assertEqual([s["mode"] for s in mixed["legs"]], ["train", "bus"])
        self.assertTrue(mixed["legs"][1]["departure_local"].startswith("2026-12-14"))
        self.assertEqual(mixed["duration_minutes"], 25 * 60 + 35)
        last_day = self.search(time_constraints=[], travel_date="2026-12-14")
        self.assertEqual(last_day["end_date"], "14-12-2026")
        self.assertEqual(len(last_day["qualifying_journeys"]), 2)

    def test_transfer_minimum_at_boundary_and_missing_rule(self):
        with closing(connect(self.path)) as db, db:
            db.execute("UPDATE transfers SET minimum_minutes=30 WHERE arrival_stop_id='MAD-train'")
        self.assertEqual(len(self.search()["qualifying_journeys"]), 2)
        with closing(connect(self.path)) as db, db:
            db.execute("DELETE FROM transfers WHERE arrival_stop_id='MAD-train' AND onward_stop_id='MAD-train'")
        result = self.search()
        self.assertEqual(len(result["qualifying_journeys"]), 1)
        self.assertIn("missing_transfer_rule", [d["reason"] for d in result["diagnostics"]])

    def test_change_from_atocha_to_airport_needs_the_full_90_minutes(self):
        # Move the mock flight to 16:00, one hour after the train reaches Madrid.
        with closing(connect(self.path)) as db, db:
            db.execute("""
                UPDATE services SET departure_local=?, arrival_local=?, departure_utc=?, arrival_utc=?
                WHERE connection_id='MAD-BCN' AND mode='flight' AND departure_local LIKE ?
            """, (DAY + "T16:00:00+01:00", DAY + "T17:20:00+01:00",
                  DAY + "T15:00:00+00:00", DAY + "T16:20:00+00:00", DAY + "%"))
        result = self.search(restrictions={"required_modes": ["flight"]})
        self.assertFalse(result["qualifying_journeys"])
        change, = [d for d in result["diagnostics"] if "flight" in d.get("onward_service_id", "")]
        self.assertEqual((change["available_minutes"], change["minimum_minutes"]), (60, 90))

    def test_ordered_intermediate_cities_on_four_legs(self):
        trip = {"origin": {"city": "Barcelona"}, "destination": {"city": "Amsterdam"}, "time_constraints": []}
        right = self.search(**trip, restrictions={"via": ["Lyon", "Brussels"]})
        self.assertTrue(right["qualifying_journeys"])
        for journey in right["qualifying_journeys"]:
            self.assertEqual(len(journey["legs"]), 4)
        wrong = self.search(**trip, restrictions={"via": ["Brussels", "Lyon"]})
        self.assertFalse(wrong["qualifying_journeys"])
        self.assertTrue(wrong["rejected_journeys"])

    def test_no_candidates_skips_lookup_but_records_run(self):
        with patch("globe.timetable_api.TimetableAPI.timetable", side_effect=AssertionError):
            result = self.search(origin={"city": "Palma"}, destination={"city": "Vienna"})
            self.assertEqual(result["diagnostics"], [{"reason": "no_pre_made_path"}])
            with closing(connect(self.path)) as db, db:
                db.execute("DELETE FROM services WHERE connection_id LIKE 'CIR-%' AND departure_local LIKE ?",
                           (DAY + "%",))
            empty = self.search()
            self.assertEqual(empty["diagnostics"], [{"reason": "no_departures"}])
        for record in [result, empty]:
            self.assertFalse(record["qualifying_journeys"] or record["rejected_journeys"])
            folder = self.runs / record["run_id"]
            self.assertEqual(json.loads((folder / "selected_routes.json").read_text("utf-8"))["routes"], [])
            self.assertTrue((folder / "matching_routes.json").is_file())
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM search_runs WHERE status='complete'").fetchone(), (2,))
            self.assertEqual(db.execute("SELECT count(*) FROM search_services").fetchone(), (0,))

    def test_request_validation_and_api_errors(self):
        self.search("unknown-run", status=404)
        invalid = self.save(run_id="wrong")
        self.assertIn("folder", self.search(invalid, status=422)["detail"])
        self.search(restrictions={"fare_limit": 40}, status=422)
        self.search(time_constraints=[{**DEADLINE, "time": "29:00"}], status=422)
        self.search(travel_date="2026-12-15", status=422)
        self.search(origin={"city": "Atlantis"}, status=404)
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT status FROM search_runs").fetchall(), [("failed",), ("failed",)])
        self.path.unlink()
        with self.assertLogs("globe.timetable_api", level="ERROR"):
            self.search(status=503)
        self.assertFalse(self.path.exists())

    def test_every_saved_request_agent_fixture_is_accepted(self):
        fixtures = Path(__file__).parent / "fixtures" / "request_agent"
        for example in fixtures.glob("*/expected_request.json"):
            with self.subTest(example=example):
                folder = self.runs / example.parent.name
                folder.mkdir(parents=True)
                path = folder / "request.json"
                path.write_bytes(example.read_bytes())
                self.assertEqual(read_request(path).run_id, folder.name)

    def test_streamlit_and_terminal_share_the_same_routes_and_ranking(self):
        from streamlit.testing.v1 import AppTest

        reference = self.search()
        greeting = GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent=PROMPT)
        decision = {"message": {"content": json.dumps({
            "has_origin": True, "has_destination": True, "has_travel_date": True, "latest_answer_unusable": False,
        })}}
        with (patch.dict(os.environ, GLOBE_API_PORT=str(self.port)),
              patch("globe.prompt_agent.classify_prompt", return_value=greeting) as classify,
              patch("globe.prompt_agent.post_json", return_value=decision),
              patch("globe.prompt_answers.post_json", side_effect=writer_reply) as writer,
              patch("globe.request_agent.post_json", return_value=model_reply(travel_date=DAY)) as extract,
              patch("globe.ranking_agent.post_json", return_value={"message": {"content": json.dumps({
                  "ordered_option_ids": [1, 2], "best_option_id": 1,
              })}}) as rank):
            app = AppTest.from_file(str(Path(__file__).parents[1] / "streamlit_app.py"), default_timeout=15).run()
            app.chat_input[0].set_value(PROMPT).run()
            self.assertFalse(list(app.exception))
            self.assertFalse(list(app.error))
            shown = app.session_state["history"][-1]["routes"]
            self.assertEqual(shown["qualifying_journeys"], reference["qualifying_journeys"])
            self.assertEqual(shown["rejected_journeys"], reference["rejected_journeys"])
            ranking = app.session_state["history"][-1]["ranking"]
            self.assertEqual(ranking["best_option_id"], reference["qualifying_journeys"][1]["option_id"])
            self.assertEqual(ranking, self.request(f"/api/runs/{shown['run_id']}/rank", {}))
            self.assertEqual(rank.call_count, 1)
            displayed = " ".join(line.value for line in app.get("html"))
            self.assertLess(displayed.index('class="journey best-route"'), displayed.index('class="alternatives"'))
            self.assertLess(displayed.index('class="alternatives"'), displayed.index('class="route-advice"'))
            self.assertLess(displayed.index("€40.00"), displayed.index("€55.00"))
            self.assertEqual(displayed.count("€40.00"), 1)
            self.assertIn("€15.00 less", displayed)
            for value in ["€55.00", "€40.00", "Madrid Atocha", "13-12-2026", "15:30", "18:00", "30 min to change"]:
                self.assertIn(value, displayed)

            prompt = PROMPT.replace("by 18:00", "at 17:50")
            classify.return_value = GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent=prompt)
            extract.return_value = model_reply(
                travel_date=DAY, time_constraints=[{**DEADLINE, "relation": "at", "time": "17:50"}],
            )
            app.chat_input[0].set_value(prompt).run()
            self.assertFalse(list(app.exception))
            second = app.session_state["history"][-1]["routes"]
            self.assertFalse(second["qualifying_journeys"])
            self.assertEqual(second["suggestion"]["journey"]["route_id"], "CIR-MAD-BCN")
            self.assertTrue(any("closest same-day arrival is at 18:00" in el.value for el in app.get("html")))
            self.assertEqual(writer.call_count, 1)
            self.assertEqual(rank.call_count, 1)
