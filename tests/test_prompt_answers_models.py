"""Exercise the configured local Prompt Agent writer with fictional timetable facts."""

import unittest

from globe.prompt_answers import write_reply


def journey(cents, minutes, transfers):
    return {
        "total_cents": cents, "duration_minutes": minutes, "transfer_count": transfers,
        "legs": [{"departure_stop": "Ciudad Real Central", "departure_local": "2026-12-13T14:00:00+01:00"}],
    }


class PromptAnswerModelTest(unittest.TestCase):
    def test_cheapest_train(self):
        reply, advice = write_reply(journey(4000, 240, 1), [journey(5500, 180, 0)])
        self.assertIn("€15.00 less", reply)
        self.assertIn("1 hour longer", reply)
        self.assertIn("option 1", advice.lower())

    def test_weighted_winner_and_two_alternatives(self):
        reply, advice = write_reply(journey(4000, 240, 1), [journey(3000, 450, 0), journey(5500, 180, 0)])
        self.assertIn("€10.00 more", reply)
        self.assertIn("3 hours 30 minutes quicker", reply)
        self.assertIn("option", advice.lower())

    def test_only_match(self):
        reply, advice = write_reply(journey(5500, 180, 0), [])
        self.assertIn("only journey", reply)
        self.assertIn("14:00", advice)

    def test_winner_improves_all_three_metrics(self):
        reply, advice = write_reply(journey(3900, 183, 0), [journey(4100, 210, 1)])
        self.assertIn("€2.00 less", reply)
        self.assertIn("27 minutes quicker", reply)
        self.assertIn("one fewer transfer", reply)
        self.assertTrue(advice)
