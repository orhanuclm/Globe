# Request Agent and `request.json`

## Proposed handoff

The Prompt Agent saves the traveler's original message and clarification answers in `runs/<run_id>/prompts_request.json`. When the Prompt Agent signals that the trip is ready, the Request Agent reads that file and writes `request.json` in the same folder. It uses the same run ID.

For example, the traveler says “Find me the cheapest train to Barcelona tomorrow arriving by 18:00.” The Prompt Agent asks where they are leaving from and saves “Ciudad Real” as the `origin` answer. In this example the traveler sent the request on 11 December 2026. The Request Agent resolves “tomorrow” to 12 December, records train travel and the arrival deadline as requirements, and records lowest fare as the ranking preference.

```json
{
  "run_id": "93ccc7d8033b4d7b8ada989fc6cb32f8",
  "source": {
    "prompt": "Find me the cheapest train to Barcelona tomorrow arriving by 18:00.",
    "answers": {
      "origin": "Ciudad Real"
    }
  },
  "origin": {
    "city": "Ciudad Real"
  },
  "destination": {
    "city": "Barcelona"
  },
  "travel_date": "2026-12-12",
  "time_constraints": [
    {"event": "arrival", "relation": "by", "time": "18:00"}
  ],
  "restrictions": {
    "allowed_modes": ["train"]
  },
  "preferences": ["lowest_fare"]
}
```

The Router Agent uses the cities and date to look for paths and connects timetable services that meet the requested times. An arrival by 18:00 includes a journey that reaches Barcelona at 18:00. The Ranking Agent filters for the traveler's hard restrictions and puts the lowest total fare first among the eligible journeys.

## Fields

| Field | What it holds |
| --- | --- |
| `run_id` | The ID of this search, shared by its saved files. |
| `source.prompt`, `source.answers` | The original wording and the answers already saved by the Prompt Agent. |
| `origin`, `destination` | A timetable city name and an optional `stop` when the traveler names a specific station, stop, or airport. |
| `travel_date` | The calendar date as `YYYY-MM-DD`. To resolve a relative date reliably, the Request Agent needs the date on which the traveler supplied that phrase. The current prompt file has no message timestamps. |
| `time_constraints` | A list of conditions on the first departure or final arrival. Each condition keeps the endpoint event, the time relation, and the local clock time as `HH:MM`. An empty list means the traveler supplied no clock conditions. |
| `restrictions` | Hard requirements. An empty object means the traveler supplied no additional restrictions. |
| `preferences` | The traveler's requested sorting criteria, such as `lowest_fare` or `shortest_duration`. An empty list means the traveler gave no ranking preference. |

## How wording maps to fields

| Traveler says | Proposed representation |
| --- | --- |
| “Ciudad Real to Barcelona at 13:00” | `{"event": "departure", "relation": "at", "time": "13:00"}`. A lone clock time defaults to departure. |
| “Reaching there at 13:00” | `{"event": "arrival", "relation": "at", "time": "13:00"}` |
| “Leave after 09:00 and arrive by 18:00” | Two entries in `time_constraints`, one for departure `after` 09:00 and one for arrival `by` 18:00. |
| “Only by train or bus” | `"allowed_modes": ["train", "bus"]` |
| “No flights” | `"excluded_modes": ["flight"]` |
| “Must include a train leg” | `"required_modes": ["train"]` |
| “Via Madrid” | `"via": ["Madrid"]` |
| “Fastest, then cheapest” | `"preferences": ["shortest_duration", "lowest_fare"]`, in the order the traveler specified. |

## Decisions for the first version

1. Should “at 13:00” require an exact timetable match, search for departures at or after 13:00, or look for the closest departure? Does “arrive at 13:00” follow the same rule for arrivals?
2. Which additional hard requirements should the first version support? Examples include direct only, maximum transfers, and a fare limit. If a requirement cannot be resolved, should the Prompt Agent ask the traveler to clarify before the search proceeds?
3. If the traveler says “cheapest and fastest” without giving either priority, should Globe ask which matters more or show the best option for each?
