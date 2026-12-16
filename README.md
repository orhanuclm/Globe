# Globe

All Globe models run on the same computer as the application. Model downloads are a setup step. Globe processes messages offline once the required models are available.

## Model configuration

Edit [models.toml](models.toml) and set each entry under `[models]` to an installed local Ollama tag. `greeting` classifies messages, `prompt_agent` checks for missing details and writes the final answer, `request_agent` extracts the trip and `ranking_agent` selects the recommended journey. The terminal, FastAPI planner and live model tests read the same file. Use `ollama list` to see the tags on your computer.

## Greeting Module

Globe gives the full message to the model configured in `greeting`, which defaults to `d3:2b`. The Greeting Module needs a model that supports Ollama's System One API. The Python client uses only `127.0.0.1:11434`. [Ollama model card](https://ollama.com/library/d3:2b)

| Message | Intent | What Globe does |
| --- | --- | --- |
| `Hello` | `greeting` | Picks a predefined reply such as “Hello! Where would you like to go?” |
| `Hi, find me a train to Barcelona tomorrow` | `routing_req` | Returns the full message in `prompt_for_agent` for the Prompt Agent. |
| `Hi, can you solve this equation?` | `non_routing_req` | Returns the full message in `prompt_for_agent` so the Prompt Agent can respond to the unrelated request. |

### Run the module

Use Python 3.11 or newer and start Ollama 0.40.9 or newer on the same computer. Download the configured model once during setup if it is missing. For the default model, run the following command.

```powershell
ollama pull d3:2b
```

With Ollama running, open a terminal in the Globe project directory and run the module.

```powershell
python -m globe.greeting "Hi, find me a train to Barcelona tomorrow"
```

Python callers can import `handle_prompt` from `globe.greeting`. If local Ollama or the model is unavailable, the module reports an error.

### Test the module

With local Ollama running and the configured greeting model installed, run the 120 model tests from the project directory.

```powershell
python -m unittest -v tests.test_greeting
```

The suite sends 40 prompts per intent to the real model. It checks each label and verifies that Globe returns a predefined reply for greetings or passes the original message to the Prompt Agent. Each prompt is reported individually, and inference can take several minutes.

## Prompt Agent

The Prompt Agent uses the Greeting Module's decision. A greeting gets the Greeting Module's reply. An unrelated request gets a fixed reply inviting the traveler to ask about routes. For a routing request, the model configured in `prompt_agent` checks whether the origin, destination, or travel date is missing. [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs)

Check `ollama list` for both configured models. Download any missing models during setup. For example, install `gemma4:e4b` with the following command.

```powershell
ollama pull gemma4:e4b
```

Start the conversation from the project directory.

```powershell
python -m globe.prompt_agent
```

1. Enter “Hi, find me the cheapest train to Barcelona tomorrow arriving by 18:00.” Globe saves the original text to `runs/<run_id>/prompts_request.json`.
2. The origin is missing, so Globe asks “Where are you leaving from?” Reply “Ciudad Real” in the same conversation. Globe reads the saved file and records `"origin": "Ciudad Real"` under `answers`.
3. Once all required details have been supplied, the terminal hands the saved file to the Request Agent, which writes `request.json` in the same folder.

Globe searches one departure date at a time. If you answer a date question with “next week” or “this week,” the Prompt Agent asks which day you mean. Reply with a specific date in the same chat to keep the original trip.

Python callers can keep a `PromptAgent` instance per conversation and call `handle_prompt` for each message. The run ID and prompt file path are available during clarification. Wait for `ready_for_request_agent` before handing off the file, or set `build_request=True` on the agent to generate `structured_request_path` automatically. Use `--runs-dir` to choose another folder in the terminal.

Run the handoff tests with `python -m unittest -v tests.test_prompt_agent`. These tests use model responses supplied by the test so they can run without Ollama.

To compare Prompt Agent models, set `prompt_agent` in [models.toml](models.toml) to the installed tag you want to test, then run the same suite for each model with Ollama running.

```powershell
python -m unittest -v tests.test_prompt_agent_models
```

## Request Agent

Globe uses day-first `DD-MM-YYYY` dates and 24-hour `HH:MM` clocks. For example, “leaving at 1pm at 13 may” on 13 December 2026 means a departure at `13:00` on `13-05-2027`. Python checks calendar dates in the original message before using a model’s interpretation. If the date is invalid or several dates are given, Globe asks for one valid departure date.

In the Barcelona example above, the Request Agent reads the original prompt and the “Ciudad Real” clarification. It takes the origin from the answer, resolves “tomorrow” using the date of the original message, and records arrival by 18:00. It records train travel as a requirement and lowest fare as the ranking preference. The [Route Agent](#route-agent) reads the resulting [`request.json`](docs/request-json.md).

To process an existing file directly, pass its path from the project directory.

```powershell
python -m globe.request_agent "runs/<run_id>/prompts_request.json"
```

Add `--reference-date DD-MM-YYYY` to supply the message date for an older file without saved dates. Python callers can use `globe.request_agent.create_request`, which returns the path of the new file.

The [saved examples](tests/fixtures/request_agent) each pair a `prompts_request.json` with the expected `request.json`. The suite processes a temporary copy through the Request Agent using the model configured in `models.toml`. Undated messages use 12 December 2026 so relative dates have a fixed starting point.

```powershell
python -m unittest -v tests.test_request_agent_models
```

## Mock timetable

Globe uses a fictional SQLite database in `data/globe.sqlite3`. It contains 22 cities, 120 direct paths and 80 paths with changes. The default timetable covers **185 days**, from 12 December 2026 through 14 June 2027 inclusive. At 546 departures per day, that gives **101,010 scheduled services**. The [database guide](docs/database-plan.md) explains the tables, the Ciudad Real → Barcelona example and the FastAPI connections.

The generated database stays out of Git because it can contain local search history. On a fresh checkout, create it once from the project directory. This uses Python's SQLite module and local time zone data. It works offline without Ollama.

```powershell
python -m globe.database
```

With the file present, use Python 3.12 or newer to inspect the two pre-made paths from Ciudad Real (`CIR`) to Barcelona (`BCN`) and their ordered connections.

```powershell
python -m sqlite3 data/globe.sqlite3 "SELECT route_id,position,connection_id FROM routes JOIN route_legs USING (route_id) WHERE origin_id='CIR' AND destination_id='BCN' ORDER BY route_id,position;"
```

The generator refuses to overwrite an existing file. To generate another 185-day timetable safely, use `python -m globe.database --output data/preview.sqlite3`. Changing `--start` alone keeps the 185-day duration. To choose a different duration, supply `--days`.

```powershell
python -m globe.database --output data/summer.sqlite3 --start 01-07-2027 --days 31
```

Edit [the fictional network and schedules](globe/mock_network.py) to change the inputs. The [SQL schema](globe/schema.sql) defines the database structure. Run `python -m unittest -v tests.test_database` to check the network and example journeys in temporary databases.

## Timetable API

Open [database health](http://127.0.0.1:8000/api/health) to check the running server, database counts and available dates. If the server is stopped, run the following command from the project directory with the virtual environment active. SQLite opens the existing file when needed. Timetable lookups work without Ollama or Streamlit.

```powershell
python -m globe.gui
```

FastAPI opens `data/globe.sqlite3` by default. Check `GET /api/health` for `services` of `101010`, `first_date` of `12-12-2026` and `last_date` of `14-06-2027`. To use a custom timetable, start the server with `python -m globe.gui --database data/summer.sqlite3`. The API reads counts and dates from the selected file. Globe listens on `127.0.0.1:8000` by default. The [API schema](http://127.0.0.1:8000/openapi.json) describes the request and response fields.

### Try the Ciudad Real to Barcelona example

Run this in a second PowerShell terminal. The first call finds pre-made paths for the day. The second uses their connection IDs to retrieve actual departures. Both calls leave the database unchanged.

```powershell
$base = 'http://127.0.0.1:8000/api'
$paths = Invoke-RestMethod -Uri "$base/routes?origin=Ciudad%20Real&destination=Barcelona&date=13-12-2026"
$paths.routes | ConvertTo-Json -Depth 5

$body = @{ connection_ids = $paths.connection_ids; start_date = $paths.date } | ConvertTo-Json
$timetable = Invoke-RestMethod -Uri "$base/timetable/lookup" -Method Post -ContentType 'application/json' -Body $body
$timetable.services | Format-Table connection_id, mode, departure_local, arrival_local, fare_cents
$timetable.stops | Format-Table
$timetable.transfers | Format-Table
```

Expect two paths and nine departures across three connections. The direct train costs 5,500 cents (€55). The 14:00 train to Madrid arrives at 15:00. Madrid Atocha requires 20 minutes to change, so the 15:10 train leaves too early. The 15:30 train reaches Barcelona at 18:00 for a combined €40.

Run `python -m unittest -v tests.test_timetable_api` to test the HTTP endpoints against temporary SQLite databases.

## Route Agent

The [Route Agent](globe/route_agent.py) checks every hard requirement in Python. Start the [local API](#timetable-api) first. With the configured models running locally, the first call below saves the trip. The second runs the search. If you already have an unused `runs/<run_id>/request.json`, use its folder name as `$runId` and skip the chat call. Searching a saved request works without Ollama.

```powershell
$base = 'http://127.0.0.1:8000/api'
$body = @{
    conversation_id = [guid]::NewGuid().ToString()
    message = 'Find the cheapest train from Ciudad Real to Barcelona on 13 December 2026 arriving by 18:00.'
} | ConvertTo-Json
$trip = Invoke-RestMethod -Uri "$base/chat" -Method Post -ContentType 'application/json' -Body $body
$runId = $trip.run_id
$result = Invoke-RestMethod -Uri "$base/runs/$runId/search" -Method Post
$result.qualifying_journeys | Format-Table route_id, duration_minutes, total_cents, option_id
$result.rejected_journeys | ConvertTo-Json -Depth 6
$result.diagnostics | Format-Table
```

1. The agent saves both paths in `selected_routes.json` before applying any restrictions.
2. It checks all nine departures, rejects the 15:10 connection and accepts the 15:30 train. The latter arrives exactly at the 18:00 deadline.
3. In `matching_routes.json`, the €55 direct train and €40 train journey via Madrid qualify. The €30 direct bus is saved separately with the train-only rejection reason. No ranking is performed. The API returns this same file's contents.

An exact time stays strict. If nothing qualifies at that time, `suggestion` can offer the closest same-day journey that meets all the other requirements. It stays outside both journey counts. See the [walkthrough](docs/route-agent-plan.md) for all checks. A run ID is used once so a new search cannot overwrite an earlier fare record.

### Test the Route Agent

Run the [50 saved requests](tests/fixtures/route_agent) from the project directory. The [test suite](tests/test_route_agent_requests.py) starts its own local FastAPI server and gives each case a fresh copy of the fictional timetable. It leaves `runs/` and `data/globe.sqlite3` untouched. No model is needed.

```powershell
python -m unittest -v tests.test_route_agent_requests
```

Each test copies its `request.json` into a temporary run and calls the search endpoint. For example, [case 01](tests/fixtures/route_agent/01_train_by_six/request.json) checks that `selected_routes.json` already contains both paths when the agent asks for departures. It compares all nine services with SQLite, then checks the two qualifying train journeys, rejected bus and missed connections in `matching_routes.json`.

The cases combine checks where one request can expose several mistakes. Cases 34 and 35 keep the same 30-minute wait in Madrid and change the minimum from 30 to 31 minutes. Only the first case should accept that connection. Cases 46–50 check that errors leave no completed results.

Run `python -m unittest -v tests.test_route_agent` for the additional integration tests, including Streamlit with fixed replies for the earlier models.

## Ranking Agent

After the [Route Agent example](#route-agent), run this command in the same PowerShell window. Streamlit calls this endpoint automatically.

```powershell
$ranking = Invoke-RestMethod -Uri "$base/runs/$runId/rank" -Method Post
$ranking.message
$ranking.ranked_journeys | Format-Table rank, route_id, total_cents, duration_minutes, transfer_count, score
$ranking.ranked_journeys | Where-Object option_id -EQ $ranking.best_option_id
```

The [Ranking Agent](globe/ranking_agent.py) reads `request.json` and `matching_routes.json`. For the cheapest train arriving by 18:00 it considers the €40 journey via Madrid and the €55 direct journey. The €30 bus was rejected and stays unranked. The Madrid option wins with 119.48 points against 145.21. The Prompt Agent explains that you save €15, travel an hour longer and make one extra transfer.

When fare is the top priority, `fare_first_minutes_per_point` reduces the influence of travel time. With all modes allowed, the [€30 direct bus wins by 0.28 points](docs/ranking-agent-plan.md#ciudad-real-to-barcelona). Fastest and fewest-transfer searches keep the usual time weight.

**Change the weights** in [ranking_weights.toml](ranking_weights.toml) and start a fresh trip. No restart is required. The three multipliers follow the traveler's priority order. A lower total score determines the highlighted Best route. The alternatives stay in priority order. See [the scoring examples](docs/ranking-agent-plan.md) for all nine comparisons.

FastAPI saves the verified list to `runs/<run_id>/routes_list.json` and records priority ranks in SQLite. Retrying `/rank` keeps the original scores and fares. If Ollama is unavailable or returns an invalid decision, the search remains available for retry. An empty search returns the recorded reasons without calling the ranking model.

Run `python -m unittest -v tests.test_ranking_agent` for arithmetic, file, API and planner checks with simulated model responses. Run `python -m unittest -v tests.test_ranking_agent_models` to test the configured local model.

## Prompt Agent answers

After the [ranking example](#ranking-agent), read the answer for the same trip. The planner makes this call automatically.

```powershell
$answer = Invoke-RestMethod -Uri "$base/runs/$runId/answer"
$answer.best_route | Format-List route_id, total_cents, duration_minutes, transfer_count
$answer.reply
$answer.alternatives | Format-Table rank, route_id, total_cents, duration_minutes
$answer.advice
```

1. **Read the saved result.** The [Prompt Agent](globe/prompt_agent.py) opens `runs/<run_id>/routes_list.json`. In the train example, `best_option_id` identifies the €40 journey from Ciudad Real via Madrid to Barcelona.
2. **Prepare the comparison.** The agent places that journey in `best_route`. The €55 direct train becomes option 1 in `alternatives`. Python checks the fares, durations and transfers. Going via Madrid costs €15 less, takes an hour longer and adds one change.
3. **Write the answer.** The [local writer](globe/prompt_answers.py) uses the same `prompt_agent` model as the clarification step. It joins the verified facts into a short explanation and chooses a closing note. Python pairs each suggestion with its reason before the model sees it. If all displayed journeys have one transfer, none of the suggestions mentions fewer changes. If one has fewer transfers, Globe can describe that as a possible comfort benefit. The timetable has no seat ratings.
4. **Show the options.** The planner highlights the winner once, then numbers up to ten alternatives in saved order. Each shows its stops, local times, fares and transfers. Option numbers refer to the displayed list. The original ranks and stable IDs stay intact, even when the weighted winner was further down the list. The full ranking remains available in **Search files**.

Python checks the explanation and advice separately and retries any rejected part once. If either part still fails, the answer API returns the ranked routes with both `reply` and `advice` set to `null`. The planner shows the highlighted best route and numbered alternatives without commentary, warnings or a retry button. If the local writer is unavailable on the initial call, the planner keeps the ranking visible and offers **Retry answer**. None of these steps repeats the search, changes the ranking or adds a search file.

An empty result uses the recorded search reasons and asks which requirement to change. A nearby departure or arrival time stays separate.

Run `python -m unittest -v tests.test_prompt_answers` for offline checks or `python -m unittest -v tests.test_prompt_answers_models` to test the configured local writer.

## Streamlit trip planner

From the project directory, install the dependencies once with a standard Python 3.11 or newer environment. With local Ollama running, start FastAPI in the first terminal.

```powershell
python -m pip install -r requirements.txt
python -m globe.gui
```

Start the planner in a second terminal from the same directory and Python environment.

```powershell
python -m streamlit run streamlit_app.py
```

Open [Globe on this computer](http://127.0.0.1:8501/). Choose an example or type a trip in your own words. Try “Find me the cheapest train to Barcelona tomorrow,” then reply “Ciudad Real” when Globe asks where you’re leaving from. After clarification, the planner lets you download `prompts_request.json` and the structured `request.json`.

Streamlit sends the conversation to FastAPI on this computer. Once the request is complete, the planner calls the same search, ranking and [answer](#prompt-agent-answers) endpoints as the terminal. It keeps excluded journeys and time suggestions separate. Download the original results as `matching_routes.json` and the ranked results as `routes_list.json`.

The [Best route animation](globe/animation) follows the highlighted journey’s legs. For the €40 train journey, the first train stops at Madrid before the second leaves for Barcelona. Each leg gets the same space on the line. The itinerary below shows the actual travel and transfer times. Use **Pause**, **Resume** or **Replay** without repeating the search. With reduced motion enabled, the card opens on the completed trip.

The vehicles are local 3D renders. The browser moves them along a road, railway, flight arc or ferry crossing. Only a selected winner gets an animation. The alternatives, excluded journeys and searches with no winner stay still.

To try the same conversation directly through FastAPI, reuse one conversation ID for both messages. The final response includes the contents of `request.json` in `request`.

```powershell
$tripId = [guid]::NewGuid().ToString()
$tripUrl = 'http://127.0.0.1:8000/api/chat'
foreach ($tripMessage in @('Find me the cheapest train to Barcelona tomorrow', 'Ciudad Real')) {
    $tripBody = @{ conversation_id = $tripId; message = $tripMessage } | ConvertTo-Json
    Invoke-RestMethod -Uri $tripUrl -Method Post -ContentType 'application/json' -Body $tripBody
}
```

## Business Integration

Open [Business Integration](http://127.0.0.1:8501/?view=Business%20Integration) beside **Trip planner**. The tab reads the latest completed search, including one made from the terminal. Use **Refresh** after an external search or ranking finishes. Opening a report works without Ollama. On an older installation, update the local environment with `python -m pip install -r requirements.txt` for the Streamlit tabs.

The [dashboard guide](docs/business-integration-plan.md) explains how Globe counts journeys, restrictions and legs. The pie shows the share of all legs by mode. The **Journeys** column counts a two-train journey once for Train. The price distribution and price versus duration plot use the full ranking. Select a row in **Journey details** to inspect the stops, transfers and rejection reasons.

### Compare the API with the dashboard

After running a [route search](#route-agent) and [ranking](#ranking-agent), read the saved result in PowerShell.

```powershell
$base = 'http://127.0.0.1:8000/api/runs'
$latest = Invoke-RestMethod -Uri "$base/latest"
$report = Invoke-RestMethod -Uri "$base/$($latest.run_id)/results"
$report.journeys
$report.legs_by_mode
$report.comparison | Format-Table route_id, total_cents, duration_minutes
$report.options | Where-Object option_id -eq $report.best_option_id
```

Compare the run ID, counts and recommendation with the dashboard. For the train-only Ciudad Real → Barcelona example arriving by 18:00, Globe finds three journeys, excludes one bus and ranks two trains. The pie counts three train legs and one bus leg.

For the fare demonstration, open **Change a mock fare and repeat the trip**, select the direct train, enter **35.00** and choose **Update fare and repeat trip**. This changes that departure in the local timetable for future searches. Globe repeats the saved request under a new ID, runs the normal ranking and adds the result to the planner. The €35 direct train now beats €40 via Madrid. Repeat with **55.00** to restore the original mock fare. Prior search records keep their saved prices.

Run `python -m unittest -v tests.test_business_integration` to check the API and Streamlit together with temporary timetables and simulated model replies.
