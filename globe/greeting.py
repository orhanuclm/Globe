"""Classify a traveler's message using the D3 model installed in local Ollama."""

import argparse
import json
from contextlib import closing
from dataclasses import asdict, dataclass
from enum import StrEnum
from http.client import HTTPConnection, HTTPException
from random import choice


MODEL = "d3:2b"
GREETING_REPLIES = (
    "Hello! Where would you like to go?",
    "Hi! Where are you headed?",
)


class Intent(StrEnum):
    GREETING = "greeting"
    ROUTING_REQUEST = "routing_req"
    NON_ROUTING_REQUEST = "non_routing_req"


INTENT_QUESTION = {
    "type": "choice",
    "instructions": "Which category describes the traveler's whole message?",
    "criteria": {
        Intent.GREETING: (
            'Only a greeting or social check-in, such as "Hi", "Good morning", '
            'or "How are you?".'
        ),
        Intent.ROUTING_REQUEST: (
            "Asks for or expresses an intent to find, compare, or plan a journey, "
            'such as "Find me the cheapest route", "I want to go to Madrid", or '
            '"How can I get to Barcelona?". Includes incomplete trip requests and '
            'requests that start with a greeting, such as "Hi, find me a train".'
        ),
        Intent.NON_ROUTING_REQUEST: (
            "Any other message, including unrelated requests that start with a "
            'greeting and questions about anything are not related to traveling, such as "What is Barcelona famous for?".'
        ),
    },
}


@dataclass(frozen=True)
class GreetingResult:
    intent: Intent
    reply: str | None = None
    prompt_for_agent: str | None = None


class DecisionModelError(RuntimeError):
    """Local Ollama could not provide a usable decision."""


def _classify(prompt: str) -> Intent:
    body = json.dumps({
        "model": MODEL,
        "state": prompt,
        "questions": {"intent": INTENT_QUESTION},
    }).encode("utf-8")

    try:
        # A direct loopback connection ignores proxy settings and never follows redirects.
        with closing(HTTPConnection("127.0.0.1", 11434, timeout=120)) as ollama:
            ollama.request("POST", "/v1/systemone", body, {"Content-Type": "application/json"})
            with ollama.getresponse() as response:
                if response.status == 404:
                    raise DecisionModelError(
                        f"Local Ollama could not find {MODEL} or the decision endpoint. "
                        f"Use Ollama 0.40.9 or newer and run 'ollama pull {MODEL}' during setup."
                    )
                if response.status != 200:
                    raise DecisionModelError(f"Local Ollama returned HTTP {response.status}.")
                decision = json.load(response)
        return Intent(decision["answers"]["intent"]["choice"])
    except TimeoutError as error:
        raise DecisionModelError("Local Ollama timed out while classifying the message.") from error
    except (OSError, HTTPException) as error:
        raise DecisionModelError("Could not connect to local Ollama at 127.0.0.1:11434.") from error
    except (KeyError, TypeError, ValueError) as error:
        raise DecisionModelError("Local Ollama returned an invalid intent decision.") from error


def handle_prompt(prompt: str) -> GreetingResult:
    """Return a predefined reply or the original prompt for the Prompt Agent."""
    if not prompt.strip():
        raise ValueError("Enter a message for Globe.")

    intent = _classify(prompt)
    if intent is Intent.GREETING:
        return GreetingResult(intent=intent, reply=choice(GREETING_REPLIES))
    return GreetingResult(intent=intent, prompt_for_agent=prompt)


def main() -> None:
    parser = argparse.ArgumentParser(description=f"Classify a Globe message using local {MODEL}.")
    parser.add_argument("prompt", help="The traveler's message, in quotes.")
    args = parser.parse_args()
    try:
        result = handle_prompt(args.prompt)
    except (DecisionModelError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(asdict(result), indent=2))


if __name__ == "__main__":
    main()
