-- Globe's fictional network. City sequences double as readable, stable route IDs.
PRAGMA foreign_keys = ON;

CREATE TABLE cities (
    city_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    country TEXT NOT NULL,
    time_zone TEXT NOT NULL
) STRICT;

-- Look up a trimmed, case-folded name, including the canonical spelling.
CREATE TABLE city_aliases (
    alias TEXT PRIMARY KEY,
    city_id TEXT NOT NULL REFERENCES cities
) STRICT;

CREATE TABLE stops (
    stop_id TEXT PRIMARY KEY,
    city_id TEXT NOT NULL REFERENCES cities,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('station', 'bus_stop', 'airport', 'port')),
    UNIQUE (city_id, name)
) STRICT;

CREATE TABLE transfers (
    arrival_stop_id TEXT NOT NULL REFERENCES stops,
    onward_stop_id TEXT NOT NULL REFERENCES stops,
    minimum_minutes INTEGER NOT NULL CHECK (minimum_minutes > 0),
    PRIMARY KEY (arrival_stop_id, onward_stop_id)
) STRICT;

CREATE TABLE connections (
    connection_id TEXT PRIMARY KEY,
    origin_id TEXT NOT NULL REFERENCES cities,
    destination_id TEXT NOT NULL REFERENCES cities,
    CHECK (origin_id <> destination_id),
    UNIQUE (origin_id, destination_id)
) STRICT;

-- The Router Agent's first lookup is by endpoints, before mode or fare filtering.
CREATE TABLE routes (
    route_id TEXT PRIMARY KEY,
    origin_id TEXT NOT NULL REFERENCES cities,
    destination_id TEXT NOT NULL REFERENCES cities,
    CHECK (origin_id <> destination_id)
) STRICT;
CREATE INDEX routes_by_endpoints ON routes (origin_id, destination_id);

CREATE TABLE route_legs (
    route_id TEXT NOT NULL REFERENCES routes,
    position INTEGER NOT NULL CHECK (position >= 1),
    connection_id TEXT NOT NULL REFERENCES connections,
    PRIMARY KEY (route_id, position)
) STRICT;

CREATE TABLE services (
    service_id TEXT PRIMARY KEY,
    connection_id TEXT NOT NULL REFERENCES connections,
    mode TEXT NOT NULL CHECK (mode IN ('train', 'bus', 'flight', 'ferry')),
    departure_stop_id TEXT NOT NULL REFERENCES stops,
    arrival_stop_id TEXT NOT NULL REFERENCES stops,
    departure_utc TEXT NOT NULL,
    arrival_utc TEXT NOT NULL,
    departure_local TEXT NOT NULL,
    arrival_local TEXT NOT NULL,
    fare_cents INTEGER NOT NULL CHECK (fare_cents >= 0),
    CHECK (arrival_utc > departure_utc),
    CHECK (departure_stop_id <> arrival_stop_id),
    UNIQUE (connection_id, departure_local, mode)
) STRICT;
CREATE INDEX services_by_time ON services (connection_id, departure_utc);

-- Keep real searches separate from the mock timetable. A search can return zero rows.
CREATE TABLE search_runs (
    run_id TEXT PRIMARY KEY,
    travel_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'complete', 'failed')),
    candidate_route_count INTEGER NOT NULL DEFAULT 0 CHECK (candidate_route_count >= 0),
    completed_at TEXT,
    rejection_reasons TEXT
) STRICT;

-- Record each dated service returned to this run once, even on repeated API reads.
CREATE TABLE search_services (
    run_id TEXT NOT NULL REFERENCES search_runs,
    service_id TEXT NOT NULL REFERENCES services,
    fare_cents INTEGER NOT NULL CHECK (fare_cents >= 0),
    PRIMARY KEY (run_id, service_id)
) STRICT;

CREATE TABLE journey_results (
    run_id TEXT NOT NULL REFERENCES search_runs,
    option_id TEXT NOT NULL,
    route_id TEXT NOT NULL REFERENCES routes,
    departure_utc TEXT NOT NULL,
    arrival_utc TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL CHECK (duration_minutes > 0),
    total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
    rank INTEGER CHECK (rank > 0),
    CHECK (arrival_utc > departure_utc),
    PRIMARY KEY (run_id, option_id),
    UNIQUE (run_id, rank)
) STRICT;

CREATE TABLE journey_legs (
    run_id TEXT NOT NULL,
    option_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position >= 1),
    service_id TEXT NOT NULL,
    PRIMARY KEY (run_id, option_id, position),
    FOREIGN KEY (run_id, option_id) REFERENCES journey_results,
    FOREIGN KEY (run_id, service_id) REFERENCES search_services
) STRICT;
CREATE INDEX journey_legs_by_service ON journey_legs (run_id, service_id);

-- Count a departure only once, even if it is shared by several possible journeys.
CREATE VIEW search_service_usage AS
SELECT ss.run_id, ss.service_id, ss.fare_cents, s.mode,
       substr(s.departure_local, 12, 2) AS departure_hour,
       max(j.option_id IS NOT NULL) AS used_in_feasible,
       max(j.rank IS NOT NULL) AS used_in_ranked
FROM search_services AS ss
JOIN services AS s USING (service_id)
LEFT JOIN journey_legs AS l USING (run_id, service_id)
LEFT JOIN journey_results AS j USING (run_id, option_id)
GROUP BY ss.run_id, ss.service_id;
