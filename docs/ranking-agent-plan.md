# Ranking Agent

Globe answers two questions for the same trip. **Priority rank** is the order the traveler asked for. **Best route** is the one highlighted recommendation. The weights affect only the second decision.

## Adjust the weights by hand

Edit [ranking_weights.toml](../ranking_weights.toml) at the project root and start a new trip. The agent reads it when ranking a new search. No server restart is needed. A completed run keeps its original settings, even if a fare or the configuration changes later.

| Setting | Selected value | What it controls |
| --- | ---: | --- |
| `first` | 4.5 | Multiplier for the first priority |
| `second` | 2.1 | Multiplier for the second priority |
| `third` | 1.3 | Multiplier for the third priority |
| `euros_per_point` | 2 | Each additional €2 costs one base point |
| `minutes_per_point` | 10 | Minutes per base point when time or transfers come first |
| `fare_first_minutes_per_point` | 18.75 | Minutes per base point when fare comes first |
| `transfer_growth` | 0.1 | How much more each change costs after the second |

Larger multipliers give a priority more influence. Larger units give fare or duration less influence. Keep multipliers and units positive. Use zero or more for growth. Choose the installed Ollama model separately under `ranking_agent` in [models.toml](../models.toml).

## Ciudad Real to Barcelona

For “Find the cheapest route from Ciudad Real to Barcelona tomorrow,” each 10 minutes of travel adds `2.1 × 10 / 18.75 = 1.12` points. Two of the nine qualifying journeys on 16 December 2026 are particularly close.

| Journey | Fare points | Time points | Transfer points | Total |
| --- | ---: | ---: | ---: | ---: |
| €30 direct bus, 10:00–17:30 | 67.50 | 50.40 | 1.30 | **119.20** |
| €40 trains via Madrid, 14:00–18:00 | 90.00 | 26.88 | 2.60 | 119.48 |

The bus saves €10 and avoids a transfer, worth 23.80 points together. The train saves 210 minutes, worth 23.52 points. The bus wins by **0.28 points**. The fare-sorted list keeps all nine journeys in the same order. The Prompt Agent highlights the bus and displays the remaining eight once each.

Older runs without the fare-first setting keep their saved `minutes_per_point` for every preference. With the original 10 minutes per point the train won 143.00 to 163.30.

## Walk through the €3 example

The traveler wants the cheapest route. The [Request Agent](request-json.md) saves `preferences: ["lowest_fare"]`. The [Route Agent](route-agent-plan.md) has already enforced all requirements. For example, “no trains” would have removed journeys containing a train leg from consideration. Imagine it passes these three eligible options to ranking.

| Option | Fare | Minutes | Transfers | Priority rank | Weighted points |
| --- | ---: | ---: | ---: | ---: | ---: |
| A | €40 | 180 | 5 | 1 | 118.74 |
| B | €41 | 180 | 3 | 2 | **117.74** |
| C | €43 | 180 | 0 | 3 | 118.21 |

1. **Order the alternatives.** Sort by fare, then time, then transfers. A has the lowest fare and keeps rank 1.
2. **Choose the recommendation.** B costs €1 more than A but saves two changes. B has the lowest score. In a search with only A and C, the direct option C would win.
3. **Pass the result to the Prompt Agent.** Save A, B and C once each in `ranked_journeys` and set `best_option_id` to B's stable ID. The planner displays B first with the comparison, then A and C. It never counts B twice.

## How to calculate the scores

Read the traveler's priorities in order, then append any unused defaults in their usual order. For the ordinary list, compare the next value only when the previous values tie. Preserve the Route Agent's original order on an exact tie.

| Traveler asks for | Saved `preferences` | Priority order |
| --- | --- | --- |
| No preference | `[]` | Time → transfers → price |
| “Fastest” | `["shortest_duration"]` | Time → transfers → price |
| “Fewest transfers” | `["fewest_transfers"]` | Transfers → time → price |
| “Cheapest” | `["lowest_fare"]` | Price → time → transfers |
| “Fastest, then cheapest” | `["shortest_duration", "lowest_fare"]` | Time → price → transfers |
| “Cheapest, then fewest changes” | `["lowest_fare", "fewest_transfers"]` | Price → transfers → time |

“As few changes as possible” is a preference. Hard limits such as “direct only” remain unsupported by the Request Agent.

For each qualifying journey, calculate three base values.

- **Fare** is the total cents divided by 100 and then by `euros_per_point`.
- **Time** is the elapsed `duration_minutes` divided by `fare_first_minutes_per_point` when fare comes first, and by `minutes_per_point` otherwise. Scheduled waits are already included.
- **Transfers** equal the number of legs minus one. The base weight starts at 1 for a direct journey. The first two changes each add 1. The next steps add 1.1, 1.2, 1.3 and so on at the selected growth rate. This measures inconvenience, without changing fares or predicting delays.

| Transfers | 0 | 1 | 2 | 3 | 4 | 5 | 6 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Increase from previous | — | +1 | +1 | +1.1 | +1.2 | +1.3 | +1.4 |
| Transfer weight | **1** | **2** | **3** | **4.1** | **5.3** | **6.6** | **8** |

For any transfer count `n`, let `k = max(0, n − 2)`. The weight is `1 + n + transfer_growth × k × (k + 1) / 2`.

**Score = 4.5 × first base value + 2.1 × second base value + 1.3 × third base value.** The lowest total wins. Python compares exact fractions and uses the better priority rank on an exact score tie. Every qualifying journey competes. There is no separate cap on price, time or changes.

For B in the example, `4.5 × 20.5 + 2.1 × 9.6 + 1.3 × 4.1 = 117.74`. With only “fewest transfers” specified, the same multipliers would apply to transfers, time and fare respectively. At equal fares the first extra change must save more than 21.43 minutes to win, or 22 whole minutes. With equal durations it must save at least €6.93.

## All nine calibration examples

In the table, each journey is shown as **euros / minutes / transfers**. Scores use the selected settings above. The [tests](../tests/test_ranking_agent.py) pin those settings so you can edit the live file independently.

| First priority | A | B | C | Scores in A, B, C order | Best |
| --- | --- | --- | --- | --- | --- |
| Transfers | 40 / 180 / 0 | 40 / 160 / 1 | 40 / 150 / 2 | 68.30, 68.60, 71.00 | A |
| Transfers | 40 / 180 / 0 | 34 / 180 / 1 | 29 / 180 / 2 | 68.30, 68.90, 70.15 | A |
| Transfers | 40 / 200 / 2 | 40 / 183 / 3 | 40 / 166 / 4 | 81.50, 82.88, 84.71 | A |
| Fare | 40 / 180 / 5 | 41 / 180 / 3 | 43 / 180 / 0 | 118.74, 117.74, 118.21 | B |
| Fare | 40 / 180 / 1 | 43 / 180 / 0 | — | 112.76, 118.21 | A |
| Fare | 40 / 240 / 1 | 48 / 180 / 0 | 55 / 175 / 0 | 119.48, 129.46, 144.65 | A |
| Time | 40 / 180 / 4 | 40 / 185 / 2 | 40 / 199 / 1 | 118.13, 115.55, 119.75 | B |
| Time | 40 / 180 / 5 | 43 / 179 / 3 | — | 120.86, 117.11 | B |
| Time | 49 / 150 / 0 | 40 / 165 / 0 | — | 101.45, 102.35 | A |

## How the agents communicate

```text
request.json                       matching_routes.json
    │ preferences                         │ qualifying journeys
    └───────────────────┬─────────────────┘
                        ↓
           Ranking Agent on this computer
           1. Python calculates priorities and scores
           2. Gemma nominates one journey
           3. Python verifies every ID and the winner
                        ↓
               FastAPI records the result
               ├─ routes_list.json → Prompt Agent summary and planner
               └─ journey_results.rank → priority ranks in SQLite
```

[FastAPI](../globe/search_api.py) keeps route search, ranking and answering separate. After `POST /api/runs/{run_id}/search`, the planner calls `POST /api/runs/{run_id}/rank` and then `GET /api/runs/{run_id}/answer`. See the [terminal example](../README.md#ranking-agent).

The [Ranking Agent](../globe/ranking_agent.py) reads both inputs for that run. It gives each qualifying option a short number in priority order. The local model receives those references and their score totals. It returns the complete priority list and a separate winner. Python rejects omissions, duplicate or reordered entries, unknown IDs and incorrect winners. It maps the references back to the original `option_id` values and copies fares, times, stops and legs from the Route Agent. Multiple departures can share a `route_id`.

For long lists, Gemma compares groups of up to nine options and then compares the group winners. Every journey enters the first round and keeps its original priority rank. A group winner must have the lowest score within its group. Because the score of a journey is independent of the other journeys, the overall minimum always survives to the last round. Ties keep their original priority order throughout.

The fifth file, `runs/<run_id>/routes_list.json`, contains the ordered journeys and their scores, the traveler's priorities, the selected weights, the winning ID, and the difference between the winner and the first alternative. The [Prompt Agent](../globe/prompt_agent.py) reads this file, checks the comparison against the journeys and asks its local model to explain the choice. The [planner](../README.md#prompt-agent-answers) shows the winner followed by up to ten alternatives. Every ranked journey remains in the file. Only FastAPI updates SQLite. Rejected journeys keep empty ranks and missed connections stay separate.

## Empty searches and retries

- With no matches, skip the model and save an empty list, no winner and the recorded reasons. An exact-time suggestion remains outside the ranking.
- A model or validation failure leaves the completed search and earlier files intact. The planner displays unranked journeys and offers **Retry ranking**. Inference uses the [local Ollama client](../globe/ollama.py) without downloads or an external fallback.
- The API checks the saved facts before ranking and again before publication. The output is written atomically. If the SQLite commit fails after the file is written, another ranking request rechecks the file against the original inputs and restores missing database ranks. Conflicting saved results produce an error.

Run `python -m unittest -v tests.test_ranking_agent` for offline checks with simulated model responses. Run `python -m unittest -v tests.test_ranking_agent_models` to exercise the configured local model.
