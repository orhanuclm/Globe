# Route Agent plan

The Route Agent answers one question. **Which journeys can the traveler actually take at the requested times?** The Ranking Agent will then decide which of those journeys meet the remaining requirements and which one to recommend.

Globe's other documents call this the Router Agent. Both names refer to the same step. The [Request Agent](request-json.md), [local FastAPI endpoints](../globe/timetable_api.py) and [SQLite timetable](database-plan.md) already exist. The Route Agent and its two output files are planned.

```text
Request Agent  →  request.json
                       ↓
                  Route Agent  ↔  local FastAPI  ↔  SQLite timetable
                       ├─ selected_routes.json     possible city paths
                       └─ matching_routes.json     journeys with times and fares
                               ↓
                  Ranking Agent  ←  request.json
```

## Follow one search

> Find the cheapest train from Ciudad Real to Barcelona on 13 December 2026 arriving by 18:00.

### 1. Read the saved request

The Request Agent has already understood the sentence. The Route Agent opens `runs/demo-13/request.json` and checks that the folder name and `run_id` agree. Here `demo-13` is an example ID.

```json
{
  "run_id": "demo-13",
  "origin": {"city": "Ciudad Real"},
  "destination": {"city": "Barcelona"},
  "travel_date": "2026-12-13",
  "time_constraints": [
    {"event": "arrival", "relation": "by", "time": "18:00"}
  ],
  "restrictions": {"allowed_modes": ["train"]},
  "preferences": ["lowest_fare"]
}
```

The Route Agent uses the cities, any named stops, the date and the clock conditions. The Ranking Agent will read the same file for the train requirement and lowest-fare preference. Ordinary Python can check times and add fares, so this step needs no language model.

### 2. Ask FastAPI which paths exist

Only FastAPI opens `data/globe.sqlite3` during a search. The Route Agent sends this question to the local server.

```http
GET /api/routes?origin=Ciudad%20Real&destination=Barcelona&date=2026-12-13
```

FastAPI resolves the city names, checks the pre-made `routes` table and reads `route_legs` and `connections` in travel order. A candidate needs a first departure on the requested local date. An onward departure may be on a later day.

| Path returned | Connections to look up, in order |
| --- | --- |
| Ciudad Real → Barcelona | `CIR-BCN` |
| Ciudad Real → Madrid → Barcelona | `CIR-MAD`, then `MAD-BCN` |

Save the response with the run ID as **`selected_routes.json`**. This records both possible paths before any check of fares, modes or specific times. A path tells us which cities are connected. We still have to find departures that work together.

### 3. Ask FastAPI for actual departures

Send the distinct connection IDs from step 2 in one request to **`POST /api/timetable/lookup`**.

```json
{
  "run_id": "demo-13",
  "connection_ids": ["CIR-BCN", "CIR-MAD", "MAD-BCN"],
  "start_date": "2026-12-13"
}
```

FastAPI reads `services`, `stops` and `transfers`. The current fictional timetable returns **nine departures** across the three connections, with service IDs, travel modes, stop IDs, times, fares in cents and minimum change times.

Providing `run_id` lets FastAPI record the search in `search_runs` and the retrieved fares in `search_services`. Looking up the same service again in that run keeps its original fare. Omitting `run_id` gives a read-only preview.

### 4. Build complete journeys

For each path, try each first departure and extend it one connection at a time. Keep every combination that works. This handles a direct trip, one change in Madrid or several changes using the same rules.

1. Check the first departure's local date, any requested origin stop and departure conditions.
2. At every change, look up the minimum time for the exact pair of arrival and onward stops. This includes travel across town when necessary. Skip a change if its rule is missing and record why.
3. Keep the onward service only if it leaves at or after the arrival time plus that minimum. Compare full UTC timestamps so midnight and clock changes are handled correctly.
4. At the final stop, check any requested destination stop and arrival conditions in local time. `by` and `at_or_after` include the stated minute. `before` and `after` exclude it.
5. Add the fares in cents. Measure duration from first departure to final arrival, including waiting time.

**The Madrid decision.** The 14:00 train reaches Madrid Atocha at 15:00. The timetable requires 20 minutes to change, so the earliest possible departure is 15:20. The 15:10 train would cost just €18, but the traveler would miss it. The 15:30 train works and reaches Barcelona exactly at the 18:00 deadline.

### 5. Hand the journeys to the Ranking Agent

The example should produce three journeys in **`matching_routes.json`**. These are expected results calculated from the existing timetable.

| Journey | Local times | Duration | Total fare |
| --- | --- | --- | --- |
| Direct bus | 10:00–17:30 | 7 h 30 min | €30 |
| Direct train | 14:00–17:00 | 3 h | €55 |
| Two trains via Madrid | 14:00–15:00 and 15:30–18:00 | 4 h | €15 + €25 = €40 |

The bus stays in the file because it meets the timetable and arrival conditions. The Ranking Agent will read `request.json` and `matching_routes.json`, remove the bus, apply any other mode or required-city rules and order the remaining journeys by preference. It will write `routes_list.json` with the **€40 trip via Madrid first**. The traveler saves €15 and spends one extra hour traveling.

Keep both Route Agent files beside the original request in `runs/<run_id>/`. The matching file should include the run ID, journeys and reasons for rejected connections or empty results. Each journey needs its path ID, ordered services with modes, stops, times and fares, total cents, duration and a stable `option_id`. Derive that ID from the ordered dated service IDs so a price or rank change still identifies the same journey.

## Proposed first-version rules

| Situation | Proposed behavior |
| --- | --- |
| “At 14:00” | Require that exact local minute. If nothing matches, explain why and let the traveler choose whether to widen the time. |
| Arrival deadline | Treat “by 18:00” as 18:00 on the requested date in the destination's local time. An arrival at 08:00 the following day would miss that deadline. |
| Overnight travel | When the request allows it, search onward departures through the following day, up to the last available timetable date. Request both days together using `end_date` so FastAPI returns the transfer rules for changes across midnight. Record the dates searched. Longer trips may need a wider search window later. |
| No pre-made path or no first departure | Save both files with empty lists and the API's reason. Skip the timetable lookup because there are no connection IDs. |
| Paths exist but no journey works | Keep the paths and save an empty journey list with reasons such as an impossible transfer or missed deadline. |
| Invalid request, unknown city, uncovered date or unavailable API | Report the specific problem separately from a successful search with zero matches. Never invent services or substitute another date. |

## Build and verify in order

1. **Read and select.** Validate a saved request, call the existing routes endpoint and save the two example paths. Test mismatched run IDs and empty results.
2. **Match and save.** Add the timetable lookup and journey checks. Verify nine departures, three feasible journeys, the missed 15:10 connection and the accepted 18:00 arrival. Also test named stations, cross-station transfers, missing transfer rules, overnight travel and a path with several changes.
3. **Connect the planner.** Add the planned `POST /api/runs/{run_id}/search` so Streamlit and the terminal can start the same workflow after `/api/chat` supplies the saved request. Have FastAPI record candidate counts, reasons and failures, including searches that never need a timetable lookup.
4. **Verify the later ranking handoff.** Once ranking is available, check that FastAPI saves the journeys and ranks together and completes the run. Compare the API and GUI results. In a new run, lowering the direct train to €35 should change the winner while preserving the option IDs and the old run's fares.
