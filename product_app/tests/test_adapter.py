"""Engine reuse, fallback provenance and deterministic queue checks."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from product_app import adapter

CONFIG = adapter.REPO_ROOT / "configs/demo.json"
FIXTURE = adapter.REPO_ROOT / adapter.FIXTURE_PATH


class AdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = adapter.load_product_context(CONFIG)
        cls.objects = {
            snapshot["object"]["building_id"]: snapshot["object"]
            for snapshot in adapter.build_all_snapshots(cls.context)
        }

    def test_all_buildings_appear_once_in_fixture_order_and_queue(self):
        expected = [f"S{index:02}" for index in range(1, 11)]
        fixture_order = [item["object"]["building_id"] for item in adapter.build_all_snapshots(self.context)]
        queue_ids = [row["building_id"] for row in adapter.build_evidence_queue(self.context)]
        self.assertEqual(fixture_order, expected)
        self.assertCountEqual(queue_ids, expected)
        with self.assertRaises(KeyError):
            adapter.build_snapshot(self.context, "unknown")

    def test_rank_and_display_sort_match_frozen_rules(self):
        queue = adapter.build_evidence_queue(self.context)
        bands = {p: [row["building_id"] for row in queue if row["review_priority"] == p]
                 for p in ("P1", "P2", "P3")}
        self.assertEqual(bands, {
            "P1": ["S09", "S06", "S07"],
            "P2": ["S03", "S04", "S05", "S02", "S10"],
            "P3": ["S08", "S01"],
        })
        self.assertEqual(queue, adapter.build_evidence_queue(self.context))
        by_id = {row["building_id"]: row for row in queue}
        self.assertIsNone(by_id["S07"]["existing_b0_mwh_a"])
        self.assertEqual(by_id["S07"]["floor_area_m2"], 400)
        self.assertEqual(by_id["S02"]["candidate_count"], 2)

    def test_sort_preserves_numeric_zero_and_uses_id_for_tied_demand(self):
        records = dict(self.context.records)
        settings = (("S03", 0, 10), ("S04", 0, 9999), ("S05", None, 10000))
        for building_id, b0, floor in settings:
            old = records[building_id]
            row = old.result | {
                "b0_mwh_a": None if b0 is None else old.result["b0_mwh_a"] | {"existing": b0},
                "floor_area_m2": floor,
            }
            records[building_id] = replace(old, result=row)
        context = replace(self.context, records=records)
        band = [row for row in adapter.build_evidence_queue(context) if row["review_priority"] == "P2"]
        self.assertEqual([row["building_id"] for row in band], ["S02", "S10", "S03", "S04", "S05"])
        self.assertEqual([row["existing_b0_mwh_a"] for row in band], [34.0, 24.0, 0, 0, None])

    def test_s02_keeps_joint_candidates_and_original_point_owners(self):
        obj = self.objects["S02"]
        self.assertEqual(obj["assignment"]["route"], "multi_candidate")
        self.assertEqual(obj["assignment"]["point_ids"], ["P02", "P03"])
        self.assertEqual([(point["point_id"], point["owner_building_ids"]) for point in obj["evidence_points"]],
                         [("P02", ["S02"]), ("P03", ["S02"])])
        self.assertEqual(obj["archetypes"], [{"period": "early", "size": "compact"},
                                             {"period": "late", "size": "spacious"}])
        self.assertIsNone(obj["fallback_attempt"])

    def test_s03_applied_fallback_has_exact_counts_and_size_assumption(self):
        obj = self.objects["S03"]
        attempt = obj["fallback_attempt"]
        self.assertTrue(attempt["attempted"])
        self.assertEqual(attempt["outcome"], "applied")
        self.assertEqual(attempt["reason"], self.context.records["S03"].estimate.reason)
        expected = {"cell_index": [0, 0], "period_counts": {"early": 55, "late": 45}, "selected_period": "early"}
        self.assertEqual({key: attempt[key] for key in expected}, expected)
        self.assertEqual({key: obj["statistical_fallback"][key] for key in expected}, expected)
        self.assertEqual(obj["statistical_fallback"]["fallback_size"], "compact")
        self.assertEqual(obj["assignment"]["route"], "statistical_fallback")
        self.assertEqual(obj["evidence_points"], [])
        self.assertIn("Supplied B2 size alternative: spacious.", obj["risk"]["uncertainty_drivers"])
        self.assertIn("Supplied construction-period probabilities.", obj["risk"]["uncertainty_drivers"])

    def test_s06_applied_fallback_with_missing_floor(self):
        obj = self.objects["S06"]
        self.assertEqual(obj["status"], "missing_floor")
        self.assertEqual(obj["fallback_attempt"]["outcome"], "applied")
        self.assertEqual(obj["statistical_fallback"]["cell_index"], [0, 0])
        self.assertIsNone(obj["floor_area_m2"])
        self.assertEqual(obj["results"], {"b0_mwh_a": None, "b1_mwh_a": None})
        self.assertEqual(set(obj["risk"]["evidence_flags"]), {"statistical_fallback", "missing_floor"})
        self.assertEqual(obj["risk"]["review_priority"], "P1")

    def test_s07_records_missing_cell_and_exact_engine_reason(self):
        obj = self.objects["S07"]
        self.assertEqual(obj["status"], "unresolved")
        self.assertEqual(obj["assignment"]["route"], "unmatched")
        self.assertIsNone(obj["statistical_fallback"])
        reason = "no_eligible_point_within_20m; missing_or_tied_grid_period"
        self.assertEqual(obj["fallback_attempt"], {
            "attempted": True,
            "cell_index": [1, 0],
            "outcome": "cell_not_found",
            "reason": reason,
            "period_counts": None,
            "selected_period": None,
        })
        self.assertEqual(obj["assignment"]["reason"], reason)
        self.assertEqual(obj["risk"]["decision_impact"]["floor_area_m2"], 400)
        self.assertIsNone(obj["risk"]["decision_impact"]["existing_b0_mwh_a"])

    def test_s09_flags_real_fixture_owner_and_s10_keeps_empty_owner_list(self):
        for building_id, route, point_id, owners, conflict in (
            ("S09", "nearest_10m", "P04", ["S08"], True),
            ("S10", "nearest_20m", "P05", [], False),
        ):
            with self.subTest(building_id=building_id):
                obj = self.objects[building_id]
                self.assertEqual(obj["assignment"]["route"], route)
                self.assertEqual(obj["assignment"]["point_ids"], [point_id])
                self.assertIs(obj["assignment"]["owner_conflict"], conflict)
                self.assertEqual(obj["evidence_points"][0]["point_id"], point_id)
                self.assertEqual(obj["evidence_points"][0]["owner_building_ids"], owners)
                self.assertIsNone(obj["fallback_attempt"])

    def test_empty_zero_and_tied_grid_failures_do_not_invent_engine_notes(self):
        buildings, points, grids, lookup = adapter.load_fixture(FIXTURE)
        for counts, outcome in (
            ({}, "empty_period_counts"),
            ({"early": 0, "late": 0}, "no_positive_period_counts"),
            ({"early": 33, "late": 33}, "tied_dominant_period"),
        ):
            with self.subTest(outcome=outcome):
                with patch.object(adapter, "load_fixture", return_value=(buildings, points, grids | {(1, 0): counts}, lookup)):
                    context = adapter.load_product_context(CONFIG)
                obj = adapter.build_snapshot(context, "S07")["object"]
                engine_reason = context.records["S07"].estimate.reason
                self.assertEqual(obj["fallback_attempt"]["reason"], engine_reason)
                self.assertEqual(obj["fallback_attempt"]["period_counts"], counts)
                self.assertEqual(obj["fallback_attempt"]["outcome"], outcome)
                self.assertIsNone(obj["fallback_attempt"]["selected_period"])
                self.assertIsNone(obj["statistical_fallback"])

    def test_applied_fallback_is_independent_of_missing_baseline_intensity(self):
        buildings, points, grids, lookup = adapter.load_fixture(FIXTURE)
        lookup.pop(("early", "compact"))
        with patch.object(adapter, "load_fixture", return_value=(buildings, points, grids, lookup)):
            context = adapter.load_product_context(CONFIG)
        obj = adapter.build_snapshot(context, "S03")["object"]
        self.assertEqual(obj["fallback_attempt"]["outcome"], "applied")
        self.assertEqual(obj["status"], "missing_baseline_intensity")
        self.assertEqual(set(obj["risk"]["evidence_flags"]), {"statistical_fallback", "missing_reference_intensity"})
        self.assertEqual(obj["risk"]["review_priority"], "P1")
        self.assertEqual(obj["results"], {"b0_mwh_a": None, "b1_mwh_a": None})

    def test_context_reads_config_and_simulates_once_in_fixture_order(self):
        with tempfile.TemporaryDirectory() as temp:
            config_path = Path(temp) / "config.json"
            # Paths with an absolute right-hand operand resolve as in the research CLI.
            config_path.write_text(json.dumps({"input_file": str(FIXTURE), "seed": 17, "draws": 12}), encoding="utf-8")
            with (
                patch.object(adapter, "load_fixture", wraps=adapter.load_fixture) as load,
                patch.object(adapter, "assign_building", wraps=adapter.assign_building) as assign,
                patch.object(adapter, "estimate_building", wraps=adapter.estimate_building) as estimate,
                patch.object(adapter, "simulate", wraps=adapter.simulate) as simulate,
            ):
                context = adapter.load_product_context(config_path)
                adapter.build_evidence_queue(context)
                adapter.build_all_snapshots(context)
                adapter.build_snapshot(context, "S09")
                selected = adapter.build_snapshot(context, "S07")
            load.assert_called_once_with(FIXTURE.resolve())
            self.assertEqual(assign.call_count, 10)
            self.assertEqual(estimate.call_count, 10)
            simulate.assert_called_once()
            estimates, _, seed, draws = simulate.call_args.args
            self.assertEqual([e.building.building_id for e in estimates], list(self.objects))
            self.assertEqual((seed, draws), (17, 12))
            metadata = selected["aggregate_uncertainty_context"]
            self.assertEqual((metadata["seed"], metadata["draws"]), (17, 12))

    def test_snapshot_mutation_cannot_change_another_selection_or_context(self):
        modified = adapter.build_snapshot(self.context, "S03")
        modified["object"]["results"]["b0_mwh_a"]["existing"] = 0
        modified["object"]["fallback_attempt"]["period_counts"]["early"] = 0
        modified["aggregate_uncertainty_context"]["b2"]["independent"]["scenarios"].clear()
        original = adapter.build_snapshot(self.context, "S03")
        self.assertEqual(original["object"], self.objects["S03"])
        self.assertEqual(original["aggregate_uncertainty_context"]["b2"], self.context.b2)
