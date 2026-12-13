"""HTTP integration tests against a temporary SQLite timetable, without Ollama."""

import json
import socket
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import date
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

import uvicorn

from globe.database import connect, create_database
from globe.greeting import GreetingResult, Intent
from globe.gui import create_app


DAY = "2026-12-13"
LOOKUP = "/api/timetable/lookup"
LINKS = ["CIR-BCN", "CIR-MAD", "MAD-BCN"]


@contextmanager
def local_server(runs, database):
    """Run Globe on an unused loopback port for one test or a whole fixture suite."""
    app = create_app(runs, database)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.01)
            if not server.started:
                raise RuntimeError("Globe's test server did not start.")
            yield port
        finally:
            server.should_exit = True
            thread.join(5)
            if thread.is_alive():
                raise RuntimeError("Globe's test server did not stop.")


class LocalApiTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = folder / "test timetable.sqlite3"
        create_database(self.path, date.fromisoformat(DAY), days=2)
        self.runs = folder / "runs"
        self.port = self.enterContext(local_server(self.runs, self.path))

    def request(self, path, body=None, *, status=200):
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=5)) as client:
            if body is None:
                client.request("GET", path)
            else:
                client.request("POST", path, json.dumps(body), {"Content-Type": "application/json"})
            response = client.getresponse()
            result = json.load(response)
            self.assertEqual(response.status, status, result)
            return result

    def routes(self, origin="Ciudad Real", destination="Barcelona", day=DAY, **kwargs):
        query = urlencode({"origin": origin, "destination": destination, "date": day})
        return self.request("/api/routes?" + query, **kwargs)


class TimetableApiTest(LocalApiTest):
    def test_course_example_uses_real_paths_and_all_modes(self):
        health = self.request("/api/health")
        self.assertEqual(health, {"status": "ok", "cities": 22, "routes": 200, "services": 1092,
                                  "first_date": "13-12-2026", "last_date": "14-12-2026"})
        paths = self.routes("  Ciudad   REAL ", "Barça")
        self.assertEqual(paths["date"], "13-12-2026")
        self.assertEqual(self.routes(day=paths["date"]), paths)
        self.assertEqual(paths["destination"], "Barcelona")
        self.assertEqual([r["route_id"] for r in paths["routes"]], ["CIR-BCN", "CIR-MAD-BCN"])
        self.assertEqual(paths["connection_ids"], LINKS)
        via = paths["routes"][1]["legs"]
        self.assertEqual([(leg["destination"], leg["departures_on_date"]) for leg in via],
                         [("Madrid", 1), ("Barcelona", 6)])

        result = self.request(LOOKUP, {"connection_ids": paths["connection_ids"], "start_date": paths["date"]})
        self.assertEqual((result["start_date"], result["end_date"]), ("13-12-2026", "13-12-2026"))
        services = {s["service_id"]: s for s in result["services"]}
        self.assertEqual(len(services), 9)
        self.assertEqual({s["mode"] for s in services.values()}, {"bus", "train", "flight"})
        direct = services[f"{DAY}-CIR-BCN-train-1400"]
        first = services[f"{DAY}-CIR-MAD-train-1400"]
        last = services[f"{DAY}-MAD-BCN-train-1530"]
        self.assertEqual((direct["fare_cents"], first["fare_cents"] + last["fare_cents"]), (5500, 4000))
        self.assertEqual(last["arrival_local"], DAY + "T18:00:00+01:00")
        stops = {s["stop_id"]: s["name"] for s in result["stops"]}
        self.assertEqual(stops[last["arrival_stop_id"]], "Barcelona Sants")
        self.assertEqual(stops[first["arrival_stop_id"]], "Madrid Atocha")
        rules = {(t["arrival_stop_id"], t["onward_stop_id"]): t["minimum_minutes"] for t in result["transfers"]}
        self.assertEqual(rules[first["arrival_stop_id"], last["departure_stop_id"]], 20)
        self.assertEqual(rules["MAD-train", "MAD-flight"], 90)
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM search_runs").fetchone()[0], 0)

    def test_aliases_ordered_paths_and_missing_routes(self):
        self.assertEqual(self.routes("Amsterdam", "Prag")["destination"], "Prague")
        paths = self.routes("Barcelona", "Amsterdam")["routes"]
        long_route = next(r for r in paths if r["route_id"] == "BCN-LYS-PAR-BRU-AMS")
        self.assertEqual([leg["destination"] for leg in long_route["legs"]],
                         ["Lyon", "Paris", "Brussels", "Amsterdam"])
        missing = self.routes("Palma", "Vienna")
        self.assertEqual((missing["routes"], missing["reason"]), ([], "no_pre_made_path"))
        with closing(connect(self.path)) as db, db:
            db.execute("DELETE FROM services WHERE connection_id LIKE 'CIR-%' AND departure_local LIKE '2026-12-13%'")
        self.assertEqual(self.routes()["reason"], "no_departures")
        self.assertEqual(len(self.routes(day="2026-12-14")["routes"]), 2)

    def test_local_departure_dates_include_overnight_arrivals(self):
        body = {"connection_ids": ["BCN-PMI", "BCN-PMI"], "start_date": DAY}
        one_day = self.request(LOOKUP, body)["services"]
        self.assertEqual(len(one_day), 2)
        self.assertEqual(one_day[-1]["arrival_local"], "2026-12-14T06:00:00+01:00")
        both_days = self.request(LOOKUP, {**body, "end_date": "2026-12-14"})["services"]
        self.assertEqual(len(both_days), 4)
        self.assertEqual(both_days[:2], one_day)

    def test_validation_does_not_create_search_records(self):
        self.routes("Atlantis", status=404)
        self.routes("BCN", "Barcelona", status=422)
        self.routes(day="not-a-date", status=422)
        error = self.routes(day="2026-12-12", status=422)
        self.assertIn("14-12-2026", error["detail"])
        body = {"connection_ids": LINKS, "start_date": DAY, "run_id": "invalid"}
        self.request(LOOKUP, {**body, "connection_ids": []}, status=422)
        self.request(LOOKUP, {**body, "connection_ids": ["CIR-MAD", "missing"]}, status=404)
        self.request(LOOKUP, {**body, "end_date": "2026-12-12"}, status=422)
        self.request(LOOKUP, {**body, "end_date": "2026-12-15"}, status=422)
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM search_runs").fetchone()[0], 0)

    def test_concurrent_reads_record_each_service_once_and_preserve_fares(self):
        body = {"connection_ids": LINKS, "start_date": DAY, "run_id": "example"}
        with ThreadPoolExecutor(max_workers=3) as pool:
            replies = list(pool.map(lambda _: self.request(LOOKUP, body), range(3)))
        self.assertEqual(replies[0], replies[1])
        with closing(connect(self.path)) as db, db:
            self.assertEqual(db.execute("SELECT count(*) FROM search_service_usage").fetchone()[0], 9)
            db.execute("UPDATE services SET fare_cents = 3500 WHERE connection_id = 'CIR-BCN' AND mode = 'train'")
        self.assertEqual(self.request(LOOKUP, body), replies[0])
        fresh = self.request(LOOKUP, {**body, "run_id": "fresh"})
        fares = {s["service_id"]: s["fare_cents"] for s in fresh["services"]}
        self.assertEqual(fares[f"{DAY}-CIR-BCN-train-1400"], 3500)
        with closing(connect(self.path)) as db, db:
            db.execute("UPDATE search_runs SET status = 'complete' WHERE run_id = 'example'")
        self.request(LOOKUP, body, status=409)

    def test_missing_database_does_not_break_chat_or_create_a_file(self):
        self.path.unlink()
        with self.assertLogs("globe.timetable_api", level="ERROR"):
            self.request("/api/health", status=503)
            self.routes(status=503)
            self.request(LOOKUP, {"connection_ids": LINKS, "start_date": DAY, "run_id": "test"}, status=503)
        self.assertFalse(self.path.exists())
        greeting = GreetingResult(Intent.GREETING, reply="Hello!")
        with patch("globe.prompt_agent.classify_prompt", return_value=greeting):
            reply = self.request("/api/chat", {"message": "Hello", "conversation_id": str(uuid4())})
        self.assertEqual(reply["reply"], "Hello!")
