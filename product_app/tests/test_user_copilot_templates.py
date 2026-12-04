"""Check the exact field and predicate declarations in the trusted registry."""
import unittest

from product_app.user_copilot_templates import B2, QUALITY, RISK, SELECTED, SUMMARY, TEMPLATES


class UserCopilotTemplatesTests(unittest.TestCase):
    def test_templates_declare_five_intents_and_scoped_advisories(self):
        self.assertEqual({template.intent for template in TEMPLATES.values()}, {SELECTED, SUMMARY, RISK, QUALITY, B2})
        for name, template in TEMPLATES.items():
            with self.subTest(template=name):
                self.assertTrue(template.slots)
                self.assertTrue(all(slot.types and slot.scope for slot in template.slots))
                for advice in template.allowed_advice:
                    self.assertEqual(TEMPLATES[advice].section, "recommendations")
                    self.assertEqual(TEMPLATES[advice].intent, template.intent)

    def test_expected_metadata_and_truth_predicates(self):
        grouped = TEMPLATES["b2_grouped_500m_p95"].slots[0]
        self.assertEqual((grouped.unit, grouped.scope, grouped.scenario, grouped.setting),
                         ("GWh/a", "dataset_aggregate", "context", "grouped_500m"))
        self.assertTrue(TEMPLATES["selected_floor_reason"].predicate(None, "missing_floor", "missing_floor"))
        self.assertFalse(TEMPLATES["selected_floor_reason"].predicate(0.0, "missing_floor", "missing_floor"))
        self.assertTrue(TEMPLATES["selected_fallback_none"].predicate(None))
        self.assertFalse(TEMPLATES["risk_review_owner"].predicate(False))
        self.assertFalse(TEMPLATES["risk_owner"].predicate(True, "strict"))
        self.assertFalse(TEMPLATES["b2_independent_interval"].predicate("dataset_aggregate", 10, 5))
