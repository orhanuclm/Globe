"""Run a saved trip through the Route Agent and record its unranked journeys."""

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path as PathParam
from pydantic import ValidationError

from .route_agent import TripRequest, read_request, search
from .timetable_api import TimetableAPI, database_session


logger = logging.getLogger(__name__)


def _begin(database: Path, trip: TripRequest) -> None:
    with database_session(database, record=True) as db:
        inserted = db.execute("""
            INSERT INTO search_runs (run_id, travel_date, status) VALUES (?, ?, 'running')
            ON CONFLICT (run_id) DO NOTHING
        """, (trip.run_id, trip.travel_date.isoformat()))
        if not inserted.rowcount:
            raise HTTPException(409, "This run ID has already been used. Start a new trip.")


def _finish(database: Path, result: dict) -> None:
    """Commit both groups together. All rank fields stay NULL until ranking exists."""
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


def search_router(runs_directory: Path, timetable: TimetableAPI) -> APIRouter:
    router = APIRouter(prefix="/api/runs", tags=["Search"])
    root = runs_directory.resolve()

    @router.post("/{run_id}/search")
    def start_search(run_id: Annotated[str, PathParam(pattern=r"^[a-zA-Z0-9_-]{1,128}$")]) -> dict:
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

    return router
