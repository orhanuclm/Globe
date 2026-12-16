"""Local timetable lookups for the Route Agent and the FastAPI demonstration."""

import logging
import sqlite3
from contextlib import closing, contextmanager
from datetime import date as Date, datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from .database import connect
from .dates import GlobeDate, format_date


logger = logging.getLogger(__name__)


class Health(BaseModel):
    status: str
    cities: int
    routes: int
    services: int
    first_date: GlobeDate
    last_date: GlobeDate


class Leg(BaseModel):
    position: int
    connection_id: str
    origin: str
    destination: str
    departures_on_date: int


class Route(BaseModel):
    route_id: str
    legs: list[Leg]


class RouteList(BaseModel):
    origin: str
    destination: str
    date: GlobeDate
    routes: list[Route]
    connection_ids: list[str]
    reason: str | None = None


class Lookup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_ids: list[str] = Field(min_length=1, max_length=200)
    start_date: GlobeDate
    end_date: GlobeDate | None = Field(default=None, description="Last local departure date, inclusive.")
    run_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,128}$",
                               description="Omit for a read-only preview.")


class Service(BaseModel):
    service_id: str
    connection_id: str
    mode: str
    departure_stop_id: str
    arrival_stop_id: str
    departure_utc: datetime
    arrival_utc: datetime
    departure_local: datetime
    arrival_local: datetime
    fare_cents: int


class Stop(BaseModel):
    stop_id: str
    city_id: str
    city: str
    name: str
    kind: str


class Transfer(BaseModel):
    arrival_stop_id: str
    onward_stop_id: str
    minimum_minutes: int


class Timetable(BaseModel):
    run_id: str | None
    start_date: GlobeDate
    end_date: GlobeDate
    currency: str = "EUR"
    services: list[Service]
    stops: list[Stop]
    transfers: list[Transfer]


class FareUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    fare_cents: int = Field(ge=0, le=2**53 - 1)
    previous_cents: int | None = Field(default=None, ge=0)


@contextmanager
def database_session(path: Path, *, record: bool = False):
    """Keep the connection and transaction on the request's worker thread."""
    try:
        with closing(connect(path, read_only=not record)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE" if record else "BEGIN")
            yield db
    except sqlite3.Error as error:
        logger.exception("Could not access the local timetable.")
        raise HTTPException(503, "Globe cannot access its SQLite timetable. Check the database file.") from error


def _coverage(db: sqlite3.Connection) -> tuple[Date, Date]:
    first, last = db.execute("""
        SELECT min(departure_local), max(departure_local) FROM services
    """).fetchone()
    if first is None:
        raise HTTPException(503, "Globe's timetable has no departures.")
    return Date.fromisoformat(first[:10]), Date.fromisoformat(last[:10])


def _check_dates(db: sqlite3.Connection, start: Date, end: Date) -> None:
    first, last = _coverage(db)
    if start < first or end > last:
        raise HTTPException(422, f"Departures are available from {format_date(first)} through {format_date(last)}.")


def _city(db: sqlite3.Connection, name: str) -> sqlite3.Row:
    alias = " ".join(name.split()).casefold()
    if not alias:
        raise HTTPException(422, "Enter a city name.")
    city = db.execute("""
        SELECT city_id, name FROM city_aliases JOIN cities USING (city_id) WHERE alias = ?
    """, (alias,)).fetchone()
    if city is None:
        raise HTTPException(404, f"Unknown timetable city: {name}")
    return city


def _paths(db: sqlite3.Connection, origin: str, destination: str, day: Date) -> RouteList:
    source, target = _city(db, origin), _city(db, destination)
    if source["city_id"] == target["city_id"]:
        raise HTTPException(422, "Choose two different cities.")

    rows = db.execute("""
        SELECT r.route_id, l.position, l.connection_id, a.name AS origin, b.name AS destination,
               (SELECT count(*) FROM services s WHERE s.connection_id = l.connection_id
                  AND s.departure_local >= :day AND s.departure_local < date(:day, '+1 day')
               ) AS departures_on_date
        FROM routes r
        JOIN route_legs l USING (route_id)
        JOIN connections c USING (connection_id)
        JOIN cities a ON a.city_id = c.origin_id
        JOIN cities b ON b.city_id = c.destination_id
        WHERE r.origin_id = :origin AND r.destination_id = :destination
        ORDER BY r.route_id, l.position
    """, {"origin": source["city_id"], "destination": target["city_id"], "day": day.isoformat()})
    paths: dict[str, list[Leg]] = {}
    for row in rows:
        fields = dict(row)
        route_id = fields.pop("route_id")
        paths.setdefault(route_id, []).append(Leg(**fields))

    # A later leg may depart after midnight. Only the first must start on this date.
    routes = [Route(route_id=key, legs=legs) for key, legs in paths.items() if legs[0].departures_on_date]
    reason = None
    if not routes:
        _check_dates(db, day, day)
        reason = "no_departures" if paths else "no_pre_made_path"
    return RouteList(
        origin=source["name"], destination=target["name"], date=day, routes=routes, reason=reason,
        connection_ids=list(dict.fromkeys(leg.connection_id for route in routes for leg in route.legs)),
    )


def _services(db: sqlite3.Connection, lookup: Lookup, end: Date) -> list[Service]:
    ids = list(dict.fromkeys(code.strip().upper() for code in lookup.connection_ids))
    placeholders = ",".join("?" for _ in ids)
    known = {row[0] for row in db.execute(
        f"SELECT connection_id FROM connections WHERE connection_id IN ({placeholders})", ids
    )}
    for code in ids:
        if code not in known:
            raise HTTPException(404, f"Unknown timetable connection: {code}")
    rows = db.execute(f"""
        SELECT s.service_id, s.connection_id, s.mode, s.departure_stop_id, s.arrival_stop_id,
               s.departure_utc, s.arrival_utc, s.departure_local, s.arrival_local,
               coalesce(saved.fare_cents, s.fare_cents) AS fare_cents
        FROM services s LEFT JOIN search_services saved
          ON saved.run_id = ? AND saved.service_id = s.service_id
        WHERE s.connection_id IN ({placeholders})
          AND s.departure_local >= ? AND s.departure_local < date(?, '+1 day')
        ORDER BY s.departure_utc, s.service_id
    """, (lookup.run_id, *ids, lookup.start_date.isoformat(), end.isoformat()))
    return [Service(**dict(row)) for row in rows]


def _record_lookup(db: sqlite3.Connection, run_id: str, start: Date, services: list[Service]) -> None:
    # The first tracked lookup starts a run. Repeated reads keep its original fares.
    db.execute("""
        INSERT INTO search_runs (run_id, travel_date, status) VALUES (?, ?, 'running')
        ON CONFLICT (run_id) DO NOTHING
    """, (run_id, start.isoformat()))
    run = db.execute("SELECT status, travel_date FROM search_runs WHERE run_id = ?", (run_id,)).fetchone()
    if run["status"] != "running" or start.isoformat() < run["travel_date"]:
        raise HTTPException(409, "This search is closed or starts after the requested date. Use a new run ID.")
    db.executemany("""
        INSERT INTO search_services (run_id, service_id, fare_cents) VALUES (?, ?, ?)
        ON CONFLICT (run_id, service_id) DO NOTHING
    """, ((run_id, service.service_id, service.fare_cents) for service in services))


class TimetableAPI:
    """Share the registered FastAPI handlers with searches in this same server."""

    def __init__(self, database_path: Path):
        self.database_path = database_path
        self.router = APIRouter(prefix="/api", tags=["Timetable"])
        self.router.add_api_route("/health", self.health, methods=["GET"])
        self.router.add_api_route("/routes", self.routes, methods=["GET"])
        self.router.add_api_route("/timetable/lookup", self.timetable, methods=["POST"])
        self.router.add_api_route("/services/{service_id}/fare", self.update_fare, methods=["PATCH"])

    def update_fare(self, service_id: str, change: FareUpdate) -> dict:
        """Change one fictional departure for future searches. Saved fares remain intact."""
        with database_session(self.database_path, record=True) as db:
            row = db.execute("SELECT fare_cents FROM services WHERE service_id=?", (service_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Unknown departure.")
            if change.previous_cents is not None and row["fare_cents"] != change.previous_cents:
                raise HTTPException(409, "This fare has already changed. Repeat the trip to load current fares.")
            db.execute("UPDATE services SET fare_cents=? WHERE service_id=?", (change.fare_cents, service_id))
        return {"service_id": service_id, "fare_cents": change.fare_cents}

    def health(self) -> Health:
        """Check the existing SQLite file and report its departure dates."""
        with database_session(self.database_path) as db:
            first, last = _coverage(db)
            return Health(
                status="ok", first_date=first, last_date=last,
                cities=db.execute("SELECT count(*) FROM cities").fetchone()[0],
                routes=db.execute("SELECT count(*) FROM routes").fetchone()[0],
                services=db.execute("SELECT count(*) FROM services").fetchone()[0],
            )

    def routes(self, origin: Annotated[str, Query(max_length=100)], destination: Annotated[str, Query(max_length=100)],
               date: GlobeDate) -> RouteList:
        """Find pre-made paths and their ordered connections before filtering by mode or fare."""
        with database_session(self.database_path) as db:
            return _paths(db, origin, destination, date)

    def city_names(self, names: list[str]) -> list[str]:
        """Resolve required intermediate cities using the same aliases as the endpoints."""
        with database_session(self.database_path) as db:
            return [_city(db, name)["name"] for name in names]

    def timetable(self, lookup: Lookup) -> Timetable:
        """Fetch all modes, stops and change times. Supply a run ID to record retrieved services."""
        end = lookup.end_date or lookup.start_date
        if end < lookup.start_date:
            raise HTTPException(422, "The end date must be on or after the start date.")
        with database_session(self.database_path, record=lookup.run_id is not None) as db:
            _check_dates(db, lookup.start_date, end)
            services = _services(db, lookup, end)
            arrivals = {s.arrival_stop_id for s in services}
            departures = {s.departure_stop_id for s in services}
            stops = [
                Stop(**dict(row)) for row in db.execute("""
                    SELECT s.stop_id, s.city_id, c.name AS city, s.name, s.kind
                    FROM stops s JOIN cities c USING (city_id) ORDER BY s.stop_id
                """) if row["stop_id"] in arrivals or row["stop_id"] in departures
            ]
            transfers = [
                Transfer(**dict(row)) for row in db.execute("""
                    SELECT * FROM transfers ORDER BY arrival_stop_id, onward_stop_id
                """) if row["arrival_stop_id"] in arrivals and row["onward_stop_id"] in departures
            ]
            if lookup.run_id is not None:
                _record_lookup(db, lookup.run_id, lookup.start_date, services)
            return Timetable(run_id=lookup.run_id, start_date=lookup.start_date, end_date=end,
                             services=services, stops=stops, transfers=transfers)
