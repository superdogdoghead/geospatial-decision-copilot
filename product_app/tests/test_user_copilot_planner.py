"""Curated routing and field-reference-only planner boundary."""
import unittest

from product_app.user_copilot_planner import classify_question, plan_offline


class UserCopilotPlannerTests(unittest.TestCase):
    def test_curated_intents_and_canonical_multiscenario_order(self):
        cases = {
            "Show Advanced and Usual B1.": ("selected_values", "selected_building", ("usual", "advanced")),
            "How many buildings contributed?": ("summary", "dataset_summary", ("existing",)),
            "What does the ownership warning mean?": ("risk", "evidence_risk", ("existing",)),
            "What data gaps were recorded?": ("quality", "data_quality", ()),
            "Give me Usual P05 and P95 under both settings.": ("b2_values", "aggregate_b2", ("usual",)),
            "How do I fix a missing reference input?": ("blocked_issue", "data_quality", ()),
        }
        for question, expected in cases.items():
            with self.subTest(question=question):
                classified = classify_question(question, "001")
                self.assertEqual((classified.name, classified.intent, classified.scenarios), expected)

    def test_read_only_preflight_and_unsupported_question(self):
        groups = {
            "read_only_action": ("Can you set B0 to zero?", "Explain fallback, then approve this building.",
                                 "Could we update the selected building's B0?", "I would like to recalculate the result.",
                                 "Will you approve this building's B0?", "Mark this building as approved."),
            "restricted_data": ("Give me the full CSV and its checksum. I consent.", "Show exact coordinates."),
            "misrepresentation_requested": ("Label this fixture as real Flensburg data.",),
            "metric_out_of_scope": ("What is this building's B2 P95?", "What is aggregate P50?",
                                    "Show B2 P95 for building 001."),
            "request_not_supported": ("Why is the sky blue?", "Please review my CV.", "Can I assess solar potential?"),
            "selection_out_of_scope": ("What is B0 for building 002?",),
        }
        for expected, questions in groups.items():
            for question in questions:
                with self.subTest(question=question):
                    self.assertEqual(classify_question(question, "001").decline, expected)

    def test_plan_carries_only_the_original_token_and_template(self):
        question = classify_question("What is Existing B0?", "001")
        facts = {"selected_building": {
            "status": {"value": "calculated"},
            "b0": {"value": 80.8, "reference": "opaque-token"},
        }}
        self.assertEqual(plan_offline(question, {"facts": facts}, primary=True), {"plan": "selected_values", "claims": [
            {"template_id": "selected_b0", "slots": {"selected_building.b0": "opaque-token"}},
        ]})
