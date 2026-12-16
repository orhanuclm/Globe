"""Summarize one verified search. Never consult today's timetable or call a model."""

from collections import Counter, defaultdict

from .ranking_agent import Matches
from .route_agent import TripRequest


MODES = ("train", "bus", "flight", "ferry")
FARE_BAND_CENTS = 1000


def _counts() -> dict:
    return {"qualified": 0, "excluded": 0}


def _comparison(qualified: list[dict]) -> list[dict]:
    """Keep the cheapest journey on each path, including every connecting path."""
    best = {}
    for option in sorted(qualified, key=lambda j: (j["total_cents"], j["duration_minutes"], j["option_id"])):
        best.setdefault(option["route_id"], option)
    rows = []
    for option in best.values():
        rows.append({
            "option_id": option["option_id"], "route_id": option["route_id"],
            "via": [leg["destination"] for leg in option["legs"][:-1]],
            "total_cents": option["total_cents"], "duration_minutes": option["duration_minutes"],
        })
    # Direct first, then connecting paths in ascending fare order.
    return sorted(rows, key=lambda row: bool(row["via"]))


def summarize(trip: TripRequest, matches: Matches, ranking: dict | None) -> dict:
    """Count complete options once, distinct modes once per option, and every leg."""
    by_mode = {mode: _counts() for mode in MODES}
    legs_by_mode = dict.fromkeys(MODES, 0)
    by_length = defaultdict(_counts)
    reasons = Counter()
    options = []
    ranks = {j["option_id"]: j["rank"] for j in ranking["ranked_journeys"]} if ranking else {}
    for group, journeys in (("qualified", matches.qualifying_journeys), ("excluded", matches.rejected_journeys)):
        for journey in journeys:
            row = journey.model_dump()
            options.append({**row, "rank": ranks.get(journey.option_id), "qualified": group == "qualified"})
            by_length[len(journey.legs)][group] += 1
            modes = [leg["mode"] for leg in journey.legs]
            for mode in modes:
                legs_by_mode[mode] += 1
            for mode in set(modes):
                by_mode[mode][group] += 1
            reasons.update({reason["rule"] for reason in row.get("rejection_reasons", [])})

    options.sort(key=lambda j: (not j["qualified"], j["rank"] or 0))
    qualified = [j for j in options if j["qualified"]]
    bands = Counter(j["total_cents"] // FARE_BAND_CENTS for j in qualified if j["rank"] is not None)
    return {
        "run_id": trip.run_id, "request": trip.model_dump(mode="json"),
        "currency": matches.currency, "message": matches.message,
        "journeys": {"total": len(options), "qualified": len(qualified), "excluded": len(matches.rejected_journeys)},
        "by_mode": by_mode, "legs_by_mode": legs_by_mode,
        "by_leg_count": [{"legs": n, **by_length[n]} for n in range(1, max(by_length, default=0) + 1)],
        "rejection_counts": dict(reasons.most_common()),
        "diagnostic_counts": dict(Counter(d["reason"] for d in matches.diagnostics).most_common()),
        "ranking_available": ranking is not None,
        "best_option_id": ranking["best_option_id"] if ranking else None,
        "fare_distribution": [
            {"lower_cents": band * FARE_BAND_CENTS, "upper_cents": (band + 1) * FARE_BAND_CENTS,
             "count": bands[band]} for band in sorted(bands)
        ],
        "comparison": _comparison(qualified),
        "options": options,
    }
