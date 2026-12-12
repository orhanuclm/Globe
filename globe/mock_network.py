"""Editable, fictional timetable inputs. All city pairs below run both ways."""

from datetime import date
from typing import NamedTuple


class City(NamedTuple):
    name: str
    country: str
    zone: str
    station: str
    aliases: tuple[str, ...] = ()


CITIES = {
    "CIR": City("Ciudad Real", "ES", "Europe/Madrid", "Ciudad Real Central"),
    "MAD": City("Madrid", "ES", "Europe/Madrid", "Madrid Atocha", ("Madrd",)),
    "BCN": City("Barcelona", "ES", "Europe/Madrid", "Barcelona Sants", ("Barça", "Barca")),
    "VAL": City("Valencia", "ES", "Europe/Madrid", "Valencia Joaquín Sorolla", ("València",)),
    "ZAZ": City("Zaragoza", "ES", "Europe/Madrid", "Zaragoza Delicias"),
    "VLL": City("Valladolid", "ES", "Europe/Madrid", "Valladolid Campo Grande"),
    "GRX": City("Granada", "ES", "Europe/Madrid", "Granada Central"),
    "ALC": City("Alicante", "ES", "Europe/Madrid", "Alicante Terminal"),
    "COR": City("Córdoba", "ES", "Europe/Madrid", "Córdoba Central", ("Cordoba",)),
    "SVQ": City("Seville", "ES", "Europe/Madrid", "Sevilla Santa Justa", ("Sevilla",)),
    "AGP": City("Málaga", "ES", "Europe/Madrid", "Málaga María Zambrano", ("Malaga",)),
    "PMI": City("Palma", "ES", "Europe/Madrid", "", ("Palma de Mallorca",)),
    "PAR": City("Paris", "FR", "Europe/Paris", "Paris Gare de Lyon", ("París",)),
    "LYS": City("Lyon", "FR", "Europe/Paris", "Lyon Part-Dieu"),
    "BRU": City("Brussels", "BE", "Europe/Brussels", "Brussels Midi", ("Bruxelles", "Brussel")),
    "AMS": City("Amsterdam", "NL", "Europe/Amsterdam", "Amsterdam Centraal"),
    "BER": City("Berlin", "DE", "Europe/Berlin", "Berlin Hauptbahnhof"),
    "FRA": City("Frankfurt", "DE", "Europe/Berlin", "Frankfurt Hauptbahnhof"),
    "MUC": City("Munich", "DE", "Europe/Berlin", "München Hauptbahnhof", ("München", "Munchen")),
    "PRG": City("Prague", "CZ", "Europe/Prague", "Praha hlavní nádraží", ("Prag", "Praha")),
    "VIE": City("Vienna", "AT", "Europe/Vienna", "Wien Hauptbahnhof", ("Wien",)),
    "MIL": City("Milan", "IT", "Europe/Rome", "Milano Centrale", ("Milano",)),
}

# City pair, main mode, minutes on board, base fare in whole euros.
# Each line yields two directed connections and two direct routes.
LINKS = (
    ("CIR-MAD", "train", 60, 15),
    ("CIR-BCN", "train", 180, 55),
    ("CIR-COR", "train", 72, 21),
    ("MAD-BCN", "train", 150, 42),
    ("MAD-VAL", "train", 115, 34),
    ("MAD-ZAZ", "train", 82, 27),
    ("MAD-VLL", "train", 65, 20),
    ("MAD-GRX", "train", 195, 43),
    ("MAD-ALC", "train", 140, 38),
    ("MAD-COR", "train", 110, 31),
    ("MAD-SVQ", "train", 160, 45),
    ("MAD-AGP", "train", 175, 47),
    ("MAD-PAR", "flight", 125, 92),
    ("MAD-AMS", "flight", 155, 110),
    ("MAD-PRG", "flight", 170, 120),
    ("BCN-VAL", "train", 175, 31),
    ("BCN-ZAZ", "train", 95, 29),
    ("BCN-ALC", "train", 295, 53),
    ("BCN-SVQ", "train", 350, 73),
    ("BCN-AGP", "train", 365, 76),
    ("BCN-PAR", "train", 400, 95),
    ("BCN-LYS", "train", 300, 68),
    ("BCN-PMI", "ferry", 450, 41),
    ("BCN-BRU", "flight", 135, 85),
    ("BCN-AMS", "flight", 150, 95),
    ("BCN-BER", "flight", 165, 115),
    ("BCN-PRG", "flight", 155, 102),
    ("BCN-MIL", "flight", 105, 78),
    ("VAL-ZAZ", "train", 260, 37),
    ("VAL-ALC", "train", 120, 23),
    ("VAL-PMI", "ferry", 480, 39),
    ("COR-GRX", "train", 95, 25),
    ("COR-SVQ", "train", 48, 16),
    ("COR-AGP", "train", 62, 18),
    ("AGP-SVQ", "train", 120, 26),
    ("AGP-GRX", "bus", 110, 14),
    ("LYS-PAR", "train", 120, 52),
    ("LYS-MIL", "train", 285, 64),
    ("PAR-BRU", "train", 85, 48),
    ("PAR-AMS", "train", 205, 72),
    ("PAR-FRA", "train", 235, 62),
    ("PAR-BER", "train", 485, 99),
    ("PAR-MUC", "train", 340, 82),
    ("PAR-PRG", "flight", 110, 85),
    ("PAR-MIL", "train", 420, 91),
    ("BRU-AMS", "train", 115, 36),
    ("BRU-FRA", "train", 185, 49),
    ("BRU-BER", "train", 410, 77),
    ("AMS-BER", "train", 355, 69),
    ("AMS-FRA", "train", 245, 58),
    ("AMS-PRG", "flight", 95, 84),
    ("BER-FRA", "train", 245, 60),
    ("BER-PRG", "train", 255, 39),
    ("BER-MUC", "train", 250, 54),
    ("BER-VIE", "train", 480, 89),
    ("FRA-MUC", "train", 200, 55),
    ("FRA-PRG", "bus", 405, 35),
    ("MUC-PRG", "train", 340, 44),
    ("MUC-VIE", "train", 250, 51),
    ("PRG-VIE", "train", 245, 39),
)

# Ordered paths chosen in advance, not a list of computed search results.
VIA_PATHS = (
    "CIR-MAD-BCN", "CIR-MAD-VAL", "CIR-MAD-ZAZ", "CIR-MAD-VLL",
    "CIR-COR-GRX", "CIR-COR-SVQ", "CIR-COR-AGP", "CIR-MAD-PAR",
    "CIR-BCN-LYS", "CIR-MAD-AMS", "CIR-MAD-PRG", "MAD-ZAZ-BCN",
    "MAD-COR-SVQ", "MAD-COR-AGP", "MAD-COR-GRX", "MAD-VAL-ALC",
    "MAD-BCN-PAR", "MAD-BCN-PMI", "MAD-PAR-BRU", "MAD-PAR-BER",
    "VAL-BCN-PAR", "VAL-MAD-SVQ", "VAL-BCN-LYS", "BCN-LYS-PAR",
    "BCN-PAR-AMS", "BCN-PAR-BRU", "BCN-PAR-FRA", "BCN-LYS-MIL",
    "BCN-BER-PRG", "PAR-BRU-AMS", "PAR-FRA-BER", "PAR-FRA-PRG",
    "PAR-MUC-VIE", "BRU-FRA-MUC", "AMS-BER-PRG", "AMS-FRA-MUC",
    "BER-PRG-VIE", "FRA-MUC-VIE", "BCN-LYS-PAR-BRU-AMS", "CIR-MAD-PAR-BRU",
)


class Departure(NamedTuple):
    clock: str
    mode: str
    minutes: int
    euros: int


def departures(link: str, mode: str, minutes: int, euros: int, day: date) -> list[Departure]:
    """Local departure times. Keep the classroom comparison easy to reproduce."""
    if link == "CIR-BCN":
        # The spring timetable starts an hour earlier.
        clock = "13:00" if 3 <= day.month <= 5 else "14:00"
        return [Departure("10:00", "bus", 450, 30), Departure(clock, mode, minutes, euros)]
    if link == "CIR-MAD":
        return [Departure("14:00", mode, minutes, euros)]
    if link == "MAD-BCN":
        return [
            Departure("06:30", mode, minutes, euros),
            Departure("08:15", "bus", 440, 23),
            Departure("09:00", "flight", 80, 65),
            Departure("10:30", mode, minutes, 39),
            # A 15:00 arrival needs 20 minutes to change at Madrid Atocha.
            Departure("15:10", mode, minutes, 18),
            Departure("15:30", mode, minutes, 25),
        ]

    if mode == "ferry":
        return [Departure("08:00", mode, minutes, euros + 5), Departure("22:30", mode, minutes, euros)]

    # Stagger the network in five-minute steps, independently of insertion order.
    offset = sum(ord(char) for char in link) % 6 * 5
    peak = 6 if day.weekday() < 5 else 3
    schedule = [
        Departure(f"06:{offset:02}", mode, minutes, euros),
        Departure(f"09:{offset:02}", mode, minutes, euros + peak),
        Departure(f"13:{offset:02}", mode, minutes, euros - 2),
        Departure(f"17:{30 + offset:02}", mode, minutes, euros + peak),
    ]
    if mode == "train" and minutes <= 360:
        schedule.append(Departure(f"22:{offset:02}", "bus", minutes * 2 + 25, euros * 3 // 5))
    return schedule
