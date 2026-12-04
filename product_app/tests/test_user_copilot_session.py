"""Exercise the local session gate before a planner is attached."""
from dataclasses import replace
from threading import Event, Thread
import unittest

from product_app.tests.test_user_copilot_contract import response_with_value
from product_app.user_copilot_session import ActiveView, UserCopilotSession


class UserCopilotSessionTests(unittest.TestCase):
    def setUp(self):
        self.session = UserCopilotSession()
        self.view = ActiveView("dataset", "run", "revision", "selected", "RUN_COMPLETE")
        self.session.observe(self.view)

    def start(self, scenario="existing"):
        view, generation = self.session.capture()
        return self.session.start("selected_building", (scenario,), expected_view=view, expected_generation=generation)

    @staticmethod
    def response(binding):
        return response_with_value(0.0, scenario=binding.scenarios[0]) | {"request_id": binding.request_id}

    def test_return_to_same_selection_does_not_restore_delayed_result(self):
        original = self.start()
        entered, resume = Event(), Event()
        result = []

        def finish():
            entered.set()
            resume.wait(3)
            result.append(self.session._publish(original, self.response(original)))

        worker = Thread(target=finish)
        worker.start()
        try:
            self.assertTrue(entered.wait(3))
            self.session.observe(replace(self.view, selected_building="different"))
            self.session.observe(self.view)
            self.assertIsNone(self.session.current(self.view))
            newer = self.start("usual")
            self.assertTrue(self.session._publish(newer, self.response(newer)))
        finally:
            resume.set()
            worker.join(3)
        self.assertEqual(result, [False])
        self.assertEqual(self.session.current(self.view)["request_id"], newer.request_id)

    def test_followups_and_view_changes_invalidate_bound_answer(self):
        first = self.start()
        self.assertTrue(self.session._publish(first, self.response(first)))
        returned = self.session.current(self.view)
        returned["evidence"][0]["value"] = 123
        self.assertEqual(self.session.current(self.view)["evidence"][0]["value"], 0.0)
        second = self.start()
        self.assertNotEqual(first.request_id, second.request_id)
        self.assertIsNone(self.session.current(self.view))
        self.assertFalse(self.session._publish(first, self.response(first)))
        self.session.observe(replace(self.view, run_id="new-run"))
        self.assertFalse(self.session._publish(second, self.response(second)))

    def test_stale_start_when_selection_returns_is_refused(self):
        view, generation = self.session.capture()
        self.session.observe(replace(view, selected_building="another"))
        self.session.observe(view)
        self.assertIsNone(self.session.start("selected_building", ("existing",), expected_view=view,
                                             expected_generation=generation))
