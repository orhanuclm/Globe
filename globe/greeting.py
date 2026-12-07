"""Classify the traveler's first message and handle standalone greetings."""

import argparse
import json
from dataclasses import asdict, dataclass
from enum import StrEnum
from http.client import HTTPException
from random import choice
from urllib.error import HTTPError
from urllib.request import Request, urlopen


MODEL = "vllm-sr/d3-mini"
DEFAULT_ENDPOINT = "http://127.0.0.1:8899/v1/systemone"

GREETING_REPLIES = (
    "Hello! Where would you like to go?",
    "Hi! Where are you headed?",
)


class Intent(StrEnum):
    GREETING = "greeting"
    ROUTING_REQUEST = "routing_req"
    NON_ROUTING_REQUEST = "non_routing_req"


@dataclass(frozen=True)
class GreetingResult:
    intent: Intent
    reply: str | None = None
    prompt_for_agent: str | None = None


class DecisionModelError(RuntimeError):
    """The model server did not provide a usable decision."""


def _classify(prompt: str, endpoint: str) -> Intent:
    payload = {
        "model": MODEL,
        "state": prompt,
        "questions": {
            "intent": {
                "type": "choice",
                "instructions": "Which category describes the user's whole message?",
                "criteria": {
                    Intent.GREETING: (
                        'Only a greeting or social check-in, such as "Hi", '
                        '"Good morning", or "Hello, how are you?".'
                    ),
                    Intent.ROUTING_REQUEST: (
                        "Asks for or expresses an intent to find, compare, or plan a "
                        "travel journey. Includes incomplete requests and messages that "
                        'start with a greeting, such as "Find me the cheapest route", '
                        '"I want to go to Madrid", or "Hi, how can I get to Barcelona?".'
                    ),
                    Intent.NON_ROUTING_REQUEST: (
                        "Any other message, including an unrelated request that starts "
                        "with a greeting or a travel question that does not concern "
                        'finding a journey, such as "Who is Bill Clintion?" or "What year is this?".'
                    ),
                },
            },
        },
    }
    request = Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            decision = json.load(response)
        return Intent(decision["answers"]["intent"]["choice"])
    except HTTPError as error:
        raise DecisionModelError(f"D3 model server returned HTTP {error.code}.") from error
    except (OSError, HTTPException) as error:
        raise DecisionModelError(f"Could not reach the D3 model server at {endpoint}.") from error
    except (KeyError, TypeError, ValueError) as error:
        raise DecisionModelError("D3 model server returned an invalid intent decision.") from error


def handle_prompt(prompt: str, *, endpoint: str = DEFAULT_ENDPOINT) -> GreetingResult:
    """Return a greeting reply or the original prompt for the Prompt Agent."""
    if not prompt.strip():
        raise ValueError("Enter a message for Globe.")

    intent = _classify(prompt, endpoint)
    if intent is Intent.GREETING:
        return GreetingResult(intent=intent, reply=choice(GREETING_REPLIES))
    return GreetingResult(intent=intent, prompt_for_agent=prompt)


def main() -> None:
    parser = argparse.ArgumentParser(description="Classify a message for Globe using D3 Mini.")
    parser.add_argument("prompt", help="The traveler's message, in quotes.")
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT, help="Full System One endpoint URL.")
    args = parser.parse_args()
    try:
        result = handle_prompt(args.prompt, endpoint=args.endpoint)
    except (DecisionModelError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(asdict(result), indent=2))


if __name__ == "__main__":
    main()
