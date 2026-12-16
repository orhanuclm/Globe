"""Verify the saved handoff and retries without running Ollama."""

import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from globe.greeting import GreetingResult, Intent
from globe.ollama import OllamaError
from globe.prompt_agent import PromptAgent
from globe.request_agent import RequestError, create_request
from tests.test_prompt_agent import decision


PROMPT = "Find me the cheapest train to Barcelona tomorrow arriving by 18:00."
EXAMPLE = {
    "origin": {"city": "Ciudad Real"},
    "destination": {"city": "Barcelona"},
    "travel_date": "12-12-2026",
    "time_constraints": [{"event": "arrival", "relation": "by", "time": "18:00"}],
    "restrictions": {"allowed_modes": ["train"]},
    "preferences": ["lowest_fare"],
}


def model_reply(**overrides) -> dict:
    return {"message": {"content": json.dumps({
        **EXAMPLE,
        "origin": {**EXAMPLE["origin"], "stop": ""},
        "destination": {**EXAMPLE["destination"], "stop": ""},
        "travel_date": "+1", "date_source": "prompt",
        "restrictions": {**EXAMPLE["restrictions"], "excluded_modes": [], "required_modes": [], "via": []},
        "issues": [], **overrides,
    })}}


class RequestAgentTest(unittest.TestCase):
    def setUp(self) -> None:
        self.runs = Path(self.enterContext(TemporaryDirectory())) / "runs"
        self.prompt_path = self.runs / "example-run" / "prompts_request.json"
        self.prompt_path.parent.mkdir(parents=True)
        self.prompt_path.write_text(json.dumps({
            "prompt": PROMPT, "answers": {"origin": "Ciudad Real"},
        }), encoding="utf-8")
        self.ollama = self.enterContext(patch("globe.request_agent.post_json", return_value=model_reply()))

    def test_gui_may_departure_survives_reversed_model_date(self):
        fixture = Path(__file__).parent / "fixtures" / "request_agent" / "21_gui_may_departure"
        original = (fixture / "prompts_request.json").read_bytes()
        self.prompt_path.write_bytes(original)
        expected = json.loads((fixture / "expected_request.json").read_text(encoding="utf-8"))
        expected["run_id"] = self.prompt_path.parent.name
        # Replay the failing Ollama response, then simulate a model that swaps the numbers.
        for model_date in ("13-05", "05-13", "2027-03-05"):
            with self.subTest(model_date=model_date):
                self.ollama.return_value = model_reply(
                    travel_date=model_date, preferences=["shortest_duration"],
                    time_constraints=[{"event": "departure", "relation": "at", "time": "13:00"}],
                )
                path = create_request(self.prompt_path)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8")), expected)
                self.assertEqual(self.prompt_path.read_bytes(), original)

    def test_calendar_wording_overrides_plausible_but_wrong_dates(self):
        for wording, expected in (
            ("3 May", "03-05-2027"), ("May 3rd, 2027", "03-05-2027"),
            ("03-05-2027", "03-05-2027"), ("03/05/2027", "03-05-2027"),
            ("2027-05-03", "03-05-2027"), ("the first of May", "01-05-2027"),
            ("29 February", "29-02-2028"), ("13 December", "13-12-2026"),
        ):
            with self.subTest(wording=wording):
                self.prompt_path.write_text(json.dumps({
                    "prompt": f"Ciudad Real to Barcelona on {wording} at 13:00.", "answers": {},
                }), encoding="utf-8")
                self.ollama.return_value = model_reply(travel_date="05-03")
                path = create_request(self.prompt_path, reference_date=date(2026, 12, 13))
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["travel_date"], expected)

    @patch("globe.prompt_agent.post_json", return_value=decision())
    def test_invalid_or_multiple_dates_ask_for_one_date_and_keep_the_trip(self, clarify):
        for bad_date in ("31 February", "13 May or 14 May", "31-04-2027"):
            with self.subTest(bad_date=bad_date):
                agent = PromptAgent(self.runs, build_request=True)
                prompt = "Ciudad Real to Barcelona on " + bad_date
                first = agent.handle_result(GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent=prompt))
                self.assertIn("DD-MM-YYYY", first.reply)
                self.assertFalse(first.request_path.with_name("request.json").exists())
                last = agent.handle_result(GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent="13-05-2027"))
                self.assertEqual(first.run_id, last.run_id)
                saved = json.loads(last.request_path.read_text(encoding="utf-8"))
                self.assertEqual((saved["prompt"], saved["answers"]), (prompt, {"travel_date": "13-05-2027"}))
                result = json.loads(last.structured_request_path.read_text(encoding="utf-8"))
                self.assertEqual(result["travel_date"], "13-05-2027")

    @patch("globe.prompt_agent.post_json", side_effect=[decision("travel_date"), decision()])
    def test_next_week_asks_for_a_specific_day_before_extraction(self, clarify):
        agent = PromptAgent(self.runs, build_request=True)

        def traveler(message):
            return agent.handle_result(GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent=message))

        prompt = "cheapest way to go to malaga from ciudad real"
        first = traveler(prompt)
        self.assertIn("What date", first.reply)
        week = traveler("next week")
        self.assertEqual(week.run_id, first.run_id)
        self.assertIn("Which day next week", week.reply)
        self.assertFalse(week.request_path.with_name("request.json").exists())
        self.ollama.assert_not_called()
        self.ollama.return_value = model_reply(
            destination={"city": "Málaga", "stop": ""}, date_source="travel_date",
            time_constraints=[], restrictions={"allowed_modes": [], "excluded_modes": [], "required_modes": [], "via": []},
        )
        final = traveler("22-12-2026")
        self.assertEqual(final.run_id, first.run_id)
        self.assertEqual(json.loads(final.request_path.read_bytes())["prompt"], prompt)
        trip = json.loads(final.structured_request_path.read_bytes())
        self.assertEqual(trip["travel_date"], "22-12-2026")
        self.assertEqual(trip["preferences"], ["lowest_fare"])
        self.assertEqual(trip["destination"]["city"], "Málaga")

    def test_documented_handoff_uses_the_folder_id_and_preserves_input(self) -> None:
        original = self.prompt_path.read_bytes()
        path = create_request(self.prompt_path, reference_date=date(2026, 12, 11))

        self.assertEqual(path, self.prompt_path.with_name("request.json"))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"run_id": "example-run", **EXAMPLE})
        self.assertEqual(self.prompt_path.read_bytes(), original)
        model_input = json.loads(self.ollama.call_args.args[1]["messages"][-1]["content"])
        self.assertEqual(model_input, json.loads(original))

    def test_relative_date_uses_the_message_that_supplied_it(self) -> None:
        self.prompt_path.write_text(json.dumps({
            "prompt": "Train from Ciudad Real to Barcelona.",
            "answers": {"travel_date": "5 days later"},
            "message_dates": {"prompt": "2026-12-11", "travel_date": "2026-12-12"},
        }), encoding="utf-8")
        self.ollama.return_value = model_reply(travel_date="5 days later", date_source="travel_date")

        path = create_request(self.prompt_path)
        model_input = json.loads(self.ollama.call_args.args[1]["messages"][-1]["content"])
        self.assertEqual(model_input["answers"]["travel_date"], "17-12-2026")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["travel_date"], "17-12-2026")

    def test_city_names_use_standard_spelling_and_casing(self) -> None:
        self.ollama.return_value = model_reply(
            origin={"city": "  ALCALÁ  DE HENARES ", "stop": ""},
            destination={"city": "bcn", "stop": "Barcelona Sants"},
            restrictions={"allowed_modes": [], "excluded_modes": [], "required_modes": [], "via": ["ciudad real"]},
        )

        path = create_request(self.prompt_path)
        request = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(request["origin"], {"city": "Alcalá de Henares"})
        self.assertEqual(request["destination"], {"city": "Barcelona", "stop": "Barcelona Sants"})
        self.assertEqual(request["restrictions"], {"via": ["Ciudad Real"]})

    def test_duration_preference_requires_a_request_for_a_shorter_trip(self) -> None:
        self.ollama.return_value = model_reply(preferences=["shortest_duration", "lowest_fare"])
        cases = (
            ("Find the cheapest route, arriving by 18:00.", {}, ["lowest_fare"]),
            ("I don't care about the fastest route. Find the cheapest.", {}, ["lowest_fare"]),
            ("Fastest first, then cheapest.", {}, ["shortest_duration", "lowest_fare"]),
            ("Find a route to Barcelona.", {"origin": "Madrid. Minimize travel time, then fare."},
             ["shortest_duration", "lowest_fare"]),
        )
        for prompt, answers, preferences in cases:
            with self.subTest(prompt=prompt):
                self.prompt_path.write_text(json.dumps({"prompt": prompt, "answers": answers}), encoding="utf-8")
                path = create_request(self.prompt_path)
                request = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(request["preferences"], preferences)

    def test_explicit_clock_and_required_leg_keep_their_meaning(self) -> None:
        self.prompt_path.write_text(json.dumps({
            "prompt": "Ciudad Real to Barcelona tomorrow after 9 am. Must include a train leg.",
            "answers": {},
        }), encoding="utf-8")
        self.ollama.return_value = model_reply(
            time_constraints=[{"event": "departure", "relation": "at_or_after", "time": "09:00"}],
            restrictions={
                "allowed_modes": ["train"], "excluded_modes": [], "required_modes": [], "via": ["", "Barcelona"],
            },
            preferences=[],
        )

        path = create_request(self.prompt_path)
        request = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(request["time_constraints"], [{"event": "departure", "relation": "after", "time": "09:00"}])
        self.assertEqual(request["restrictions"], {"required_modes": ["train"]})

    def test_invalid_or_unrepresentable_request_does_not_replace_valid_file(self) -> None:
        path = create_request(self.prompt_path)
        original = path.read_bytes()
        for override in ({"travel_date": "2026-02-30"}, {"time_constraints": [
            {"event": "arrival", "relation": "by", "time": "25:00"},
        ]}, {"run_id": "other-run"}):
            with self.subTest(override=override), self.assertRaises(RequestError):
                self.ollama.return_value = model_reply(**override)
                create_request(self.prompt_path)
            self.assertEqual(path.read_bytes(), original)

        self.ollama.return_value = model_reply(issues=["Maximum fare is unsupported."])
        with self.assertRaisesRegex(RequestError, "Maximum fare"):
            create_request(self.prompt_path)
        self.assertEqual(path.read_bytes(), original)

    @patch("globe.prompt_agent.post_json")
    @patch("globe.prompt_agent.date")
    def test_completed_clarification_builds_request_and_preserves_dates_on_retry(self, clock, clarify) -> None:
        def traveler(message: str) -> GreetingResult:
            return GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent=message)

        agent = PromptAgent(self.runs, build_request=True)
        clock.today.side_effect = [date(2026, 12, day) for day in (11, 12, 13)]
        clarify.side_effect = [decision("origin"), decision(), decision()]
        self.ollama.side_effect = [OllamaError("Local Ollama timed out."), model_reply()]

        waiting = agent.handle_result(traveler(PROMPT))
        self.assertEqual(waiting.reply, "Where are you leaving from?")
        self.ollama.assert_not_called()
        answer = traveler("Ciudad Real")
        with self.assertRaises(OllamaError):
            agent.handle_result(answer)
        self.assertFalse(waiting.request_path.with_name("request.json").exists())
        complete = agent.handle_result(answer)
        self.assertEqual(complete.run_id, waiting.run_id)
        self.assertTrue(complete.structured_request_path.is_file())
        saved = json.loads(complete.request_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["message_dates"], {"prompt": "11-12-2026", "origin": "12-12-2026"})
        request = json.loads(complete.structured_request_path.read_text(encoding="utf-8"))
        self.assertEqual(request["travel_date"], "12-12-2026")
