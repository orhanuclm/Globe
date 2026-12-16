# Business Integration dashboard

Open **Business Integration** beside **Trip planner** in Streamlit. It shows how many journeys met the traveler's requirements and which modes and leg counts appeared across the entire search. [Start Globe and run the example](../README.md#business-integration).

FastAPI calculates these answers in Python from the records Globe already saves. Opening the tab is read-only and works offline without any model calls. Only submitting the fare form can change the timetable and start a fresh search.

## What the traveler sees

The header shows the cities, travel date, restrictions, preference, completion time and a short run ID. The recommendation comes from the same saved result as the trip planner. If a cheaper qualifying option exists, its price appears below the recommendation.

For all three charts, **total routes pulled** means **complete journeys found**. One option is one sequence of dated departures that fits the date, stops, times and minimum transfers. Count each `(run_id, option_id)` once across the qualifying and rejected lists. Several options can follow the same city path.

| Chart | Display | Counting rule |
| --- | --- | --- |
| 1. How many journeys qualified? | Total above one horizontal bar split into **Qualified** and **Excluded by restrictions**. Label each count and percentage. | Total = qualifying + rejected. Divide rejected by total for the share lost. Count an option that failed several rules once. |
| 2. Which transport modes appeared? | Pie chart for Train, Bus, Plane and Ferry, with a table showing legs, share of legs and journeys. | Each leg contributes one slice of the total, including legs in excluded options. A two-train journey adds two train legs and one journey containing a train. A train followed by a bus adds one journey in each mode's row. |
| 3. How many legs did journeys have? | Ordered bars for 1 leg (direct), 2 legs (1 change), 3 legs (2 changes) and so on. Split each bar by the same two outcomes as chart 1. | Use the length of each option's ordered `legs` list. Every journey belongs to one bar. The counts must sum to chart 1's total. |

Charts 2 and 3 include both rejected and qualifying journeys, even when the planner displays only a few alternatives. The pie counts every occurrence of a leg across these options. A single departure can be part of many journeys.

**What was lost?** The Route Agent records mode and required intermediate city failures in `rejected_journeys`. It records time and stop mismatches, missing services and failed connections separately in `diagnostics`. These entries can describe incomplete trips. Show them as **Search checks** grouped by reason. Adding them to chart 1 would overstate the number of journeys. Keep a nearby-time `suggestion` separate too.

## Follow one search

> Find the cheapest train from Ciudad Real to Barcelona on 13 December 2026 arriving by 18:00.

1. The Prompt Agent saves the traveler's words. The Request Agent identifies the two cities, the date, train-only travel, the arrival deadline and the lowest-fare preference.
2. The Route Agent asks FastAPI for paths and then departures. It finds **2 paths** and **9 departures**. The train reaching Madrid at 15:00 cannot connect to the 15:10 departure because the change requires 20 minutes. The 15:30 departure works.
3. Three journeys fit the timetable and deadline. The Route Agent excludes the bus, records why and sends the two train options to ranking.
4. The Ranking Agent ranks the trains. The Prompt Agent presents the saved winner. Business Integration reads the same result and also shows the excluded bus.

| Journey | Local times | Duration | Total fare | Outcome |
| --- | --- | ---: | ---: | --- |
| Train → Train via Madrid | 14:00–18:00 | 4 h | €40 | Recommended, rank 1 |
| Direct train | 14:00–17:00 | 3 h | €55 | Rank 2 |
| Direct bus | 10:00–17:30 | 7 h 30 min | €30 | Excluded, train only |

Chart 1 shows **3 found, 2 qualified, 1 excluded (33.3%)**. The pie shows **3 train legs (75%) and 1 bus leg (25%)**. Its table shows 2 journeys containing a train and 1 containing a bus. Chart 3 shows **2 direct and 1 two-leg journey**. The nine retrieved departures include a flight, but no complete journey in this example uses it.

## How the parts connect

```text
Streamlit trip planner → local FastAPI
  │
  ├─ POST /chat    Prompt Agent → prompts_request.json → Request Agent → request.json
  │
  ├─ POST /search  request.json → Route Agent ↔ FastAPI timetable ↔ SQLite
  │                                 ├→ selected_routes.json (candidate paths)
  │                                 └→ matching_routes.json (both groups and reasons)
  │
  ├─ POST /rank    Preferences + qualifying journeys → Ranking Agent → routes_list.json
  │
  └─ GET /answer   routes_list.json → Prompt Agent → planner recommendation

SQLite search records ─┐
                       ├→ FastAPI → Python counts for one run → Business Integration tab
Saved run files ───────┘
```

The diagram shortens endpoint names. Streamlit calls `/api/chat` and then `/api/runs/{run_id}/search`, `/rank` and `/answer` under that run. The existing [search API](../globe/search_api.py) records search results and ranks in [SQLite](../globe/schema.sql). All five files live in `runs/<run_id>/`. Only FastAPI reads the database and files for the dashboard.

| Source | What Business Integration uses |
| --- | --- |
| `prompts_request.json` | Original words and clarifications stay with the Prompt and Request Agents. The dashboard can omit the conversation. |
| `request.json` | Travel date, requested places, time conditions, restrictions and preferences for the header. |
| `selected_routes.json` | Resolved city names and candidate paths before filtering. A path is identified by `route_id`. |
| `matching_routes.json` | Both journey lists, ordered legs, modes, snapshot fares, durations, rejection reasons and diagnostics. Use these lists for charts 1–3. |
| `routes_list.json` | Full `ranked_journeys` and `best_option_id`. Join by option ID to add rank and mark the recommendation. Never append these rows to the total. |
| `search_runs` | Completion status, completion time, path count and the saved rejection reasons and diagnostics. |
| `journey_results` and `journey_legs` | Check option IDs, fares, durations, ranks and service order against the saved files. Group by run and option before counting journeys. |
| `search_services` | Fares at lookup time and the count of distinct departures retrieved. Each service counts once in this lookup summary. |

### Selecting the latest run

1. **On opening the dashboard or choosing Refresh**, `GET /api/runs/latest` returns the most recently completed search ID and timestamp, including searches started through the API. FastAPI orders `search_runs` by `completed_at DESC, run_id DESC` where `status = 'complete'`. It skips failed and running rows. A completed search with zero matches still counts. With no completed search the ID is null.
2. **Load one result** with `GET /api/runs/{run_id}/results`. The ID pins the recommendation, charts and table to a single run. Selecting a table row uses that report's saved legs. Previous chat answers remain tied to their original runs.
3. **After ranking or a retry**, reopen or refresh the tab. When the planner and dashboard show the same run ID, the recommendation, times and fares should agree. An answer retry only changes the wording.

### Implementation

| File | Responsibility |
| --- | --- |
| [globe/search_api.py](../globe/search_api.py) | Reads the latest ID and verified search results. Repeats a saved trip with a fresh ID on request. |
| [globe/timetable_api.py](../globe/timetable_api.py) | Updates a dated service's mock fare and checks whether another edit already changed it. |
| [globe/business_integration.py](../globe/business_integration.py) | Turns verified records into counts, fare bands and comparison rows. |
| [streamlit_app.py](../streamlit_app.py) | Handles the tabs, calls FastAPI and passes a repeated search through the planner's ranking and answer steps. |
| [globe/dashboard.py](../globe/dashboard.py) and [dashboard.css](../globe/dashboard.css) | Render the pie, bars, interactive scatter plot, selectable journey table and fare form. |
| [tests/test_business_integration.py](../tests/test_business_integration.py) | Checks counts, API responses and displayed values against temporary searches. |

### What FastAPI returns

This excerpt comes from the Barcelona example. The five failed transfers are checks of possible connections.

```json
{
  "candidate_route_count": 2,
  "services_retrieved": 9,
  "journeys": {"total": 3, "qualified": 2, "excluded": 1},
  "legs_by_mode": {"train": 3, "bus": 1, "flight": 0, "ferry": 0},
  "by_mode": {
    "train": {"qualified": 2, "excluded": 0},
    "bus": {"qualified": 0, "excluded": 1},
    "flight": {"qualified": 0, "excluded": 0},
    "ferry": {"qualified": 0, "excluded": 0}
  },
  "by_leg_count": [
    {"legs": 1, "qualified": 1, "excluded": 1},
    {"legs": 2, "qualified": 1, "excluded": 0}
  ],
  "diagnostic_counts": {"insufficient_transfer": 5}
}
```

Return the run ID, trip summary, one row per option with all rejection reasons, ranking availability and winning ID alongside these counts. Keep full IDs in the response even if the screen shortens them. Use the saved `total_cents` and `duration_minutes`, including waiting time. Reading current timetable prices would change historical results.

**Ranking is a separate step.** A completed search can have blank ranks for every journey. Use the Route Agent's lists for eligibility. Show the first three charts immediately. Show ranked prices and the winner only when the saved ranking and database ranks agree and cover every qualifying ID exactly once. If the files disagree with the search, report the mismatch instead of combining records. A missing explanation has no effect on the charts.

## Comparing options

| View | What it shows |
| --- | --- |
| **Price distribution** | Each ranked journey, including the winner, contributes once to a €10 band. Only populated bands appear. A fare of €49.99 is in the €40 band. Exactly €50 starts the next band. |
| **Direct versus connecting journeys** | The cheapest eligible option on each path, breaking ties by shorter duration then option ID. The note compares the cheapest connecting path with direct when both exist. |
| **Rejection reasons** | Distinct rejected IDs per rule. One option can appear under multiple rules. |
| **Price versus duration** | Ranked options by elapsed hours and total fare. A diamond identifies the recommendation. Hover for details. Options with identical fares and durations overlap. |
| **Journey details** | All options with modes, path, local times, fare, duration, rank or rejection reasons and stable ID. Select a row for the stops, transfers and reasons. |

Use the saved `best_option_id` to highlight the same journey as the planner. Globe's current [weighted recommendation](ranking-agent-plan.md) can differ from priority rank 1. Label **Lowest fare** and **Recommended** separately when they differ.

## Verify the course demonstration

1. Compare the [train example](../tests/fixtures/route_agent/01_train_by_six/request.json) in FastAPI and Streamlit. Changing in Madrid saves **€15** and adds **1 hour**.
2. In the fare form, lower the direct train to **€35**. The dashboard sends `PATCH /api/services/{service_id}/fare` with integer cents. This changes the local timetable for future searches. The price check prevents overwriting a newer edit.
3. The form then calls `POST /api/runs/{run_id}/repeat`. FastAPI copies the original prompt when available and the structured request, assigns a new ID and runs the Route Agent. Streamlit calls the standard ranking and answer endpoints. The direct train now wins by **€5**. The price chart and recommendation switch together. Counts and option IDs stay the same. The old run still shows €55.
4. Restore the €55 fare with the same form. If ranking is unavailable, the fare is already saved and the planner offers **Retry ranking**. The offline tests use temporary databases and simulated model replies so they leave the local timetable untouched.
