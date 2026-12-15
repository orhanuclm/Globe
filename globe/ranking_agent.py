"""Rank qualifying journeys by priority and select one weighted recommendation."""

import json
import tomllib
from fractions import Fraction
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .config import get_model
from .ollama import OllamaError, post_json
from .route_agent import TripRequest, read_request


WEIGHTS_PATH = Path(__file__).resolve().parent.parent / "ranking_weights.toml"
DEFAULT_ORDER = ("shortest_duration", "fewest_transfers", "lowest_fare")
# Gemma can confuse the winner with a different journey in a long list.
MODEL_GROUP_SIZE = 9


class Weights(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, frozen=True)

    first: float = Field(gt=0)
    second: float = Field(gt=0)
    third: float = Field(gt=0)
    euros_per_point: float = Field(gt=0)
    minutes_per_point: float = Field(gt=0)
    fare_first_minutes_per_point: float | None = Field(default=None, gt=0)
    transfer_growth: float = Field(ge=0)

    def score(self, journey: dict, order: list[str]) -> Fraction:
        """Use exact decimal ratios so a rounding error cannot decide a tie."""
        transfers = len(journey["legs"]) - 1
        extra = max(0, transfers - 2)
        minutes_per_point = self.minutes_per_point
        if order[0] == "lowest_fare" and self.fare_first_minutes_per_point is not None:
            minutes_per_point = self.fare_first_minutes_per_point
        points = {
            "lowest_fare": journey["total_cents"] / (100 * Fraction(str(self.euros_per_point))),
            "shortest_duration": journey["duration_minutes"] / Fraction(str(minutes_per_point)),
            "fewest_transfers": 1 + transfers + Fraction(str(self.transfer_growth)) * extra * (extra + 1) / 2,
        }
        multipliers = (self.first, self.second, self.third)
        total = sum(Fraction(str(w)) * points[key] for w, key in zip(multipliers, order, strict=True))
        try:
            float(total)
        except OverflowError as error:
            raise ValueError("The weights in ranking_weights.toml produce a score too large to display.") from error
        return total


def load_weights() -> Weights:
    try:
        with WEIGHTS_PATH.open("rb") as source:
            return Weights.model_validate(tomllib.load(source))
    except (OSError, ValueError) as error:
        raise ValueError(f"Check ranking_weights.toml. {error}") from error


class Journey(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")
    option_id: str = Field(min_length=1)
    route_id: str = Field(min_length=1)
    total_cents: int = Field(ge=0)
    duration_minutes: int = Field(gt=0)
    legs: list[dict] = Field(min_length=1)


class RejectedJourney(Journey):
    rejection_reasons: list[dict] = Field(min_length=1)


class Matches(BaseModel):
    model_config = ConfigDict(strict=True)
    run_id: str
    request_hash: str | None = None
    currency: str
    qualifying_journeys: list[Journey]
    rejected_journeys: list[RejectedJourney]
    diagnostics: list[dict]
    message: str
    suggestion: dict | None = None


def read_inputs(directory: Path) -> tuple[TripRequest, Matches]:
    trip = read_request(directory / "request.json")
    matches = Matches.model_validate_json((directory / "matching_routes.json").read_bytes())
    return trip, matches


def _validate_search(trip: TripRequest, matches: Matches) -> None:
    if matches.run_id != trip.run_id:
        raise ValueError("The matching routes belong to a different run.")
    if matches.request_hash is not None and matches.request_hash != trip.fingerprint():
        raise ValueError("The request changed after the search. Start a new trip.")
    journeys = matches.qualifying_journeys + matches.rejected_journeys
    if len({j.option_id for j in journeys}) != len(journeys):
        raise ValueError("Each journey must have a unique option_id.")
    if any(hasattr(j, "rejection_reasons") for j in matches.qualifying_journeys):
        raise ValueError("A qualifying journey has rejection reasons.")


def priority_order(preferences: list[str]) -> list[str]:
    return list(dict.fromkeys([*preferences, *DEFAULT_ORDER]))


class Decision(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    ordered_option_ids: list[int]
    best_option_id: int


INSTRUCTIONS = (
    "Copy ordered_option_ids from the input unchanged. The scores are a separate competition. "
    "Find the id with the least points and give this id as best_option_id."
)


def _ask_model(model: str, scores: list[Fraction]) -> Decision:
    options = {
        "ordered_option_ids": list(range(1, len(scores) + 1)),
        "scores": [{"id": i, "points": float(score)} for i, score in enumerate(scores, 1)],
    }
    response = post_json("/api/chat", {
        "model": model, "stream": False, "think": False,
        "options": {"temperature": 0},
        "format": Decision.model_json_schema(),
        "messages": [
            {"role": "system", "content": INSTRUCTIONS},
            {"role": "user", "content": json.dumps(options)},
        ],
    })
    try:
        return Decision.model_validate_json(response["message"]["content"])
    except (KeyError, TypeError, ValidationError) as error:
        raise OllamaError("The local model returned an invalid ranking.") from error


def _choose_best(scores: list[Fraction]) -> int:
    """Keep the original indices through each round, including the tie-break order."""
    model = get_model("ranking_agent")
    candidates = list(range(len(scores)))
    while True:
        winners = []
        for start in range(0, len(candidates), MODEL_GROUP_SIZE):
            group = candidates[start:start + MODEL_GROUP_SIZE]
            decision = _ask_model(model, [scores[i] for i in group])
            if decision.ordered_option_ids != list(range(1, len(group) + 1)):
                raise OllamaError("The local ranking omitted, duplicated or misordered a journey.")
            if not 1 <= decision.best_option_id <= len(group):
                raise OllamaError("The local model selected an unknown journey.")
            winner = group[decision.best_option_id - 1]
            if winner != min(group, key=scores.__getitem__):
                raise OllamaError("The local recommendation did not match the weighted scores.")
            winners.append(winner)
        if len(winners) == 1:
            return winners[0]
        candidates = winners


def _values(journey: dict, order: list[str]) -> list[int]:
    facts = {
        "shortest_duration": journey["duration_minutes"],
        "fewest_transfers": len(journey["legs"]) - 1,
        "lowest_fare": journey["total_cents"],
    }
    return [facts[key] for key in order]


def rank_routes(trip: TripRequest, matches: Matches, *, saved: dict | None = None) -> dict:
    """Recheck a saved result with its original weights, or ask the local ranking model."""
    _validate_search(trip, matches)
    order = priority_order(trip.preferences)
    result = {
        "run_id": trip.run_id, "currency": matches.currency,
        "preferences": trip.preferences, "priority_order": order,
        "ranked_journeys": [], "best_option_id": None, "recommendation": None, "no_match": None,
    }
    if not matches.qualifying_journeys:
        result["no_match"] = {
            "message": matches.message, "diagnostics": matches.diagnostics,
            "by_option_id": {j.option_id: j.rejection_reasons for j in matches.rejected_journeys},
            "suggestion": matches.suggestion,
        }
        return result

    weights = load_weights() if saved is None else Weights.model_validate(saved.get("weights"))
    # Older saved runs have only minutes_per_point. Keep their original scores and file shape.
    result["weights"] = weights.model_dump(exclude_none=True)
    # Short local references avoid asking a small model to transcribe long hashes.
    journeys = sorted((j.model_dump() for j in matches.qualifying_journeys), key=lambda j: _values(j, order))
    scores = [weights.score(j, order) for j in journeys]
    best = _choose_best(scores) if saved is None else scores.index(min(scores))

    ranked = [
        {**j, "rank": i + 1, "transfer_count": len(j["legs"]) - 1, "score": float(scores[i])}
        for i, j in enumerate(journeys)
    ]
    result["ranked_journeys"] = ranked
    result["best_option_id"] = journeys[best]["option_id"]
    winner = ranked[best]
    other = next((j for j in ranked if j is not winner), None)
    result["recommendation"] = {
        "score": winner["score"],
        "compared_with": other["option_id"] if other else None,
        "difference": {
            key: winner[key] - other[key] for key in ("total_cents", "duration_minutes", "transfer_count")
        } if other else None,
    }
    return result
