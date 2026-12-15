"""Verify the visual handoff from the highlighted result without model calls."""

import unittest
from base64 import b64decode

from globe.animation import scene_data


class RouteAnimationTest(unittest.TestCase):
    def test_bus_train_flight_in_travel_order(self):
        scene = scene_data([
            {"origin": "Granada", "destination": "Málaga", "mode": "bus"},
            {"origin": "Málaga", "destination": "Madrid", "mode": "train"},
            {"origin": "Madrid", "destination": "Paris", "mode": "flight"},
        ])
        self.assertEqual(scene["cities"], ["Granada", "Málaga", "Madrid", "Paris"])
        self.assertEqual(scene["modes"], ["bus", "train", "flight"])
        self.assertEqual(set(scene["images"]), {"bus", "train", "flight", "cloud"})
        for uri in scene["images"].values():
            prefix, image = uri.split(",")
            self.assertEqual(prefix, "data:image/png;base64")
            self.assertTrue(b64decode(image, validate=True).startswith(b"\x89PNG"))

    def test_direct_ferry(self):
        scene = scene_data([{"origin": "Valencia", "destination": "Palma", "mode": "ferry"}])
        self.assertEqual(scene["cities"], ["Valencia", "Palma"])
        self.assertEqual(scene["modes"], ["ferry"])
        self.assertEqual(set(scene["images"]), {"ferry", "cloud"})
