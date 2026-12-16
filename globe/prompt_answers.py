"""Ground the Prompt Agent's local writing in the journeys the traveler can see."""

import json
import re

from .config import get_model
from .ollama import OllamaError, post_json


MAX_ALTERNATIVES = 10
WRITING_INSTRUCTIONS = """Write a brief, conversational recommendation for a traveler in English.
Return only the requested fields. Use plain text and only the supplied facts.
For explanation, start with the supplied opening and join ALL the phrases exactly once.
Write one sentence with the benefits first. Use commas, "and" or "but it" between phrases.
For advice, choose the most useful complete closing note from the supplied choices.
Copy it exactly, keeping each reason with its option. Favor useful alternatives.
"""


def route_fields(ranking: dict) -> dict:
    """Keep the saved recommendation and display order even if the writer is offline."""
    journeys = ranking["ranked_journeys"]
    winner = ranking["best_option_id"]
    best = next((j for j in journeys if j["option_id"] == winner), None)
    alternatives = [j for j in journeys if j["option_id"] != winner][:MAX_ALTERNATIVES]
    return {
        "run_id": ranking["run_id"],
        "best_route": best,
        "alternatives": alternatives,
        "total_alternatives": max(0, len(journeys) - 1),
        "priority_order": ranking["priority_order"],
        "suggestion": (ranking.get("no_match") or {}).get("suggestion"),
    }


def _duration(minutes: int) -> str:
    hours, minutes = divmod(minutes, 60)
    return " ".join(f"{n} {unit}{'s' if n != 1 else ''}"
                    for n, unit in ((hours, "hour"), (minutes, "minute")) if n)


def _comparison(best: dict, other: dict | None) -> list[str]:
    """Give the writer the benefits first, followed by any trade-offs."""
    if other is None:
        return ["is the only journey that meets all your requirements"]
    fare = best["total_cents"] - other["total_cents"]
    time = best["duration_minutes"] - other["duration_minutes"]
    changes = best["transfer_count"] - other["transfer_count"]
    benefits, costs = [], []
    if fare:
        (benefits if fare < 0 else costs).append(f"costs €{abs(fare) / 100:.2f} {'less' if fare < 0 else 'more'}")
    if time:
        (benefits if time < 0 else costs).append(f"is {_duration(abs(time))} {'quicker' if time < 0 else 'longer'}")
    if changes:
        count = "one" if abs(changes) == 1 else str(abs(changes))
        unit = "transfer" if abs(changes) == 1 else "transfers"
        phrase = f"requires {count} {'fewer' if changes < 0 else 'extra'} {unit}"
        (benefits if changes < 0 else costs).append(phrase)
    if not benefits and not costs:
        benefits.append("has the same fare, travel time and number of transfers")
    return benefits + costs


def _advice_choices(routes: list[dict]) -> list[str]:
    """Tie each introduction to its verified fact before the model chooses a note."""
    labels = ["the highlighted route", *(f"option {i}" for i in range(1, len(routes)))]
    tips = []
    for key in ("duration_minutes", "total_cents", "transfer_count"):
        values = [route[key] for route in routes]
        value = min(values)
        if value == max(values):
            continue
        index = values.index(value)
        label = labels[index]
        if key == "duration_minutes":
            note = f"For a quicker trip, {label} takes just {_duration(value)}, the shortest travel time shown."
        elif key == "total_cents":
            note = f"If price is your priority, {label} has the lowest fare shown at €{value / 100:.2f}."
        else:
            detail = "is direct" if not value else f"has just {value} transfer{'s' if value != 1 else ''}"
            note = f"If you prefer fewer changes, {label} {detail}, which may make the trip more comfortable."
        tips.append((index == 0, key == "total_cents", note))
    if not tips:
        first = routes[0]["legs"][0]
        return [f"The highlighted route leaves {first['departure_stop']} at {first['departure_local'][11:16]}."]
    # Prefer alternatives, and offer at most two distinct tips together.
    notes = [note for _, _, note in sorted(tips, key=lambda tip: tip[:2])[:2]]
    return [" ".join(notes), *notes] if len(notes) == 2 else notes


def _valid_explanation(text: object, opening: str, facts: list[str]) -> bool:
    """Only punctuation and linking words may separate the exact comparison facts."""
    if not isinstance(text, str) or len(text) > 320 or "#" in text:
        return False
    sentence = text.strip().casefold()
    if not sentence.startswith(opening.casefold() + " "):
        return False
    body = sentence[len(opening) + 1:]
    for fact in facts:
        if body.count(fact.casefold()) != 1:
            return False
        body = body.replace(fact.casefold(), "#")
    return re.fullmatch(r"#(?:(?:,|,? (?:and|but|yet)(?: it)?) #)*[.!]?", body) is not None


def _write(model: str, data: dict, *, retry: bool) -> dict:
    properties = {}
    if "explanation" in data:
        properties["explanation"] = {"type": "string"}
    if "advice" in data:
        properties["advice"] = {"type": "string", "enum": data["advice"]}
    instructions = WRITING_INSTRUCTIONS
    if retry:
        instructions += (
            "The previous wording failed verification. Rewrite only the requested fields. "
            "Keep every supplied phrase intact. Do not add reasons or reword the advice."
        )
    response = post_json("/api/chat", {
        "model": model, "stream": False, "think": False,
        "format": {"type": "object", "properties": properties,
                   "required": list(properties), "additionalProperties": False},
        "options": {"temperature": 0},
        "messages": [
            {"role": "system", "content": instructions},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
        ],
    })
    try:
        result = json.loads(response["message"]["content"])
    except (KeyError, TypeError, ValueError):
        return {}
    return result if isinstance(result, dict) else {}


def write_reply(best: dict, alternatives: list[dict]) -> tuple[str, str] | tuple[None, None]:
    """Publish commentary only when both paragraphs pass verification."""
    opening = "Compared with option 1, this route" if alternatives else "This route"
    facts = _comparison(best, alternatives[0] if alternatives else None)
    choices = _advice_choices([best, *alternatives])
    model = get_model("prompt_agent")
    pending = {"opening": opening, "explanation": facts, "advice": choices}
    explanation = advice = None
    for retry in (False, True):
        try:
            result = _write(model, pending, retry=retry)
        except OllamaError:
            if not retry:
                raise  # A genuinely unavailable local model still offers Retry answer.
            break
        if not explanation and _valid_explanation(result.get("explanation"), opening, facts):
            explanation = result["explanation"].strip()
            del pending["opening"], pending["explanation"]
        if not advice and result.get("advice") in choices:
            advice = result["advice"]
            del pending["advice"]
        if explanation and advice:
            return explanation, advice

    return None, None
