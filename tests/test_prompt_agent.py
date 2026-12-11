"""Verify that Globe hands off a complete trip after clarification."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from globe.greeting import GreetingResult, Intent
from globe.ollama import OllamaError
from globe.prompt_agent import NON_ROUTING_REPLY, PromptAgent


class PromptAgentTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.runs = Path(temporary.name) / "runs"
        self.agent = PromptAgent(self.runs)
        self.partial_trip = {
            "origin": None,
            "destination": "Barcelona",
            "travel_date": "tomorrow",
            "departure_time": None,
            "arrival_time": "by 18:00",
            "clarification_question": None,
            "priorities": ["cheapest"],
            "allowed_modes": ["train"],
            "required_modes": [],
            "excluded_modes": [],
            "other_restrictions": [],
        }

    @patch("globe.prompt_agent.post_json")
    @patch("globe.prompt_agent.classify_prompt")
    def test_clarification_retains_trip_and_writes_handoff(self, classify, ollama) -> None:
        request = "Find the cheapest train to Barcelona tomorrow arriving by 18:00."
        classify.side_effect = [
            GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent=request),
            GreetingResult(Intent.GREETING, reply="Hello!"),
            GreetingResult(Intent.NON_ROUTING_REQUEST, prompt_for_agent="Tell me a joke."),
            GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent="Ciudad Real"),
        ]
        completed_trip = {**self.partial_trip, "origin": "Ciudad Real"}
        ollama.side_effect = [
            {"message": {"content": json.dumps(trip)}}
            for trip in (self.partial_trip, completed_trip)
        ]

        pending = self.agent.handle_prompt(request)
        self.assertEqual(pending.reply, "Where are you leaving from?")
        self.assertFalse(pending.ready_for_request_agent)
        self.assertEqual(self.agent.handle_prompt("Hi").reply, "Hello!")
        self.assertEqual(self.agent.handle_prompt("Tell me a joke.").reply, NON_ROUTING_REPLY)
        self.assertFalse(self.runs.exists())

        result = self.agent.handle_prompt("Ciudad Real")
        classify.assert_called_with("Ciudad Real", clarification_question=pending.reply)
        self.assertTrue(result.ready_for_request_agent)
        self.assertEqual(result.request_path, self.runs / result.run_id / "prompts_request.json")
        saved = json.loads(result.request_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["run_id"], result.run_id)
        for field in completed_trip.keys() - {"clarification_question"}:
            self.assertEqual(saved[field], completed_trip[field])
        self.assertEqual([turn["message"] for turn in saved["traveler_turns"]], [request, "Ciudad Real"])
        self.assertEqual(saved["traveler_turns"][-1]["in_reply_to"], pending.reply)
        self.assertEqual(ollama.call_count, 2)

    @patch("globe.prompt_agent.post_json")
    def test_failed_extraction_can_be_retried_without_duplicating_the_reply(self, ollama) -> None:
        completed_trip = {**self.partial_trip, "origin": "Ciudad Real"}
        ollama.side_effect = [
            {"message": {"content": json.dumps(self.partial_trip)}},
            {"message": {"content": "{}"}},
            {"message": {"content": json.dumps(completed_trip)}},
        ]
        self.agent.handle_result(
            GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent="Train to Barcelona tomorrow.")
        )
        answer = GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent="Ciudad Real")
        with self.assertRaises(OllamaError):
            self.agent.handle_result(answer)
        self.assertFalse(self.runs.exists())

        result = self.agent.handle_result(answer)
        saved = json.loads(result.request_path.read_text(encoding="utf-8"))
        self.assertEqual(len(saved["traveler_turns"]), 2)

    @patch("globe.prompt_agent.post_json")
    def test_exclusion_does_not_add_modes_the_traveler_never_named(self, ollama) -> None:
        model_trip = {
            **self.partial_trip,
            "origin": "Ciudad Real",
            "allowed_modes": ["bus", "train"],
            "excluded_modes": ["plane"],
        }
        ollama.return_value = {"message": {"content": json.dumps(model_trip)}}
        result = self.agent.handle_result(GreetingResult(
            Intent.ROUTING_REQUEST,
            prompt_for_agent="Find the cheapest route from Ciudad Real to Barcelona tomorrow. No flights.",
        ))
        saved = json.loads(result.request_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["allowed_modes"], [])
        self.assertEqual(saved["excluded_modes"], ["plane"])
