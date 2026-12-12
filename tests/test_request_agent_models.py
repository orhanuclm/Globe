"""Compare saved Request Agent examples with the configured local Ollama model."""

import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from globe.request_agent import create_request


FIXTURES = Path(__file__).parent / "fixtures" / "request_agent"
REFERENCE_DATE = date(2026, 12, 12)


class RequestAgentModelCase(unittest.TestCase):
    def __init__(self, case_directory: Path) -> None:
        super().__init__("check_request")
        self.case_directory = case_directory
        self.maxDiff = None

    def __str__(self) -> str:
        return self.case_directory.name

    def check_request(self) -> None:
        original = (self.case_directory / "prompts_request.json").read_bytes()
        expected = json.loads((self.case_directory / "expected_request.json").read_text(encoding="utf-8"))
        temporary = Path(self.enterContext(TemporaryDirectory())).resolve()
        run = temporary / self.case_directory.name
        run.mkdir()
        prompt = run / "prompts_request.json"
        prompt.write_bytes(original)

        result = create_request(prompt, reference_date=REFERENCE_DATE)

        self.assertEqual(result, run / "request.json")
        self.assertEqual(prompt.read_bytes(), original)
        actual = json.loads(result.read_text(encoding="utf-8"))
        for request in (expected, actual):
            request["time_constraints"].sort(key=lambda condition: (
                condition["event"], condition["relation"], condition["time"],
            ))
            for key in ("allowed_modes", "excluded_modes", "required_modes"):
                if key in request["restrictions"]:
                    request["restrictions"][key].sort()
        self.assertEqual(actual, expected)


def load_tests(loader, suite, pattern):
    """Report each saved example as an individual test."""
    for prompt in sorted(FIXTURES.glob("*/prompts_request.json")):
        suite.addTest(RequestAgentModelCase(prompt.parent))
    return suite
