"""Reject malformed plans, provenance drift and disclosures at the real response gate."""
from dataclasses import replace
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from product_app.ingestion.models import ValidationReport
from product_app.snapshot_dispatch import consume_snapshot
from product_app.tests.test_user_copilot_evals import confirmed_view, fixture_run
from product_app.user_copilot import ask_user_copilot
from product_app.user_copilot_planner import plan_offline
from product_app.user_copilot_session import capture_view, UserCopilotSession


class UserCopilotGroundingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_data = fixture_run()

    def setUp(self):
        self.session = UserCopilotSession()
        self.view = confirmed_view(self.run_data, "001")
        self.session.observe(self.view)

    def rejected(self):
        response = self.session.current(self.view)
        self.assertEqual((response["response_status"], response["refusal_reason"]),
                         ("refused", {"code": "invalid_grounding"}))
        for field in ("evidence", "findings", "uncertainty", "recommendations"):
            self.assertFalse(response[field])

    def test_bad_tokens_extra_data_and_omissions_reject_entire_answer(self):
        edits = {
            "invalid token": lambda claims: claims[0]["slots"].update({"selected_building.b0": "not-a-token"}),
            "unrequested field": lambda claims: claims[0]["slots"].update({"selected_building.floor_area": "false"}),
            "invented value": lambda claims: claims[0].update(value=990.1),
            "free text": lambda claims: claims[0].update(answer="This building has 99 m2"),
            "unknown template": lambda claims: claims[0].update(template_id="approve_review"),
            "omission": lambda claims: claims.pop(),
        }
        for name, change in edits.items():
            with self.subTest(name=name):
                def adversarial(question, context, *, primary):
                    plan = plan_offline(question, context, primary=primary)
                    change(plan["claims"])
                    return plan
                self.assertTrue(ask_user_copilot(self.session, "What is Existing B0?", planner=adversarial))
                self.rejected()

    def test_wrong_context_run_and_selection_with_coinciding_results(self):
        snapshot = self.run_data[2]
        same_data_other_run = fixture_run(dataset_id=self.run_data[0])[2]
        cases = (
            consume_snapshot(snapshot, "selected_building", building_id="002"),
            consume_snapshot(same_data_other_run, "selected_building", building_id="001"),
            consume_snapshot(snapshot, "selected_building", building_id="001", scenario="usual"),
        )
        for context in cases:
            with self.subTest(context=context), patch("product_app.user_copilot.consume_snapshot", return_value=context):
                self.assertTrue(ask_user_copilot(self.session, "What is Existing B0?"))
                self.rejected()

    def test_cross_scenario_and_prior_request_tokens_fail_closed(self):
        first_token = []

        def cross_scenario(question, context, *, primary):
            plan = plan_offline(question, context, primary=primary)
            slots = plan["claims"][0]["slots"]
            if primary:
                first_token.append(slots["selected_building.b1"])
            else:
                slots["selected_building.b1"] = first_token[0]
            return plan

        self.assertTrue(ask_user_copilot(self.session, "Show Existing and Usual B1.", planner=cross_scenario))
        self.rejected()

        def prior_request(question, context, *, primary):
            plan = plan_offline(question, context, primary=primary)
            plan["claims"][0]["slots"]["selected_building.b1"] = first_token[0]
            return plan

        self.assertTrue(ask_user_copilot(self.session, "Show Existing B1.", planner=prior_request))
        self.rejected()

    def test_value_scope_unit_lineage_and_wrong_setting_are_checked(self):
        snapshot = self.run_data[2]
        baseline = consume_snapshot(snapshot, "selected_building", building_id="001")
        for changed in ({"unit": "GWh/a"}, {"scope": "dataset_aggregate"}, {"value": 500}):
            data = baseline.to_dict()
            data["facts"]["selected_building"]["b0"].update(changed)
            spoofed = replace(baseline, _payload=json.dumps(data).encode())
            with self.subTest(changed=changed), patch("product_app.user_copilot.consume_snapshot", return_value=spoofed):
                self.assertTrue(ask_user_copilot(self.session, "What is Existing B0?"))
                self.rejected()
        with patch.object(type(baseline), "local_lineage", return_value=None):
            self.assertTrue(ask_user_copilot(self.session, "What is Existing B0?"))
            self.rejected()

        def wrong_setting(question, context, *, primary):
            plan = plan_offline(question, context, primary=primary)
            stat = next(item for item in plan["claims"] if item["template_id"] == "b2_grouped_500m_p95")
            stat["slots"]["grouped_500m.p95_gwh_a"] = context["facts"]["independent"]["p95_gwh_a"]["reference"]
            return plan

        self.assertTrue(ask_user_copilot(self.session, "Show grouped B2 P95.", planner=wrong_setting))
        self.rejected()

    def test_partial_and_neutral_facts_preserve_exact_results(self):
        self.assertTrue(ask_user_copilot(self.session, "Show aggregate Existing P95 and P50."))
        response = self.session.current(self.view)
        self.assertEqual(response["response_status"], "partial")
        self.assertEqual(response["refusal_reason"], {"code": "metric_out_of_scope"})
        self.assertTrue(response["findings"])
        self.assertFalse(any("p50" in item["field_key"] for item in response["evidence"]))
        self.assertTrue(ask_user_copilot(self.session, "Did fallback supply this match?"))
        response = self.session.current(self.view)
        fallback = next(item for item in response["evidence"] if item["field_key"] == "selected_building.fallback_outcome")
        self.assertEqual((fallback["value"], fallback["value_state"]), (None, "present"))
        self.assertTrue(ask_user_copilot(self.session, "What does the ownership warning mean?"))
        response = self.session.current(self.view)
        conflict = next(item for item in response["evidence"] if item["field_key"] == "evidence_risk.owner_conflict")
        self.assertEqual(conflict["value_state"], "present")
        self.assertIs(conflict["value"], False)

    def test_other_blockers_and_missing_run_return_no_invented_detail(self):
        report = ValidationReport("revision")
        report.add("OTHER_CODE", "buildings", "field", "not for planner", "private correction")
        blocked = capture_view(str(uuid4()), "VALIDATED", report=report)
        for view, code in ((blocked, "validation_blocked"),
                           (capture_view(str(uuid4()), "EMPTY"), "no_completed_run")):
            with self.subTest(code=code):
                self.session.observe(view)
                self.assertTrue(ask_user_copilot(self.session, "Which validation problem blocks this upload?",
                                                planner=lambda *args, **kwargs: self.fail("unexpected planner")))
                response = self.session.current(view)
                self.assertEqual(response["response_status"], "missing_evidence")
                self.assertEqual(response["refusal_reason"], {"code": code})
                self.assertFalse(response["evidence"])
                self.assertNotIn("OTHER_CODE", json.dumps(response))

    def test_explanation_path_has_no_network_or_engine_dependency(self):
        with (patch("socket.socket.connect", side_effect=AssertionError("Network call")),
              patch("socket.getaddrinfo", side_effect=AssertionError("Network lookup")),
              patch("product_app.ingestion.run_csv_pilot", side_effect=AssertionError("Calculation call")),
              patch("product_app.ingestion.engine_bridge.simulate", side_effect=AssertionError("Simulation call"))):
            self.assertTrue(ask_user_copilot(self.session, "Show dataset Existing B0 and B1."))
        self.assertEqual(self.session.current(self.view)["response_status"], "supported")
