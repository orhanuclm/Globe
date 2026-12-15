# Request Agent and `request.json`

## Handoff

The Prompt Agent saves the traveler's original message and clarification answers in `runs/<run_id>/prompts_request.json`. When the trip is ready, the Request Agent reads that file and writes the structured `request.json` in the same folder. The Route Agent uses the structured request to look up timetable data.

### Input from the Prompt Agent (`prompts_request.json`)

On 11 December 2026, the traveler says “Find me the cheapest train to Barcelona tomorrow arriving by 18:00.” The Prompt Agent asks “Where are you leaving from?” The traveler replies “Ciudad Real.” The file contains both messages when the Request Agent receives it.

```json
{
  "prompt": "Find me the cheapest train to Barcelona tomorrow arriving by 18:00.",
  "answers": {
    "origin": "Ciudad Real"
  }
}
```

New runs also save a `message_dates` object in `prompts_request.json`. It records the local calendar date for `prompt` and each answer key, such as `origin`. A relative date uses the date of the message containing it. For older files, `--reference-date DD-MM-YYYY` supplies the date for undated messages. The default is the current local date.

### Output from the Request Agent (`request.json`)

The Request Agent takes the run ID from the containing folder and puts the “Ciudad Real” clarification in `origin.city`. It resolves “tomorrow” to 12 December, records train travel and the arrival deadline as requirements, and records lowest fare as the ranking preference.

```json
{
  "run_id": "93ccc7d8033b4d7b8ada989fc6cb32f8",
  "origin": {
    "city": "Ciudad Real"
  },
  "destination": {
    "city": "Barcelona"
  },
  "travel_date": "12-12-2026",
  "time_constraints": [
    {"event": "arrival", "relation": "by", "time": "18:00"}
  ],
  "restrictions": {
    "allowed_modes": ["train"]
  },
  "preferences": ["lowest_fare"]
}
```

The [Route Agent](route-agent-plan.md) checks paths, stops, times, transfers, modes and required intermediate cities in Python. An arrival by 18:00 includes a journey that reaches Barcelona at 18:00. Only qualifying journeys go to the [Ranking Agent](ranking-agent-plan.md).

## Fields

New calendar fields in saved requests, search records and FastAPI responses use `DD-MM-YYYY`. Existing `YYYY-MM-DD` dates remain readable. Clock conditions use `HH:MM`. SQLite dates, service IDs and timestamps with time zone offsets retain their ISO representation so existing searches and overnight comparisons stay valid. Globe preserves the traveler’s own words in the original prompt and answers.

| Field | What it holds |
| --- | --- |
| `run_id` | The ID of this search, shared by its saved files. |
| `origin`, `destination` | A timetable city name and an optional `stop` when the traveler names a specific station, stop, or airport. |
| `travel_date` | The calendar date as `DD-MM-YYYY`. Relative dates use the calendar date of the message that supplied the date. A calendar date without a year uses its next occurrence, including the message date itself. |
| `time_constraints` | A list of conditions on the first departure or final arrival. Each condition keeps the endpoint event, the time relation, and the local clock time as `HH:MM`. An empty list means the traveler supplied no clock conditions. |
| `restrictions` | Hard requirements. An empty object means the traveler supplied no additional restrictions. |
| `preferences` | The traveler's ordered criteria, drawn from `lowest_fare`, `shortest_duration` and `fewest_transfers`. An empty list uses time, transfers and fare in that order. |

## How wording maps to fields

| Traveler says | Representation |
| --- | --- |
| “Ciudad Real to Barcelona at 13:00” | `{"event": "departure", "relation": "at", "time": "13:00"}`. A lone clock time defaults to departure. |
| “Reaching there at 13:00” | `{"event": "arrival", "relation": "at", "time": "13:00"}` |
| “Leave after 09:00 and arrive by 18:00” | Two entries in `time_constraints`, one for departure `after` 09:00 and one for arrival `by` 18:00. |
| “Only by train or bus” | `"allowed_modes": ["train", "bus"]` |
| “No flights” | `"excluded_modes": ["flight"]` |
| “Must include a train leg” | `"required_modes": ["train"]` |
| “Via Madrid” | `"via": ["Madrid"]` |
| “Fastest, then cheapest” | `"preferences": ["shortest_duration", "lowest_fare"]`, in the order the traveler specified. |
| “Fewest changes, then cheapest” | `"preferences": ["fewest_transfers", "lowest_fare"]`. A strict limit on changes is a separate, unsupported requirement. |
| “5 days later” | `travel_date` is five calendar days after the date of the message containing that phrase. |
| “First of May” | `travel_date` is the next 1 May on or after the date of the message. |

`by` and `at_or_after` include the stated time. `before` and `after` are strict. `at` requires that exact minute on the requested date. If nothing qualifies, the Route Agent checks for the closest same-day alternative that meets every other requirement. It keeps this suggestion separate from matches. If the traveler names multiple ranking criteria without specifying priority, the Request Agent keeps the order in which they appear. A hard requirement outside the supported fields, such as a fare limit, produces an error before `request.json` is written.

## Open decisions

Which additional hard requirements should Globe support, and should the Prompt Agent ask a follow-up when a requirement is unresolved?
