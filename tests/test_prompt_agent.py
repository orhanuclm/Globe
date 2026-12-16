"""Verify the Prompt Agent's raw prompt handoff without running a model."""

import json
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from globe.greeting import GreetingResult, Intent
from globe.ollama import OllamaError
from globe.prompt_agent import NON_ROUTING_REPLY, PromptAgent, PromptResult


def decision(*missing_fields: str, unusable: bool = False) -> dict:
    return {"message": {"content": json.dumps({
        "has_origin": "origin" not in missing_fields,
        "has_destination": "destination" not in missing_fields,
        "has_travel_date": "travel_date" not in missing_fields,
        "latest_answer_unusable": unusable,
    })}}


def writer_reply(endpoint, payload):
    """Simulate a writer using just the verified phrases for this particular run."""
    data = json.loads(payload["messages"][-1]["content"])
    result = {}
    if "explanation" in data:
        result["explanation"] = data["opening"] + " " + " and ".join(data["explanation"]) + "."
    if "advice" in data:
        result["advice"] = data["advice"][0]
    return {"message": {"content": json.dumps(result)}}


class PromptAgentTest(unittest.TestCase):
    def setUp(self) -> None:
        self.runs = Path(self.enterContext(TemporaryDirectory())) / "runs"
        self.agent = PromptAgent(self.runs)

    def send(self, message: str) -> PromptResult:
        return self.agent.handle_result(GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent=message))

    def saved_messages(self, path: Path) -> dict:
        record = json.loads(path.read_text(encoding="utf-8"))
        message_dates = record.pop("message_dates")
        self.assertEqual(set(message_dates), {"prompt", *record["answers"]})
        for value in message_dates.values():
            self.assertEqual(datetime.strptime(value, "%d-%m-%Y").strftime("%d-%m-%Y"), value)
        return record

    @patch("globe.prompt_agent.post_json")
    @patch("globe.prompt_agent.classify_prompt")
    def test_clarification_updates_the_same_prompt_file(self, classify, ollama) -> None:
        prompt = "Find the cheapest train to Barcelona tomorrow arriving by 18:00."
        classify.side_effect = [
            GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent=prompt),
            GreetingResult(Intent.GREETING, reply="Hello!"),
            GreetingResult(Intent.NON_ROUTING_REQUEST, prompt_for_agent="Tell me a joke."),
            GreetingResult(Intent.ROUTING_REQUEST, prompt_for_agent="Ciudad Real"),
        ]
        ollama.side_effect = [decision("origin"), decision()]

        pending = self.agent.handle_prompt(prompt)
        self.assertEqual(pending.reply, "Where are you leaving from?")
        self.assertFalse(pending.ready_for_request_agent)
        self.assertTrue(pending.run_id)
        path = self.runs / pending.run_id / "prompts_request.json"
        self.assertEqual(pending.request_path, path)
        self.assertEqual(self.saved_messages(path), {"prompt": prompt, "answers": {}})
        self.assertEqual(self.agent.handle_prompt("Hi").reply, "Hello!")
        self.assertEqual(self.agent.handle_prompt("Tell me a joke.").reply, NON_ROUTING_REPLY)
        self.assertEqual(self.saved_messages(path), {"prompt": prompt, "answers": {}})

        complete = self.agent.handle_prompt("Ciudad Real")
        classify.assert_called_with("Ciudad Real", clarification_question=pending.reply)
        self.assertTrue(complete.ready_for_request_agent)
        self.assertEqual((complete.run_id, complete.request_path), (pending.run_id, path))
        saved = {"prompt": prompt, "answers": {"origin": "Ciudad Real"}}
        self.assertEqual(self.saved_messages(path), saved)
        model_input = json.loads(ollama.call_args.args[1]["messages"][-1]["content"])
        self.assertEqual(model_input, {**saved, "latest_answer_to": "origin"})
        self.assertEqual(list(path.parent.iterdir()), [path])
        self.assertEqual(ollama.call_count, 2)

    @patch("globe.prompt_agent.post_json")
    def test_saved_answers_prevent_repeat_questions_even_when_model_flags_them(self, ollama) -> None:
        ollama.return_value = decision("origin", "destination", "travel_date")
        prompt = "Find me a train."
        pending = self.send(prompt)
        self.assertEqual(pending.reply, "Where are you leaving from?")

        next_question = self.send("Madrid")
        self.assertEqual(next_question.reply, "Where would you like to go?")
        self.assertEqual(self.saved_messages(pending.request_path), {
            "prompt": prompt, "answers": {"origin": "Madrid"},
        })

        self.assertEqual(self.send("Barcelona").reply, "What date would you like to travel?")
        complete = self.send("Tomorrow")
        self.assertTrue(complete.ready_for_request_agent)
        self.assertEqual(complete.request_path, pending.request_path)
        self.assertEqual(self.saved_messages(complete.request_path), {
            "prompt": prompt, "answers": {
                "origin": "Madrid", "destination": "Barcelona", "travel_date": "Tomorrow",
            },
        })

    @patch("globe.prompt_agent.post_json")
    def test_failed_model_check_keeps_the_file_ready_for_retry(self, ollama) -> None:
        ollama.side_effect = [decision("origin"), {"message": {"content": "{}"}}, decision()]
        initial = self.send("Train to Barcelona tomorrow.")
        contents = initial.request_path.read_bytes()

        with self.assertRaises(OllamaError):
            self.send("Ciudad Real")
        self.assertEqual(initial.request_path.read_bytes(), contents)

        complete = self.send("Ciudad Real")
        self.assertEqual(complete.request_path, initial.request_path)
        self.assertEqual(self.saved_messages(complete.request_path), {
            "prompt": "Train to Barcelona tomorrow.", "answers": {"origin": "Ciudad Real"},
        })

    @patch("globe.prompt_agent.post_json")
    def test_unusable_reply_keeps_the_question_open(self, ollama) -> None:
        ollama.side_effect = [decision("travel_date"), decision("travel_date", unusable=True), decision()]
        pending = self.send("Madrid to Barcelona, please.")
        contents = pending.request_path.read_bytes()

        unanswered = self.send("At 1 pm.")
        self.assertEqual(unanswered, pending)
        self.assertEqual(pending.request_path.read_bytes(), contents)

        completed = self.send("Next Friday")
        self.assertTrue(completed.ready_for_request_agent)
        self.assertEqual(json.loads(completed.request_path.read_text(encoding="utf-8"))["answers"], {
            "travel_date": "Next Friday",
        })

    @patch("globe.prompt_agent.post_json")
    def test_new_request_starts_a_new_file_after_handoff(self, ollama) -> None:
        ollama.side_effect = [decision(), decision()]
        first = self.send("  Madrid to Barcelona tomorrow  ")
        second = self.send("Barcelona to Madrid next Friday")
        self.assertTrue(first.ready_for_request_agent)
        self.assertTrue(second.ready_for_request_agent)
        self.assertNotEqual(first.run_id, second.run_id)
        self.assertEqual(self.saved_messages(first.request_path), {
            "prompt": "  Madrid to Barcelona tomorrow  ", "answers": {},
        })
        self.assertEqual(self.saved_messages(second.request_path), {
            "prompt": "Barcelona to Madrid next Friday", "answers": {},
        })
