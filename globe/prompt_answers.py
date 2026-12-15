"""Ground the Prompt Agent's local writing in the journeys the traveler can see."""

import json
import re

from .config import get_model
from .ollama import OllamaError, post_json


MAX_ALTERNATIVES = 10
WRITING_SCHEMA = {
    "type": "object",
    "properties": {"explanation": {"type": "string"}, "advice": {"type": "string"}},
    "required": ["explanation", "advice"],
    "additionalProperties": False,
}
WRITING_INSTRUCTIONS = """Write a brief, conversational recommendation for a traveler in English.
Use ONLY the supplied facts. Copy each fact phrase exactly, without changing any words.
Write your own connecting words and punctuation. Plain text, no brackets or Markdown.
explanation: Start with the supplied opening. Join ALL the explanation phrases once in
one sentence. Put benefits before trade-offs. Do not invent extra comparisons.
advice: Write one or two helpful closing sentences using one or two of the supplied advice
clauses verbatim. Favor alternatives when useful. Introduce each with a fitting phrase such
as "If you prefer fewer changes, " or "For a quicker trip, " or "For your trip, ".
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


def _comparison(best: dict, other: dict | None) -> dict[str, str]:
    if other is None:
        return {"[only]": "is the only journey that meets all your requirements"}
    fare = best["total_cents"] - other["total_cents"]
    time = best["duration_minutes"] - other["duration_minutes"]
    changes = best["transfer_count"] - other["transfer_count"]
    facts = {}
    if fare:
        facts["[fare]"] = f"costs €{abs(fare) / 100:.2f} {'less' if fare < 0 else 'more'}"
    if time:
        facts["[time]"] = f"is {_duration(abs(time))} {'quicker' if time < 0 else 'longer'}"
    if changes:
        count = "one" if abs(changes) == 1 else str(abs(changes))
        unit = "transfer" if abs(changes) == 1 else "transfers"
        facts["[changes]"] = f"requires {count} {'fewer' if changes < 0 else 'extra'} {unit}"
    return facts or {"[tie]": "has the same fare, travel time and number of transfers"}


def _tips(routes: list[dict]) -> dict[str, str]:
    labels = ["the highlighted route", *(f"option {i}" for i in range(1, len(routes)))]
    tips = {}
    for key in ("duration_minutes", "total_cents", "transfer_count"):
        values = [route[key] for route in routes]
        value = min(values)
        if value == max(values):
            continue
        label = labels[values.index(value)]
        if key == "duration_minutes":
            tips["[quick]"] = f"{label} takes just {_duration(value)}, the shortest travel time shown"
        elif key == "total_cents":
            tips["[budget]"] = f"{label} has the lowest fare shown at €{value / 100:.2f}"
        else:
            detail = "is direct" if not value else f"has just {value} transfer{'s' if value != 1 else ''}"
            tips["[simple]"] = f"{label} {detail}, which may make the trip more comfortable"
    if not tips:
        legs = routes[0]["legs"]
        tips["[schedule]"] = (f"the highlighted route leaves {legs[0]['departure_stop']} "
                              f"at {legs[0]['departure_local'][11:16]}")
    # Keep the closing note short. Prefer a different journey when it has a benefit.
    ordered = sorted(tips, key=lambda key: (tips[key].startswith("the highlighted"), key == "[budget]"))
    return {key: tips[key] for key in ordered[:2]}


def _checked_text(text: str, facts: dict[str, str], *, explanation: bool) -> str:
    """Mask exact facts, then check what the model added around them."""
    if not isinstance(text, str) or not text.strip() or len(text) > 320 or "[" in text or "]" in text:
        raise ValueError
    original = text.strip()
    for key, phrase in facts.items():
        text = re.sub(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", key, text, flags=re.IGNORECASE)
    keys = re.findall(r"\[\w+\]", text)
    if not keys or len(set(keys)) != len(keys) or not set(keys).issubset(facts):
        raise ValueError
    if explanation and set(keys) != facts.keys():
        raise ValueError
    neutral = text.strip().lower().replace("’", "'")
    if explanation:
        opening = "this route" if "[only]" in facts else "compared with option 1, this route"
        if not neutral.startswith(opening + " "):
            raise ValueError
        neutral = neutral[len(opening):]
    allowed = set("and but also though although even while yet it does".split())
    cues = {
        "[quick]": "time quicker faster speed shortest saving",
        "[budget]": "money cost price budget fare cheaper lowest saving",
        "[simple]": "fewer changes transfers comfort simpler easier",
    }
    if not explanation:
        allowed.update("""i i'd you you'd if your for a an the this that trip journey choice
            would recommend suggest prefer consider keep in mind as so however instead
            on other hand is are may be worth considering want looking like care about
            matters more priority when comes travel""".split())
    for key in keys:
        before, neutral = neutral.split(key, 1)
        # A speed cue may only introduce the quickest journey, for example.
        words = re.sub(r"[.,!?\s]+", " ", before).split()
        if not set(words).issubset(allowed.union(cues.get(key, "").split())):
            raise ValueError
    if neutral.strip(" .!\n"):
        raise ValueError
    return original


def write_reply(best: dict, alternatives: list[dict]) -> tuple[str, str]:
    """Ask the configured Prompt Agent to compose both paragraphs in one local call."""
    comparison = _comparison(best, alternatives[0] if alternatives else None)
    tips = _tips([best, *alternatives])
    response = post_json("/api/chat", {
        "model": get_model("prompt_agent"), "stream": False, "think": False,
        "format": WRITING_SCHEMA, "options": {"temperature": 0},
        "messages": [
            {"role": "system", "content": WRITING_INSTRUCTIONS},
            {"role": "user", "content": json.dumps({
                "opening": "Compared with option 1, this route" if alternatives else "This route",
                "explanation": list(comparison.values()), "advice": list(tips.values()),
            }, ensure_ascii=False)},
        ],
    })
    try:
        result = json.loads(response["message"]["content"])
        if not isinstance(result, dict) or result.keys() != WRITING_SCHEMA["properties"].keys():
            raise ValueError
        return (_checked_text(result["explanation"], comparison, explanation=True),
                _checked_text(result["advice"], tips, explanation=False))
    except (KeyError, TypeError, ValueError) as error:
        raise OllamaError("The local Prompt Agent returned an unverifiable route explanation.") from error
