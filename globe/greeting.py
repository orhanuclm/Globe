"""Classify a traveler's message using the configured local Ollama model."""

import argparse
import json
from dataclasses import asdict, dataclass
from enum import StrEnum
from random import choice

from .config import get_model
from .ollama import OllamaError, post_json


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


class DecisionModelError(OllamaError):
    """Local Ollama could not provide a usable decision."""


def _classify(prompt: str, clarification_question: str | None = None) -> Intent:
    state = prompt
    question = INTENT_QUESTION
    if clarification_question is not None:
        state = {"clarification_question": clarification_question, "message": prompt}
        question = {
            "type": "choice",
            "instructions": (
                "Classify only the traveler's latest message in the message field. "
                "Use the clarification question to recognize short answers to a pending trip."
            ),
            "criteria": {
                **INTENT_QUESTION["criteria"],
                Intent.ROUTING_REQUEST: (
                    INTENT_QUESTION["criteria"][Intent.ROUTING_REQUEST]
                    + " Also includes an answer to the clarification question, such as a "
                    "city, date, departure time, or arrival time supplied by itself."
                ),
            },
        }
    try:
        decision = post_json(
            "/v1/systemone",
            {"model": get_model("greeting"), "state": state, "questions": {"intent": question}},
        )
        return Intent(decision["answers"]["intent"]["choice"])
    except OllamaError as error:
        raise DecisionModelError(str(error)) from error
    except (KeyError, TypeError, ValueError) as error:
        raise DecisionModelError("Local Ollama returned an invalid intent decision.") from error


def handle_prompt(
    prompt: str, *, clarification_question: str | None = None
) -> GreetingResult:
    """Return a predefined reply or the original prompt for the Prompt Agent."""
    if not prompt.strip():
        raise ValueError("Enter a message for Globe.")

    intent = _classify(prompt, clarification_question)
    if intent is Intent.GREETING:
        return GreetingResult(intent=intent, reply=choice(GREETING_REPLIES))
    return GreetingResult(intent=intent, prompt_for_agent=prompt)


def main() -> None:
    parser = argparse.ArgumentParser(description="Classify a Globe message using the configured local model.")
    parser.add_argument("prompt", help="The traveler's message, in quotes.")
    args = parser.parse_args()
    try:
        result = handle_prompt(args.prompt)
    except (DecisionModelError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(asdict(result), indent=2))


if __name__ == "__main__":
    main()
