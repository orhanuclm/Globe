# Globe database and FastAPI plan

**Implemented** — the [SQLite schema](../globe/schema.sql), [mock network](../globe/mock_network.py), [database generator](../globe/database.py) and [FastAPI timetable endpoints](../globe/timetable_api.py). See the [setup instructions](../README.md#mock-timetable) and [PowerShell example](../README.md#try-the-ciudad-real-to-barcelona-example). All data is fictional.

The [Route Agent](route-agent-plan.md) records qualifying and rejected journeys. The [Ranking Agent](ranking-agent-plan.md) orders the qualifying journeys and selects the recommendation. The [Business Integration guide](business-integration-plan.md) explains how the dashboard reads the latest completed search.

## What counts as one of the 200 routes?

A **route** is an ordered list of cities in one direction. A **service** is one actual departure on a particular date. A **journey** is a combination of services a traveler can take from start to finish.

| Example | How it counts |
| --- | --- |
| Ciudad Real → Barcelona | One direct route |
| Ciudad Real → Madrid → Barcelona | A second route, with a change |
| Barcelona → Ciudad Real | A third route, in the opposite direction |
| Three trains and a bus on the direct route | Four services on the same route |

The database contains **120 direct routes and 80 routes with changes**. The 22 cities include Ciudad Real, Madrid, Barcelona, Paris, Amsterdam and Prague. “Prag” and “Praha” share Prague's ID, `PRG`. A path like `BCN-LYS-PAR-BRU-AMS` crosses borders and uses four connections.

By default, 546 departures per day for 185 days give **101,010 services**. Local departure dates run from 12 December 2026 through 14 June 2027 inclusive. The generator assigns IDs from the date, connection, mode and local departure time. The €55 train in the example is `2026-12-13-CIR-BCN-train-1400`. Changing its fare leaves that ID intact.

The generator and FastAPI share the default file `data/globe.sqlite3`. FastAPI reads the available dates from that file for health checks, route searches and timetable lookups. The final day can include overnight arrivals on 15 June. For a departure on 15 June, select a timetable covering that date.

## How the parts will communicate

```text
Streamlit trip planner  ↔  FastAPI  ↔  Prompt and Request Agents
                                                 │
                                           request.json
                                                 ↓
SQLite timetable        ↔  FastAPI  ↔  Route Agent
                                           │
                                qualifying and rejected journeys
                                           ↓
SQLite search results   ←  FastAPI  ←  Route Agent
         ↕
      FastAPI  ↔  Streamlit recommendation and dashboard
```

Every FastAPI label refers to the same local application at `127.0.0.1:8000`. Both sets of tables live in one database. Only the API opens the database during a search. The Route Agent asks for timetable facts. The Business Integration tab reads the completed report through the same API.

## What goes in the database

Each row has an ID or a combination of keys that identifies it. A reference to another table links the two records. For example, two routes can reuse the same Madrid → Barcelona connection.

| Table | What one row means | Main fields |
| --- | --- | --- |
| `cities` | One city | City ID, name, country, time zone |
| `city_aliases` | Another spelling of a city | Alias, city ID |
| `stops` | A station, airport or bus stop | Stop ID, city ID, name, type |
| `connections` | One directed link between two cities | Connection ID, origin city ID, destination city ID |
| `routes` | One of the 200 pre-made paths | Route ID, origin city ID, destination city ID, unique city sequence |
| `route_legs` | One step in a path | Route ID, step number, connection ID |
| `services` | One dated departure | Service ID, connection ID, mode, start and end stop IDs, departure and arrival timestamps, fare in euro cents |
| `transfers` | Minimum time to change at or between stops | Arrival stop ID, onward stop ID, minimum minutes |
| `search_runs` | One search | Run ID, travel date, candidate route count, status, completion time, reasons for rejection |
| `search_services` | One distinct departure retrieved by a search | Run ID, service ID, fare at lookup time |
| `journey_results` | One feasible journey from that search | Run ID, option ID, route ID, times, duration, total cents, rank if eligible |
| `journey_legs` | A retrieved departure used in one journey | Run ID, option ID, step number, service ID |

The two extra tables, `search_services` and `journey_legs`, let the dashboard distinguish retrieved departures from those used in feasible and ranked journeys. The `search_service_usage` view joins these records into one row per departure per search. A view is a saved SQL query.

**Checks for the timetable**

- Count unique ordered city sequences. Check that each leg starts where the previous one ends, the endpoints match the route and each service uses stops in the correct cities.
- Store €15.50 as 1550 cents. Require nonnegative fares and arrival after departure. Store full timestamps in UTC, the common time standard, and show local times at each stop. A journey can cross midnight.
- Define transfer times even at the same station. When stations differ, include travel between them. If a transfer rule is missing, flag the gap and do not assume an instant change.
- Enable foreign keys so references point to real rows. Index routes by endpoints, services by connection and departure, and results by run and rank. These indexes help SQLite find the relevant rows quickly.

## First lookup for the Route Agent

FastAPI resolves the two city names using `city_aliases`, checks the pre-made `routes` table first and returns the ordered legs. This example can be run against the current database.

```sql
SELECT r.route_id, l.position, l.connection_id
FROM routes AS r JOIN route_legs AS l USING (route_id)
WHERE r.origin_id = 'CIR' AND r.destination_id = 'BCN'
ORDER BY r.route_id, l.position;
```

| Pre-made path | Step | Connection to look up |
| --- | --- | --- |
| CIR-BCN | 1 | CIR-BCN |
| CIR-MAD-BCN | 1 | CIR-MAD |
| CIR-MAD-BCN | 2 | MAD-BCN |

The next lookup only needs services on these three connections for the relevant dates. Both paths remain candidates at this stage, even for a train-only request.

## Available FastAPI calls

The [local server](../globe/gui.py) opens one SQLite connection per timetable request and closes it after the response data is ready. A missing database leaves the chat endpoint available. Globe never generates a database during an API request.

| Caller | API call | What comes back |
| --- | --- | --- |
| Planner or terminal | `POST /api/chat` | A reply or a completed prompt and answers with their `run_id`. |
| Terminal or browser | `GET /api/health` | Counts of cities, routes and services, plus the first and last departure dates. |
| Terminal or Route Agent | `GET /api/routes?origin=Ciudad%20Real&destination=Barcelona&date=13-12-2026` | Pre-made paths, ordered legs, local departure counts for the day and the distinct connection IDs. Only the first leg must have a departure on this date. |
| Terminal or Route Agent | `POST /api/timetable/lookup` | All modes, service IDs, station and stop details, local and UTC times, fares in euro cents and relevant transfer rules. |

### Timetable lookup body

```json
{
  "connection_ids": ["CIR-BCN", "CIR-MAD", "MAD-BCN"],
  "start_date": "13-12-2026"
}
```

The default looks up one local departure day. An arrival after midnight stays with its departure. To include onward services leaving the next day, set `end_date` to `14-12-2026`. Both dates are inclusive. Check transfer times using UTC timestamps so clock changes are handled correctly.

Omitting `run_id` gives a read-only preview. A manual lookup with a new `run_id` starts a tracked lookup using `start_date` as the travel date. Each returned service and fare is saved once in `search_services`. Repeated calls reuse that fare. For a full search, let the search endpoint reserve the run ID and perform the lookups.

| Response | Meaning |
| --- | --- |
| 200 with an empty `routes` list | Known cities, with reason `no_pre_made_path` or `no_departures` on that date. |
| 404 | Unknown city or connection ID. |
| 409 | The run is closed or the lookup starts before its travel date. |
| 422 | Invalid input, identical endpoints or dates outside the timetable. |
| 503 | The local database is missing, unavailable or has no timetable. |

## Search and dashboard calls

| Caller | API call | What comes back |
| --- | --- | --- |
| Planner or terminal | `POST /api/runs/{run_id}/search` | Runs the Route Agent on an unused saved request and returns `matching_routes.json` with qualifying and rejected journeys, diagnostics and any alternative. |
| Planner or terminal | `POST /api/runs/{run_id}/rank` | Ranks a completed search and returns `routes_list.json` with priority ranks and the highlighted `best_option_id`. |
| Planner or terminal | `GET /api/runs/{run_id}/answer` | The Prompt Agent presents the ranked result. |
| Dashboard | `GET /api/runs/latest` | ID and completion time of the latest completed route search, including one with no matches. |
| Dashboard | `GET /api/runs/{run_id}/results` | Counts, options, reasons, chart values, ranking status and the winning ID if available. |
| Fare demonstration | `PATCH /api/services/{service_id}/fare` | Saves `fare_cents` for future searches. An optional `previous_cents` must match the current price. |
| Fare demonstration | `POST /api/runs/{run_id}/repeat` | Returns a new ID, the copied trip and request, and new unranked results. The planner then calls the usual ranking and answer endpoints. |

### How a search becomes a dashboard

1. The Prompt Agent saves `prompts_request.json` in `runs/<run_id>/`. Once the Request Agent supplies `request.json` there, the planner can start the search.
2. The Route Agent reads `request.json` and asks FastAPI for the pre-made paths first. The first departure must fall on the travel date in the origin city's time zone. Save candidates for the endpoints and day in `selected_routes.json` before considering modes or price. Then check named stops, time constraints and transfers.
3. The Route Agent applies all mode requirements and ordered intermediate cities in Python. It writes qualifying and rejected journeys to separate lists in `matching_routes.json`. Missed connections stay in `diagnostics`.
4. FastAPI saves all feasible journeys and their legs in one transaction. Each `option_id` comes from the ordered dated service IDs, independent of price, rank and run ID. The rejection reasons identify excluded options. Every rank stays blank at this stage.
5. Streamlit calls the ranking endpoint. FastAPI saves the verified priority ranks to `journey_results` and the weighted recommendation to `routes_list.json`. Read `best_option_id` for the highlighted journey since it can differ from priority rank 1.

A completed chat and route search produces four files. Ranking adds the fifth. The dashboard can use the database to count qualifying and rejected journeys without recalculating prices.

## Worked example for the course

“Find the cheapest train from Ciudad Real to Barcelona on 13 December 2026 arriving by 18:00.”

The times and prices below come from the mock database. The Madrid change requires 20 minutes. Arriving at 15:00 rules out a 15:10 departure. The 15:30 train works, and arriving at exactly 18:00 meets the deadline.

| Feasible journey | Local times | Total duration | Total fare | Ranking decision |
| --- | --- | --- | --- | --- |
| Direct train | 14:00–17:00 | 3 h | €55 | Second |
| Trains via Madrid | 14:00–15:00 and 15:30–18:00 | 4 h | €15 + €25 = €40 | **First** |
| Direct bus | 10:00–17:30 | 7 h 30 min | €30 | Excluded by train-only rule |

For a lookup of all departures on those three connections on 13 December, the dashboard should label each chart with the group being counted. A service counts once even if two journeys share it. A journey with two trains counts once in the train journey chart.

| Chart | Source and expected result |
| --- | --- |
| Search volume | 2 candidate paths, 9 departures retrieved, 4 distinct departures used in feasible journeys, 3 used in ranked journeys. |
| Search outcome | Of 3 complete journeys, 2 qualify and 1 is excluded by the train-only rule. |
| Modes in complete journeys | The pie counts 3 train legs and 1 bus leg. The table counts 2 journeys containing a train and 1 containing a bus. The two-train journey counts once for Train. |
| Legs per journey | 2 journeys have one leg (direct) and 1 has two legs (via Madrid). |
| Modes of retrieved departures | Of 9 retrieved departures, 6 are trains (66.7%), 2 are buses (22.2%) and 1 is a flight (11.1%). |
| Departures by hour | Group retrieved services by local departure hour. The busiest hours start at 14:00 and 15:00, each with two departures. |
| Fare distribution | The two ranked journeys contribute €40 and €55. |
| Direct versus via Madrid | Compare the cheapest eligible journey in each group. Changing in Madrid saves €15 and adds one hour, including the wait. |

**Live fare demonstration.** The [dashboard form](../README.md#business-integration) can change the direct train to €35 and call `repeat`. FastAPI copies the prompt, answers and structured request into a new run, updating the request's run ID. The direct train now wins by €5. Its option ID stays the same and the previous search still shows €55.

## Technology choices

| Technology | What it does for Globe |
| --- | --- |
| Python | Already runs the agents. It can check transfers, add fares and calculate durations with ordinary rules. |
| SQLite, SQL and Python's `sqlite3` | SQLite stores related tables in one local file. SQL is the language for querying them. The built-in Python module sends those queries, so the course demo needs no separate database server. |
| FastAPI and Uvicorn | FastAPI defines which questions the application accepts. Uvicorn runs that API on this computer. Both are already in the project. |
| Pydantic | Already checks the shape of chat messages. Extend it to validate dates, IDs, fares and API responses. |
| HTTP and JSON | HTTP carries local requests and replies. JSON is the readable format used for their data and for the agents' saved files. |
| Streamlit | Displays the trip planner and Business Integration tab with charts from the same saved search. |

## Build order and checks

1. **Database complete.** The [database tests](../tests/test_database.py) check invalid references, duplicate paths and negative fares.
2. **Mock data complete.** The tests verify 200 paths, dated services, city aliases, connections, transfer rules and repeatable IDs.
3. **FastAPI connection complete.** The [HTTP tests](../tests/test_timetable_api.py) verify both paths, the actual stops, times, prices and change rules. They distinguish an unknown city, a missing path and a date outside timetable coverage.
4. **Route Agent complete.** The [Route Agent tests](../tests/test_route_agent.py) verify the saved records, restrictions, transfers, overnight journeys and nearest-time suggestions, including a comparison of the API and Streamlit results.
5. **Business Integration complete.** The [dashboard tests](../tests/test_business_integration.py) verify the API and Streamlit results, including the switch in recommendation when the direct fare drops.
