# Route Agent plan

| Agent | Question | How it decides |
| --- | --- | --- |
| Route Agent | Which journeys meet every hard requirement? | Python checks the timetable, transfers and the traveler's restrictions. |
| Ranking Agent | Which qualifying journey is best? | A local language model (LLM) interprets the traveler's preferences and ranks the qualifying journeys. |

The [Request Agent](request-json.md), [Route Agent](../globe/route_agent.py), [local search endpoint](../globe/search_api.py) and [SQLite timetable](database-plan.md) are implemented. The Ranking Agent and dashboard are planned. [Run the example through FastAPI or Streamlit](../README.md#route-agent).

```text
Request Agent  →  request.json
                       ↓
                  Route Agent (Python)  ↔  local FastAPI  ↔  SQLite timetable
                       ├─ selected_routes.json     possible city paths
                       └─ matching_routes.json
                            ├─ all feasible journeys and rejection reasons → dashboard via FastAPI
                            └─ qualifying journeys only
                                     ↓
                           Ranking Agent (local LLM) ← preferences from request.json
                                     ↓
                               routes_list.json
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

“Train” and “arriving by 18:00” are hard requirements. The Route Agent checks both in Python. “Cheapest” is a preference. The Ranking Agent uses it to put the lowest total fare first among the journeys that qualify.

### 2. Ask FastAPI which paths exist

Only FastAPI opens `data/globe.sqlite3` during a search. Streamlit and the terminal call `POST /api/runs/{run_id}/search`. The agent uses the registered FastAPI timetable handlers inside that same process. You can also call those handlers individually to inspect the data.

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

### 5. Apply hard restrictions in Python

For this first version, build all journeys that meet the date, stop, time and transfer checks before filtering by mode or intermediate city. This gives the dashboard an accurate count of feasible journeys, including options that the traveler ruled out.

| Request field | Check on the complete journey |
| --- | --- |
| `allowed_modes` | Every leg uses one of the allowed modes. |
| `excluded_modes` | No leg uses an excluded mode. |
| `required_modes` | Each required mode appears on at least one leg. A bus followed by a train satisfies “must include a train.” |
| `via` | The journey passes through the required intermediate cities in the requested order. |

Apply every supplied rule and record all failed checks for each rejected option. For the example, `allowed_modes` contains only `train`. The Route Agent should make these decisions.

| Journey | Local times | Duration | Total fare | Route Agent decision |
| --- | --- | --- | --- | --- |
| Direct bus | 10:00–17:30 | 7 h 30 min | €30 | Reject. The bus violates the train-only rule. |
| Direct train | 14:00–17:00 | 3 h | €55 | Qualifies |
| Two trains via Madrid | 14:00–15:00 and 15:30–18:00 | 4 h | €15 + €25 = €40 | Qualifies |

### 6. Keep the evidence for the dashboard

Save **`matching_routes.json`** beside `selected_routes.json` in `runs/<run_id>/`. Include the run ID and keep three groups separate.

- **`qualifying_journeys`** contains the two train options. Only this list goes to the ranking model.
- **`rejected_journeys`** contains the complete €30 bus option and its rejection reasons. Record which rule failed, what the traveler required and what the journey offered.
- **`diagnostics`** explains problems such as missing services, departure or arrival mismatches and impossible transfers. The missed 15:10 connection belongs here. It never formed a feasible journey.

For both journey lists, keep the path ID, ordered dated services with modes, stops, times and fares, total cents, duration and a stable `option_id`. Derive the ID from the ordered dated service IDs so changing a fare or rank preserves the ID.

FastAPI saves both lists in `journey_results` and `journey_legs` with all ranks empty. In `search_runs.rejection_reasons`, `by_option_id` keeps each rejected journey's reasons together and `diagnostics` keeps failed connections separate. This search has **3 feasible journeys, 2 qualifying and 1 rejected**. The future dashboard can count each option once even if several rules fail.

### 7. Future handoff to the Ranking Agent

The Ranking Agent reads the ordered `preferences` from `request.json` and the qualifying journeys from `matching_routes.json`. Its local LLM answers **“Which qualifying journey is best?”** It ranks the supplied option IDs according to the traveler's priorities. For “fastest, then cheapest,” it compares duration first and uses fare to break ties. When implemented, the agent will load its own local model with `globe.config.get_model("ranking_agent")` from the root `models.toml`.

For this search, `lowest_fare` puts **€40 via Madrid first** and **€55 direct second**. Changing in Madrid saves €15 and adds an hour. Before saving `routes_list.json`, verify the order against the stated preferences and check that every qualifying ID appears exactly once, with no extra IDs. Reuse the Route Agent's fares and times. The Prompt Agent can then present the winner and alternatives.

## First-version rules

| Situation | Behavior |
| --- | --- |
| “At 14:00” | Require that exact local minute. If nothing qualifies, explain the mismatch and suggest the closest earlier or later journey on the same day that meets all other requirements. There is no cutoff. For a tie, keep the first one encountered in path and timetable order. `suggestion` is separate from both lists and never counts as a feasible journey. |
| Arrival deadline | Treat “by 18:00” as 18:00 on the requested date in the destination's local time. An arrival at 08:00 the following day would miss that deadline. |
| Overnight travel | When the request allows it, search onward departures through the following day, up to the last available timetable date. Request both days together using `end_date` so FastAPI returns the transfer rules for changes across midnight. Record the dates searched. Longer trips may need a wider search window later. |
| No pre-made path or no first departure | Save both files with empty lists and the API's reason. Skip the timetable lookup because there are no connection IDs. |
| Paths exist but no journey works | Keep the paths and save an empty journey list with reasons such as an impossible transfer or missed deadline. |
| Every feasible journey fails a restriction | Save each rejected option and its reasons once. Return an empty `qualifying_journeys` list. No ranked file is written. |
| Future ranking failure | Keep the Route Agent's results intact if the local ranking model is unavailable or returns an invalid ranking. |
| Invalid request, unknown city, uncovered date or unavailable API | Report the specific problem separately from a successful search with zero matches. Never invent services or substitute another date. |

## Verification

Run `python -m unittest -v tests.test_route_agent` from the project root. The [tests](../tests/test_route_agent.py) use temporary local databases.

1. Check both example paths, nine services, the missed connection, the arrival deadline and the two unranked train options.
2. Exercise named stops, midnight changes, ordered intermediate cities, all mode restrictions, nearest-time suggestions, empty results and failures. Compare the API with the Streamlit planner and verify stable IDs across fare changes.
3. **Future ranking checks.** Confirm the fastest request favors the direct train. Lower the direct fare to €35 for a fresh cheapest-route search and verify the recommendation and chart change together.
