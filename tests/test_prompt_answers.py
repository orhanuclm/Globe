"""Verify the Prompt Agent's replies using real saved rankings from a temporary timetable."""

import json
import os
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from globe.config import get_model
from globe.greeting import GreetingResult, Intent
from globe.ollama import OllamaError
from globe.prompt_agent import read_ranking
from globe.prompt_answers import write_reply
from globe.search_files import write_json
from tests.test_prompt_agent import decision, writer_reply
from tests.test_ranking_agent import LEGACY_WEIGHTS, choose_lowest
from tests.test_request_agent import model_reply
from tests.test_route_agent import EXAMPLE, PROMPT
from tests.test_timetable_api import LocalApiTest


class PromptAnswerTest(LocalApiTest):
    def setUp(self):
        super().setUp()
        self.run = self.runs / uuid4().hex
        self.run.mkdir(parents=True)
        self.path_to_ranking = self.run / "routes_list.json"
        self.base = f"/api/runs/{self.run.name}"
        self.writer = self.enterContext(patch("globe.prompt_answers.post_json", side_effect=writer_reply))

    def save_ranking(self, **changes):
        write_json(self.run / "request.json", {**EXAMPLE, **changes, "run_id": self.run.name})
        self.request(self.base + "/search", {})
        with patch("globe.ranking_agent.post_json", side_effect=choose_lowest):
            return self.request(self.base + "/rank", {})

    def test_answer_reads_saved_file_and_keeps_each_journey_once(self):
        self.request(self.base + "/answer", status=404)
        ranking = self.save_ranking()
        original = {p: p.read_bytes() for p in self.run.iterdir()}
        with patch("globe.ranking_agent.post_json") as model:
            answer = self.request(self.base + "/answer")
            model.assert_not_called()
        self.assertEqual(answer["run_id"], self.run.name)
        via, direct = ranking["ranked_journeys"]
        self.assertEqual(answer["best_route"], via)
        self.assertEqual(answer["alternatives"], [direct])
        self.assertIn("€15.00 less", answer["reply"])
        self.assertIn("option 1", answer["advice"])
        self.assertEqual(self.writer.call_args.args[1]["model"], get_model("prompt_agent"))
        self.assertIsNone(answer["suggestion"])
        self.assertEqual({p: p.read_bytes() for p in self.run.iterdir()}, original)
        write_json(self.path_to_ranking, {**ranking, "run_id": "wrong"})
        self.request(self.base + "/answer", status=422)
        self.path_to_ranking.write_text("{", encoding="utf-8")
        self.request(self.base + "/answer", status=422)

    def test_rejections_explain_which_requirements_the_traveler_could_change(self):
        self.save_ranking(restrictions={"allowed_modes": ["flight"], "via": ["Lyon"]})
        answer = self.request(self.base + "/answer")
        self.assertIsNone(answer["best_route"])
        self.assertEqual(answer["alternatives"], [])
        self.assertIn("flights", answer["reply"])
        self.assertIn("Lyon", answer["reply"])
        self.assertTrue(answer["reply"].endswith("?"))
        self.writer.assert_not_called()

    def test_different_time_is_never_promoted_to_a_match(self):
        ranking = self.save_ranking(time_constraints=[{"event": "arrival", "relation": "at", "time": "17:50"}])
        answer = self.request(self.base + "/answer")
        self.assertIsNone(answer["best_route"])
        self.assertEqual(answer["alternatives"], [])
        self.assertEqual(answer["suggestion"], ranking["no_match"]["suggestion"])
        self.assertIn("17:50", answer["reply"])
        self.assertIn("18:00", answer["reply"])
        self.assertTrue(answer["reply"].endswith("?"))
        self.writer.assert_not_called()

    def test_limit_applies_after_lifting_the_winner_and_keeps_all_saved_journeys(self):
        # Exercise removal from the middle of the list, as in a pre-adjustment run.
        with patch("globe.ranking_agent.load_weights", return_value=LEGACY_WEIGHTS):
            ranking = self.save_ranking(restrictions={})
        bus, best, direct = ranking["ranked_journeys"]
        more = [{**direct, "rank": i, "option_id": f"extra-{i}"} for i in range(4, 17)]
        ranking["ranked_journeys"].extend(more)
        write_json(self.path_to_ranking, ranking)
        answer = self.request(self.base + "/answer")
        self.assertEqual(answer["best_route"], best)
        self.assertEqual(answer["alternatives"], [bus, direct, *more[:8]])
        self.assertEqual(answer["total_alternatives"], 15)
        self.assertIn("3 hours 30 minutes quicker", answer["reply"])
        self.assertIn("€10.00 more", answer["reply"])
        self.assertIn("option 2", answer["advice"])
        self.assertEqual(json.loads(self.path_to_ranking.read_bytes()), ranking)

    def test_one_journey_has_no_comparison_or_alternative(self):
        ranking = self.save_ranking(restrictions={"allowed_modes": ["bus"]})
        answer = self.request(self.base + "/answer")
        self.assertEqual(answer["best_route"], ranking["ranked_journeys"][0])
        self.assertFalse(answer["alternatives"])
        self.assertIn("only journey", answer["reply"])
        self.assertIn("Ciudad Real Coach Station", answer["advice"])

    def test_unavailable_model_can_retry_the_same_file(self):
        self.save_ranking()
        original = self.path_to_ranking.read_bytes()
        self.writer.side_effect = OllamaError("Model stopped")
        self.assertIn("Model stopped", self.request(self.base + "/answer", status=503)["detail"])
        self.writer.side_effect = writer_reply
        self.assertTrue(self.request(self.base + "/answer")["advice"])
        self.assertEqual(self.path_to_ranking.read_bytes(), original)

    def test_unsupported_claims_retry_only_bad_field_then_omit_all_commentary(self):
        ranking = self.save_ranking()
        original = self.path_to_ranking.read_bytes()

        def incorrect(endpoint, payload):
            output = writer_reply(endpoint, payload)
            content = json.loads(output["message"]["content"])
            self.assertIn(before, content[field])
            content[field] = content[field].replace(before, after)
            return {"message": {"content": json.dumps(content)}}

        self.writer.side_effect = incorrect
        for field, before, after in (
            ("explanation", "€15.00", "€5.00"),
            ("explanation", "longer", "quicker"),
            ("advice", "option 1", "option 7"),
            ("advice", "For a quicker trip", "For guaranteed comfort"),
        ):
            with self.subTest(after=after):
                self.writer.reset_mock()
                answer = self.request(self.base + "/answer")
                self.assertEqual(self.writer.call_count, 2)
                self.assertEqual(self.writer.call_args.args[1]["format"]["required"], [field])
                self.assertIsNone(answer["reply"])
                self.assertIsNone(answer["advice"])
                self.assertEqual(answer["best_route"], ranking["ranked_journeys"][0])
                self.assertEqual(answer["alternatives"], ranking["ranked_journeys"][1:])
        self.assertEqual(self.path_to_ranking.read_bytes(), original)

    def test_malaga_retries_wrong_reason_and_keeps_good_explanation(self):
        # All displayed journeys change once. The writer previously inferred fewer changes from price.
        def route(cents, minutes):
            return {"total_cents": cents, "duration_minutes": minutes, "transfer_count": 1}

        best = route(3000, 542)
        others = [route(2200, 1589)] + [route(3100, 1109)] * 8 + [route(3700, 419)]
        valid = "Compared with option 1, this route is 17 hours 27 minutes quicker, yet it costs €8.00 more."
        invalid = "If you prefer fewer changes, option 1 has the lowest fare shown at €22.00."

        def writer(endpoint, payload):
            choices = payload["format"]["properties"]["advice"]["enum"]
            self.assertTrue(all("fewer changes" not in note for note in choices))
            self.assertTrue(any("option 10 takes just 6 hours 59 minutes" in note for note in choices))
            if self.writer.call_count == 1:
                result = {"explanation": valid, "advice": invalid}
            else:
                self.assertEqual(payload["format"]["required"], ["advice"])
                result = {"advice": next(note for note in choices if "option 10" not in note)}
            return {"message": {"content": json.dumps(result)}}

        self.writer.side_effect = writer
        reply, advice = write_reply(best, others)
        self.assertEqual(self.writer.call_count, 2)
        self.assertEqual(reply, valid)
        self.assertEqual(advice, "If price is your priority, option 1 has the lowest fare shown at €22.00.")

    def test_malformed_writer_output_and_failed_retry_return_ranking_only(self):
        self.save_ranking()
        self.writer.side_effect = [{"message": {"content": "bad JSON"}}, OllamaError("Retry timed out")]
        answer = self.request(self.base + "/answer")
        self.assertEqual(self.writer.call_count, 2)
        self.assertIsNone(answer["reply"])
        self.assertIsNone(answer["advice"])
        self.assertTrue(answer["best_route"])
        self.assertTrue(answer["alternatives"])

    def test_reads_only_the_requested_run_and_keeps_saved_order(self):
        ranking = self.save_ranking(restrictions={})
        original = self.path_to_ranking.read_bytes()
        self.assertEqual(read_ranking(self.path_to_ranking), ranking)
        self.assertEqual(self.path_to_ranking.read_bytes(), original)
        first, second, third = ranking["ranked_journeys"]
        for change in (
            {"run_id": "other"}, {"best_option_id": "missing"},
            {"ranked_journeys": [second, first, third]},
            {"ranked_journeys": [first, second, {**third, "option_id": first["option_id"]}]},
            {"ranked_journeys": [{**first, "rejection_reasons": [{}]}, second, third]},
            {"ranked_journeys": [{**first, "total_cents": 10}, second, third]},
            {"ranked_journeys": [{**first, "transfer_count": 1}, second, third]},
            {"ranked_journeys": [{**first, "duration_minutes": 10}, second, third]},
            {"ranked_journeys": [], "best_option_id": None},
        ):
            with self.subTest(fields=change.keys()):
                write_json(self.path_to_ranking, {**ranking, **change})
                with self.assertRaises(ValueError):
                    read_ranking(self.path_to_ranking)

    def test_rejected_commentary_shows_only_highlighted_winner_and_ordered_options(self):
        from streamlit.testing.v1 import AppTest

        with patch("globe.ranking_agent.load_weights", return_value=LEGACY_WEIGHTS):
            ranking = self.save_ranking(restrictions={})
        routes = json.loads((self.run / "matching_routes.json").read_bytes())
        self.writer.side_effect = None
        self.writer.return_value = {"message": {"content": "bad JSON"}}
        answer = self.request(self.base + "/answer")
        for outcome in (
            {"answer": answer},
            {"answer_error": "The local Prompt Agent returned an unverifiable route explanation."},
        ):
            with self.subTest(outcome=list(outcome)):
                app = AppTest.from_string(
                    "import streamlit as st\nfrom streamlit_app import show_turn\n"
                    "show_turn(st.session_state.turn, busy=False)"
                )
                app.session_state["turn"] = {
                    "role": "assistant", "run_id": self.run.name, "ranking": ranking, "routes": routes, **outcome,
                }
                app.run()
                self.assertFalse(app.exception or app.warning or app.error)
                self.assertNotIn("Retry answer", [button.label for button in app.button])
                html = "".join(el.value for el in app.get("html"))
                self.assertEqual(html.count('class="journey best-route"'), 1)
                self.assertEqual(html.count('class="option-number"'), 2)
                self.assertLess(html.index("€40.00"), html.index("€30.00"))
                self.assertLess(html.index("€30.00"), html.index("€55.00"))
                self.assertIn("Madrid Atocha", html)
                self.assertNotIn("<p>", html)
                self.assertNotIn("route-advice", html)
                self.assertNotIn(ranking["message"], html)

    def test_planner_keeps_the_ranking_while_retrying_only_the_writer(self):
        from streamlit.testing.v1 import AppTest

        self.writer.side_effect = OllamaError("Writer stopped")
        with (patch.dict(os.environ, GLOBE_API_PORT=str(self.port)),
              patch("globe.prompt_agent.classify_prompt", return_value=GreetingResult(
                  Intent.ROUTING_REQUEST, prompt_for_agent=PROMPT)),
              patch("globe.prompt_agent.post_json", return_value=decision()),
              patch("globe.request_agent.post_json", return_value=model_reply(travel_date=EXAMPLE["travel_date"])),
              patch("globe.ranking_agent.post_json", side_effect=choose_lowest) as rank):
            app = AppTest.from_file(str(Path(__file__).parents[1] / "streamlit_app.py"), default_timeout=15).run()
            app.chat_input[0].set_value(PROMPT).run()
            self.assertFalse(app.exception)
            self.assertIn("Writer stopped", app.warning[0].value)
            html = "".join(el.value for el in app.get("html"))
            self.assertIn('class="journey best-route"', html)
            self.assertIn('class="option-number"', html)
            self.assertNotIn('class="route-advice"', html)
            self.writer.side_effect = writer_reply
            run = app.session_state["history"][-1]["run_id"]
            app.button(key=f"answer-{run}").click().run()
            self.assertFalse(app.exception or app.warning)
            self.assertIn('class="route-advice"', "".join(el.value for el in app.get("html")))
            self.assertEqual(self.writer.call_count, 2)
            rank.assert_called_once()

    def test_overnight_details_and_escaped_stop_names(self):
        from streamlit_app import journey_html

        ranking = self.save_ranking(time_constraints=[], restrictions={"required_modes": ["bus", "train"]})
        journey, = ranking["ranked_journeys"]
        journey["legs"][0]["departure_stop"] = "<Test & station>"
        html = journey_html(journey, "Use <this> route.")
        for expected in ("&lt;Test &amp; station&gt;", "Use &lt;this&gt;", "13-12-2026", "14-12-2026",
                         "08:15", "Madrid Atocha", "Madrid Coach Station", "17 h 15 min to change"):
            self.assertIn(expected, html)
