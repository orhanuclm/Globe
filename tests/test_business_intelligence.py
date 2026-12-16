"""Verify the dashboard against a fresh local API and a private copy of the mock timetable."""

import json
import os
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from streamlit.testing.v1 import AppTest

from globe.database import connect
from globe.search_files import write_json
from tests.test_ranking_agent import LEGACY_WEIGHTS, choose_lowest
from tests.test_route_agent import EXAMPLE, PROMPT
from tests.test_timetable_api import LocalApiTest


class DashboardTest(LocalApiTest):
    def setUp(self):
        super().setUp()
        self.rank_model = self.enterContext(patch("globe.ranking_agent.post_json", side_effect=choose_lowest))
        self.enterContext(patch.dict(os.environ, GLOBE_API_PORT=str(self.port)))

    def search(self, **changes):
        run = self.runs / uuid4().hex
        run.mkdir(parents=True)
        write_json(run / "prompts_request.json", {"prompt": PROMPT, "answers": {}})
        write_json(run / "request.json", {**EXAMPLE, **changes, "run_id": run.name})
        self.request(f"/api/runs/{run.name}/search", {})
        return run

    def report(self, run, status=200):
        return self.request(f"/api/runs/{run.name}/results", status=status)

    def update_fare(self, service_id, data, status=200):
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=5)) as client:
            client.request("PATCH", f"/api/services/{service_id}/fare", json.dumps(data),
                           {"Content-Type": "application/json"})
            self.assertEqual(client.getresponse().status, status)

    def app(self):
        app = AppTest.from_file(str(Path(__file__).parents[1] / "streamlit_app.py"), default_timeout=20).run()
        self.assertEqual([t.label for t in app.tabs], ["Trip planner", "Business Intelligence"])
        app.session_state["view"] = "Business Intelligence"
        app.run()
        self.assertFalse(app.exception or app.error)
        return app

    def markup(self, app):
        self.assertFalse(app.exception or app.error)
        return "".join(element.value for element in app.get("html"))

    def test_latest_skips_unfinished_and_failed_searches_but_keeps_zero(self):
        self.assertIsNone(self.request("/api/runs/latest")["run_id"])
        self.assertIn("Plan a trip", self.app().info[0].value)
        self.request("/api/runs/unknown/results", status=404)
        self.search()
        run = self.search(time_constraints=[
            {"event": "departure", "relation": "at", "time": "12:00"}, *EXAMPLE["time_constraints"]
        ], restrictions={})
        with closing(connect(self.path)) as db, db:
            for status in ("failed", "running"):
                db.execute("INSERT INTO search_runs(run_id, travel_date, status, completed_at) VALUES(?,?,?,?)",
                           (status, "2026-12-13", status, "2100-01-01"))
        self.assertEqual(self.request("/api/runs/latest")["run_id"], run.name)
        self.request("/api/runs/failed/results", status=409)
        result = self.report(run)
        self.assertFalse(result["options"] or result["fare_distribution"] or result["comparison"])
        self.assertEqual(result["diagnostic_counts"]["time_mismatch"], 3)
        html = self.markup(self.app())
        self.assertIn("0 journeys found", html)
        self.assertIn("closest same-day", html)
        self.assertNotIn("0.0%", html)

    def test_unranked_then_ranked_search_does_not_double_count(self):
        run = self.search()
        report = self.report(run)
        self.assertEqual(report["journeys"], {"total": 3, "qualified": 2, "excluded": 1})
        self.assertEqual((report["candidate_route_count"], report["services_retrieved"]), (2, 9))
        self.assertEqual(report["diagnostic_counts"], {"insufficient_transfer": 5})
        self.assertEqual(report["by_mode"]["train"], {"qualified": 2, "excluded": 0})
        self.assertEqual(report["legs_by_mode"], {"train": 3, "bus": 1, "flight": 0, "ferry": 0})
        self.assertEqual(report["by_leg_count"], [
            {"legs": 1, "qualified": 1, "excluded": 1}, {"legs": 2, "qualified": 1, "excluded": 0}
        ])
        self.assertFalse(report["ranking_available"] or report["best_option_id"] or report["fare_distribution"])
        self.assertTrue(all(j["rank"] is None for j in report["options"]))
        app = self.app()
        self.assertIn("Unranked", self.markup(app))
        self.rank_model.assert_not_called()
        ranking = self.request(f"/api/runs/{run.name}/rank", {})
        saved = {p: p.read_bytes() for p in run.iterdir()}
        ranked = self.report(run)
        self.assertEqual(ranked["journeys"], report["journeys"])
        self.assertEqual([j["rank"] for j in ranked["options"]], [1, 2, None])
        self.assertEqual(ranked["best_option_id"], ranking["best_option_id"])
        self.assertEqual([b["lower_cents"] for b in ranked["fare_distribution"]], [4000, 5000])
        self.assertEqual([(p["via"], p["total_cents"], p["duration_minutes"]) for p in ranked["comparison"]],
                         [([], 5500, 180), (["Madrid"], 4000, 240)])
        app.button(key="refresh-results").click().run()
        self.assertIn("Recommended · Via Madrid", self.markup(app))
        self.assertEqual({p: p.read_bytes() for p in run.iterdir()}, saved)
        self.rank_model.assert_called_once()

    def test_exclusion_counts_multiple_reasons_but_only_one_journey(self):
        run = self.search(restrictions={"allowed_modes": ["train", "flight"], "excluded_modes": ["bus"],
                                        "required_modes": ["flight"], "via": ["Lyon"]})
        self.request(f"/api/runs/{run.name}/rank", {})
        report = self.report(run)
        self.assertEqual(report["journeys"], {"total": 3, "qualified": 0, "excluded": 3})
        self.assertEqual(report["rejection_counts"],
                         {"allowed_modes": 1, "excluded_modes": 1, "required_modes": 3, "via": 3})
        self.assertFalse(report["comparison"] or report["best_option_id"] or report["fare_distribution"])
        self.assertTrue(all(j["rank"] is None and j["rejection_reasons"] for j in report["options"]))
        app = self.app()
        self.assertIn("3 (100.0%)", self.markup(app))
        self.assertEqual(len(app.dataframe[0].value), 3)
        self.rank_model.assert_not_called()

    def test_all_legs_and_every_rank_including_long_mixed_lists(self):
        run = self.search(destination={"city": "Brussels"}, time_constraints=[], restrictions={},
                          preferences=["shortest_duration"])
        self.request(f"/api/runs/{run.name}/rank", {})
        report = self.report(run)
        self.assertEqual(report["journeys"]["total"], 15)
        self.assertEqual(report["legs_by_mode"], {"train": 24, "bus": 6, "flight": 15, "ferry": 0})
        self.assertEqual(report["by_mode"]["train"]["qualified"], 15)
        self.assertEqual(report["by_leg_count"][-1], {"legs": 3, "qualified": 15, "excluded": 0})
        self.assertEqual(sum(b["count"] for b in report["fare_distribution"]), 15)
        app = self.app()
        html = self.markup(app)
        self.assertIn("Share of all 45 legs", html)
        self.assertIn("conic-gradient", html)
        self.assertIn("Price versus duration", html)
        self.assertIn("Lowest qualifying fare · €133.00", html)
        self.assertEqual(len(app.dataframe[0].value), 15)

    def test_saved_winner_can_differ_from_rank_one(self):
        run = self.search(restrictions={})
        with patch("globe.ranking_agent.load_weights", return_value=LEGACY_WEIGHTS):
            ranking = self.request(f"/api/runs/{run.name}/rank", {})
        report = self.report(run)
        self.assertEqual(report["best_option_id"], ranking["ranked_journeys"][1]["option_id"])
        self.assertEqual(list(self.app().dataframe[0].value["Status"]), ["Qualified", "Recommended", "Qualified"])

    def test_read_only_dashboard_refreshes_after_api_fare_change(self):
        run = self.search()
        self.request(f"/api/runs/{run.name}/rank", {})
        old = self.report(run)
        app = self.app()
        self.assertNotIn("Change a mock fare and repeat the trip", [e.label for e in app.expander])
        self.assertFalse(app.number_input)
        self.assertEqual([button.label for button in app.button], ["Refresh"])
        self.assertIn("€15.00 less · 1 h longer", self.markup(app))
        direct = next(j for j in old["options"] if j["qualified"] and len(j["legs"]) == 1)
        self.update_fare(direct["legs"][0]["service_id"], {"fare_cents": 3500, "previous_cents": 5500})
        repeat = self.request(f"/api/runs/{run.name}/repeat", {})
        new_run = self.runs / repeat["run_id"]
        self.request(f"/api/runs/{new_run.name}/rank", {})
        app.button(key="refresh-results").click().run()
        html = self.markup(app)
        self.assertEqual(self.request("/api/runs/latest")["run_id"], new_run.name)
        self.assertNotEqual(run, new_run)
        self.assertEqual({p.name for p in run.iterdir()}, {p.name for p in new_run.iterdir()})
        self.assertEqual(self.report(run), old)
        new = self.report(new_run)
        self.assertEqual(old["journeys"], new["journeys"])
        self.assertEqual({o["option_id"] for o in old["options"]}, {o["option_id"] for o in new["options"]})
        self.assertEqual(new["best_option_id"], old["comparison"][0]["option_id"])
        self.assertIn("Recommended · Direct", html)
        self.assertIn("€35.00 · 3 h", html)
        self.assertIn("€30 – &lt;€40", html)
        self.assertEqual(list(app.dataframe[0].value["Fare"]), [35, 40, 30])
        self.assertEqual(app.session_state["history"], [])

    def test_conflicting_files_do_not_publish_invented_counts(self):
        run = self.search()
        self.request(f"/api/runs/{run.name}/rank", {})
        for name, field in [("matching_routes", "qualifying_journeys"), ("routes_list", "ranked_journeys")]:
            path = run / f"{name}.json"
            original = path.read_bytes()
            data = json.loads(original)
            data[field].append(data[field][0])
            write_json(path, data)
            self.report(run, status=409)
            path.write_bytes(original)
        path = run / "request.json"
        write_json(path, {**json.loads(path.read_bytes()), "preferences": []})
        self.report(run, status=409)

    def test_fare_update_rejects_invalid_and_stale_edits(self):
        run = self.search()
        service = self.report(run)["options"][0]["legs"][0]["service_id"]
        for name, data, status in [(service, {"fare_cents": -1}, 422), (service, {"fare_cents": 10.1}, 422),
                                   ("unknown", {"fare_cents": 10}, 404),
                                   (service, {"fare_cents": 3500, "previous_cents": 99}, 409)]:
            self.update_fare(name, data, status=status)
        self.assertEqual(self.report(self.search())["comparison"][0]["total_cents"], 5500)
