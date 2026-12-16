# Business Integration dashboard

**Proposed design.** Add a **Business Integration** tab beside **Trip planner** in Streamlit. It shows how many journeys met the traveler's requirements and which modes and leg counts appeared across the entire search.

FastAPI can calculate these answers in Python from the records Globe already saves. Opening the tab is read-only. It needs no new agent, model, database table or sixth search file.

## What the traveler sees

Show the cities, travel date, restrictions, preference, completion time and a short run ID at the top. Keep the candidate path count and retrieved departure count together in a smaller line. Show the planner's recommendation when available.

For all three charts, **total routes pulled** means **complete journeys found**. One option is one sequence of dated departures that fits the date, stops, times and minimum transfers. Count each `(run_id, option_id)` once across the qualifying and rejected lists. Several options can follow the same city path.

| Chart | Display | Counting rule |
| --- | --- | --- |
| 1. How many journeys qualified? | Total above one horizontal bar split into **Qualified** and **Excluded by restrictions**. Label each count and percentage. | Total = qualifying + rejected. Divide rejected by total for the share lost. Count an option that failed several rules once. |
| 2. Which transport modes appeared? | Horizontal bars for Train, Bus, Plane and Ferry. Label each with a count and share of all complete journeys. | Use the distinct modes in each option's legs. Display `flight` as Plane. Two trains count once for Train. A train followed by a bus counts once in each bar. Shares can add up to more than 100%. |
| 3. How many legs did journeys have? | Ordered bars for 1 leg (direct), 2 legs (1 change), 3 legs (2 changes) and so on. Split each bar by the same two outcomes as chart 1. | Use the length of each option's ordered `legs` list. Every journey belongs to one bar. The counts must sum to chart 1's total. |

Place charts 2 and 3 side by side when space allows. Use counts as well as color, the same scale from zero to the total, and a short note about overlapping modes. Keep both rejected and qualifying journeys in these charts, even when ranking displays only a few alternatives.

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

Chart 1 shows **3 found, 2 qualified, 1 excluded (33.3%)**. Chart 2 shows **2 train, 1 bus, 0 plane, 0 ferry**. Chart 3 shows **2 direct and 1 two-leg journey**. The nine retrieved departures include a flight, but no complete journey in this example uses it.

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
| `search_services` and `search_service_usage` | Fares at lookup time and distinct departures retrieved or used in the run. Use for the smaller lookup summary. |

### Selecting the latest run

1. **On opening or refreshing the dashboard**, proposed `GET /api/runs/latest` returns the most recently completed search ID and timestamp, including searches started through the API. Order `search_runs` by `completed_at DESC, run_id DESC` where `status = 'complete'`. A failed search can also have a completion time. Ignore failed and running rows. A completed search with zero matches still counts.
2. **Load one result** with the proposed `GET /api/runs/{run_id}/results` for the whole tab. After a planner search, use the `run_id` returned by `/search` directly. Keep the same ID for the recommendation and every chart. Refresh that ID after ranking or a ranking retry. An answer retry only changes the wording.
3. **When switching searches**, replace the whole view together. If another search finishes while results are loading, discard responses for the old ID. Keep past chat answers tied to their own runs. With no completed search, show “Plan a trip to see its results here.”

### Proposed code changes

| File | Responsibility |
| --- | --- |
| [globe/search_api.py](../globe/search_api.py) | Add the two GET handlers to the existing search router. Reuse run ID and file path checks, a read-only database session and the search consistency checks used by ranking. |
| `globe/business_integration.py` (new) | Turn verified records into counts, price groups and comparison rows. Keep this function independent of Streamlit and model calls so it can be tested with saved examples. |
| [streamlit_app.py](../streamlit_app.py) | Add the tab, track the active run in session state and call FastAPI with the existing `api_request` helper. |
| `globe/dashboard.py` (new) | Draw Streamlit charts and tables from one response. Format cents as euros and elapsed minutes as hours and minutes. |
| `tests/test_business_integration.py` (new) | Check the counts, API response and displayed values against the same temporary searches. |

### What FastAPI returns

The chart data for the Barcelona example could look like this inside the results response. The five failed transfers are checks of possible connections.

```json
{
  "candidate_route_count": 2,
  "services_retrieved": 9,
  "journeys": {"total": 3, "qualified": 2, "excluded": 1},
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

## Additional views worth building

| Priority | View | What it helps answer |
| --- | --- | --- |
| Course demo | **Ranked fare distribution** · histogram in €10 bands | How many ranked journeys are in each price range? Count each ranked option once, including the winner. Group by integer cents, e.g. €40 up to but excluding €50. |
| Course demo | **Direct versus via Madrid** · comparison table | What does changing in Madrid save? Compare the lowest eligible fare in each group, breaking ties by shorter duration then option ID. Show the two options' fares, elapsed times, changes and differences. Show a missing group as unavailable. |
| Next | **Why journeys were excluded** · horizontal bars | Which rule removed the most options? Count distinct rejected IDs per rule. One option can appear under multiple rules. |
| Next | **Journey details** · expandable table | Which departures explain a count? Show mode sequence, path, times, fare, duration, rank or all rejection reasons. Expand a row for each leg and transfer. |
| Optional | **Mode sequences** · frequency table | How common is Train → Plane → Bus? Group by the ordered modes of every complete journey. These shares sum to 100% even when chart 2 overlaps. |
| Optional | **Transport by leg** · stacked bars | Where does the mode change? For each city pair, count how many complete journeys use each mode on that segment. A shared departure counts once per journey using it. |
| Optional | **Fare versus duration** · scatter plot | Which ranked alternatives save time for a modest fare increase? Use elapsed time on the horizontal axis and total fare on the vertical axis. Mark the planner's winner. |

Use the saved `best_option_id` to highlight the same journey as the planner. Globe's current [weighted recommendation](ranking-agent-plan.md) can differ from priority rank 1. Label **Lowest fare** and **Recommended** separately when they differ.

## Build and verify

1. Start with charts 1–3 and a journey details table. Check the [train example](../tests/fixtures/route_agent/01_train_by_six/request.json), [one option failing four rules](../tests/fixtures/route_agent/27_four_reasons_one_option/request.json) and [three modes in one journey](../tests/fixtures/route_agent/32_three_modes_three_legs/request.json). With zero journeys, show the recorded explanation and no percentages. If every journey is rejected, show 100% excluded and no winner.
2. Check both new reads against the same run in FastAPI and Streamlit. Compare IDs, counts, times, fares and the winner. Include a later failed search, a completed search awaiting ranking, a retry and a result with more than ten alternatives.
3. Add the two course views. For the example above, changing in Madrid saves **€15** and adds **1 hour**. Use the [planned fare edit and repeat calls](database-plan.md#search-and-future-calls) on the mock timetable to lower the direct train to **€35** and run the same request under a new ID. The direct train should now win by **€5**. The price chart and recommendation should switch together. The first three counts and option IDs stay the same, and the previous run still shows €55.
