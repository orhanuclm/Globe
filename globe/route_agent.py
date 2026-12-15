"""Build journeys from dated services and check every hard requirement in Python."""

import hashlib
import operator
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .dates import CLOCK_PATTERN, GlobeDate, format_date
from .search_files import write_json
from .timetable_api import Lookup, Route, RouteList, Service, Stop, Timetable, TimetableAPI


class RequestFields(BaseModel):
    # Unknown restrictions must never be silently discarded.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


Name = Annotated[str, Field(min_length=1, max_length=100)]
Mode = Literal["train", "bus", "flight", "ferry", "car", "metro", "tram"]


class Place(RequestFields):
    city: Name
    stop: Name | None = None


class TimeConstraint(RequestFields):
    event: Literal["departure", "arrival"]
    relation: Literal["at", "by", "before", "after", "at_or_after"]
    time: str = Field(pattern=CLOCK_PATTERN)

    def difference(self, day: date, local: datetime) -> int:
        """Compare dated local minutes. Tomorrow morning misses today's deadline."""
        hour, minute = map(int, self.time.split(":"))
        return (local.date() - day).days * 1440 + (local.hour - hour) * 60 + local.minute - minute


class Restrictions(RequestFields):
    allowed_modes: list[Mode] = Field(default_factory=list)
    excluded_modes: list[Mode] = Field(default_factory=list)
    required_modes: list[Mode] = Field(default_factory=list)
    via: list[Name] = Field(default_factory=list)


class TripRequest(RequestFields):
    run_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")
    origin: Place
    destination: Place
    travel_date: GlobeDate
    time_constraints: list[TimeConstraint]
    restrictions: Restrictions
    preferences: list[Literal["lowest_fare", "shortest_duration", "fewest_transfers"]]

    def fingerprint(self) -> str:
        """Bind a completed search to the original request, including its restrictions."""
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


def read_request(path: Path) -> TripRequest:
    trip = TripRequest.model_validate_json(path.read_bytes())
    if path.name != "request.json" or trip.run_id != path.parent.name:
        raise ValueError("The run_id in request.json must match its folder.")
    return trip


def _rejections(rules: Restrictions, services: list[Service], intermediate: list[str]) -> list[dict]:
    modes = [s.mode for s in services]
    failures = []

    def reject(rule: str, actual: list[str]) -> None:
        failures.append({"rule": rule, "required": getattr(rules, rule), "actual": actual})

    if rules.allowed_modes and not set(modes).issubset(rules.allowed_modes):
        reject("allowed_modes", modes)
    if set(modes).intersection(rules.excluded_modes):
        reject("excluded_modes", modes)
    if not set(rules.required_modes).issubset(modes):
        reject("required_modes", modes)
    # Each successful match advances the iterator beyond that city.
    remaining = iter(intermediate)
    if any(city not in remaining for city in rules.via):
        reject("via", intermediate)
    return failures


def _journey(route: Route, services: list[Service], stops: dict[str, Stop]) -> dict:
    first, last = services[0], services[-1]
    ids = "\n".join(s.service_id for s in services)
    return {
        "option_id": hashlib.sha256(ids.encode()).hexdigest()[:24],
        "route_id": route.route_id,
        "legs": [
            {
                **s.model_dump(mode="json"),
                "departure_stop": stops[s.departure_stop_id].name,
                "arrival_stop": stops[s.arrival_stop_id].name,
                "origin": leg.origin, "destination": leg.destination,
            }
            for leg, s in zip(route.legs, services, strict=True)
        ],
        "duration_minutes": (last.arrival_utc - first.departure_utc) // timedelta(minutes=1),
        "total_cents": sum(s.fare_cents for s in services),
    }


def _same_stop(requested: str | None, actual: str) -> bool:
    return requested is None or " ".join(requested.casefold().split()) == actual.casefold()


def _connections(route: Route, first: list[Service], by_connection: dict[str, list[Service]],
                 transfers: dict[tuple[str, str], int], diagnostics: list[dict]):
    """Extend every viable partial trip by one leg. A bad change ends only that branch."""
    partial = [[service] for service in first]
    for leg in route.legs[1:]:
        following = []
        departures = by_connection[leg.connection_id]
        if not departures:
            diagnostics.append({"reason": "missing_services", "connection_id": leg.connection_id})
            return
        for chain in partial:
            previous = chain[-1]
            for onward in departures:
                minimum = transfers.get((previous.arrival_stop_id, onward.departure_stop_id))
                wait = (onward.departure_utc - previous.arrival_utc) // timedelta(minutes=1)
                if minimum is not None and wait >= minimum:
                    following.append([*chain, onward])
                else:
                    diagnostics.append({
                        "reason": "missing_transfer_rule" if minimum is None else "insufficient_transfer",
                        "route_id": route.route_id,
                        "arrival_service_id": previous.service_id, "onward_service_id": onward.service_id,
                        "available_minutes": wait, "minimum_minutes": minimum,
                    })
        partial = following
        if not partial:
            return
    yield from partial


_RELATIONS = {"at": operator.eq, "by": operator.le, "before": operator.lt,
              "after": operator.gt, "at_or_after": operator.ge}


def _time_misses(trip: TripRequest, services: list[Service]) -> list[dict]:
    times = {"departure": services[0].departure_local, "arrival": services[-1].arrival_local}
    misses = []
    for condition in trip.time_constraints:
        actual = times[condition.event]
        delta = condition.difference(trip.travel_date, actual)
        if not _RELATIONS[condition.relation](delta, 0):
            misses.append({
                **condition.model_dump(), "actual": actual.isoformat(), "difference_minutes": delta,
            })
    return misses


def _explain(trip: TripRequest, paths: RouteList, count: int, suggestion: dict | None,
             rejected: list[dict]) -> str:
    if count == 1:
        return "One journey meets all your requirements."
    if count:
        return f"{count} journeys meet all your requirements."
    if paths.reason == "no_pre_made_path":
        return "The timetable has no saved path between these cities."
    if paths.reason == "no_departures":
        return "No services start these paths on your travel date."
    if suggestion:
        event = suggestion["event"]
        actual = suggestion["actual"][11:16]
        return (f"No journey meets all your requirements with {event} at {suggestion['time']}. "
                f"The closest same-day {event} is at {actual}.")
    exact = [f"{c.event} at {c.time}" for c in trip.time_constraints if c.relation == "at"]
    if exact:
        return (f"No journey meets all your requirements with {' and '.join(exact)}. "
                "There is no same-day alternative that meets the other requirements.")
    if rejected:
        return "Every journey that fits the timetable fails a travel mode or intermediate city requirement."
    return "No journey fits the requested stops, times and minimum transfer times."


def match_routes(trip: TripRequest, paths: RouteList, table: Timetable) -> dict:
    by_connection = defaultdict(list)
    for service in table.services:
        by_connection[service.connection_id].append(service)
    stops = {stop.stop_id: stop for stop in table.stops}
    transfers = {(t.arrival_stop_id, t.onward_stop_id): t.minimum_minutes for t in table.transfers}

    qualifying, rejected, diagnostics = [], [], []
    suggestion = None
    if paths.reason:
        diagnostics.append({"reason": paths.reason})
    for route in paths.routes:
        intermediate = [leg.destination for leg in route.legs[:-1]]
        first = []
        for service in by_connection[route.legs[0].connection_id]:
            if service.departure_local.date() != trip.travel_date:
                continue
            origin = stops[service.departure_stop_id].name
            if _same_stop(trip.origin.stop, origin):
                first.append(service)
            else:
                diagnostics.append({"reason": "origin_stop", "service_id": service.service_id,
                                    "required": trip.origin.stop, "actual": origin})

        for services in _connections(route, first, by_connection, transfers, diagnostics):
            last = services[-1]
            destination = stops[last.arrival_stop_id].name
            if not _same_stop(trip.destination.stop, destination):
                diagnostics.append({"reason": "destination_stop", "service_id": last.service_id,
                                    "required": trip.destination.stop, "actual": destination})
                continue

            misses = _time_misses(trip, services)
            if misses:
                diagnostics.append({"reason": "time_mismatch", "conditions": misses,
                                    "service_ids": [s.service_id for s in services]})
                # An alternative may change one exact time only. Never count it as a match.
                miss = misses[0]
                if qualifying or len(misses) != 1 or miss["relation"] != "at":
                    continue
                if datetime.fromisoformat(miss["actual"]).date() != trip.travel_date:
                    continue
                if _rejections(trip.restrictions, services, intermediate):
                    continue
                if suggestion is None or abs(miss["difference_minutes"]) < abs(suggestion["difference_minutes"]):
                    suggestion = {**miss, "journey": _journey(route, services, stops)}
                continue

            journey = _journey(route, services, stops)
            failures = _rejections(trip.restrictions, services, intermediate)
            if failures:
                rejected.append({**journey, "rejection_reasons": failures})
            else:
                qualifying.append(journey)

    if qualifying:
        suggestion = None
    return {
        "run_id": trip.run_id, "candidate_route_count": len(paths.routes),
        "start_date": format_date(table.start_date), "end_date": format_date(table.end_date),
        "services_retrieved": len(table.services), "currency": table.currency,
        "qualifying_journeys": qualifying, "rejected_journeys": rejected,
        "diagnostics": diagnostics, "suggestion": suggestion,
        "message": _explain(trip, paths, len(qualifying), suggestion, rejected),
    }


def search(trip: TripRequest, directory: Path, api: TimetableAPI) -> dict:
    """Use the local FastAPI handlers in process. Only the API accesses SQLite."""
    request_hash = trip.fingerprint()
    day = trip.travel_date
    paths = api.routes(trip.origin.city, trip.destination.city, day)
    write_json(directory / "selected_routes.json", {"run_id": trip.run_id, **paths.model_dump(mode="json")})

    if paths.connection_ids:
        deadline = any(c.event == "arrival" and c.relation in ("at", "by", "before")
                       for c in trip.time_constraints)
        end = day
        if not deadline and any(len(route.legs) > 1 for route in paths.routes):
            end = min(day + timedelta(days=1), api.health().last_date)
        table = api.timetable(Lookup(run_id=trip.run_id, connection_ids=paths.connection_ids,
                                    start_date=day, end_date=end))
        if trip.restrictions.via:
            trip = trip.model_copy(deep=True)
            trip.restrictions.via = api.city_names(trip.restrictions.via)
    else:
        table = Timetable(run_id=trip.run_id, start_date=day, end_date=day, services=[], stops=[], transfers=[])

    result = match_routes(trip, paths, table)
    result["request_hash"] = request_hash
    write_json(directory / "matching_routes.json", result)
    return result
