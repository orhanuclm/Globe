"""Evaluate clarification and the raw handoff using the configured local model.

Set prompt_agent in models.toml to an installed local Ollama model tag.
Run python -m unittest -v tests.test_prompt_agent_models from the project root.
The tests keep all output files in temporary folders.
"""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from globe.greeting import GreetingResult, Intent
from globe.prompt_agent import PromptAgent, PromptResult


QUESTIONS = {
    "origin": "Where are you leaving from?",
    "destination": "Where would you like to go?",
    "travel_date": "What date would you like to travel?",
}


class PromptAgentModelTest(unittest.TestCase):
    def setUp(self) -> None:
        self.runs = Path(self.enterContext(TemporaryDirectory())) / "runs"
        self.agent = PromptAgent(self.runs)

    def send(self, message: str) -> PromptResult:
        # Supply the Greeting Module's decision so only the Prompt Agent's model is measured.
        return self.agent.handle_result(GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent=message))

    def saved_messages(self, path: Path) -> dict:
        record = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(set(record.pop("message_dates")), {"prompt", *record["answers"]})
        return record

    def check_request(self, prompt: str, clarifications: tuple[tuple[str, str], ...] = ()) -> None:
        result = self.send(prompt)
        self.assertTrue(result.run_id)
        path = self.runs / result.run_id / "prompts_request.json"
        self.assertEqual(result.request_path, path)
        answers = {}
        for field, answer in clarifications:
            self.assertFalse(result.ready_for_request_agent)
            self.assertEqual(result.reply, QUESTIONS[field])
            self.assertEqual(self.saved_messages(path), {"prompt": prompt, "answers": answers})
            result = self.send(answer)
            self.assertEqual(result.request_path, path)
            answers[field] = answer

        self.assertTrue(result.ready_for_request_agent, f"Globe replied {result.reply!r}")
        self.assertEqual(self.saved_messages(path), {"prompt": prompt, "answers": answers})
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_informal_prompt_preserves_the_clock_time_as_written(self) -> None:
        self.check_request("i wanna go to barcelona from madrid at 5 may 1pm")

    def test_explicit_departure_stays_in_the_original_prompt(self) -> None:
        self.check_request("i wanna leave madrid for barcelona at 1pm on 5 may")

    def test_fastest_request_without_date(self) -> None:
        self.check_request("how can i get to madrid fastest from ciudad real", (("travel_date", "Tomorrow"),))

    def test_cheapest_request_without_date(self) -> None:
        self.check_request("what is the cheapest way to go to madrid from barcelona", (("travel_date", "Next Friday"),))

    def test_arrival_deadline_stays_in_the_original_prompt(self) -> None:
        self.check_request("Find the cheapest train from Ciudad Real to Barcelona tomorrow arriving by 18:00.")

    def test_departure_time_does_not_supply_a_date(self) -> None:
        self.check_request("I want to leave Madrid for Barcelona after 09:00.", (("travel_date", "Tomorrow"),))

    def test_both_time_limits_stay_in_the_original_prompt(self) -> None:
        self.check_request("From Madrid to Barcelona tomorrow, leave after 09:00 and arrive by 18:00.")

    def test_city_alias_and_typo_with_no_optional_details(self) -> None:
        self.check_request("how do i get to BCN from madrd tomorrow")

    def test_missing_origin_keeps_destination_date_and_mode(self) -> None:
        self.check_request("Hi, find me a train to Barcelona tomorrow", (("origin", "Ciudad Real"),))

    def test_missing_destination_keeps_origin_date_and_departure_limit(self) -> None:
        self.check_request("I need a train leaving Madrid tomorrow after 09:00.", (("destination", "Barcelona"),))

    def test_missing_origin_destination_and_date_are_requested_in_turn(self) -> None:
        self.check_request("Find me a train.", (
            ("origin", "Madrid"), ("destination", "Barcelona"), ("travel_date", "Tomorrow"),
        ))

    def test_mode_choices_stay_in_the_original_prompt(self) -> None:
        self.check_request("Find a train or a bus from Madrid to Barcelona tomorrow.")

    def test_mode_exclusion_stays_in_the_original_prompt(self) -> None:
        self.check_request("Get me from Madrid to Barcelona tomorrow, no flights.")

    def test_required_train_leg_stays_in_the_original_prompt(self) -> None:
        self.check_request("Find a route from Madrid to Barcelona tomorrow that must include a train leg.")

    def test_route_restriction_stays_in_the_original_prompt(self) -> None:
        self.check_request("Find the cheapest journey from Ciudad Real to Barcelona tomorrow, via Madrid.")
