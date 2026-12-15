"""Exercise the planner's two Globe poses without calling a model."""

import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import streamlit_app as planner


class MascotTest(unittest.TestCase):
    def setUp(self):
        self.app = AppTest.from_string("from streamlit_app import main\nmain()").run()

    def markup(self):
        self.assertFalse(self.app.exception)
        return "".join(element.value for element in self.app.get("html"))

    def test_welcome_changes_only_on_a_new_trip(self):
        self.assertIn(f'src="{planner.MASCOT}"', self.markup())
        self.assertIn("What’s the destination?", self.markup())
        self.app.run()
        self.assertIn("What’s the destination?", self.markup())
        with patch.object(planner, "api_request"):
            self.app.button[0].click().run()
        self.assertIn("Where are we headed?", self.markup())

    def test_thinking_pose_clears_after_an_error_and_a_reply(self):
        replies = [planner.PlannerError("Service unavailable"), {"reply": "Where are you leaving from?"}]
        with (patch.object(planner, "api_request", side_effect=replies),
              patch.object(planner.st, "html", wraps=planner.st.html) as render):
            for attempt in range(2):
                render.reset_mock()
                self.app.chat_input[0].set_value("Train to Barcelona tomorrow").run()
                poses = [call for call in render.call_args_list if '#thinking"' in str(call.args[0])]
                self.assertEqual(len(poses), 1)
                self.assertNotIn('class="globe-thinking"', self.markup())
                self.assertNotIn('class="welcome"', self.markup())
                if attempt == 0:
                    self.assertIn("Service unavailable", self.app.error[0].value)
        self.assertFalse(self.app.error)
        self.assertIn("Where are you leaving from?", self.markup())
