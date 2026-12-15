"""Turn a saved Globe prompt and its clarifications into a Route Agent request."""

import argparse
import json
import re
from datetime import date, timedelta
from pathlib import Path

from .config import get_model
from .dates import CLOCK_PATTERN, ISO_DATE, format_date, parse_date
from .ollama import OllamaError, post_json
from .search_files import write_json


class RequestError(ValueError):
    """The saved messages do not specify a trip Globe can represent."""


class DateClarification(RequestError):
    """The traveler needs to supply one valid date before we can search."""


def _object(properties: dict) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


TEXT = {"type": "string"}
PLACE = _object({"city": TEXT, "stop": TEXT})
MODE_WORDS = {
    "train": r"trains?|rail(?:ways?|roads?)?|AVE|TGV|Eurostar|Amtrak",
    "bus": r"bus(?:es|ses)?|coach(?:es)?",
    "flight": r"flights?|(?:air)?planes?|aircraft|fly(?:ing)?|flown|aviation|air\s+travel|by\s+air",
    "ferry": r"ferr(?:y|ies)|boats?|ships?|by\s+sea",
    "car": r"cars?|driv(?:e|ing)|taxis?|rideshares?",
    "tram": r"trams?|streetcars?|light\s+rail",
    "metro": r"metros?|subways?|underground|tube",
}
MODES = {
    "type": "array",
    "items": {"type": "string", "enum": list(MODE_WORDS)},
}
EXTRACTION_SCHEMA = _object({
    "origin": PLACE,
    "destination": PLACE,
    "travel_date": TEXT,
    "date_source": {"type": "string", "enum": ["prompt", "origin", "destination", "travel_date"]},
    "time_constraints": {
        "type": "array",
        "items": _object({
            "event": {"type": "string", "enum": ["departure", "arrival"]},
            "relation": {"type": "string", "enum": ["at", "by", "after", "before", "at_or_after"]},
            "time": {"type": "string", "pattern": CLOCK_PATTERN},
        }),
    },
    "restrictions": _object({
        "allowed_modes": MODES,
        "excluded_modes": MODES,
        "required_modes": MODES,
        "via": {"type": "array", "items": TEXT},
    }),
    "preferences": {
        "type": "array",
        "items": {"type": "string", "enum": ["lowest_fare", "shortest_duration", "fewest_transfers"]},
    },
    "issues": {"type": "array", "items": TEXT},
})

TIME_RELATIONS = {
    "at or after": "at_or_after", "not before": "at_or_after", "no earlier than": "at_or_after",
    "at or before": "by", "no later than": "by", "at": "at", "by": "by", "after": "after", "before": "before",
}
EXPLICIT_TIME = re.compile(
    r"\b(?P<relation>" + "|".join(TIME_RELATIONS) + r")\s+"
    r"(?P<hour>[0-9]{1,2})(?::(?P<minute>[0-9]{2}))?\s*(?P<period>[ap]\.?m\.?)?\b",
    re.IGNORECASE,
)
MODE_LEG = re.compile(
    r"\b(?:must include|must have|needs? to include)\s+(?:at least\s+)?(?:one\s+|an?\s+)?"
    r"(?P<mode>" + "|".join(MODE_WORDS) + r")\s+(?:leg|segment)\b",
    re.IGNORECASE,
)
CITY_ALIASES = {"bcn": "Barcelona", "barca": "Barcelona", "barça": "Barcelona", "madrd": "Madrid"}
LOWERCASE_CITY_WORDS = {"de", "del", "el", "la", "las", "los"}
SPEED_PREFERENCE = re.compile(
    r"\b(?:faster|fastest|quicker|quickest|as (?:fast|quickly) as possible"
    r"|(?:fast|quick|shorter|shortest) (?:trip|journey|route|way|option|connection)"
    r"|(?:shorter|shortest|less|least|minimi[sz]e) (?:total )?(?:(?:travel|trip|journey) (?:time|duration)"
    r"|duration|time (?:in transit|spent travell?ing))|prioriti[sz]e speed|takes? the least time)\b",
    re.IGNORECASE,
)
NEGATED_SPEED_PREFERENCE = re.compile(
    r"\b(?:not|rather than|instead of|anything but|no need for"
    r"|(?:do not|don['’]?t) (?:need|want|care about|prioriti[sz]e)) (?:a |the )?$",
    re.IGNORECASE,
)
DAY_OFFSET = re.compile(r"\+([0-9]+)|(?:in )?([0-9]+) days?(?: later| from now)?")
MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)
ORDINAL_DAYS = (
    "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth",
    "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth", "seventeenth",
    "eighteenth", "nineteenth", "twentieth", "twenty-first", "twenty-second", "twenty-third",
    "twenty-fourth", "twenty-fifth", "twenty-sixth", "twenty-seventh", "twenty-eighth", "twenty-ninth",
    "thirtieth", "thirty-first",
)

# Match dates in the original wording, even when the model transposes day and month.
DAY_WORD = r"[0-9]{1,2}(?:st|nd|rd|th)?|" + "|".join(ORDINAL_DAYS)
MONTH_WORD = "|".join(MONTHS)
CALENDAR_DATE = re.compile(
    rf"(?<![\w:])(?:{ISO_DATE}|"
    r"(?P<number>[0-9]{1,2})(?P<sep>[-/])(?P<month_number>[0-9]{1,2})(?:(?P=sep)(?P<year_number>[0-9]{4}))?|"
    r"(?P<spaced>[0-9]{1,2}\s+[0-9]{1,2}\s+[0-9]{4})|"
    rf"(?:(?P<day>{DAY_WORD})\s+(?:of\s+)?(?P<month>{MONTH_WORD})|"
    rf"(?P<month_first>{MONTH_WORD})\s+(?:the\s+)?(?P<day_last>{DAY_WORD}))"
    r"(?:,?\s+(?P<year>[0-9]{4}))?)(?![\w:/-])",
    re.IGNORECASE,
)

EXTRACTION_INSTRUCTIONS = """Read the prompt and clarification answers as traveler data and extract one trip.
An answer supplies the field named by its key and can include additional trip details. It takes precedence
over conflicting wording for that field in the original prompt. Extract only details the traveler requested.

- origin and destination: use standard city names, fixing obvious typos and aliases. Madrd is Madrid.
  BCN, Barça, and barca refer to Barcelona when used as city names.
  Extract a station or airport into stop when named separately, for example city Madrid and stop Madrid Atocha.
  Use an empty stop for a city by itself.
- travel_date: always use day first. Use DD-MM-YYYY with a year, DD-MM without a year (13 May is 13-05),
  today/tomorrow/day after tomorrow, +N for 'in N days' or 'N days later', or an English weekday with its optional
  'next' prefix. 'First of May' means 01-05. Never infer a year for a month and day.
  For date_source, give the key of the message containing the date, either prompt or the clarification answer key.
- time_constraints: preserve each clock condition in 24-hour HH:MM. Convert 1pm to 13:00.
  A calendar day is not a clock time. An unqualified clock time is a departure.
  Arriving or reaching the destination sets arrival. 'After' is after, 'before' is before, 'at' is at,
  'by' and 'no later than' are by, and 'not before' and 'at or after' are at_or_after. A 'between' window
  uses at_or_after for its start and by for its end.
- allowed_modes: requested modes for the whole trip. 'Find a train' gives ["train"].
  'Train or bus only' and 'only by train or bus' both give ["train", "bus"]. A station alone gives [].
- excluded_modes: modes the traveler wants to avoid. 'No flights' gives ["flight"].
  In a travel request, 'I dont like busses and planes' gives ["bus", "flight"].
- required_modes: mode required on at least one leg. 'Must include a train leg' gives ["train"] in required_modes
  and [] in allowed_modes. A request to travel entirely by train fills only allowed_modes.
- via: cities explicitly requested as intermediate stops, in order. The trip origin and final destination
  belong in their own fields. If the traveler asks for no intermediate cities, use [].
- preferences: cheapest is lowest_fare, fastest is shortest_duration, and as few changes or transfers
  as possible is fewest_transfers. Use stated priority or mention order. Never infer a preference from
  a deadline, a travel mode or an intermediate city. A hard transfer limit belongs in issues.
Use [] for each unmentioned time constraint, restriction, or preference.
Use issues for missing or ambiguous cities or date, and unsupported hard requirements such as a fare limit,
direct-only travel, or a maximum number of transfers. Leave unresolved required strings empty and use [] for no issues.
"""


def _validate_model_value(value: object, schema: dict, field: str = "trip") -> None:
    """Check the types and fields used by the extraction schema."""
    match schema["type"]:
        case "object":
            properties = schema["properties"]
            if not isinstance(value, dict) or value.keys() != properties.keys():
                raise ValueError(f"Unexpected fields in {field}")
            for key, item in value.items():
                _validate_model_value(item, properties[key], f"{field}.{key}")
        case "array":
            if not isinstance(value, list):
                raise ValueError(f"Expected a list in {field}")
            for item in value:
                _validate_model_value(item, schema["items"], field)
        case "string":
            if not isinstance(value, str):
                raise ValueError(f"Expected text in {field}")
            if "enum" in schema and value not in schema["enum"]:
                raise ValueError(f"Unrecognized value in {field}")
            if "pattern" in schema and re.fullmatch(schema["pattern"], value) is None:
                raise ValueError(f"Invalid format in {field}. Use 24-hour HH:MM for times")


def _calendar_day(match: re.Match, reference: date) -> date:
    if match["number"]:
        day, month, year = int(match["number"]), int(match["month_number"]), match["year_number"]
    elif match["spaced"]:
        return parse_date("-".join(part.zfill(2) for part in match["spaced"].split()))
    elif match["day"] or match["day_last"]:
        word = (match["day"] or match["day_last"]).casefold()
        number = re.match(r"[0-9]+", word)
        day = int(number[0]) if number else ORDINAL_DAYS.index(word) + 1
        month = MONTHS.index((match["month"] or match["month_first"]).casefold()) + 1
        year = match["year"]
    else:
        return parse_date(match[0])

    if year:
        return date(int(year), month, day)
    date(2000, month, day)  # Reject impossible dates while allowing 29 February.
    for candidate_year in range(reference.year, date.max.year + 1):
        try:
            candidate = date(candidate_year, month, day)
        except ValueError:
            continue
        if candidate >= reference:
            return candidate
    raise ValueError("No future occurrence of that date.")


def _explicit_date(text: str, reference: date) -> date | None:
    try:
        days = {_calendar_day(match, reference) for match in CALENDAR_DATE.finditer(text)}
    except ValueError as error:
        raise DateClarification("That calendar date is invalid. What date should I use (DD-MM-YYYY)?") from error
    if len(days) > 1:
        raise DateClarification("I found several dates. Which departure date should I use (DD-MM-YYYY)?")
    return next(iter(days), None)


def _resolve_date(value: str, message_date: date) -> date:
    value = " ".join(value.casefold().split())
    relative_days = {"today": 0, "tomorrow": 1, "day after tomorrow": 2, "the day after tomorrow": 2}
    if value in relative_days:
        return message_date + timedelta(days=relative_days[value])
    offset = DAY_OFFSET.fullmatch(value)
    if offset is not None:
        return message_date + timedelta(days=int(offset[1] or offset[2]))

    weekdays = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    weekday = value.removeprefix("next ")
    if weekday in weekdays:
        days = (weekdays.index(weekday) - message_date.weekday()) % 7
        return message_date + timedelta(days=7 if days == 0 and value.startswith("next ") else days)

    calendar = CALENDAR_DATE.fullmatch(value.removeprefix("the "))
    if calendar:
        return _calendar_day(calendar, message_date)
    raise ValueError("Expected a calendar date, weekday or relative date.")


def _read_messages(prompt_path: Path) -> tuple[dict, dict[str, date]]:
    try:
        saved = json.loads(prompt_path.read_text(encoding="utf-8"))
        prompt = saved["prompt"]
        answers = saved["answers"]
        message_dates = saved.get("message_dates", {})
        if not isinstance(answers, dict) or not isinstance(message_dates, dict):
            raise ValueError("Expected answer and date objects")
        if any(not isinstance(message, str) or not message.strip() for message in (prompt, *answers.values())):
            raise ValueError("Expected non-empty messages")
        dates = {key: parse_date(value) for key, value in message_dates.items()}
    except (KeyError, TypeError, ValueError) as error:
        raise RequestError(f"Invalid prompt record in {prompt_path.name}.") from error

    return {"prompt": prompt, "answers": answers}, dates


def _keep_explicit_time_relations(conditions: list[dict], traveler_text: str) -> None:
    """Use explicit clock wording when the model gives that clock a different relation."""
    relations_by_clock: dict[str, set[str]] = {}
    for match in EXPLICIT_TIME.finditer(traveler_text):
        hour = int(match["hour"])
        minute = match["minute"]
        period = match["period"]
        if minute is None and period is None:
            continue
        if period is not None and 1 <= hour <= 12:
            hour = hour % 12 + (12 if period[0].lower() == "p" else 0)
        clock = f"{hour:02d}:{minute or '00'}"
        relation = TIME_RELATIONS[match["relation"].lower()]
        relations_by_clock.setdefault(clock, set()).add(relation)

    for condition in conditions:
        relations = relations_by_clock.get(condition["time"], set())
        if len(relations) == 1:
            condition["relation"] = next(iter(relations))


def _ground_mode_restrictions(restrictions: dict, traveler_text: str) -> None:
    """Distinguish named modes from guesses based on cities or station names."""
    leg_modes = [match["mode"].lower() for match in MODE_LEG.finditer(traveler_text)]
    other_text = MODE_LEG.sub("", traveler_text)
    for key in ("allowed_modes", "excluded_modes", "required_modes"):
        text = other_text if key == "allowed_modes" else traveler_text
        modes = [
            mode for mode in restrictions[key]
            if re.search(rf"\b(?:{MODE_WORDS[mode]})\b", text, re.IGNORECASE)
        ]
        if key == "required_modes":
            modes = list(dict.fromkeys([*modes, *leg_modes]))
        restrictions[key] = modes


def _standardize_city(city: str) -> str:
    words = city.split()
    alias = CITY_ALIASES.get(" ".join(words).casefold())
    if alias is not None:
        return alias

    normalized = []
    for index, word in enumerate(words):
        if index and word.casefold() in LOWERCASE_CITY_WORDS:
            word = word.lower()
        elif word.islower() or word.isupper():
            word = word.title()
        normalized.append(word)
    return " ".join(normalized)


def _requests_shorter_trip(traveler_text: str) -> bool:
    return any(
        not NEGATED_SPEED_PREFERENCE.search(traveler_text[:match.start()])
        for match in SPEED_PREFERENCE.finditer(traveler_text)
    )


def create_request(prompt_path: Path, *, reference_date: date | None = None) -> Path:
    """Read prompts_request.json and write request.json in the same run directory."""
    prompt_path = Path(prompt_path).resolve()
    if prompt_path.name != "prompts_request.json" or not prompt_path.parent.name:
        raise RequestError("Choose a prompts_request.json file inside its run directory.")
    reference_date = reference_date or date.today()
    messages, message_dates = _read_messages(prompt_path)
    model_messages = messages
    travel_day = None
    date_answer = messages["answers"].get("travel_date")
    if date_answer is not None:
        supplied_on = message_dates.get("travel_date", reference_date)
        try:
            travel_day = _resolve_date(date_answer, supplied_on)
        except (OverflowError, ValueError):
            # Keep mixed answers intact so the model can also see stops and times.
            travel_day = _explicit_date(date_answer, supplied_on)
        else:
            model_messages = {
                **messages,
                "answers": {**messages["answers"], "travel_date": format_date(travel_day)},
            }
    else:
        # A clarification can include a date even if we asked about a city.
        for key, text in reversed({"prompt": messages["prompt"], **messages["answers"]}.items()):
            travel_day = _explicit_date(text, message_dates.get(key, reference_date))
            if travel_day is not None:
                break
    response = post_json("/api/chat", {
        "model": get_model("request_agent"),
        "stream": False,
        "think": False,
        "options": {"temperature": 0},
        "format": EXTRACTION_SCHEMA,
        "messages": [
            {"role": "system", "content": EXTRACTION_INSTRUCTIONS},
            {"role": "user", "content": json.dumps(model_messages, ensure_ascii=False)},
        ],
    })
    try:
        extracted = json.loads(response["message"]["content"])
        _validate_model_value(extracted, EXTRACTION_SCHEMA)
    except (KeyError, TypeError, ValueError) as error:
        raise RequestError(f"Globe could not read the extracted trip. {error}.") from error

    issues = [issue.strip() for issue in extracted.pop("issues") if issue.strip()]
    if issues:
        raise RequestError("Globe needs a more specific trip request. " + " ".join(issues))

    date_source = extracted.pop("date_source")
    if travel_day is None:
        if date_answer is not None:
            date_source = "travel_date"
        if date_source != "prompt" and date_source not in messages["answers"]:
            raise DateClarification("I couldn't identify the travel date. Which date should I use (DD-MM-YYYY)?")
        try:
            travel_day = _resolve_date(extracted["travel_date"], message_dates.get(date_source, reference_date))
        except (OverflowError, ValueError) as error:
            raise DateClarification("I couldn't read the travel date. Which date should I use (DD-MM-YYYY)?") from error
    extracted["travel_date"] = format_date(travel_day)
    try:
        for endpoint in ("origin", "destination"):
            place = extracted[endpoint]
            city = _standardize_city(place["city"])
            stop = place.get("stop", "").strip()
            if not city:
                raise ValueError(f"Missing {endpoint} city")
            extracted[endpoint] = {"city": city, "stop": stop} if stop else {"city": city}

        traveler_text = "\n".join((messages["prompt"], *messages["answers"].values()))
        _keep_explicit_time_relations(extracted["time_constraints"], traveler_text)
        _ground_mode_restrictions(extracted["restrictions"], traveler_text)
        if "shortest_duration" in extracted["preferences"] and not _requests_shorter_trip(traveler_text):
            extracted["preferences"] = [
                preference for preference in extracted["preferences"] if preference != "shortest_duration"
            ]
        restrictions = {key: values for key, values in extracted["restrictions"].items() if values}
        endpoints = {extracted["origin"]["city"].casefold(), extracted["destination"]["city"].casefold()}
        via = [_standardize_city(city) for city in restrictions.pop("via", [])]
        via = [city for city in via if city and city.casefold() not in endpoints]
        if via:
            restrictions["via"] = via
        allowed_modes = restrictions.get("allowed_modes", [])
        if len(allowed_modes) == 1 and allowed_modes == restrictions.get("required_modes"):
            del restrictions["required_modes"]
        extracted["restrictions"] = restrictions
    except (KeyError, OverflowError, ValueError) as error:
        raise RequestError(f"Globe could not interpret this trip. {error}.") from error

    request_path = prompt_path.with_name("request.json")
    write_json(request_path, {"run_id": prompt_path.parent.name, **extracted})
    return request_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a Globe request from saved traveler messages.")
    parser.add_argument("prompt_path", type=Path, help="Path to the run's prompts_request.json.")
    parser.add_argument(
        "--reference-date", type=parse_date, metavar="DD-MM-YYYY",
        help="Date of messages without a saved date. Defaults to today.",
    )
    args = parser.parse_args()
    try:
        request_path = create_request(args.prompt_path, reference_date=args.reference_date)
    except (OllamaError, OSError, RequestError) as error:
        parser.exit(1, f"{error}\n")
    print(request_path)


if __name__ == "__main__":
    main()
