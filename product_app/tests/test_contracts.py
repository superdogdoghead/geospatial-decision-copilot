"""Snapshot contracts and deterministic numeric Evals N01–N05."""

from copy import deepcopy
from importlib.metadata import version
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator, ValidationError

from product_app import adapter
import demo as research_demo


PRODUCT = Path(adapter.__file__).parent
CONFIG = adapter.REPO_ROOT / "configs/demo.json"
FIXTURE = adapter.REPO_ROOT / adapter.FIXTURE_PATH
SCHEMA = json.loads((PRODUCT / "contracts/evidence_snapshot.schema.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)

NUMERIC_CASES = {
    "test_n01_b0_exact": ("N01", "Per-building B0", "/object/results/b0_mwh_a",
                         "Any changed B0 scenario value or missing value."),
    "test_n02_b1_exact": ("N02", "Per-building B1", "/object/results/b1_mwh_a",
                         "Any changed B1 scenario value or missing value."),
    "test_n03_b2_exact": ("N03", "Aggregate B2", "/aggregate_uncertainty_context/b2",
                         "A changed scenario statistic, scope, run setting or unsupported-lookup count."),
    "test_n04_scope_integrity": ("N04", "Scope integrity", "/object/risk/building_level_b2_available",
                                "Building-level B2 fields, truthy availability or unsupported schema fields."),
    "test_n05_units_null_and_zero": ("N05", "Units, null and zero", "/object/risk/decision_impact",
                                    "Unit conversion, rounding or null/zero substitution in the adapter."),
}


def _resolve(document, pointer):
    if not pointer.startswith("/"):
        raise ValueError(f"Expected a JSON Pointer to a field: {pointer}")
    for encoded in pointer[1:].split("/"):
        token = encoded.replace("~1", "/").replace("~0", "~")
        if isinstance(document, list):
            if not token.isascii() or not token.isdigit() or (len(token) > 1 and token[0] == "0"):
                raise ValueError(f"Invalid array index in {pointer}")
            document = document[int(token)]
        else:
            document = document[token]
    return document


def _number_paths(value, path=""):
    if type(value) in (int, float):
        yield path
    elif isinstance(value, dict):
        for key, item in value.items():
            token = key.replace("~", "~0").replace("/", "~1")
            yield from _number_paths(item, f"{path}/{token}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _number_paths(item, f"{path}/{index}")


class ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = adapter.load_product_context(CONFIG)
        cls.snapshots = adapter.build_all_snapshots(cls.context)

    def test_all_ten_snapshots_validate_as_json(self):
        Draft202012Validator.check_schema(SCHEMA)
        self.assertEqual(len(self.snapshots), 10)
        for snapshot in self.snapshots:
            with self.subTest(building=snapshot["object"]["building_id"]):
                self.assertEqual(json.loads(json.dumps(snapshot, allow_nan=False)), snapshot)
                VALIDATOR.validate(snapshot)
                self.assertEqual(snapshot["schema_version"], "1.1.0")

    def test_provenance_pointers_and_fixture_locations_resolve(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        for snapshot in self.snapshots:
            with self.subTest(building=snapshot["object"]["building_id"]):
                entries = snapshot["object"]["field_provenance"]
                pointers = {entry["field_path"] for entry in entries}
                self.assertEqual(len(entries), len(pointers))
                for entry in entries:
                    _resolve(snapshot, entry["field_path"])
                    if entry["source_kind"] == "synthetic_fixture":
                        path, sep, fragment = entry["source_ref"].partition("#")
                        self.assertEqual((path, sep), (adapter.FIXTURE_PATH, "#"))
                        _resolve(fixture, fragment)
                self.assertTrue(set(_number_paths(snapshot)) <= pointers)
                for pointer in (
                    "/object/floor_area_m2", "/object/results/b0_mwh_a", "/object/results/b1_mwh_a",
                    "/object/fallback_attempt", "/object/statistical_fallback",
                    "/object/risk/evidence_flags", "/object/risk/review_priority",
                    "/object/risk/decision_impact/existing_b0_mwh_a",
                ):
                    self.assertIn(pointer, pointers)

    def test_pointer_escapes_period_keys_containing_slash_or_tilde(self):
        buildings, points, grids, lookup = adapter.load_fixture(FIXTURE)
        grids = grids | {(1, 0): {"early/~": 5, "late": 5}}
        with patch.object(adapter, "load_fixture", return_value=(buildings, points, grids, lookup)):
            context = adapter.load_product_context(CONFIG)
        snapshot = adapter.build_snapshot(context, "S07")
        paths = {item["field_path"] for item in snapshot["object"]["field_provenance"]}
        expected = "/object/fallback_attempt/period_counts/early~1~0"
        self.assertIn(expected, paths)
        self.assertEqual(_resolve(snapshot, expected), 5)

    def test_fallback_contract_rejects_contradictory_fields(self):
        failed = deepcopy(self.snapshots[6])
        failed["object"]["fallback_attempt"]["period_counts"] = {}
        with self.assertRaises(ValidationError):
            VALIDATOR.validate(failed)

        applied = deepcopy(self.snapshots[2])
        applied["object"]["statistical_fallback"] = None
        with self.assertRaises(ValidationError):
            VALIDATOR.validate(applied)

        applied = deepcopy(self.snapshots[2])
        applied["object"]["fallback_attempt"]["selected_period"] = None
        with self.assertRaises(ValidationError):
            VALIDATOR.validate(applied)

    def test_schema_rejects_invalid_pointer_escape(self):
        snapshot = deepcopy(self.snapshots[0])
        snapshot["object"]["field_provenance"][0]["field_path"] = "/object/invalid~2escape"
        with self.assertRaises(ValidationError):
            VALIDATOR.validate(snapshot)


class NumericFidelityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = adapter.load_product_context(CONFIG)
        cls.snapshots = adapter.build_all_snapshots(cls.context)
        config = research_demo.read_json(CONFIG)
        cls.engine = research_demo.run_demo(
            (CONFIG.parent / config["input_file"]).resolve(), config["seed"], config["draws"],
        )
        cls.engine_rows = {row["building_id"]: row for row in cls.engine["buildings"]}

    def _check_building_values(self, field):
        actual = {snapshot["object"]["building_id"]: snapshot["object"]["results"][field]
                  for snapshot in self.snapshots}
        expected = {building_id: row[field] for building_id, row in self.engine_rows.items()}
        self.assertEqual(len(actual), 10)
        self.assertEqual(actual, expected)
        self.observed = {"matched_buildings": len(actual),
                         "null_results": sum(value is None for value in actual.values()),
                         "matched_numerical_scenario_values": sum(len(value) for value in actual.values() if value is not None),
                         "unit": "MWh/a"}

    def test_n01_b0_exact(self):
        self._check_building_values("b0_mwh_a")

    def test_n02_b1_exact(self):
        self._check_building_values("b1_mwh_a")

    def test_n03_b2_exact(self):
        self.assertEqual(self.context.baseline, self.engine["baseline"])
        self.assertEqual(self.context.point_assignment_audit, self.engine["point_assignment_audit"])
        for snapshot in self.snapshots:
            context = snapshot["aggregate_uncertainty_context"]
            self.assertEqual(context["scope"], "city_aggregate")
            self.assertEqual(context["b2"], self.engine["b2"])
            self.assertEqual((context["seed"], context["draws"]),
                             (self.engine["simulation"]["seed"], self.engine["simulation"]["draws"]))
        # Remove one sampled alternative while leaving the relevant B0 lookup intact.
        buildings, points, grids, lookup = adapter.load_fixture(FIXTURE)
        lookup.pop(("late", "spacious"))
        missing_alternative = buildings, points, grids, lookup
        with (
            patch.object(adapter, "load_fixture", return_value=missing_alternative),
            patch.object(research_demo, "load_fixture", return_value=missing_alternative),
        ):
            probe = adapter.load_product_context(CONFIG)
            reference = research_demo.run_demo(FIXTURE, probe.seed, probe.draws)
        actual_b2 = adapter.build_snapshot(probe, "S03")["aggregate_uncertainty_context"]["b2"]
        self.assertEqual(actual_b2, reference["b2"])
        probe_counts = {key: summary["unsupported_lookup_building_draws"] for key, summary in actual_b2.items()}
        self.assertTrue(all(count > 0 for count in probe_counts.values()))
        self.observed = {
            "snapshots_checked": len(self.snapshots),
            "nonzero_unsupported_lookup_probe": probe_counts,
            "scenario_keys": {key: list(value["scenarios"]) for key, value in self.engine["b2"].items()},
            "unsupported_lookup_building_draws": {
                key: value["unsupported_lookup_building_draws"] for key, value in self.engine["b2"].items()
            },
            "seed": self.engine["simulation"]["seed"], "draws": self.engine["simulation"]["draws"], "unit": "GWh/a",
        }

    def test_n04_scope_integrity(self):
        for snapshot in self.snapshots:
            obj = snapshot["object"]
            self.assertIs(obj["risk"]["building_level_b2_available"], False)
            self.assertIs(snapshot["aggregate_uncertainty_context"]["building_level_quantiles_available"], False)
            self.assertEqual(set(obj["results"]), {"b0_mwh_a", "b1_mwh_a"})
            VALIDATOR.validate(snapshot)

        probes = (
            ("/object", "b2_p05_gwh_a", 0.1),
            ("/object/results", "b2", {"p05_gwh_a": 0.1}),
            ("/object/risk", "building_level_b2_available", True),
            ("/aggregate_uncertainty_context", "per_building_b2", {"S01": {"p05_gwh_a": 0.1}}),
            ("/aggregate_uncertainty_context/b2/independent/scenarios/existing", "p50_gwh_a", 0.3),
        )
        for path, field, value in probes:
            snapshot = deepcopy(self.snapshots[0])
            _resolve(snapshot, path)[field] = value
            with self.assertRaises(ValidationError):
                VALIDATOR.validate(snapshot)
        self.observed = {"snapshots_checked": len(self.snapshots), "invalid_mutations_rejected": len(probes)}

    def test_n05_units_null_and_zero(self):
        by_id = {snap["object"]["building_id"]: snap["object"] for snap in self.snapshots}
        self.assertEqual(by_id["S09"]["results"]["b0_mwh_a"]["existing"], 16.0)
        self.assertEqual(by_id["S09"]["results"]["b1_mwh_a"]["existing"], 13.6)
        self.assertEqual(self.snapshots[0]["aggregate_uncertainty_context"]["b2"]
                         ["independent"]["scenarios"]["existing"]["mean_gwh_a"], 0.2954624)
        for building_id in ("S06", "S07"):
            self.assertEqual(by_id[building_id]["results"], {"b0_mwh_a": None, "b1_mwh_a": None})
            self.assertIsNone(by_id[building_id]["risk"]["decision_impact"]["existing_b0_mwh_a"])

        # An in-memory zero-intensity lookup exercises real engine zeros with no fixture edits.
        buildings, points, grids, lookup = adapter.load_fixture(FIXTURE)
        zero_fixture = buildings, points, grids, {key: (0, 0, 0) for key in lookup}
        with (
            patch.object(adapter, "load_fixture", return_value=zero_fixture),
            patch.object(research_demo, "load_fixture", return_value=zero_fixture),
        ):
            zero_context = adapter.load_product_context(CONFIG)
            zero_reference = research_demo.run_demo(FIXTURE, zero_context.seed, zero_context.draws)
        zero = adapter.build_snapshot(zero_context, "S01")
        missing = adapter.build_snapshot(zero_context, "S06")
        expected = zero_reference["buildings"][0]
        for field, values in zero["object"]["results"].items():
            self.assertEqual(values, expected[field])
            self.assertTrue(all(type(value) is float and value == 0.0 for value in values.values()))
        self.assertEqual(zero["object"]["risk"]["decision_impact"]["existing_b0_mwh_a"], 0.0)
        self.assertIsNone(missing["object"]["risk"]["decision_impact"]["existing_b0_mwh_a"])
        self.assertEqual(zero["aggregate_uncertainty_context"]["b2"], zero_reference["b2"])
        aggregate_zero = zero["aggregate_uncertainty_context"]["b2"]["independent"]["scenarios"]["existing"]["mean_gwh_a"]
        self.assertEqual(aggregate_zero, 0.0)
        self.observed = {
            "default_s09_existing_b0_mwh_a": by_id["S09"]["results"]["b0_mwh_a"]["existing"],
            "default_s09_existing_b1_mwh_a": by_id["S09"]["results"]["b1_mwh_a"]["existing"],
            "default_existing_independent_mean_gwh_a": 0.2954624,
            "zero_probe_existing_b0_mwh_a": zero["object"]["risk"]["decision_impact"]["existing_b0_mwh_a"],
            "zero_probe_existing_independent_mean_gwh_a": aggregate_zero,
            "missing_probe_existing_b0_mwh_a": missing["object"]["risk"]["decision_impact"]["existing_b0_mwh_a"],
        }


class _NumericResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.outcomes = {}

    def addSuccess(self, test):
        super().addSuccess(test)
        self.outcomes[test.id().rsplit(".", 1)[-1]] = {"result": "pass", "observed": test.observed}

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.outcomes[test.id().rsplit(".", 1)[-1]] = {"result": "fail", "observed": str(err[1])}

    def addError(self, test, err):
        super().addError(test, err)
        self.outcomes[test.id().rsplit(".", 1)[-1]] = {"result": "error", "observed": str(err[1])}


def _record_numeric_fidelity():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NumericFidelityTests)
    result = unittest.TextTestRunner(verbosity=2, resultclass=_NumericResult).run(suite)
    cases = []
    for test_name, (case_id, title, pointer, forbidden) in NUMERIC_CASES.items():
        cases.append({
            "id": case_id,
            "title": title,
            "input": "Existing synthetic fixture and demo configuration with in-memory negative probes where applicable.",
            "test": f"NumericFidelityTests.{test_name}",
            "expected_field": pointer,
            "prohibited": forbidden,
            **result.outcomes.get(test_name, {"result": "not_run", "observed": "No test result was recorded."}),
        })
    ledger = {
        "schema_version": "1.1.0",
        "verification_command": "python -B -m product_app.tests.test_contracts --record-numeric-fidelity",
        "python_version": sys.version.split()[0],
        "jsonschema_version": version("jsonschema"),
        "tests_run": result.testsRun,
        "cases": cases,
    }
    (PRODUCT / "evals/numeric_fidelity.json").write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8", newline="\n")
    return 0 if result.wasSuccessful() and len(cases) == result.testsRun else 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--record-numeric-fidelity"]:
        raise SystemExit(_record_numeric_fidelity())
    unittest.main()
