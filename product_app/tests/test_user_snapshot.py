"""Local audit, provenance and privacy regression tests for Snapshot 2.0.0."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from jsonschema import Draft202012Validator, ValidationError
from streamlit.testing.v1 import AppTest

from product_app import adapter, copilot
from product_app.ingestion import run_csv_pilot, validate_csv_pilot
from product_app.ingestion.csv_reader import source_revision
from product_app.snapshot_dispatch import consume_snapshot
from product_app.upload_workflow import State, Workflow, manifest_bytes
from product_app.user_snapshot import EvidenceSnapshot, SCHEMA_PATH, resolve_pointer
from product_app.user_snapshot_context import build_user_context


HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures/user_data_csv_synthetic"
MANIFEST = "dataset_manifest.json"


class UserSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workspace_id = str(uuid4())
        cls.outcome = cls.confirmed(FIXTURE, cls.workspace_id)
        if cls.outcome.snapshot is None:
            raise AssertionError(cls.outcome.validation.issues)
        cls.snapshot = cls.outcome.snapshot

    @staticmethod
    def confirmed(directory, dataset_id):
        report, _ = validate_csv_pilot(directory)
        return run_csv_pilot(directory, acknowledged_revision=report.revision,
                             expected_revision=report.revision, dataset_id=dataset_id)

    def copied_fixture(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return shutil.copytree(FIXTURE, Path(temp.name) / "dataset")

    def test_separate_schema_and_exact_engine_output(self):
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        data = self.snapshot.to_dict()
        Draft202012Validator(schema).validate(data)
        self.assertEqual((data["schema_version"], data["snapshot_type"]), ("2.0.0", "user_data_run_audit"))
        self.assertEqual(data["baseline"], self.outcome.run.baseline)
        self.assertEqual(data["b2"], self.outcome.run.b2)
        for actual, expected in zip(data["buildings"], self.outcome.run.buildings, strict=True):
            self.assertEqual({key: actual[key] for key in expected}, json.loads(json.dumps(expected)))
        self.assertEqual(data["buildings"][0]["b1_mwh_a"]["existing"], 68.67999999999999)
        self.assertEqual(data["dataset"]["analysis_crs"], "EPSG:25832")
        self.assertEqual(data["spatial"]["coordinate_unit"], "m")
        self.assertEqual(data["spatial"]["fallback_grid"]["cell_width_m"], 1000)
        self.assertEqual(data["spatial"]["grouping_grid"]["cell_width_m"], 500)
        self.assertFalse(data["spatial"]["reprojected"])

    def test_manifest_binds_exact_files_without_self_hash(self):
        data = self.snapshot.to_dict()
        files = {path.stem: path for path in FIXTURE.glob("*.csv")} | {"manifest": FIXTURE / MANIFEST}
        digests = {role: sha256(path.read_bytes()).hexdigest() for role, path in files.items()}
        self.assertEqual({role: metadata["sha256"] for role, metadata in data["source_manifest"].items()}, digests)
        manifest = json.loads(files["manifest"].read_text(encoding="utf-8"))
        self.assertNotIn("sha256", manifest)
        self.assertEqual(manifest_bytes(manifest), manifest_bytes(dict(reversed(list(manifest.items())))))
        self.assertEqual(data["input_revision"], source_revision(digests))
        report = data["validation"]
        self.assertEqual(report["revision"], data["input_revision"])
        self.assertEqual(report["warning_acknowledgement_revision"], data["input_revision"])
        self.assertEqual((report["warning_count"], report["blocking_errors"]), (2, 0))

    def test_run_and_workspace_identity_and_revision_invalidation(self):
        old = self.snapshot.to_dict()
        self.assertEqual(UUID(old["run_id"]).version, 4)
        self.assertEqual(UUID(old["dataset"]["dataset_id"]).version, 4)
        self.assertNotEqual(old["dataset"]["dataset_id"], old["dataset"]["label"])
        repeated = self.confirmed(FIXTURE, self.workspace_id).snapshot.to_dict()
        self.assertNotEqual(repeated["run_id"], old["run_id"])
        self.assertEqual(repeated["dataset"]["dataset_id"], old["dataset"]["dataset_id"])
        self.assertEqual(repeated["input_revision"], old["input_revision"])
        directory = self.copied_fixture()
        no_ack = run_csv_pilot(directory, dataset_id=self.workspace_id)
        self.assertTrue(no_ack.acknowledgement_required)
        self.assertIsNone(no_ack.snapshot)
        source = directory / "buildings.csv"
        source.write_bytes(source.read_bytes().replace(b"500100", b"500101", 1))
        stale = run_csv_pilot(directory, acknowledged_revision=old["input_revision"],
                             expected_revision=old["input_revision"], dataset_id=self.workspace_id)
        self.assertIn("VALIDATION_REVISION_CHANGED", {issue.code for issue in stale.validation.issues})
        self.assertIsNone(stale.run)
        self.assertIsNone(stale.snapshot)
        revised = self.confirmed(directory, self.workspace_id).snapshot.to_dict()
        self.assertEqual(revised["dataset"]["dataset_id"], old["dataset"]["dataset_id"])
        self.assertNotEqual(revised["input_revision"], old["input_revision"])
        manifest = directory / MANIFEST
        manifest.write_bytes(manifest_bytes(json.loads(manifest.read_text(encoding="utf-8"))) + b"\n")
        self.assertNotEqual(self.confirmed(directory, self.workspace_id).validation.revision, revised["input_revision"])
        (directory / "reference_intensities.csv").unlink()
        blocked = self.confirmed(directory, self.workspace_id)
        self.assertGreater(blocked.validation.blocking_errors, 0)
        self.assertIsNone(blocked.snapshot)

    def test_successful_no_warning_run_records_null_acknowledgement(self):
        directory = self.copied_fixture()
        source = directory / "buildings.csv"
        rows = source.read_bytes().splitlines(keepends=True)
        source.write_bytes(b"".join(row for row in rows if not row.startswith((b"004,", b"005,"))))
        validation, _ = validate_csv_pilot(directory)
        self.assertFalse(validation.warnings)
        result = run_csv_pilot(directory, expected_revision=validation.revision, dataset_id=self.workspace_id)
        self.assertIsNotNone(result.snapshot, result.validation.issues)
        self.assertIsNone(result.snapshot.to_dict()["validation"]["warning_acknowledgement_revision"])
        self.assertIsNone(run_csv_pilot(directory).snapshot)

    def test_fallback_attempt_and_retained_point_sources(self):
        data = self.snapshot.to_dict()
        strict, conflict, applied, _, failed, *_ = data["buildings"]
        self.assertIsNone(strict["fallback_attempt"])
        self.assertTrue(conflict["nearest_cross_owner_flag"])
        self.assertEqual(conflict["assignment_route"], "nearest_10m")
        self.assertEqual(conflict["retained_evidence"], strict["retained_evidence"])
        point = conflict["retained_evidence"][0]
        self.assertEqual(point["point_id"], "T01")
        self.assertEqual((point["source"]["role"], point["source"]["row"]), ("evidence_points", 3))
        self.assertEqual(applied["fallback_attempt"]["period_counts"], {"older_test": 7, "newer_test": 3})
        self.assertEqual(applied["fallback_attempt"]["cell_index"], [500, 6000])
        self.assertEqual(applied["fallback_attempt"]["selected_period"], "older_test")
        self.assertEqual(applied["fallback_attempt"]["selected_size"], "compact_test")
        for period, row, count in (("older_test", 3, 7), ("newer_test", 4, 3)):
            link = data["provenance"][f"/buildings/2/fallback_attempt/period_counts/{period}"]
            source, = link["sources"]
            self.assertEqual((source["role"], source["original_field"], source["row"]), ("grid_counts", "count", row))
            self.assertEqual(self.snapshot.resolve(link["field"]), count)
        failed_attempt = failed["fallback_attempt"]
        self.assertEqual(failed_attempt["cell_index"], [501, 6000])
        self.assertEqual(failed_attempt["reason_code"], "cell_not_found")
        self.assertIsNone(failed_attempt["period_counts"])
        self.assertIsNone(failed_attempt["selected_period"])

    def test_distinguishes_tied_zero_and_absent_fallback_counts(self):
        directory = self.copied_fixture()
        source = directory / "grid_counts.csv"
        original = source.read_bytes()
        for content, expected in (
            (original.replace(b"older_test,7", b"older_test,3"), "tied_dominant_period"),
            (original.replace(b"older_test,7", b"older_test,0").replace(b"newer_test,3", b"newer_test,0"),
             "no_positive_period_counts"),
            (None, "cell_not_found"),
        ):
            with self.subTest(expected=expected):
                if content is None:
                    source.unlink()
                else:
                    source.write_bytes(content)
                outcome = self.confirmed(directory, self.workspace_id)
                self.assertIsNotNone(outcome.snapshot, outcome.validation.issues)
                attempt = outcome.snapshot.to_dict()["buildings"][2]["fallback_attempt"]
                self.assertEqual(attempt["outcome"], expected)
                self.assertIsNone(attempt["selected_period"])

    def test_b2_scope_population_zero_null_and_lookup_counters(self):
        directory = self.copied_fixture()
        source = directory / "year_weights.csv"
        source.write_bytes(source.read_bytes().replace(b"002,newer_test,0.75", b"002,rare_test,0.75"))
        result = self.confirmed(directory, self.workspace_id)
        data = result.snapshot.to_dict()
        self.assertEqual(data["b2_scope"], "dataset_aggregate")
        self.assertFalse(data["building_level_quantiles_available"])
        self.assertEqual(data["population"], {
            "contributors": ["001", "002", "003", "006", "007"],
            "excluded": [{"building_id": "004", "reason": "missing_floor"},
                         {"building_id": "005", "reason": "unresolved"}],
        })
        self.assertEqual(data["status_counts"], {"calculated": 5, "missing_floor": 1, "unresolved": 1})
        missing, unresolved, zero = data["buildings"][3:6]
        self.assertEqual(set(missing["null_reasons"]), {"floor_area_m2", "b0_mwh_a", "b1_mwh_a"})
        self.assertIsNone(missing["floor_area_m2"])
        self.assertEqual(unresolved["floor_area_m2"], 800.0)
        self.assertIsNone(unresolved["b0_mwh_a"])
        self.assertEqual(zero["b0_mwh_a"]["existing"], 0.0)
        self.assertEqual(zero["null_reasons"], {})
        self.assertEqual((data["dataset"]["seed"], data["dataset"]["draws"]), (19, 16))
        self.assertTrue(all("b2" not in row for row in data["buildings"]))
        for setting, details in data["b2"].items():
            counter = details["unsupported_lookup_building_draws"]
            self.assertGreater(counter, 0)
            self.assertEqual(counter, result.run.b2[setting]["unsupported_lookup_building_draws"])
            self.assertNotIn("p50_gwh_a", details["scenarios"]["existing"])

    def test_provenance_json_pointer_units_and_cross_run_rejection(self):
        data = self.snapshot.to_dict()
        path = "/buildings/0/b1_mwh_a/existing"
        line = data["provenance"][path]
        self.assertEqual((line["unit"], line["scenario"], line["scope"]), ("MWh/a", "existing", "building"))
        b0 = next(ref for ref in line["depends_on"] if "/b0_" in ref["pointer"])
        b0_line = data["provenance"][b0["pointer"]]
        self.assertTrue(any(source["role"] == "reference_intensities" and source["row"] is not None
                            for source in b0_line["sources"]))
        self.assertEqual(self.snapshot.resolve(line["field"]), data["buildings"][0]["b1_mwh_a"]["existing"])
        self.assertEqual(resolve_pointer({"a/b": {"~": [14]}}, "/a~1b/~0/0"), 14)
        for pointer in ("/a~2b", "/a~1b/~0/00", "/a~1b/~0/-", "/missing", "no-slash"):
            with self.subTest(pointer=pointer), self.assertRaises(ValueError):
                resolve_pointer({"a/b": {"~": [14]}}, pointer)
        later = self.confirmed(FIXTURE, self.workspace_id).snapshot
        with self.assertRaisesRegex(ValueError, "Cross-run"):
            later.resolve(line["field"])

    def test_invalid_shapes_populations_and_references_fail_closed(self):
        path = "/buildings/0/b1_mwh_a/existing"
        invalid = (
            ("schema", lambda d: d["buildings"][0].update(b2={"p95": 7})),
            ("boolean-as-number", lambda d: d["buildings"][0]["b0_mwh_a"].update(existing=True)),
            ("contributors", lambda d: d["population"]["contributors"].remove("006")),
            ("null reasons", lambda d: d["buildings"][3]["null_reasons"].clear()),
            ("acknowledgement", lambda d: d["validation"].update(warning_acknowledgement_revision=None)),
            ("digest", lambda d: d["source_manifest"]["manifest"].update(sha256="0" * 64)),
            ("unit", lambda d: d["provenance"][path].update(unit="GWh/a")),
            ("broken", lambda d: d["provenance"][path]["depends_on"][0].update(pointer="/does-not-exist")),
            ("same-pointer-other-run", lambda d: d["provenance"][path]["depends_on"][0].update(run_id=str(uuid4()))),
            ("cycle", lambda d: d["provenance"][path]["depends_on"].append(d["provenance"][path]["field"])),
        )
        for cause, tamper in invalid:
            data = self.snapshot.to_dict()
            with self.subTest(cause=cause), self.assertRaises((ValueError, ValidationError)):
                tamper(data)
                EvidenceSnapshot.from_dict(data)

    def test_context_allowlists_and_local_numeric_provenance(self):
        building = {"status", "matching_route", "owner_conflict", "fallback_outcome"}
        impact = {"floor_area", "b0", "b1"}
        quality = {"warnings", "blockers", "missing_floor", "unresolved", "excluded"}
        summary = {"accepted", "contributors", "excluded", "coverage_scope", "b0", "b1"}
        b2 = {"mean_gwh_a", "p05_gwh_a", "p95_gwh_a", "p05_p95_width_gwh_a", "unsupported_building_draws"}
        requests = (
            ("selected_building", "001", {"selected_building": building | impact}),
            ("evidence_risk", "002", {"evidence_risk": building, "decision_impact": impact,
                                      "uncertainty_risk": {"building_quantiles_available"}}),
            ("dataset_summary", None, {"summary": summary}),
            ("data_quality", None, {"quality": quality, "issue_codes": {"STOREYS_MISSING", "EVIDENCE_UNRESOLVED"}}),
            ("aggregate_b2", None, {"aggregate": {"scope", "contributors", "excluded", "seed", "draws",
                                                  "building_quantiles_available"}, "independent": b2, "grouped_500m": b2}),
        )
        for intent, selected, expected in requests:
            with self.subTest(intent=intent):
                context = build_user_context(self.snapshot, intent, building_id=selected, scenario="usual")
                view = context.to_dict()
                self.assertEqual({key: set(section) for key, section in view["facts"].items()}, expected)
                for section in view["facts"].values():
                    for fact in section.values():
                        self.assertEqual(set(fact), {"value", "unit", "scope", "scenario", "reference"})
                        self.assertEqual(context.resolve(self.snapshot, fact["reference"]), fact["value"])
                        if type(fact["value"]) in (int, float):
                            line = context.local_lineage(self.snapshot, fact["reference"])
                            self.assertEqual(line["unit"], fact["unit"])
                            self.assertEqual(line["scenario"], fact["scenario"])
                            self.assertEqual(line["scope"], fact["scope"])
                            self.assertTrue(line["sources"] or line["depends_on"])
        unresolved = build_user_context(self.snapshot, "selected_building", building_id="005").to_dict()
        facts = unresolved["facts"]["selected_building"]
        self.assertEqual(facts["fallback_reason"]["value"], "cell_not_found")
        self.assertEqual(facts["b0_mwh_a_reason"]["value"], "unresolved")
        self.assertIsNone(facts["b0"]["value"])
        self.assertEqual(build_user_context(self.snapshot, "selected_building", building_id="006")
                         .to_dict()["facts"]["selected_building"]["b0"]["value"], 0.0)

    def test_user_owned_upload_projection_keeps_untrusted_source_text_local(self):
        directory = self.copied_fixture()
        for path in directory.glob("*.csv"):
            path.write_bytes(path.read_bytes().split(b"\n", 1)[1])
        manifest = directory / MANIFEST
        metadata = json.loads(manifest.read_text(encoding="utf-8"))
        metadata.pop("notice")
        metadata.update(dataset_kind="user_owned", is_synthetic=False, dataset_id="INJECT_IN_LABEL")
        metadata["geometry_attestation"].update(method="source_declared", source_reference="INJECT_IN_GEOMETRY")
        metadata["sources"]["buildings"].update(source="INJECT_IN_SOURCE")
        manifest.write_bytes(manifest_bytes(metadata))
        with (patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected network lookup")),
              patch("socket.socket.connect", side_effect=AssertionError("Unexpected network connection"))):
            result = self.confirmed(directory, self.workspace_id)
        self.assertIsNotNone(result.snapshot, result.validation.issues)
        audit = result.snapshot.to_dict()
        view = build_user_context(result.snapshot, "selected_building", building_id="002").to_dict()
        self.assertFalse(view["is_synthetic"])
        self.assertEqual(view["dataset_kind"], "user_owned")
        self.assertTrue(view["facts"]["selected_building"]["owner_conflict"]["value"])
        self.assertIn("INJECT_IN_SOURCE", json.dumps(audit))
        wire = json.dumps(view)
        for restricted in ("INJECT", "6000100", '"001"', '"002"', "T01", "sha256", "source_manifest",
                           "precision", "period_counts", "cell_index", "population", "building_id", "engine_note",
                           audit["run_id"], audit["input_revision"], self.workspace_id,
                           audit["source_manifest"]["buildings"]["sha256"]):
            self.assertNotIn(restricted, wire)

    def test_dedicated_version_dispatch_and_request_validation(self):
        demo = adapter.build_snapshot(adapter.load_product_context(adapter.REPO_ROOT / "configs/demo.json"), "S09")
        question = "What is Existing B0?"
        self.assertEqual(consume_snapshot(demo, question), copilot.explain(demo, question))
        outcome = consume_snapshot(self.snapshot.to_dict(), "aggregate_b2", scenario="advanced").to_dict()
        self.assertEqual(outcome["schema_version"], "2.0.0")
        self.assertEqual(outcome["facts"]["independent"]["p95_gwh_a"]["scenario"], "advanced")
        for selector in ({"building_id": "001"}, {"scenario": "unknown"}):
            with self.assertRaises(ValueError):
                consume_snapshot(self.snapshot, "dataset_summary", **selector)
        for building_id in (None, "invalid"):
            with self.assertRaises(ValueError):
                consume_snapshot(self.snapshot, "selected_building", building_id=building_id)
        with self.assertRaises(ValueError):
            consume_snapshot(self.snapshot, question)
        for version in (None, "1.0", "3.0.0"):
            with self.assertRaises(ValueError):
                consume_snapshot({"schema_version": version}, question)
        inconsistent = deepcopy(self.snapshot.to_dict())
        inconsistent["dataset"]["is_synthetic"] = False
        with self.assertRaises((ValidationError, ValueError)):
            consume_snapshot(inconsistent, "dataset_summary")

    def test_snapshot_and_context_copies_do_not_allow_cross_request_evidence(self):
        data = self.snapshot.to_dict()
        data["buildings"][0]["b0_mwh_a"]["existing"] = 200
        first = build_user_context(self.snapshot, "selected_building", building_id="001")
        second = build_user_context(self.snapshot, "selected_building", building_id="002")
        view = first.to_dict()
        item = view["facts"]["selected_building"]["b0"]
        self.assertEqual(item["value"], 80.8)
        item["value"] = 200
        self.assertEqual(first.to_dict()["facts"]["selected_building"]["b0"]["value"], 80.8)
        with self.assertRaisesRegex(ValueError, "absent from"):
            second.local_lineage(self.snapshot, item["reference"])
        with self.assertRaisesRegex(ValueError, "different run"):
            first.resolve(self.confirmed(FIXTURE, self.workspace_id).snapshot, item["reference"])

    def test_workflow_invalidates_snapshot_and_rejects_another_workspace(self):
        workflow = Workflow(dataset_id=self.workspace_id)
        workflow.synchronize("first-fingerprint")
        workflow.inspect(None)
        workflow.validate(*validate_csv_pilot(FIXTURE))
        workflow.acknowledge()
        foreign = self.confirmed(FIXTURE, str(uuid4()))
        with self.assertRaisesRegex(ValueError, "workspace"):
            workflow.complete(foreign)
        workflow.complete(self.outcome)
        self.assertIs(workflow.snapshot, self.snapshot)
        workflow.synchronize("replacement")
        self.assertIs(workflow.state, State.EMPTY)
        self.assertIsNone(workflow.snapshot)
        self.assertIsNone(workflow.acknowledgement)
        self.assertEqual(workflow.dataset_id, self.workspace_id)

    def test_pending_eval_catalogue_retains_all_25_design_cases(self):
        path = HERE.parent / "evals/user_data_snapshot_2_cases.json"
        catalogue = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(catalogue["status"], "NOT_RUN")
        ids = [row["id"] for row in catalogue["cases"]]
        self.assertEqual(ids, [f"UD-{group}{n:02}" for group in "NPURA" for n in range(1, 6)])
        self.assertTrue(all("passed" not in row for row in catalogue["cases"]))

    def test_streamlit_dataset_id_survives_mode_switch_but_not_reset(self):
        app = AppTest.from_file(str(HERE.parent / "app.py")).run()
        app.selectbox(key="dataset_mode").select("Upload Own Data").run()
        before = app.session_state["upload_workflow"].dataset_id
        app.selectbox(key="dataset_mode").select("Demo Dataset").run()
        app.selectbox(key="dataset_mode").select("Upload Own Data").run()
        self.assertEqual(app.session_state["upload_workflow"].dataset_id, before)
        next(button for button in app.button if button.label == "Reset upload").click().run()
        self.assertFalse(app.exception)
        workflow = app.session_state["upload_workflow"]
        self.assertIs(workflow.state, State.EMPTY)
        self.assertNotEqual(workflow.dataset_id, before)
        self.assertIsNone(workflow.snapshot)


if __name__ == "__main__":
    unittest.main()
