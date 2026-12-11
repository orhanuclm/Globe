"""Evaluate one installed local Prompt Agent model against the same trip cases.

Set prompt_agent in models.toml to an installed local Ollama model tag.
Run python -m unittest -v tests.test_prompt_agent_models from the project root.
The tests keep all output files in temporary folders.
"""

import json
import re
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from globe import prompt_agent
from globe.greeting import GreetingResult, Intent


ASK_ORIGIN = "Where are you leaving from?"
ASK_DESTINATION = "Where would you like to go?"
ASK_DATE = "What date would you like to travel?"
ASK_DEPARTURE_OR_ARRIVAL = re.compile(
    r"(?=.*\b(?:depart\w*|leav\w*|start\w*|set off)\b)"
    r"(?=.*\b(?:arriv\w*|reach\w*|get there|get to)\b).*\?",
    re.IGNORECASE | re.DOTALL,
)
MAY_5 = ("5 may", "may 5", "05 may", "5th may", "may 5th", "5th of may", "05-05", "05/05")
ONE_PM = ("1pm", "1 pm", "1:00pm", "1:00 pm", "13:00")
AT_ONE_PM = (*ONE_PM, *(f"at {time}" for time in ONE_PM))
AFTER_NINE = ("after 09:00", "after 9:00", "after 9am", "after 9 am", "after 9:00 am")
BY_SIX_PM = ("by 18:00", "by 6pm", "by 6 pm", "by 6:00pm", "by 6:00 pm")


class PromptAgentModelTest(unittest.TestCase):
    def setUp(self) -> None:
        clock = self.enterContext(patch.object(prompt_agent, "date"))
        self.received_on = date(2026, 4, 20)
        clock.today.return_value = self.received_on
        self.runs = Path(self.enterContext(TemporaryDirectory())) / "runs"
        self.agent = prompt_agent.PromptAgent(self.runs)

    def send_routing_message(self, message: str) -> prompt_agent.PromptResult:
        # Supply the Greeting Module's decision so only the extraction model is measured.
        routing = GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent=message)
        return self.agent.handle_result(routing)

    def check_request(
        self,
        prompt: str,
        *,
        origin: str,
        destination: str,
        travel_date: str | tuple[str, ...],
        clarifications: tuple[tuple[str | re.Pattern[str], str], ...] = (),
        **specified_fields: str | tuple[str, ...] | list[str],
    ) -> None:
        turns = [self.traveler_turn(prompt, None)]
        result = self.send_routing_message(prompt)
        for expected_question, answer in clarifications:
            self.assertFalse(
                result.ready_for_request_agent, f"Saved a request before asking {expected_question!r}"
            )
            self.assertIsNone(result.run_id)
            self.assertFalse(list(self.runs.glob("*/prompts_request.json")))
            if isinstance(expected_question, str):
                self.assertEqual(result.reply, expected_question)
            else:
                self.assertIsNotNone(result.reply, "Expected a question about departure or arrival")
                self.assertRegex(result.reply, expected_question)

            turns.append(self.traveler_turn(answer, result.reply))
            result = self.send_routing_message(answer)

        self.assertTrue(result.ready_for_request_agent, f"Globe replied {result.reply!r}")
        self.assertIsNone(result.reply)
        self.assertTrue(result.run_id)
        self.assertEqual(result.request_path, self.runs / result.run_id / "prompts_request.json")
        saved = json.loads(result.request_path.read_text(encoding="utf-8"))
        self.assertEqual(saved.pop("run_id"), result.run_id)
        self.assertEqual(saved.pop("traveler_turns"), turns)

        expected = {
            "origin": origin,
            "destination": destination,
            "travel_date": (travel_date.casefold(),) if isinstance(travel_date, str) else travel_date,
            "departure_time": None,
            "arrival_time": None,
            "priorities": [],
            "allowed_modes": [],
            "required_modes": [],
            "excluded_modes": [],
            "other_restrictions": [],
            **specified_fields,
        }
        self.assertEqual(saved.keys(), expected.keys())
        for field, value in expected.items():
            with self.subTest(field=field):
                actual = saved[field]
                if isinstance(value, tuple):
                    self.assertIsInstance(actual, str)
                    normalized = actual.casefold().replace("a.m.", "am").replace("p.m.", "pm")
                    self.assertIn(" ".join(normalized.split()), value)
                elif isinstance(value, list):
                    self.assertIsInstance(actual, list)
                    self.assertCountEqual(actual, value)
                else:
                    self.assertEqual(actual, value)

    def traveler_turn(self, message: str, question: str | None) -> dict[str, str | None]:
        return {
            "message": message,
            "received_on": self.received_on.isoformat(),
            "in_reply_to": question,
        }

    def test_informal_clock_time_needs_departure_or_arrival_clarification(self) -> None:
        self.check_request(
            "i wanna go to barcelona from madrid at 5 may 1pm",
            origin="Madrid",
            destination="Barcelona",
            travel_date=MAY_5,
            arrival_time=AT_ONE_PM,
            clarifications=((ASK_DEPARTURE_OR_ARRIVAL, "I want to arrive at 1 pm."),),
        )

    def test_explicit_departure_keeps_arrival_null(self) -> None:
        self.check_request(
            "i wanna leave madrid for barcelona at 1pm on 5 may",
            origin="Madrid",
            destination="Barcelona",
            travel_date=MAY_5,
            departure_time=AT_ONE_PM,
        )

    def test_fastest_request_without_date(self) -> None:
        self.check_request(
            "how can i get to madrid fastest from ciudad real",
            origin="Ciudad Real",
            destination="Madrid",
            travel_date="tomorrow",
            priorities=["fastest"],
            clarifications=((ASK_DATE, "Tomorrow"),),
        )

    def test_cheapest_request_without_date(self) -> None:
        self.check_request(
            "what is the cheapest way to go to madrid from barcelona",
            origin="Barcelona",
            destination="Madrid",
            travel_date="next Friday",
            priorities=["cheapest"],
            clarifications=((ASK_DATE, "Next Friday"),),
        )

    def test_arrival_deadline_keeps_departure_null(self) -> None:
        self.check_request(
            "Find the cheapest train from Ciudad Real to Barcelona tomorrow arriving by 18:00.",
            origin="Ciudad Real",
            destination="Barcelona",
            travel_date="tomorrow",
            arrival_time=BY_SIX_PM,
            priorities=["cheapest"],
            allowed_modes=["train"],
        )

    def test_departure_time_does_not_supply_a_date(self) -> None:
        self.check_request(
            "I want to leave Madrid for Barcelona after 09:00.",
            origin="Madrid",
            destination="Barcelona",
            travel_date="tomorrow",
            departure_time=AFTER_NINE,
            clarifications=((ASK_DATE, "Tomorrow"),),
        )

    def test_departure_and_arrival_limits_are_separate(self) -> None:
        self.check_request(
            "From Madrid to Barcelona tomorrow, leave after 09:00 and arrive by 18:00.",
            origin="Madrid",
            destination="Barcelona",
            travel_date="tomorrow",
            departure_time=AFTER_NINE,
            arrival_time=BY_SIX_PM,
        )

    def test_city_alias_and_typo_with_no_optional_details(self) -> None:
        self.check_request(
            "how do i get to BCN from madrd tomorrow",
            origin="Madrid",
            destination="Barcelona",
            travel_date="tomorrow",
        )

    def test_missing_origin_keeps_destination_date_and_mode(self) -> None:
        self.check_request(
            "Hi, find me a train to Barcelona tomorrow",
            origin="Ciudad Real",
            destination="Barcelona",
            travel_date="tomorrow",
            allowed_modes=["train"],
            clarifications=((ASK_ORIGIN, "Ciudad Real"),),
        )

    def test_missing_destination_keeps_origin_date_and_departure_limit(self) -> None:
        self.check_request(
            "I need a train leaving Madrid tomorrow after 09:00.",
            origin="Madrid",
            destination="Barcelona",
            travel_date="tomorrow",
            departure_time=AFTER_NINE,
            allowed_modes=["train"],
            clarifications=((ASK_DESTINATION, "Barcelona"),),
        )

    def test_missing_origin_destination_and_date_are_requested_in_turn(self) -> None:
        self.check_request(
            "Find me a train.",
            origin="Madrid",
            destination="Barcelona",
            travel_date="tomorrow",
            allowed_modes=["train"],
            clarifications=(
                (ASK_ORIGIN, "Madrid"),
                (ASK_DESTINATION, "Barcelona"),
                (ASK_DATE, "Tomorrow"),
            ),
        )

    def test_train_or_bus_allows_both_without_requiring_either(self) -> None:
        self.check_request(
            "Find a train or a bus from Madrid to Barcelona tomorrow.",
            origin="Madrid",
            destination="Barcelona",
            travel_date="tomorrow",
            allowed_modes=["train", "bus"],
        )

    def test_excluding_flights_leaves_allowed_modes_empty(self) -> None:
        self.check_request(
            "Get me from Madrid to Barcelona tomorrow, no flights.",
            origin="Madrid",
            destination="Barcelona",
            travel_date="tomorrow",
            excluded_modes=["plane"],
        )

    def test_required_train_leg_leaves_allowed_modes_empty(self) -> None:
        self.check_request(
            "Find a route from Madrid to Barcelona tomorrow that must include a train leg.",
            origin="Madrid",
            destination="Barcelona",
            travel_date="tomorrow",
            required_modes=["train"],
        )

    def test_other_restriction_stays_separate_from_price_preference(self) -> None:
        self.check_request(
            "Find the cheapest journey from Ciudad Real to Barcelona tomorrow, via Madrid.",
            origin="Ciudad Real",
            destination="Barcelona",
            travel_date="tomorrow",
            priorities=["cheapest"],
            other_restrictions=["via Madrid"],
        )
