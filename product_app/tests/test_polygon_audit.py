"""Regression checks for the independent, optional Polygon audit route."""
import importlib.util
import json
from copy import deepcopy
from hashlib import sha256
from math import nextafter
import unittest

from product_app.polygon_audit import (
    AUDIT_VERSION,
    FIXTURES,
    INPUT_VERSION,
    _audit_controlled,
    _controlled_fixture,
    _encoded,
    _rectangle,
    audit_fixture,
    main,
)

HAS_GEOMETRY = all(importlib.util.find_spec(name) for name in ("shapely", "pyproj"))
HAS_V2 = HAS_GEOMETRY and importlib.util.find_spec("jsonschema") is not None


class PolygonAuditBoundaryTests(unittest.TestCase):
    def test_catalogue_has_no_user_supplied_path(self):
        with self.assertRaisesRegex(ValueError, "bundled synthetic fixture"):
            audit_fixture("input.json")


@unittest.skipUnless(HAS_GEOMETRY, "Optional Polygon audit dependencies unavailable")
class PolygonAuditFixtureTests(unittest.TestCase):
    def test_catalogue_emits_exact_separate_versions_and_stable_identity(self):
        digests = set()
        for name in FIXTURES:
            result = audit_fixture(name)
            self.assertEqual(result, audit_fixture(name))
            self.assertEqual(result["schema_version"], AUDIT_VERSION)
            self.assertEqual(result["input"]["schema_version"], INPUT_VERSION)
            self.assertEqual(result["authorized_scope"], "BUNDLED_SYNTHETIC_SPATIAL_AUDIT")
            self.assertEqual(result["input"]["dataset_kind"], "synthetic")
            self.assertEqual(result["input"]["crs"], "EPSG:25832")
            for row in result["buildings"]:
                self.assertIsNone(row["thermal_area_m2"])
                self.assertEqual(row["matching"]["fallback_status"], "DISABLED_BY_SCOPE")
                self.assertEqual(len(row["geometry_fingerprint"]), 64)
                input_row = result["input"]["targets"][int(row["source_feature_ref"].split("/")[-1])]
                self.assertEqual(input_row["id"], row["source_feature_id"])
            digests.add(result["run_id"])
        self.assertEqual(len(digests), len(FIXTURES))

    def test_concave_area_centroid_and_distance_use_true_polygon(self):
        row = audit_fixture("concave")["buildings"][0]
        self.assertEqual(row["actual_footprint_area_m2"], 36)
        self.assertEqual(row["diagnostic_envelope_area_m2"], 100)
        self.assertEqual(row["centroid_relation"], "EXTERIOR")
        self.assertEqual(row["matching"]["candidates"][0]["target_relation"], "EXTERIOR")
        self.assertEqual(row["matching"]["candidates"][0]["distance_m"], 6)
        self.assertEqual(row["matching"]["raw_route"], "nearest_10m")

    def test_cross_owner_and_tie_preserve_raw_routes_and_hold(self):
        a, b = [row["matching"] for row in audit_fixture("cross_owner")["buildings"]]
        self.assertEqual(a["raw_route"], "strict")
        self.assertEqual(b["raw_route"], "nearest_10m")
        self.assertIs(b["owner_conflict"], True)
        self.assertEqual(b["decision"], "REVIEW_REQUIRED")
        tie = audit_fixture("tie")["buildings"][0]["matching"]
        self.assertEqual(tie["raw_reason"], "equal_nearest_distance")
        self.assertEqual(tie["decision"], "REVIEW_REQUIRED")
        self.assertEqual(tie["retained_point_ids"], [])
        self.assertEqual(tie["fallback_status"], "DISABLED_BY_SCOPE")

    def test_half_open_centroid_index_at_an_exact_grid_edge(self):
        record = audit_fixture("grid_edge")["buildings"][0]
        self.assertEqual(record["math_area_centroid_xy_m"], [527500,6072001])
        self.assertEqual(record["grid"]["500"], {"cell":[1055,12144],"crosses_grid_line":True})
        self.assertEqual(record["grid"]["1000"], {"cell":[527,6072],"crosses_grid_line":False})

    def test_cli_stdout_is_a_versioned_audit(self):
        from contextlib import redirect_stdout
        from io import StringIO
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["tie"]), 0)
        self.assertEqual(json.loads(output.getvalue()), audit_fixture("tie"))

@unittest.skipUnless(HAS_V2, "Optional Polygon v2 dependencies unavailable")
class PolygonAuditContractTests(unittest.TestCase):
    def _capture(self, targets, points):
        from product_app.polygon_validation import controlled_artifact

        source, _ = _controlled_fixture("cross_owner")
        source["targets"] = [
            {"id": key, "geometry_type": "Polygon", "reference": "synthetic_footprint",
             "ring": [list(xy) for xy in ring]}
            for key, ring in targets
        ]
        source["points"] = [
            {"id": key, "observation_meaning": "controlled_fixture_point", "xy": list(xy)}
            for key, xy in points
        ]
        source["spatial_coverage"]["extent_xy_m"] = [-100, -100, 100, 100]
        artifact = controlled_artifact(source)
        source["source"]["original_source_file_sha256"] = sha256(artifact).hexdigest()
        return source, artifact

    def _single(self, *points):
        return self._capture([("A", _rectangle(0, 0, 2, 1))], points)

    def _checked(self, source, artifact):
        from product_app.polygon_validation import validate_output

        result = _audit_controlled(source, artifact)
        validate_output(json.loads(_encoded(result)), artifact)
        self.assertEqual(_encoded(result), _encoded(_audit_controlled(deepcopy(source), artifact)))
        self.assertEqual(result["input"], source)
        self.assertEqual(result["authorized_scope"], "BUNDLED_SYNTHETIC_SPATIAL_AUDIT")
        self.assertEqual(result["grid"]["use"], "DIAGNOSTIC_ONLY")
        self.assertEqual(result["units"], {"area": "m²", "coordinate": "m", "distance": "m"})
        expected_checksum = sha256(artifact).hexdigest()
        self.assertEqual(source["source"]["original_source_file_sha256"], expected_checksum)
        for index, row in enumerate(result["buildings"]):
            original = source["targets"][index]
            lineage = row["feature_provenance"]
            self.assertEqual(
                lineage["original_geometry_fingerprint"],
                sha256(_encoded(["polygon-audit-geos/v1", "Polygon", "EPSG:25832", original["ring"]])).hexdigest(),
            )
            self.assertEqual(lineage["original_feature_id"], original["id"])
            self.assertEqual(lineage["original_geometry_ref"], f"/input/targets/{index}/ring")
            self.assertEqual(lineage["source_manifest_ref"], "/input/source")
            self.assertEqual(lineage["source_artifact_sha256"], expected_checksum)
            self.assertIsNone(lineage["normalized_geometry_fingerprint"])
            self.assertEqual(lineage["validation_disposition"], "ACCEPTED")
            self.assertEqual(lineage["exclusion_reasons"], [])
            self.assertEqual(row["qualification"]["real_world_ownership"], "NOT_ASSESSED")
            self.assertEqual(row["qualification"]["real_spatial_assignment"], "UNQUALIFIED")
            self.assertIsNone(row["thermal_area_m2"])
            self.assertEqual(row["matching"]["fallback_status"], "DISABLED_BY_SCOPE")
        for index, point in enumerate(result["evidence_provenance"]):
            self.assertEqual(point["source_point_id"], source["points"][index]["id"])
            self.assertEqual(point["source_point_ref"], f"/input/points/{index}")
            self.assertEqual(point["source_artifact_sha256"], expected_checksum)
        return result

    def _expect(self, row, candidates, route, decision, reasons, *, retained=(), raw_reason=None,
                context_reasons=(), conflict=False):
        matching = row["matching"]
        self.assertEqual(
            [(p["point_id"], p["target_relation"], p["distance_m"], p["interior_owners"],
              p["boundary_contacts"], p["eligible_for_nearest"], p["retained_by_raw_route"])
             for p in matching["candidates"]],
            candidates,
        )
        self.assertEqual(matching["raw_route"], route)
        self.assertEqual(matching["raw_reason"], raw_reason)
        self.assertEqual(matching["retained_point_ids"], list(retained))
        self.assertEqual(matching["owner_conflict"], conflict)
        self.assertEqual(matching["decision"], decision)
        self.assertEqual(matching["review_reasons"], reasons)
        combined_reasons = reasons + list(context_reasons)
        qualification = row["qualification"]
        self.assertEqual(qualification["review_reasons"], combined_reasons)
        self.assertEqual(qualification["review_decision"], "REVIEW_REQUIRED" if combined_reasons else decision)
        self.assertEqual(qualification["evidence_validity"],
                         "SYNTHETIC_ONLY" if retained else "NO_RETAINED_EVIDENCE")

    def test_strict_interior_and_multiple_candidate_priority(self):
        for points, route, retained in (
            ([("P", (1, .5))], "strict", ("P",)),
            ([("Q", (1.5, .5)), ("P", (1, .5))], "multi_candidate", ("Q", "P")),
        ):
            with self.subTest(route=route):
                result = self._checked(*self._single(*points, ("R", (3, .5))))
                self._expect(result["buildings"][0], [
                    *((key, "INTERIOR", 0, ["A"], [], False, True) for key in retained),
                    ("R", "EXTERIOR", 1, [], [], True, False),
                ], route, "BASELINE", [], retained=retained)
                self.assertEqual(result["evidence_provenance"][0]["geometric_ownership"],
                                 "UNIQUE_IN_SUPPLIED_FEATURES")
                self.assertEqual(result["evidence_provenance"][0]["unique_geometric_owner_id"], "A")

    def test_exterior_boundary_point(self):
        result = self._checked(*self._single(("P", (2, .5))))
        self._expect(result["buildings"][0], [("P", "BOUNDARY", 0, [], ["A"], False, False)],
                     "unmatched", "REVIEW_REQUIRED", ["MATERIAL_BOUNDARY_CONTACT"],
                     raw_reason="boundary_contact_excluded")
        self.assertEqual(result["evidence_provenance"][0]["geometric_ownership"], "NO_INTERIOR_OWNER")
        self.assertIsNone(result["evidence_provenance"][0]["unique_geometric_owner_id"])

    def test_concave_envelope_exclusion(self):
        row = self._checked(*_controlled_fixture("concave"))["buildings"][0]
        self.assertEqual((row["actual_footprint_area_m2"], row["diagnostic_envelope_area_m2"]), (36, 100))
        self.assertEqual(row["centroid_relation"], "EXTERIOR")
        self._expect(row, [("P", "EXTERIOR", 6, [], [], True, True)],
                     "nearest_10m", "BASELINE", [], retained=("P",))

    def test_multiple_strict_interior_owners(self):
        result = self._checked(*self._capture(
            [("A", _rectangle(0, 0, 2, 1)), ("B", _rectangle(1, 0, 3, 1))],
            [("P", (1.5, .5))],
        ))
        for row in result["buildings"]:
            self._expect(row, [("P", "INTERIOR", 0, ["A", "B"], [], False, False)],
                         "unmatched", "REVIEW_REQUIRED", ["MULTIPLE_INTERIOR_OWNERS"],
                         raw_reason="no_eligible_point_within_20m")
        point = result["evidence_provenance"][0]
        self.assertEqual(point["geometric_ownership"], "MULTIPLE_INTERIOR_OWNERS")
        self.assertIsNone(point["unique_geometric_owner_id"])

    def test_positive_area_overlap_is_diagnostic_and_pairs_are_sorted(self):
        targets = [("D", _rectangle(10, 0, 11, 1)),
                   ("C", _rectangle(3, 0, 4, 1)),
                   ("B", _rectangle(1, 0, 3, 1)),
                   ("A", _rectangle(0, 0, 2, 1))]
        result = self._checked(*self._capture(targets, [("P", (.5, .5))]))
        expected = [
            (["A", "B"], "POSITIVE_AREA_OVERLAP", 1),
            (["A", "C"], "DISJOINT", 0), (["A", "D"], "DISJOINT", 0),
            (["B", "C"], "BOUNDARY_TOUCHING", 0), (["B", "D"], "DISJOINT", 0),
            (["C", "D"], "DISJOINT", 0),
        ]
        self.assertEqual([(p["feature_ids"], p["relation"], p["intersection_area_m2"])
                          for p in result["overlap_inventory"]], expected)
        reordered = self._checked(*self._capture(list(reversed(targets)), [("P", (.5, .5))]))
        self.assertEqual(result["overlap_inventory"], reordered["overlap_inventory"])
        self.assertEqual(result["buildings"][-1]["matching"], reordered["buildings"][0]["matching"])
        self._expect(result["buildings"][-1], [("P", "INTERIOR", 0, ["A"], [], False, True)],
                     "strict", "BASELINE", [], retained=("P",))

    def test_coincident_polygons_preserve_distinct_ordered_geometry_fingerprints(self):
        ring = _rectangle(0, 0, 2, 1)
        result = self._checked(*self._capture([("B", ring[::-1]), ("A", ring)], [("P", (1, .5))]))
        self.assertEqual(result["overlap_inventory"], [
            {"feature_ids": ["A", "B"], "relation": "COINCIDENT", "intersection_area_m2": 2},
        ])
        self.assertNotEqual(*(row["geometry_fingerprint"] for row in result["buildings"]))
        for row in result["buildings"]:
            self._expect(row, [("P", "INTERIOR", 0, ["B", "A"], [], False, False)],
                         "unmatched", "REVIEW_REQUIRED", ["MULTIPLE_INTERIOR_OWNERS"],
                         raw_reason="no_eligible_point_within_20m")

    def test_interior_and_another_building_boundary(self):
        result = self._checked(*self._capture(
            [("A", _rectangle(0, 0, 2, 1)), ("B", _rectangle(1, 0, 3, 1))],
            [("P", (1, .5))],
        ))
        self._expect(result["buildings"][0], [("P", "INTERIOR", 0, ["A"], ["B"], False, True)],
                     "strict", "REVIEW_REQUIRED", ["RETAINED_POINT_BOUNDARY_CONTACT"], retained=("P",))
        self._expect(result["buildings"][1], [("P", "BOUNDARY", 0, ["A"], ["B"], False, False)],
                     "unmatched", "REVIEW_REQUIRED", ["MATERIAL_BOUNDARY_CONTACT"],
                     raw_reason="boundary_contact_excluded")

    def test_eligible_near_point_with_unrelated_boundary_contact(self):
        result = self._checked(*self._single(("P", (0, .5)), ("Q", (-3, .5))))
        self._expect(result["buildings"][0], [
            ("P", "BOUNDARY", 0, [], ["A"], False, False),
            ("Q", "EXTERIOR", 3, [], [], True, True),
        ], "nearest_10m", "BASELINE", [], retained=("Q",))

    def test_equal_nearest(self):
        row = self._checked(*_controlled_fixture("tie"))["buildings"][0]
        self._expect(row, [
            ("P", "EXTERIOR", 1, [], [], True, False),
            ("Q", "EXTERIOR", 1, [], [], True, False),
        ], "unmatched", "REVIEW_REQUIRED", ["EQUAL_NEAREST_DISTANCE"], raw_reason="equal_nearest_distance")

    def test_tie_tolerance_adjacent_binary64_values_on_true_geometry(self):
        first = 2 ** -31
        limit = first + 1e-9
        for distance, tied in ((nextafter(limit, 0), True), (limit, True), (nextafter(limit, 2), False)):
            with self.subTest(delta=distance - first):
                row = self._checked(*self._single(("P", (-first, .5)), ("Q", (-distance, .5))))["buildings"][0]
                self._expect(row, [
                    ("P", "EXTERIOR", first, [], [], True, not tied),
                    ("Q", "EXTERIOR", distance, [], [], True, False),
                ], "unmatched" if tied else "nearest_10m", "REVIEW_REQUIRED" if tied else "BASELINE",
                    ["EQUAL_NEAREST_DISTANCE"] if tied else [], retained=() if tied else ("P",),
                    raw_reason="equal_nearest_distance" if tied else None)
                self.assertEqual(row["matching"]["candidates"][1]["distance_m"] -
                                 row["matching"]["candidates"][0]["distance_m"], distance - first)
        self.assertLess(nextafter(limit, 0) - first, 1e-9)
        self.assertEqual(limit - first, 1e-9)
        self.assertGreater(nextafter(limit, 2) - first, 1e-9)

    def _check_distance_band(self, threshold, routes):
        for distance, route in zip((nextafter(threshold, 0), threshold, nextafter(threshold, 30)), routes):
            with self.subTest(distance=distance):
                row = self._checked(*self._single(("P", (-distance, .5))))["buildings"][0]
                retained = route != "unmatched"
                self._expect(row, [("P", "EXTERIOR", distance, [], [], retained, retained)], route,
                             "BASELINE" if retained else "UNMATCHED", [],
                             retained=("P",) if retained else (),
                             raw_reason=None if retained else "no_eligible_point_within_20m")

    def test_10m_boundary_adjacent_binary64_values(self):
        self._check_distance_band(10, ("nearest_10m", "nearest_10m", "nearest_20m"))

    def test_20m_boundary_adjacent_binary64_values(self):
        self._check_distance_band(20, ("nearest_20m", "nearest_20m", "unmatched"))

    def _check_qualification(self, *, coverage=None, unknown_accuracy=False, reasons):
        source, artifact = self._single(("P", (1, .5)))
        if coverage is not None:
            source["spatial_coverage"] = coverage
        if unknown_accuracy:
            source["positional_accuracy"] = dict.fromkeys(source["positional_accuracy"]) | {"status": "UNKNOWN"}
        result = self._checked(source, artifact)
        self._expect(result["buildings"][0], [("P", "INTERIOR", 0, ["A"], [], False, True)],
                     "strict", "BASELINE", [], retained=("P",), context_reasons=reasons)
        self.assertEqual(result["evidence_provenance"][0]["unique_geometric_owner_id"], "A")

    def test_partial_coverage_holds_scientific_use_even_with_unique_geometric_owner(self):
        self._check_qualification(coverage={
            "status": "PARTIAL", "extent_xy_m": [-1, -1, 3, 2],
            "basis": "Only supplied test features were observed",
        }, reasons=("PARTIAL_SPATIAL_COVERAGE",))

    def test_unknown_coverage_and_accuracy_preserve_both_reasons(self):
        self._check_qualification(coverage={
            "status": "UNKNOWN", "extent_xy_m": None, "basis": None,
        }, unknown_accuracy=True, reasons=("UNKNOWN_SPATIAL_COVERAGE", "UNKNOWN_POSITIONAL_ACCURACY"))

    def test_unknown_positional_accuracy_preserves_geometry_and_null_metadata(self):
        self._check_qualification(unknown_accuracy=True, reasons=("UNKNOWN_POSITIONAL_ACCURACY",))

    def _reject(self, source, artifact, reason):
        from product_app.polygon_validation import PolygonContractError, validate_input

        for check in (validate_input, _audit_controlled):
            with self.assertRaisesRegex(PolygonContractError, reason):
                check(source, artifact)

    def test_missing_feature_identity(self):
        source, artifact = self._single(("P", (1, .5)))
        del source["targets"][0]["id"]
        self._reject(source, artifact, r"SCHEMA_VALIDATION_FAILED at \$\.targets\[0\]")

    def test_source_checksum_mismatch(self):
        source, artifact = self._single(("P", (1, .5)))
        self._reject(source, artifact + b"\n", "SOURCE_CHECKSUM_MISMATCH")
        source["source"]["original_source_file_sha256"] = "g" * 64
        self._reject(source, artifact, "SCHEMA_VALIDATION_FAILED")

    def test_invalid_or_conflicting_crs_and_axes(self):
        source, artifact = self._single(("P", (1, .5)))
        for block, key, wrong in (("analysis", "crs", "EPSG:0"), ("source", "source_crs", "EPSG:4326"),
                                  ("analysis", "axis_order", ["N", "E"]), ("source", "coordinate_unit", "ft")):
            with self.subTest(block=block, key=key):
                altered = deepcopy(source)
                (altered if block == "analysis" else altered["source"])[key] = wrong
                self._reject(altered, artifact, "SCHEMA_VALIDATION_FAILED")

    def test_invalid_versions_and_unknown_fields(self):
        from product_app.polygon_validation import PolygonContractError, validate_output

        source, artifact = self._single(("P", (1, .5)))
        for version in ("polygon-spatial-input/1.0.0", "polygon-spatial-input/9.9.9"):
            self._reject(source | {"schema_version": version}, artifact, "SCHEMA_VALIDATION_FAILED")
        with self.assertRaisesRegex(ValueError, "Unsupported Polygon audit contract"):
            audit_fixture("tie", contract="9.9.9")
        report = self._checked(source, artifact)
        for extra in ({"schema_version": "polygon-spatial-audit/1.0.0"}, {"unexpected": True}):
            with self.assertRaisesRegex(PolygonContractError, "SCHEMA_VALIDATION_FAILED"):
                validate_output(report | extra, artifact)

    def test_contradictory_provenance_and_coverage(self):
        source, artifact = self._single(("P", (1, .5)))
        original = deepcopy(source)
        source["points"][0]["xy"] = [3, .5]
        self._reject(source, artifact, "SOURCE_ARTIFACT_CONTENT_MISMATCH")
        source = deepcopy(original)
        source["spatial_coverage"]["extent_xy_m"] = [-1, -1, 3, 2]
        self._reject(source, artifact, "INCOMPLETE_DECLARED_SEARCH_NEIGHBOURHOOD")
        source = deepcopy(original)
        source["positional_accuracy"]["status"] = "UNKNOWN"
        self._reject(source, artifact, "SCHEMA_VALIDATION_FAILED")
        source = deepcopy(original)
        source["source"]["retrieval_date"] = "2026-02-31"
        self._reject(source, artifact, "INVALID_RETRIEVAL_DATE")
        source = deepcopy(original)
        source["spatial_coverage"]["extent_xy_m"] = [30, 30, 40, 40]
        self._reject(source, artifact, "SOURCE_OUTSIDE_DECLARED_COVERAGE")

    def test_invalid_geometry_and_coordinates_reject_before_output(self):
        from product_app.polygon_validation import controlled_artifact

        source, artifact = self._single(("P", (1, .5)))
        for coordinate, reason in ((True, "SCHEMA_VALIDATION_FAILED"), (float("nan"), "NON_FINITE"),
                                   (10**999, "NON_FINITE"), ("12", "SCHEMA_VALIDATION_FAILED")):
            with self.subTest(reason=reason, coordinate=type(coordinate).__name__):
                changed = deepcopy(source)
                changed["points"][0]["xy"][0] = coordinate
                self._reject(changed, artifact, reason)
        changed = deepcopy(source)
        changed["targets"][0]["geometry_type"] = "MultiPolygon"
        self._reject(changed, artifact, "SCHEMA_VALIDATION_FAILED")
        changed = deepcopy(source)
        changed["targets"][0]["ring"] = [[0, 0], [2, 1], [2, 0], [0, 1], [0, 0]]
        bad_artifact = controlled_artifact(changed)
        changed["source"]["original_source_file_sha256"] = sha256(bad_artifact).hexdigest()
        self._reject(changed, bad_artifact, "UNSUPPORTED_OR_INVALID_ORIGINAL_POLYGON")

    def test_output_lineage_and_derived_values_cannot_be_substituted(self):
        from product_app.polygon_validation import PolygonContractError, validate_output

        source, artifact = _controlled_fixture("cross_owner")
        report = self._checked(source, artifact)
        for branch, key, value in (
            ("feature_provenance", "original_geometry_ref", "/input/targets/1/ring"),
            ("feature_provenance", "source_artifact_sha256", "0" * 64),
            ("qualification", "review_decision", "UNMATCHED"),
            ("matching", "retained_point_ids", []),
            (None, "actual_footprint_area_m2", 7),
        ):
            with self.subTest(branch=branch, key=key):
                altered = deepcopy(report)
                row = altered["buildings"][0]
                (row if branch is None else row[branch])[key] = value
                with self.assertRaisesRegex(PolygonContractError, "AUDIT_DERIVATION_OR_LINEAGE_MISMATCH"):
                    validate_output(altered, artifact)
        with self.assertRaisesRegex(PolygonContractError, "SOURCE_CHECKSUM_MISMATCH"):
            validate_output(report, _controlled_fixture("tie")[1])

    def test_four_fixture_contract_compatibility_and_cli_opt_in(self):
        from contextlib import redirect_stdout
        from io import StringIO

        for name in FIXTURES:
            with self.subTest(fixture=name):
                current = self._checked(*_controlled_fixture(name))
                old = audit_fixture(name)
                self.assertEqual(old["schema_version"], AUDIT_VERSION)
                self.assertEqual(current["schema_version"], "polygon-spatial-audit/2.0.0")
                self.assertNotEqual(old["run_id"], current["run_id"])
                for before, after in zip(old["buildings"], current["buildings"], strict=True):
                    self.assertEqual(before, {key: after[key] for key in before})
                output = StringIO()
                with redirect_stdout(output):
                    self.assertEqual(main([name, "--contract", "2.0.0"]), 0)
                self.assertEqual(output.getvalue(), _encoded(current).decode("ascii") + "\n")

    def test_cross_building_owner_conflict_keeps_raw_nearest(self):
        result = self._checked(*_controlled_fixture("cross_owner"))
        self._expect(result["buildings"][1], [("P", "EXTERIOR", 3, ["A"], [], True, True)],
                     "nearest_10m", "REVIEW_REQUIRED", ["OWNER_CONFLICT"], retained=("P",), conflict=True)

