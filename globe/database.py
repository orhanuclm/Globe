"""Build Globe's local SQLite database. Run with python -m globe.database."""

import argparse
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise, product
from pathlib import Path
from zoneinfo import ZoneInfo

from .dates import format_date, parse_date
from .mock_network import CITIES, LINKS, VIA_PATHS, departures


SCHEMA = Path(__file__).with_name("schema.sql")
DEFAULT_DATABASE = SCHEMA.parent.parent / "data" / "globe.sqlite3"
DEFAULT_START = date(2026, 12, 12)
DEFAULT_DAYS = 185
STOP_KINDS = {"train": "station", "bus": "bus_stop", "flight": "airport", "ferry": "port"}
Links = dict[str, tuple[str, int, int]]


def connect(path: Path, *, read_only: bool = False) -> sqlite3.Connection:
    """Open an existing file. SQLite needs foreign keys enabled on each connection."""
    mode = "ro" if read_only else "rw"
    db = sqlite3.connect(path.resolve().as_uri() + f"?mode={mode}", uri=True)
    db.execute("PRAGMA foreign_keys = ON")
    return db


def transfer_minutes(arrival: str, onward: str) -> int:
    """Fictional minimums include changing terminals or crossing town."""
    if arrival == onward:
        return {"train": 20, "bus": 15, "flight": 60, "ferry": 30}[arrival]
    if "flight" in (arrival, onward):
        return 90
    if "ferry" in (arrival, onward):
        return 60
    return 45


def add_cities(db: sqlite3.Connection, links: Links, start: date) -> None:
    modes = {code: set() for code in CITIES}
    for link, spec in links.items():
        link_modes = {trip.mode for trip in departures(link, *spec, start)}
        for code in link.split("-"):
            modes[code].update(link_modes)

    for code, city in CITIES.items():
        db.execute("INSERT INTO cities VALUES (?, ?, ?, ?)", (code, city.name, city.country, city.zone))
        for alias in (code, city.name, *city.aliases):
            db.execute("INSERT INTO city_aliases VALUES (?, ?)", (alias.casefold(), code))
        names = {
            "train": city.station, "bus": f"{city.name} Coach Station",
            "flight": f"{city.name} Airport", "ferry": f"{city.name} Port",
        }
        for mode in sorted(modes[code]):
            db.execute("INSERT INTO stops VALUES (?, ?, ?, ?)",
                       (f"{code}-{mode}", code, names[mode], STOP_KINDS[mode]))
        for arrival, onward in product(sorted(modes[code]), repeat=2):
            db.execute("INSERT INTO transfers VALUES (?, ?, ?)",
                       (f"{code}-{arrival}", f"{code}-{onward}", transfer_minutes(arrival, onward)))


def add_paths(db: sqlite3.Connection, links: Links) -> None:
    for link in links:
        db.execute("INSERT INTO connections VALUES (?, ?, ?)", (link, *link.split("-")))

    paths = list(links)
    for path in VIA_PATHS:
        paths.extend((path, "-".join(reversed(path.split("-")))))
    if len(links) != 120 or len(paths) != 200:
        raise ValueError("Expected 120 direct routes and 80 routes with changes.")
    for path in paths:
        cities = path.split("-")
        if len(set(cities)) != len(cities):
            raise ValueError(f"Repeated city in {path}")
        db.execute("INSERT INTO routes VALUES (?, ?, ?)", (path, cities[0], cities[-1]))
        for position, (origin, destination) in enumerate(pairwise(cities), start=1):
            db.execute("INSERT INTO route_legs VALUES (?, ?, ?)",
                       (path, position, f"{origin}-{destination}"))


def service_rows(links: Links, start: date, days: int):
    zones = {code: ZoneInfo(city.zone) for code, city in CITIES.items()}
    for offset in range(days):
        day = start + timedelta(days=offset)
        for link, spec in links.items():
            origin, destination = link.split("-")
            for trip in departures(link, *spec, day):
                local = datetime.combine(day, time.fromisoformat(trip.clock), zones[origin])
                departure = local.astimezone(UTC)
                # Elapsed minutes stay correct even when clocks change during the trip.
                arrival = departure + timedelta(minutes=trip.minutes)
                service_id = f"{day}-{link}-{trip.mode}-{trip.clock.replace(':', '')}"
                yield (
                    service_id, link, trip.mode, f"{origin}-{trip.mode}", f"{destination}-{trip.mode}",
                    departure.isoformat(), arrival.isoformat(), local.isoformat(),
                    arrival.astimezone(zones[destination]).isoformat(), trip.euros * 100,
                )


def create_database(path: Path, start: date = DEFAULT_START, days: int = DEFAULT_DAYS) -> int:
    """Create a new database without overwriting fares or search history."""
    if days < 1:
        raise ValueError("The timetable needs at least one day.")
    links = {}
    for pair, mode, minutes, euros in LINKS:
        a, b = pair.split("-")
        links[pair] = links[f"{b}-{a}"] = (mode, minutes, euros)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=False)
    try:
        with closing(connect(path)) as db, db:
            db.executescript(SCHEMA.read_text(encoding="utf-8"))
            add_cities(db, links, start)
            add_paths(db, links)
            db.executemany("INSERT INTO services VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           service_rows(links, start, days))
            mismatch = db.execute("""
                SELECT s.service_id
                FROM services AS s
                JOIN connections AS c USING (connection_id)
                JOIN stops AS a ON a.stop_id = s.departure_stop_id
                JOIN stops AS b ON b.stop_id = s.arrival_stop_id
                WHERE a.city_id <> c.origin_id OR b.city_id <> c.destination_id
                LIMIT 1
            """).fetchone()
            if mismatch:
                raise ValueError(f"Stops do not match the connection for {mismatch[0]}")
            return db.execute("SELECT count(*) FROM services").fetchone()[0]
    except BaseException:
        # Only the new file reserved above belongs to this failed build.
        path.unlink(missing_ok=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create a new fictional Globe timetable.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_DATABASE, help="New SQLite file")
    parser.add_argument("--start", type=parse_date, default=format_date(DEFAULT_START), help="First day, DD-MM-YYYY")
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS, help="Number of departure dates")
    args = parser.parse_args()
    try:
        count = create_database(args.output, args.start, args.days)
    except FileExistsError:
        parser.error(f"{args.output} already exists. Choose a new file with --output.")
    except (ValueError, OverflowError) as error:
        parser.error(str(error))
    print(f"Created {args.output}")
    print(f"{len(CITIES)} cities, 200 routes (120 direct, 80 connecting), {count:,} services")
    last_day = args.start + timedelta(days=args.days - 1)
    print(f"Departure dates: {format_date(args.start)} through {format_date(last_day)}")


if __name__ == "__main__":
    main()
