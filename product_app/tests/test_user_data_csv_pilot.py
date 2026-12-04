"""Backend acceptance tests for the independent, local CSV test dataset."""

from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from product_app.ingestion import run_csv_pilot
from product_app.ingestion import engine_bridge
from product_app.ingestion.csv_reader import SYNTHETIC_NOTICE
from product_app.ingestion.research import (
    EvidencePoint, Footprint, aggregate_baseline, assign_building, building_result,
    estimate_building, point_owners, simulate,
)

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures/user_data_csv_synthetic"
ROOT = HERE.parents[1]


class CsvPilotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name) / "dataset"
        shutil.copytree(FIXTURE, self.directory)

    def revise_csv(self, role, before, after):
        path = self.directory / f"{role}.csv"
        text = path.read_text(encoding="utf-8")
        self.assertIn(before, text)
        path.write_text(text.replace(before, after, 1), encoding="utf-8")

    def revise_manifest(self, change):
        path = self.directory / "dataset_manifest.json"
        value = json.loads(path.read_text(encoding="utf-8"))
        change(value)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def codes(self, outcome):
        return {issue.code for issue in outcome.validation.issues}

    def run_accepted(self, directory=None):
        directory = directory or self.directory
        validation = run_csv_pilot(directory)
        self.assertFalse(validation.validation.blocking_errors, validation.validation.issues)
        result = run_csv_pilot(directory, acknowledged_revision=validation.validation.revision)
        self.assertIsNotNone(result.run, result.validation.issues)
        return result.run

    def assert_blocked(self, code):
        outcome = run_csv_pilot(self.directory)
        self.assertIsNone(outcome.run)
        self.assertFalse(outcome.acknowledgement_required)
        matching = [issue for issue in outcome.validation.issues if issue.code == code]
        self.assertTrue(matching, outcome.validation.issues)
        self.assertTrue(all(not issue.calculation_allowed and issue.field and issue.correction for issue in matching))
        return matching

    def test_synthetic_dataset_warns_before_b2_and_preserves_partial_statuses(self):
        with patch.object(engine_bridge, "simulate", wraps=engine_bridge.simulate) as simulator:
            outcome = run_csv_pilot(self.directory)
            self.assertTrue(outcome.acknowledgement_required)
            self.assertIsNone(outcome.run)
            self.assertEqual(self.codes(outcome), {"STOREYS_MISSING", "EVIDENCE_UNRESOLVED"})
            self.assertEqual(outcome.validation.accepted_buildings, 7)
            simulator.assert_not_called()
            result = run_csv_pilot(self.directory, acknowledged_revision=outcome.validation.revision)
            args = simulator.call_args.args
            simulator.assert_called_once()
            self.assertEqual([entry.building.building_id for entry in args[0]], [f"{i:03d}" for i in range(1, 8)])
            self.assertEqual(args[2:], (19, 16))
        run = result.run
        self.assertTrue(run.dataset.is_synthetic)
        self.assertEqual(run.dataset.analysis_crs, "EPSG:25832")
        self.assertEqual(run.status_counts, {"calculated": 5, "missing_floor": 1, "unresolved": 1})
        self.assertEqual((run.eligible_buildings, run.excluded_buildings), (5, 2))
        self.assertEqual(run.b2_scope, "dataset_aggregate")
        self.assertEqual({row["building_id"] for row in run.buildings}, {f"{i:03d}" for i in range(1, 8)})

    def test_strict_proximity_conflict_and_statistical_fallback_routes(self):
        rows = {row["building_id"]: row for row in self.run_accepted().buildings}
        self.assertEqual(rows["001"]["assignment_route"], "strict")
        self.assertEqual(rows["002"]["assignment_route"], "nearest_10m")
        self.assertEqual(rows["002"]["point_ids"], ("T01",))
        self.assertTrue(rows["002"]["nearest_cross_owner_flag"])
        self.assertEqual(rows["003"]["assignment_route"], "statistical_fallback")
        self.assertEqual(rows["003"]["point_ids"], ())
        self.assertEqual(rows["007"]["assignment_route"], "nearest_20m")
        self.assertFalse(rows["007"]["nearest_cross_owner_flag"])

    def test_zero_and_null_remain_distinct(self):
        rows = {row["building_id"]: row for row in self.run_accepted().buildings}
        self.assertIsNone(rows["004"]["floor_area_m2"])
        self.assertIsNone(rows["004"]["b0_mwh_a"])
        self.assertIsNone(rows["004"]["b1_mwh_a"])
        self.assertEqual(rows["005"]["floor_area_m2"], 800)
        self.assertIsNone(rows["005"]["b0_mwh_a"])
        self.assertIsNone(rows["005"]["b1_mwh_a"])
        self.assertEqual(rows["006"]["b0_mwh_a"], dict.fromkeys(("existing", "usual", "advanced"), 0.0))

    def test_missing_size_blocks_only_when_fallback_can_win(self):
        run = self.run_accepted()
        self.assertEqual(run.buildings[0]["status"], "calculated")  # Blank size on a strict match.
        self.assertEqual(run.buildings[4]["status"], "unresolved")  # Blank size in an absent cell.
        self.revise_csv("buildings", "6000120,1,compact_test,", "6000120,1,,")
        issue, = self.assert_blocked("FALLBACK_SIZE_REQUIRED")
        self.assertEqual((issue.record_id, issue.row, issue.field), ("003", 5, "fallback_size"))
        self.revise_csv("grid_counts", "older_test,7", "older_test,3")
        empty_run = self.run_accepted()
        self.assertEqual(empty_run.buildings[2]["status"], "unresolved")

    def test_missing_baseline_blocks_eligible_building_only(self):
        self.revise_csv("reference_intensities", "rare_test,broad_test,145,91,36\n", "")
        self.assertEqual(self.run_accepted().buildings[3]["status"], "missing_floor")
        self.revise_csv("reference_intensities", "older_test,compact_test,101,54,22\n", "")
        self.assertTrue(self.assert_blocked("BASELINE_INTENSITY_MISSING"))

    def test_sampled_only_missing_pair_keeps_engine_b0_substitution_and_counters(self):
        self.revise_csv("year_weights", "002,newer_test,0.75", "002,rare_test,0.75")
        run = self.run_accepted()
        self.assertEqual(run.buildings[1]["b0_mwh_a"]["existing"], 80.8)
        for setting in run.b2.values():
            self.assertGreater(setting["unsupported_lookup_building_draws"], 0)

    def test_malformed_b2_weights_on_excluded_building_still_block(self):
        file = self.directory / "year_weights.csv"
        with file.open("a", encoding="utf-8") as stream:
            stream.write("005,older_test,0.1\n")
        self.assert_blocked("B2_YEAR_WEIGHTS_INVALID")

    def test_zero_valid_b0_blocks_the_run_but_numeric_zero_is_eligible(self):
        path = self.directory / "buildings.csv"
        rows = path.read_text(encoding="utf-8").splitlines()
        selected = next(row for row in rows if row.startswith("005,"))
        path.write_text("\n".join([*rows[:2], selected]) + "\n", encoding="utf-8")
        (self.directory / "year_weights.csv").unlink()
        self.assert_blocked("NO_VALID_B0_CONTRIBUTORS")
        zero = next(row for row in rows if row.startswith("006,"))
        path.write_text("\n".join([*rows[:2], zero]) + "\n", encoding="utf-8")
        run = self.run_accepted()
        self.assertEqual(run.eligible_buildings, 1)
        self.assertEqual(run.b2["independent"]["scenarios"]["existing"]["mean_gwh_a"], 0.0)

    def test_duplicate_keys_and_missing_building_id_have_stable_codes(self):
        cases = (
            ("buildings", "002,500122", "001,500122", "BUILDING_ID_DUPLICATE"),
            ("buildings", "002,500122", ",500122", "BUILDING_ID_MISSING"),
            ("evidence_points", "T02,500335", "T01,500335", "POINT_ID_DUPLICATE"),
            ("grid_counts", "6000,newer_test,3", "6000,older_test,3", "GRID_KEY_DUPLICATE"),
        )
        for role, before, after, code in cases:
            with self.subTest(code=code):
                self.revise_csv(role, before, after)
                self.assert_blocked(code)
                shutil.copyfile(FIXTURE / f"{role}.csv", self.directory / f"{role}.csv")

    def test_crs_definitions_must_be_recognized_projected_and_metre(self):
        tests = (
            ("bad-crs", "CRS_MISSING_OR_INVALID"), ("EPSG:4326", "CRS_GEOGRAPHIC"),
            ("EPSG:2263", "CRS_LINEAR_UNIT_NOT_METRE"),
        )
        for crs, code in tests:
            with self.subTest(crs=crs):
                self.revise_manifest(lambda value: value.update(analysis_crs=crs))
                self.assert_blocked(code)
        shutil.copyfile(FIXTURE / "dataset_manifest.json", self.directory / "dataset_manifest.json")
        self.revise_manifest(lambda value: value["sources"]["evidence_points"].update(crs="EPSG:25833"))
        self.assert_blocked("CRS_MISMATCH")

    def test_area_of_use_checks_coordinates_without_reprojection(self):
        self.revise_csv("buildings", "001,500100,6000100,500120,6000120", "001,100,100,120,120")
        self.assert_blocked("CRS_COORDINATE_OUTSIDE_AREA")

    def test_bad_geometry_grid_and_metadata_are_rejected(self):
        csv_cases = (
            ("buildings", "001,500100,6000100,500120", "001,500120,6000100,500120", "FOOTPRINT_INVALID_GEOMETRY"),
            ("grid_counts", "older_test,7", "older_test,-7", "GRID_COUNT_INVALID"),
            ("evidence_points", "older_test,compact_test", "older_test,bogus", "SIZE_CLASS_INVALID"),
        )
        for role, before, after, code in csv_cases:
            with self.subTest(code=code):
                self.revise_csv(role, before, after)
                self.assert_blocked(code)
                shutil.copyfile(FIXTURE / f"{role}.csv", self.directory / f"{role}.csv")
        manifest_cases = (
            (lambda value: value["grid_support"].update(origin_m=[1000, 0]), "GRID_ALIGNMENT_UNSUPPORTED"),
            (lambda value: value["reference_intensity"].pop("permission"), "SOURCE_METADATA_INVALID"),
            (lambda value: value["geometry_attestation"].update(uses_polygon_envelopes=True), "FOOTPRINT_RECTANGLE_UNVERIFIED"),
        )
        for change, code in manifest_cases:
            with self.subTest(code=code):
                self.revise_manifest(change)
                self.assert_blocked(code)
                shutil.copyfile(FIXTURE / "dataset_manifest.json", self.directory / "dataset_manifest.json")

    def test_invalid_numeric_and_formula_text_in_numeric_field(self):
        for value, code in (
            ("-2.5", "STOREYS_INVALID"), ("0", "STOREYS_INVALID"), ("=2+2", "CSV_FORMULA_NUMERIC_INVALID"),
        ):
            with self.subTest(value=value):
                self.revise_csv("buildings", "500120,6000120,2,,", f"500120,6000120,{value},,")
                self.assert_blocked(code)
                shutil.copyfile(FIXTURE / "buildings.csv", self.directory / "buildings.csv")
        self.revise_csv("reference_intensities", "101,54,22", "1e999,54,22")
        self.assert_blocked("REFERENCE_INTENSITY_INVALID")

    def test_underflow_is_reported_instead_of_becoming_zero(self):
        self.revise_csv("reference_intensities", "101,54,22", "1e-999,54,22")
        self.assert_blocked("REFERENCE_INTENSITY_INVALID")

    def test_crs_runtime_refuses_enabled_proj_network(self):
        with patch("product_app.ingestion.manifest.network.is_network_enabled", return_value=True):
            self.assert_blocked("CRS_NETWORK_ENABLED")

    def test_formula_like_text_remains_literal_and_utf8_bom_is_supported(self):
        self.revise_csv("buildings", "001,500100", "=1+2,500100")
        path = self.directory / "buildings.csv"
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
        outcome = run_csv_pilot(self.directory)
        self.assertIn("CSV_FORMULA_TEXT_LITERAL", self.codes(outcome))
        self.assertEqual(self.run_accepted().buildings[0]["building_id"], "=1+2")

    def test_encoding_noncanonical_header_and_malformed_records(self):
        path = self.directory / "buildings.csv"
        data = path.read_bytes()
        path.write_bytes(data + b"\xff")
        self.assert_blocked("CSV_ENCODING_INVALID")
        path.write_bytes(data)
        self.revise_csv("buildings", "xmin_m,ymin_m", "xmin_m,xmin_m")
        self.assert_blocked("CSV_HEADER_DUPLICATE")
        path.write_bytes(data)
        self.revise_csv("buildings", "001,500100", '001,"500100')
        self.assert_blocked("CSV_RECORD_MALFORMED")
        path.write_bytes(data)
        self.revise_csv("buildings", "xmin_m,ymin_m", "left,ymin_m")
        self.assert_blocked("CSV_HEADER_INVALID")

    def test_acknowledgement_is_invalidated_by_changed_inputs(self):
        validation = run_csv_pilot(self.directory).validation
        self.revise_csv("buildings", "001,500100", "001,500099")
        rerun = run_csv_pilot(self.directory, acknowledged_revision=validation.revision)
        self.assertIsNone(rerun.run)
        self.assertTrue(rerun.acknowledgement_required)
        self.assertNotEqual(rerun.validation.revision, validation.revision)
        self.assertIn("VALIDATION_REVISION_CHANGED", self.codes(rerun))
        self.assertIsNotNone(run_csv_pilot(self.directory, acknowledged_revision=rerun.validation.revision).run)

    def test_changed_grid_cannot_reuse_previous_fallback_preflight(self):
        original = run_csv_pilot(self.directory).validation
        path = self.directory / "grid_counts.csv"
        with path.open("a", encoding="utf-8") as stream:
            stream.write("501,6000,older_test,2\n")
        outcome = run_csv_pilot(self.directory, acknowledged_revision=original.revision)
        self.assertNotEqual(outcome.validation.revision, original.revision)
        self.assertIsNone(outcome.run)
        self.assertIn("FALLBACK_SIZE_REQUIRED", self.codes(outcome))

    def test_separate_attributes_are_joined_without_manufacturing_points(self):
        buildings = self.directory / "buildings.csv"
        rows = buildings.read_text(encoding="utf-8").splitlines()
        metadata = lambda value: value["sources"].update(building_attributes={
            "source": "synthetic test split", "version": "1", "permission": "local test",
        })
        self.revise_manifest(metadata)
        buildings.write_text(rows[0] + "\n" + "\n".join(",".join(row.split(",")[:5]) for row in rows[1:]) + "\n",
                             encoding="utf-8")
        attrs = self.directory / "building_attributes.csv"
        attrs.write_text(f"# {SYNTHETIC_NOTICE}\nbuilding_id,storeys,fallback_size,accepted_size\n" + "\n".join(
            ",".join([row.split(",")[0], *row.split(",")[5:]]) for row in rows[2:]
        ) + "\n", encoding="utf-8")
        run = self.run_accepted()
        self.assertEqual(run.buildings[2]["assignment_route"], "statistical_fallback")
        self.assertEqual(run.buildings[2]["point_ids"], ())
        self.assertEqual(run.provenance["/buildings/2/floor_area_m2"].sources[-1].role, "building_attributes")

    def test_provenance_row_checksum_and_every_result_value(self):
        run = self.run_accepted()
        row = run.provenance["/buildings/0/b0_mwh_a/existing"]
        self.assertEqual((row.unit, row.scenario, row.candidates), ("MWh/a", "existing", (("older_test", "compact_test"),)))
        reference = next(item for item in row.sources if item.original_field == "existing_kwh_m2a")
        checksum = sha256((self.directory / "reference_intensities.csv").read_bytes()).hexdigest()
        self.assertEqual((reference.role, reference.row, reference.sha256, reference.normalized_field),
                         ("reference_intensities", 3, checksum, "existing"))
        paths = run.provenance
        self.assertEqual(paths["/buildings/3/floor_area_m2"].sources[-1].row, 6)
        for i, building in enumerate(run.buildings):
            self.assertIn(f"/buildings/{i}/floor_area_m2", paths)
            for model in ("b0_mwh_a", "b1_mwh_a"):
                prefix = f"/buildings/{i}/{model}"
                if building[model] is None:
                    self.assertIn(prefix, paths)
                else:
                    for scenario in building[model]:
                        self.assertIn(f"{prefix}/{scenario}", paths)
        for setting, summary in run.b2.items():
            self.assertIn(f"/b2/{setting}/unsupported_lookup_building_draws", paths)
            for scenario, stats in summary["scenarios"].items():
                for statistic in stats:
                    self.assertEqual(paths[f"/b2/{setting}/scenarios/{scenario}/{statistic}"].unit, "GWh/a")
        self.assertTrue(all(key in paths for entry in paths.values() for key in entry.depends_on))
        self.assertNotIn(str(self.directory), json.dumps(asdict(run)))

    def test_exact_engine_parity_and_repeatability_without_source_changes(self):
        old = {file.name: file.read_bytes() for file in self.directory.iterdir() if file.is_file()}
        run = self.run_accepted()
        self.assertEqual(run, self.run_accepted())
        self.assertEqual(old, {file.name: file.read_bytes() for file in self.directory.iterdir() if file.is_file()})
        older, newer, rare, zero = "older_test", "newer_test", "rare_test", "zero_test"
        compact, broad = "compact_test", "broad_test"
        buildings = [
            Footprint("001", (500100, 6000100, 500120, 6000120), 2, None),
            Footprint("002", (500122, 6000100, 500142, 6000120), 2, None, ((older, .25), (newer, .75))),
            Footprint("003", (500250, 6000100, 500270, 6000120), 1, compact, ((older, .5), (newer, .5))),
            Footprint("004", (500330, 6000100, 500350, 6000120), None, None),
            Footprint("005", (501100, 6000100, 501120, 6000120), 2, None),
            Footprint("006", (500700, 6000100, 500720, 6000120), 1, None),
            Footprint("007", (500810, 6000100, 500830, 6000120), 1, None),
        ]
        points = [
            EvidencePoint("T01", (500118, 6000110), (older, compact)),
            EvidencePoint("T02", (500335, 6000110), (rare, broad)),
            EvidencePoint("T03", (500705, 6000110), (zero, compact)),
            EvidencePoint("T04", (500844, 6000110), (newer, compact)),
        ]
        grid = {(500, 6000): {older: 7, newer: 3}}
        lookup = {(older, compact): (101, 54, 22), (newer, compact): (71, 39, 13),
                  (rare, broad): (145, 91, 36), (zero, compact): (0, 0, 0)}
        owners = point_owners(buildings, points)
        estimates = [estimate_building(building, assign_building(building, points, owners), grid, lookup)
                     for building in buildings]
        self.assertEqual(run.buildings, [building_result(estimate) for estimate in estimates])
        self.assertEqual(run.baseline, aggregate_baseline(estimates))
        self.assertEqual(run.b2, simulate(estimates, lookup, 19, 16))

    def test_cli_prints_notice_and_explicit_confirmation(self):
        base = [sys.executable, "-B", "-X", "utf8", "-m", "product_app.ingestion", str(self.directory)]
        preflight = subprocess.run(base, cwd=ROOT, capture_output=True, encoding="utf-8", check=False)
        self.assertEqual(preflight.returncode, 3, preflight.stderr)
        self.assertIn("SYNTHETIC CSV INGESTION TEST — NOT REAL BUILDING DATA.", preflight.stdout)
        validation = json.loads(preflight.stdout[preflight.stdout.index("{"):])
        result = subprocess.run([*base, "--acknowledge-revision", validation["revision"]], cwd=ROOT,
                                capture_output=True, encoding="utf-8", check=True)
        run = json.loads(result.stdout[result.stdout.index("{"):])
        self.assertEqual(run["eligible_buildings"], 5)
        self.assertEqual(run["b2_scope"], "dataset_aggregate")
        self.assertTrue(run["provenance_available"])
