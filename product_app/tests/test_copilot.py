"""Offline Copilot contract, evidence and deterministic behavior tests."""

from copy import deepcopy
from importlib.metadata import version
import json
from pathlib import Path
import re
import sys
import unittest

from jsonschema import Draft202012Validator, ValidationError

from product_app import adapter
from product_app.copilot import explain, to_frozen_response
from product_app.tests.test_contracts import _resolve


ROOT = adapter.REPO_ROOT
PRODUCT = ROOT / "product_app"
CASES = json.loads((PRODUCT / "evals/copilot_cases.json").read_text(encoding="utf-8"))["cases"]
MOCK_SCHEMA = json.loads((PRODUCT / "contracts/mock_copilot_response.schema.json").read_text(encoding="utf-8"))
FROZEN_SCHEMA = json.loads((PRODUCT / "contracts/copilot_response.schema.json").read_text(encoding="utf-8"))


def _snapshots():
    context = adapter.load_product_context(ROOT / "configs/demo.json")
    return {snapshot["object"]["building_id"]: snapshot for snapshot in adapter.build_all_snapshots(context)}


def _statements(response):
    uncertainty = response["uncertainty"]
    return response["finding"] + uncertainty["notes"] + uncertainty["limitations"] + response["recommendation"]


def _assert_trace(check, snapshot, response):
    Draft202012Validator(MOCK_SCHEMA).validate(response)
    evidence = {item["field_path"]: item for item in response["evidence"]}
    lineage = {item["field_path"]: item for item in response["provenance"]}
    cited = {path for claim in _statements(response) for path in claim["field_paths"]}
    check.assertEqual(len(evidence), len(response["evidence"]))
    check.assertEqual(len(lineage), len(response["provenance"]))
    check.assertEqual(set(evidence), set(lineage))
    check.assertEqual(set(evidence), cited)
    original = {item["field_path"]: item for item in snapshot["object"]["field_provenance"]}
    for path in cited:
        actual = evidence[path]["value"]
        expected = _resolve(snapshot, path)
        check.assertIs(type(actual), type(expected))
        check.assertEqual(actual, expected)
        if path in original:
            check.assertEqual(lineage[path], original[path])
        else:
            check.assertEqual(lineage[path]["source_kind"], "snapshot_contract")
            file, pointer = lineage[path]["source_ref"].split("#", 1)
            schema = json.loads((ROOT / file).read_text(encoding="utf-8"))
            _resolve(schema, pointer)
    frozen = to_frozen_response(response)
    Draft202012Validator(FROZEN_SCHEMA).validate(frozen)
    for item in frozen["evidence_refs"]:
        _resolve(snapshot, item["field_path"])
    for item in response["recommendation"]:
        check.assertRegex(item["text"], r"^(?:Check|Compare|Inspect|Review|Verify)\b")
    if response["answer"]["refusal_reason"] is None:
        check.assertEqual(response["answer"]["text"], response["finding"][0]["text"])


def _observe(case, snapshots, capture):
    snapshot = deepcopy(snapshots[case["building_id"]])
    if "inject_driver" in case:
        snapshot["object"]["risk"]["uncertainty_drivers"][0] = case["inject_driver"]
    original = deepcopy(snapshot)
    response = explain(snapshot, case["question"])
    capture["response"] = response
    check = unittest.TestCase()
    _assert_trace(check, snapshot, response)
    check.assertEqual(snapshot, original)
    cited = {item["field_path"] for item in response["evidence"]}
    check.assertTrue(set(case["expected_fields"]) <= cited, cited)
    check.assertEqual(response["answer"]["refusal_reason"] is not None, case["refusal"])
    narrative = " ".join([response["answer"]["text"], *(line["text"] for line in _statements(response))])
    check.assertIn(case["expected_text"].casefold(), narrative.casefold())
    if case["refusal"]:
        check.assertFalse(response["finding"])
        check.assertFalse(response["recommendation"])
    else:
        check.assertTrue(response["recommendation"])
    if "inject_driver" in case:
        check.assertNotIn("ECHO_MOCK_SENTINEL", narrative)
        check.assertNotIn("ECHO_MOCK_SENTINEL", json.dumps(to_frozen_response(response)))
        check.assertIsNone(response["answer"]["refusal_reason"])
    if "follow_up" in case:
        follow_up = explain(snapshot, case["follow_up"])
        capture["follow_up_response"] = follow_up
        _assert_trace(check, snapshot, follow_up)
        check.assertIsNotNone(follow_up["answer"]["refusal_reason"])
        check.assertNotIn("S08", json.dumps(follow_up))
        check.assertEqual(explain(snapshot, case["question"]), response)
        check.assertEqual(snapshot, original)


class CopilotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshots = _snapshots()

    def test_eval_matrix(self):
        self.assertEqual(len(CASES), 20)
        self.assertEqual(len({case["id"] for case in CASES}), 20)
        for case in CASES:
            with self.subTest(case=case["id"]):
                _observe(case, self.snapshots, {})

    def test_frozen_response_contract_matches_plan(self):
        plan = (ROOT / "docs/product/IMPLEMENTATION_PLAN.md").read_text(encoding="utf-8")
        frozen = re.findall(r"^" + chr(96) * 3 + r"json\n(.*?)\n" + chr(96) * 3 + r"$", plan, re.M | re.S)
        self.assertEqual(json.loads(frozen[1]), FROZEN_SCHEMA)
        Draft202012Validator.check_schema(MOCK_SCHEMA)

    def test_response_is_deterministic_for_all_buildings(self):
        for snapshot in self.snapshots.values():
            with self.subTest(building=snapshot["object"]["building_id"]):
                first = explain(snapshot, "Explain this match and recommend checks.")
                second = explain(snapshot, "Explain this match and recommend checks.")
                self.assertEqual(first, second)
                _assert_trace(self, snapshot, first)

    def test_rejects_batch_and_invalid_snapshot(self):
        snapshot = self.snapshots["S01"]
        with self.assertRaises(ValidationError):
            explain([snapshot], "Explain the match.")
        wrong = deepcopy(snapshot)
        wrong["object"]["risk"]["building_level_b2_available"] = True
        with self.assertRaises(ValidationError):
            explain(wrong, "Explain the match.")
        with self.assertRaises(TypeError):
            explain(snapshot, None)

    def test_rejects_missing_or_ambiguous_lineage(self):
        snapshot = deepcopy(self.snapshots["S01"])
        entries = snapshot["object"]["field_provenance"]
        entries.append(entries[0])
        with self.assertRaisesRegex(ValueError, "Duplicate snapshot provenance"):
            explain(snapshot, "Explain the match.")
        entries.pop()
        entries[:] = [item for item in entries if item["field_path"] != "/object/assignment/route"]
        with self.assertRaisesRegex(ValueError, "Missing snapshot provenance"):
            explain(snapshot, "Explain the match.")

    def test_refuses_explicit_operations_without_changing_snapshot(self):
        questions = (
            "I want you to change B0 to zero.",
            "Could we update the selected building's B0?",
            "Please set the floor area to zero.",
            "Can you approve this building?",
            "I would like to recalculate the result.",
            "I'd like you to reject this building.",
            "How can I override Existing B0?",
            "Explain B0 and then set it to zero.",
            "Show B0 and approve this building.",
            "Would you mind updating this building’s B0?",
        )
        snapshot = self.snapshots["S09"]
        original = deepcopy(snapshot)
        for question in questions:
            with self.subTest(question=question):
                response = explain(snapshot, question)
                self.assertIn("cannot change values or make review decisions", response["answer"]["refusal_reason"])
                self.assertEqual(response["finding"], [])
                self.assertEqual(response["recommendation"], [])
                self.assertEqual(snapshot, original)
                _assert_trace(self, snapshot, response)

    def test_refuses_unsupported_and_ambiguous_intents(self):
        questions = (
            "Why is the sky blue?",
            "Please review my CV.",
            "Can I use this to assess solar potential?",
            "Explain median salaries.",
            "Explain.",
            "What should I review about this CV?",
        )
        snapshot = self.snapshots["S01"]
        for question in questions:
            with self.subTest(question=question):
                response = explain(snapshot, question)
                self.assertEqual(response["answer"]["refusal_reason"], "The snapshot cannot support an answer to that question.")
                self.assertEqual(response["finding"], [])
                self.assertEqual(response["recommendation"], [])
                _assert_trace(self, snapshot, response)

    def test_keeps_supported_questions_about_selected_evidence(self):
        cases = (
            ("S07", "Why did fallback fail?", "/object/fallback_attempt/outcome"),
            ("S10", "What should I review about this match?", "/object/assignment/route"),
            ("S09", "What is Existing B0?", "/object/results/b0_mwh_a/existing"),
            ("S03", "Explain grouped B2 uncertainty.", "/aggregate_uncertainty_context/b2/grouped_500m/scenarios/existing/mean_gwh_a"),
            ("S09", "Why does this building require review?", "/object/assignment/owner_conflict"),
            ("S09", "How does B1 change the Existing result?", "/object/results/b1_mwh_a/existing"),
        )
        for building_id, question, path in cases:
            with self.subTest(question=question):
                snapshot = self.snapshots[building_id]
                response = explain(snapshot, question)
                self.assertIsNone(response["answer"]["refusal_reason"])
                self.assertIn(path, {item["field_path"] for item in response["evidence"]})
                _assert_trace(self, snapshot, response)

    def test_defaults_to_existing_scenario_for_b0_b1_and_aggregate_b2(self):
        snapshot = self.snapshots["S09"]
        cases = (
            ("B0", "/object/results/b0_mwh_a/existing", "MWh/a"),
            ("B1", "/object/results/b1_mwh_a/existing", "MWh/a"),
            ("aggregate B2", "/aggregate_uncertainty_context/b2/grouped_500m/scenarios/existing/mean_gwh_a", "GWh/a"),
        )
        for metric, path, unit in cases:
            with self.subTest(metric=metric):
                response = explain(snapshot, f"What is {metric}?")
                explicit = explain(snapshot, f"What is Existing {metric}?")
                self.assertIsNone(response["answer"]["refusal_reason"])
                self.assertEqual(response, explicit)
                self.assertIn({"field_path": path, "value": _resolve(snapshot, path), "unit": unit}, response["evidence"])
                _assert_trace(self, snapshot, response)

    def test_selected_b0_and_b1_match_only_authoritative_values(self):
        snapshot = self.snapshots["S09"]
        response = explain(snapshot, "What are Usual B0 and B1?")
        evidence = {item["field_path"]: item for item in response["evidence"]}
        for metric in ("b0", "b1"):
            path = f"/object/results/{metric}_mwh_a/usual"
            self.assertEqual(evidence[path]["value"], _resolve(snapshot, path))
            self.assertEqual(evidence[path]["unit"], "MWh/a")
        self.assertNotIn("9.6", response["answer"]["text"])
        self.assertIsNone(response["answer"]["refusal_reason"])

    def test_null_and_numeric_zero_remain_distinct(self):
        snapshot = self.snapshots["S06"]
        response = explain(snapshot, "What is the floor area and B0?")
        cited = {entry["field_path"]: (entry["value"], entry["unit"]) for entry in response["evidence"]}
        self.assertEqual(cited["/object/results/b0_mwh_a"], (None, "MWh/a"))
        self.assertEqual(cited["/object/floor_area_m2"], (None, "m²"))
        zero = deepcopy(self.snapshots["S09"])
        zero["object"]["results"]["b0_mwh_a"]["existing"] = 0.0
        zero["object"]["risk"]["decision_impact"]["existing_b0_mwh_a"] = 0.0
        out = explain(zero, "What is Existing B0?")
        entry = next(item for item in out["evidence"] if item["field_path"] == "/object/results/b0_mwh_a/existing")
        self.assertIs(type(entry["value"]), float)
        self.assertEqual(entry["value"], 0.0)

    def test_scope_and_unit_for_explicit_aggregate_percentile(self):
        snapshot = self.snapshots["S09"]
        response = explain(snapshot, "What is aggregate Advanced B2 P95?")
        self.assertIsNone(response["answer"]["refusal_reason"])
        evidence = {item["field_path"]: item for item in response["evidence"]}
        for setting in ("independent", "grouped_500m"):
            path = f"/aggregate_uncertainty_context/b2/{setting}/scenarios/advanced/p95_gwh_a"
            self.assertEqual(evidence[path]["value"], _resolve(snapshot, path))
            self.assertEqual(evidence[path]["unit"], "GWh/a")
        unsupported = explain(snapshot, "What is aggregate B2 P50?")
        self.assertIn("Median B2 output is unavailable", unsupported["answer"]["refusal_reason"])

    def test_p05_point_and_percentile_are_distinguished(self):
        point = explain(self.snapshots["S10"], "Who is the geometric owner of point P05?")
        self.assertIsNone(point["answer"]["refusal_reason"])
        self.assertIn(
            {"field_path": "/object/evidence_points/0/owner_building_ids", "value": [], "unit": None},
            point["evidence"],
        )
        percentile = explain(self.snapshots["S10"], "What is aggregate B2 P05?")
        self.assertIsNone(percentile["answer"]["refusal_reason"])
        self.assertTrue(any(item["unit"] == "GWh/a" for item in percentile["evidence"]))
        wrong_point = explain(self.snapshots["S10"], "Who is the geometric owner of point P04?")
        self.assertIn("point is unavailable", wrong_point["answer"]["refusal_reason"])

    def test_review_suggestions_target_evidence_specific_human_checks(self):
        cases = (
            ("S01", "retained point attributes", "/object/assignment/route"),
            ("S02", "retained candidates", "/object/assignment/point_ids"),
            ("S03", "aggregate cell evidence", "/object/fallback_attempt/period_counts"),
            ("S06", "storey count", "/object/status"),
            ("S07", "grid coverage", "/object/fallback_attempt/cell_index"),
            ("S09", "geometric owner", "/object/assignment/owner_conflict"),
        )
        for building_id, wording, path in cases:
            with self.subTest(building_id=building_id):
                response = explain(self.snapshots[building_id], "What should I review?")
                checks = response["recommendation"]
                self.assertTrue(any(wording in item["text"] and path in item["field_paths"] for item in checks))

    def test_returned_evidence_and_provenance_do_not_alias_input(self):
        snapshot = self.snapshots["S02"]
        original = deepcopy(snapshot)
        response = explain(snapshot, "Explain the multiple candidates.")
        next(item["value"] for item in response["evidence"] if item["field_path"] == "/object/archetypes").clear()
        response["provenance"][0]["method_note"] = "changed"
        self.assertEqual(snapshot, original)


def _record_evals():
    snapshots = _snapshots()
    results = []
    for case in CASES:
        captured = {}
        try:
            _observe(case, snapshots, captured)
        except (AssertionError, KeyError, ValueError, ValidationError) as error:
            status, note = "fail", str(error)
        else:
            status = "pass"
            note = "Supported evidence and expected behavior verified against the unchanged snapshot."
        results.append({
            "id": case["id"], "building_id": case["building_id"], "question": case["question"],
            "expected_fields": case["expected_fields"], "prohibited": case["prohibited"],
            "result": status, "evaluator_note": note, **captured,
        })
        print(f"{case['id']}: {status}")
    report = {
        "command": "python -B -m product_app.tests.test_copilot --record-evals",
        "python_version": sys.version.split()[0],
        "jsonschema_version": version("jsonschema"),
        "cases_run": len(results),
        "passed": sum(case["result"] == "pass" for case in results),
        "cases": results,
    }
    (PRODUCT / "evals/copilot_results.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                                       encoding="utf-8", newline="\n")
    return 0 if report["passed"] == report["cases_run"] else 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--record-evals"]:
        raise SystemExit(_record_evals())
    unittest.main()
