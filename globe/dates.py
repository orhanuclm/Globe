"""Globe's calendar dates and clocks at the boundaries of the application."""

import re
from datetime import date
from typing import Annotated

from pydantic import BeforeValidator, PlainSerializer, WithJsonSchema


DATE_FORMAT = "%d-%m-%Y"
CLOCK_FORMAT = "%H:%M"
CLOCK_PATTERN = r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$"
DAY_FIRST = r"[0-9]{2}-[0-9]{2}-[0-9]{4}"
ISO_DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"


def format_date(day: date) -> str:
    return day.strftime(DATE_FORMAT)


def duration_label(minutes: int) -> str:
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h {minutes:02} min" if minutes else f"{hours} h"


def parse_date(value: str | date) -> date:
    """Read DD-MM-YYYY and legacy ISO records. Never guess a month-first date."""
    if type(value) is date:
        return value
    if isinstance(value, str):
        if re.fullmatch(DAY_FIRST, value):
            day, month, year = map(int, value.split("-"))
            return date(year, month, day)
        if re.fullmatch(ISO_DATE, value):
            return date.fromisoformat(value)
    raise ValueError("Expected a date in DD-MM-YYYY format.")


# FastAPI and the Route Agent work with date objects. Only JSON needs formatting.
GlobeDate = Annotated[
    date,
    BeforeValidator(parse_date),
    PlainSerializer(format_date, return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "pattern": f"^({DAY_FIRST}|{ISO_DATE})$",
                    "examples": ["13-05-2027"]}, mode="validation"),
    WithJsonSchema({"type": "string", "pattern": f"^{DAY_FIRST}$",
                    "examples": ["13-05-2027"]}, mode="serialization"),
]
