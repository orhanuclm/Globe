"""Search, rank and answer a saved trip in independently retryable stages."""

import json
import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Path as PathParam
from pydantic import ValidationError

from .business_intelligence import summarize
from .ollama import OllamaError
from .prompt_agent import answer_routes, check_itinerary, describe_ranking, read_ranking
from .ranking_agent import Matches, rank_routes, read_inputs, validate_search
from .route_agent import TripRequest, read_request, search
from .search_files import write_json
from .timetable_api import RouteList, TimetableAPI, database_session


logger = logging.getLogger(__name__)
RunID = Annotated[str, PathParam(pattern=r"^[a-zA-Z0-9_-]{1,128}$")]


def _begin(database: Path, trip: TripRequest) -> None:
    with database_session(database, record=True) as db:
        inserted = db.execute("""
            INSERT INTO search_runs (run_id, travel_date, status) VALUES (?, ?, 'running')
            ON CONFLICT (run_id) DO NOTHING
        """, (trip.run_id, trip.travel_date.isoformat()))
        if not inserted.rowcount:
            raise HTTPException(409, "This run ID has already been used. Start a new trip.")


def _finish(database: Path, result: dict) -> None:
    """Commit both groups together. Ranks stay NULL until the ranking step."""
    run_id = result["run_id"]
    rejected = result["rejected_journeys"]
    reasons = {
        "by_option_id": {j["option_id"]: j["rejection_reasons"] for j in rejected},
        "diagnostics": result["diagnostics"],
    }
    with database_session(database, record=True) as db:
        for journey in result["qualifying_journeys"] + rejected:
            legs = journey["legs"]
            option = journey["option_id"]
            db.execute("""
                INSERT INTO journey_results
                    (run_id, option_id, route_id, departure_utc, arrival_utc, duration_minutes, total_cents)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (run_id, option, journey["route_id"], legs[0]["departure_utc"], legs[-1]["arrival_utc"],
                  journey["duration_minutes"], journey["total_cents"]))
            db.executemany("""
                INSERT INTO journey_legs (run_id, option_id, position, service_id) VALUES (?, ?, ?, ?)
            """, ((run_id, option, position, s["service_id"]) for position, s in enumerate(legs, 1)))
        db.execute("""
            UPDATE search_runs SET status='complete', completed_at=?, candidate_route_count=?, rejection_reasons=?
            WHERE run_id=?
        """, (datetime.now(UTC).isoformat(), result["candidate_route_count"], json.dumps(reasons), run_id))


def _check_search(db: sqlite3.Connection, trip: TripRequest, matches: Matches) -> dict:
    """Compare with this run's saved facts, including fares before any later edits."""
    row = db.execute("SELECT * FROM search_runs WHERE run_id=?", (trip.run_id,)).fetchone()
    if not row or row["status"] != "complete":
        raise HTTPException(409, "Complete the route search before ranking.")
    reasons = json.loads(row["rejection_reasons"])
    if (row["travel_date"] != trip.travel_date.isoformat()
            or reasons["by_option_id"] != {j.option_id: j.rejection_reasons for j in matches.rejected_journeys}
            or reasons["diagnostics"] != matches.diagnostics):
        raise HTTPException(409, "The saved request or exclusions disagree with the completed search.")

    journeys = matches.qualifying_journeys + matches.rejected_journeys
    records = {r["option_id"]: r for r in db.execute(
        "SELECT * FROM journey_results WHERE run_id=?", (trip.run_id,))}
    legs = {key: [] for key in records}
    for r in db.execute("""
        SELECT l.option_id, l.service_id, s.fare_cents, t.mode
        FROM journey_legs AS l JOIN search_services AS s USING (run_id, service_id)
        JOIN services AS t USING (service_id)
        WHERE l.run_id=? ORDER BY l.position
    """, (trip.run_id,)):
        legs[r["option_id"]].append((r["service_id"], r["fare_cents"], r["mode"]))
    if records.keys() != {j.option_id for j in journeys}:
        raise HTTPException(409, "The saved options disagree with the completed search.")
    for j in journeys:
        record = records[j.option_id]
        if (j.route_id != record["route_id"] or j.total_cents != record["total_cents"]
                or j.duration_minutes != record["duration_minutes"]
                or j.legs[0].get("departure_utc") != record["departure_utc"]
                or j.legs[-1].get("arrival_utc") != record["arrival_utc"]
                or [(s.get("service_id"), s.get("fare_cents"), s.get("mode")) for s in j.legs] != legs[j.option_id]):
            raise HTTPException(409, "A saved journey disagrees with the completed search.")
    return {key: r["rank"] for key, r in records.items() if r["rank"] is not None}


def _dashboard(directory: Path, database: Path) -> dict:
    """Only publish a ranking when the file and committed ranks describe the same options."""
    with database_session(database) as db:
        run = db.execute("SELECT * FROM search_runs WHERE run_id=?", (directory.name,)).fetchone()
        if not run:
            raise HTTPException(404, "Unknown search.")
        if run["status"] != "complete":
            raise HTTPException(409, "This search did not complete.")
        trip, matches = read_inputs(directory)
        validate_search(trip, matches)
        ranks = _check_search(db, trip, matches)
        services = db.execute("SELECT count(*) FROM search_services WHERE run_id=?", (trip.run_id,)).fetchone()[0]

    selected = json.loads((directory / "selected_routes.json").read_bytes())
    paths = RouteList.model_validate(selected)
    if (selected["run_id"] != trip.run_id or paths.date != trip.travel_date
            or len(paths.routes) != run["candidate_route_count"]):
        raise HTTPException(409, "The saved paths disagree with this search.")
    for journey in matches.qualifying_journeys + matches.rejected_journeys:
        check_itinerary(journey.model_dump())

    ranking = None
    path = directory / "routes_list.json"
    # A ranking file can appear just before SQLite commits. Keep showing the search until then.
    if ranks or (not matches.qualifying_journeys and path.exists()):
        ranking = read_ranking(path)
        ranked = ranking["ranked_journeys"]
        qualified = {j.option_id: j.model_dump() for j in matches.qualifying_journeys}
        if (ranks.keys() != qualified.keys() or ranks != {j["option_id"]: j["rank"] for j in ranked}
                or any(any(j.get(k) != v for k, v in qualified[j["option_id"]].items()) for j in ranked)):
            raise HTTPException(409, "The ranking disagrees with the completed search.")

    return {
        **summarize(trip, matches, ranking),
        "status": run["status"], "completed_at": run["completed_at"],
        "origin": paths.origin, "destination": paths.destination,
        "candidate_route_count": len(paths.routes), "services_retrieved": services,
    }


def _rank_run(directory: Path, database: Path) -> dict:
    trip, matches = read_inputs(directory)
    path = directory / "routes_list.json"
    with database_session(database) as db:
        _check_search(db, trip, matches)

    saved = None
    if path.exists():
        saved = json.loads(path.read_bytes())
        if not isinstance(saved, dict):
            raise HTTPException(409, "The saved ranking is invalid.")
    # Keep SQLite unlocked while the local model is running.
    result = rank_routes(trip, matches, saved=saved)
    result["message"] = describe_ranking(result)
    if saved is not None and saved != result:
        raise HTTPException(409, "The saved ranking conflicts with this search.")
    if read_inputs(directory) != (trip, matches):
        raise HTTPException(409, "The search changed during ranking. Start a new trip.")

    with database_session(database, record=True) as db:
        current = _check_search(db, trip, matches)
        ranks = {j["option_id"]: j["rank"] for j in result["ranked_journeys"]}
        if current and current != ranks:
            raise HTTPException(409, "This run already has different ranks.")
        if not current:
            db.executemany("UPDATE journey_results SET rank=? WHERE run_id=? AND option_id=?",
                           ((rank, trip.run_id, key) for key, rank in ranks.items()))
        # A failed write rolls back SQLite. A failed commit leaves a verified file for retry.
        if path.exists():
            if json.loads(path.read_bytes()) != result:
                raise HTTPException(409, "Another ranking was saved for this run.")
        else:
            write_json(path, result)
    return result


def search_router(runs_directory: Path, timetable: TimetableAPI) -> APIRouter:
    router = APIRouter(prefix="/api/runs", tags=["Search"])
    root = runs_directory.resolve()
    ranking_lock = Lock()
    ranking_runs = set()

    @router.get("/latest")
    def latest_search() -> dict:
        """Find the last completed route search, including one with no matches."""
        with database_session(timetable.database_path) as db:
            row = db.execute("""
                SELECT run_id, completed_at FROM search_runs
                WHERE status='complete' ORDER BY completed_at DESC, run_id DESC LIMIT 1
            """).fetchone()
        return dict(row) if row else {"run_id": None, "completed_at": None}

    @router.get("/{run_id}/results")
    def search_results(run_id: RunID) -> dict:
        """Read one dashboard without searching, running a model or writing any files."""
        directory = root / run_id
        files = ("request.json", "selected_routes.json", "matching_routes.json", "routes_list.json")
        if directory.resolve() != directory or any((directory / name).is_symlink() for name in files):
            raise HTTPException(422, "Choose a search inside the runs directory.")
        try:
            return _dashboard(directory, timetable.database_path)
        except FileNotFoundError as error:
            raise HTTPException(404, "This search is missing a saved result file.") from error
        except (ValueError, KeyError, TypeError) as error:
            raise HTTPException(409, "The saved search files are invalid or inconsistent.") from error
        except OSError as error:
            raise HTTPException(500, "Globe could not read this search.") from error

    @router.get("/{run_id}/answer")
    def answer_search(run_id: RunID) -> dict:
        """Ask the Prompt Agent to present this run's saved routes_list.json."""
        path = root / run_id / "routes_list.json"
        if path.resolve() != path:
            raise HTTPException(422, "Choose a ranking inside the runs directory.")
        try:
            return answer_routes(path)
        except FileNotFoundError as error:
            raise HTTPException(404, "Complete ranking first. This run has no routes_list.json.") from error
        except OllamaError as error:
            raise HTTPException(503, str(error)) from error
        except (ValidationError, KeyError, TypeError) as error:
            raise HTTPException(422, "Invalid journey details in routes_list.json.") from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except OSError as error:
            raise HTTPException(500, "Globe could not read routes_list.json.") from error

    @router.post("/{run_id}/rank")
    def rank_search(run_id: RunID) -> dict:
        """Verify and save a recommendation for an already completed search."""
        directory = root / run_id
        files = ("request.json", "matching_routes.json", "routes_list.json")
        if directory.resolve() != directory or any((directory / f).is_symlink() for f in files):
            raise HTTPException(422, "Choose a search inside the runs directory.")
        with ranking_lock:
            if run_id in ranking_runs:
                raise HTTPException(409, "This search is already being ranked.")
            ranking_runs.add(run_id)
        try:
            return _rank_run(directory, timetable.database_path)
        except FileNotFoundError as error:
            raise HTTPException(404, "Ranking needs request.json and matching_routes.json.") from error
        except OllamaError as error:
            raise HTTPException(503, str(error)) from error
        except ValidationError as error:
            raise HTTPException(422, "Invalid ranking input. " + error.errors()[0]["msg"]) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except OSError as error:
            raise HTTPException(500, "Globe could not read or save the ranking.") from error
        finally:
            with ranking_lock:
                ranking_runs.remove(run_id)

    @router.post("/{run_id}/search")
    def start_search(run_id: RunID) -> dict:
        """Check the saved request and return the Route Agent's unranked results."""
        directory = root / run_id
        path = directory / "request.json"
        if directory.resolve().parent != root or path.is_symlink():
            raise HTTPException(422, "Choose a request inside the runs directory.")
        try:
            trip = read_request(path)
        except FileNotFoundError as error:
            raise HTTPException(404, "No request.json exists for this run.") from error
        except ValidationError as error:
            problem = error.errors()[0]
            field = ".".join(map(str, problem["loc"]))
            raise HTTPException(422, f"Invalid request.json field {field}. {problem['msg']}") from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except OSError as error:
            raise HTTPException(500, "Could not read the saved request.") from error

        _begin(timetable.database_path, trip)
        try:
            result = search(trip, directory, timetable)
            _finish(timetable.database_path, result)
            return result
        except Exception as error:
            if isinstance(error, HTTPException):
                detail = error.detail
            else:
                logger.exception("Could not complete route search %s", run_id)
                detail = "Globe could not build or save the route results."
            with database_session(timetable.database_path, record=True) as db:
                db.execute("""
                    UPDATE search_runs SET status='failed', completed_at=?, rejection_reasons=? WHERE run_id=?
                """, (datetime.now(UTC).isoformat(), json.dumps({"error": detail}), run_id))
            if isinstance(error, HTTPException):
                raise
            raise HTTPException(500, detail) from error

    @router.post("/{run_id}/repeat")
    def repeat_search(run_id: RunID) -> dict:
        """Recheck the original trip with current fares under a fresh ID. Ranking is a separate step."""
        source = root / run_id / "prompts_request.json"
        if source.resolve() != source:
            raise HTTPException(422, "Choose a search inside the runs directory.")
        previous = search_results(run_id)
        new_id = uuid4().hex
        directory = root / new_id
        request = {**previous["request"], "run_id": new_id}
        try:
            prompt = json.loads(source.read_bytes()) if source.exists() else None
            directory.mkdir()
            if prompt is not None:
                write_json(directory / source.name, prompt)
            write_json(directory / "request.json", request)
        except (OSError, ValueError) as error:
            raise HTTPException(500, "Globe could not copy the trip for a new search.") from error
        return {"run_id": new_id, "trip": prompt, "request": request, "routes": start_search(new_id)}

    return router
