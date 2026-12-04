"""Controlled parser and audit regression without placing ALKIS records in Git."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import importlib.util
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from product_app import polygon_alkis_gml as gml
from product_app import polygon_alkis_intake as intake
from product_app.polygon_audit import _encoded


HAS_GEOMETRY = all(importlib.util.find_spec(name) for name in ("shapely", "pyproj", "jsonschema"))
_ENVELOPE = ("499998.00", "6000001.00", "500004.00", "6000009.00")
_QUERY = (500000, 6000000, 500010, 6000010)
_CROSSING = (
    "499998.00 6000001.00 500004.00 6000001.00 500004.00 6000004.00 "
    "499998.00 6000004.00 499998.00 6000001.00"
)
_INNER = "500002 6000006 500004 6000006 500004 6000009 500002 6000009 500002 6000006"


def _member(identifier, positions, *, designation=gml.FOOTPRINT, reference="true", crs=gml.SOURCE_CRS):
    return f"""
    <w:member>
      <c:Building g:id="{identifier}">
        <g:identifier>{gml.SOURCE_NAMESPACE}/{identifier}</g:identifier>
        <b:inspireId><i:Identifier><i:localId>{identifier}</i:localId>
          <i:namespace>{gml.SOURCE_NAMESPACE}</i:namespace></i:Identifier></b:inspireId>
        <c:geometry2D><b:BuildingGeometry2D>
          <b:geometry><g:Polygon g:id="geometry-{identifier}" srsName="{crs}" srsDimension="2">
            <g:exterior><g:LinearRing><g:posList>{positions}</g:posList></g:LinearRing></g:exterior>
          </g:Polygon></b:geometry>
          <b:referenceGeometry>{reference}</b:referenceGeometry>
          <b:horizontalGeometryReference x:href="{designation}"/>
          <b:horizontalGeometryEstimatedAccuracy s:nil="true"/>
        </b:BuildingGeometry2D></c:geometry2D>
      </c:Building>
    </w:member>"""


def _xml(members=None):
    if members is None:
        members = [_member("synthetic-a", _CROSSING), _member("synthetic-b", _INNER, designation=gml.COMBINED)]
    namespaces = {"w": gml.WFS[1:-1], "g": gml.GML[1:-1], "c": gml.CORE[1:-1],
                  "b": gml.BUILDING[1:-1], "i": gml.BASE[1:-1], "x": "http://www.w3.org/1999/xlink",
                  "s": "http://www.w3.org/2001/XMLSchema-instance"}
    declarations = " ".join(f'xmlns:{prefix}="{uri}"' for prefix, uri in namespaces.items())
    xmin, ymin, xmax, ymax = _ENVELOPE
    return f"""<?xml version="1.0" encoding="UTF-8"?>
      <w:FeatureCollection {declarations} numberMatched="{len(members)}" numberReturned="{len(members)}"
       timeStamp="2020-01-01T10:00:00+01:00" s:schemaLocation="https://invalid.example/inert.xsd">
        <w:boundedBy><g:Envelope srsName="{gml.SOURCE_CRS}" srsDimension="2">
          <g:lowerCorner>{xmin} {ymin}</g:lowerCorner>
          <g:upperCorner>{xmax} {ymax}</g:upperCorner>
        </g:Envelope></w:boundedBy>
        {''.join(members)}
      </w:FeatureCollection>""".encode("ascii")


def _capture(raw=None, *, envelope=_ENVELOPE):
    raw = _xml() if raw is None else raw
    source = {
        "filename": "synthetic.xml", "sha256": sha256(raw).hexdigest(), "bytes": len(raw),
        "artifact_encoding": "WFS_2_0_GML_3_2_UTF8", "metadata_sha256": "0" * 64, "manifest_sha256": "1" * 64,
        "provider": "Controlled test", "product": "Controlled test", "dataset_registry": "test-registry",
        "archived_request": "not-a-live-request", "retrieved_at": "2020-01-01T10:00:00+01:00", "release_id": None,
        "licence": "CC BY 4.0", "licence_url": "https://creativecommons.org/licenses/by/4.0/",
        "attribution": "Controlled test", "adaptation": "Controlled test",
    }
    return gml._Capture(raw, source, _QUERY, envelope)


class AlkisSourceTests(unittest.TestCase):
    def test_pinned_approved_manifest_lookup_and_gml_checksum(self):
        manifest = {"files": [{"path": "ALKIS_INSPIRE_BUILDINGS_RAW.gml", "bytes": 101212,
                              "sha256": "74948e1544c376c6cfb587f9558becffbba5f2648c4e2b32f52fd42e7eb2e190"}]}
        metadata = {
            "source_response": {**manifest["files"][0], "url": "mock", "timestamp_asia_shanghai": "mock"},
            "source_crs": gml.NATIVE_CRS, "requested_srs_override": False, "bbox_25832_xy_m": _QUERY,
            "source_envelope_status": {"lowerCorner": _ENVELOPE[:2], "upperCorner": _ENVELOPE[2:]},
            "provider": "mock", "product": "mock", "dataset_registry": "mock",
            "release_id": None, "licence": "CC BY 4.0", "attribution": "mock",
        }
        with TemporaryDirectory() as directory:
            with patch.object(gml, "_read", side_effect=[json.dumps(manifest), json.dumps(metadata), b"mock"]) as read:
                gml._load_archive(directory)
        self.assertEqual(read.call_args_list[0].args[1], "SOURCE_SHA256_MANIFEST.json")
        self.assertEqual(read.call_args_list[-1].args[1:],
                         ("ALKIS_INSPIRE_BUILDINGS_RAW.gml", gml.MAX_XML_BYTES, manifest["files"][0]["sha256"]))
        self.assertEqual(read.call_args_list[-1].kwargs, {"size": 101212})

    def test_modified_bytes_rejected_before_parser_and_bounded_reader_checks_sha(self):
        capture = _capture()
        changed = capture.raw[:-1] + b" "
        with patch.object(gml, "_xml") as parser:
            with self.assertRaisesRegex(gml.AlkisError, "SOURCE_SIZE_OR_CHECKSUM_MISMATCH"):
                gml._parse(replace(capture, raw=changed))
            parser.assert_not_called()
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "fixture.xml").write_bytes(changed)
            with self.assertRaisesRegex(gml.AlkisError, "SOURCE_SIZE_OR_CHECKSUM_MISMATCH"):
                gml._read(root, "fixture.xml", gml.MAX_XML_BYTES, capture.source["sha256"])

    def test_rejects_archive_path_escape(self):
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(gml.AlkisError, "INVALID_ARCHIVE_MEMBER_PATH"):
                gml._read(Path(directory).resolve(), "../fixture.xml", 10, "0" * 64)

    def test_xml_dtd_entity_and_external_resolution_rejected(self):
        unsafe = (
            b'<!DOCTYPE w:FeatureCollection SYSTEM "file:///unexpected">',
            b'<!DOCTYPE w:FeatureCollection [<!ENTITY x SYSTEM "https://invalid.example/no">]>',
            b'<!DOCTYPE w:FeatureCollection [<!ENTITY x "unapproved">]>',
            b'<?unapproved process?>',
        )
        for markup in unsafe:
            with self.subTest(markup=markup[:20]):
                raw = _xml().replace(b"?>", b"?>" + markup, 1)
                with self.assertRaisesRegex(gml.AlkisError, "FORBIDDEN_XML_DECLARATION_OR_ENTITY"):
                    gml._parse(_capture(raw))

    def test_malformed_xml_and_encoding_are_rejected(self):
        for raw, reason in ((_xml()[:-8], "MALFORMED_XML"),
                            (_xml().replace(b'encoding="UTF-8"', b'encoding="UTF-16"'), "UNAPPROVED_XML_ENCODING")):
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(gml.AlkisError, reason):
                    gml._parse(_capture(raw))

    def test_size_nesting_element_feature_and_coordinate_limits(self):
        with self.assertRaisesRegex(gml.AlkisError, "XML_BYTE_LIMIT"):
            gml._xml(b"x" * (gml.MAX_XML_BYTES + 1))
        for name, low, cause in (("MAX_DEPTH", 2, "XML_STRUCTURE_LIMIT"),
                                 ("MAX_ELEMENTS", 10, "XML_STRUCTURE_LIMIT"),
                                 ("MAX_FEATURES", 1, "UNAPPROVED_WFS_COLLECTION"),
                                 ("MAX_PAIRS", 5, "XML_COORDINATE_LIMIT")):
            with self.subTest(limit=name), patch.object(gml, name, low):
                with self.assertRaisesRegex(gml.AlkisError, cause):
                    gml._parse(_capture())
        with self.assertRaisesRegex(gml.AlkisError, "XML_COORDINATE_LIMIT"):
            gml._ordinates("1 2 3 4 5", limit=4)

    def test_missing_and_duplicate_source_identity(self):
        missing = _xml().replace(b'<i:localId>synthetic-a</i:localId>', b'<i:localId/>')
        duplicate = _xml([_member("synthetic-a", _CROSSING), _member("synthetic-a", _INNER)])
        for raw, reason in ((missing, "MISSING_OR_INCONSISTENT_SOURCE_ID"), (duplicate, "DUPLICATE_SOURCE_ID")):
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(gml.AlkisError, reason):
                    gml._parse(_capture(raw))

    def test_conflicting_crs_dimension_and_axis_labels(self):
        for raw, reason in (
            (_xml([_member("synthetic-a", _CROSSING, crs="EPSG:3035"), _member("synthetic-b", _INNER)]),
             "MISSING_OR_CONFLICTING_NATIVE_CRS"),
            (_xml().replace(b' srsDimension="2"', b' srsDimension="3"', 1), "MISSING_OR_CONFLICTING_NATIVE_CRS"),
            (_xml().replace(b' srsDimension="2"', b' srsDimension="2" axisLabels="N E"', 1), "CONFLICTING_AXES_OR_UNITS"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(gml.AlkisError, reason):
                gml._parse(_capture(raw))

    def test_unsupported_geometry_and_unapproved_designation_are_rejected(self):
        for raw, reason in (
            (_xml().replace(b"g:Polygon", b"g:MultiSurface"), "UNAPPROVED_GML_STRUCTURE"),
            (_xml().replace(b"</g:Polygon>", b"<g:interior/></g:Polygon>", 1), "UNSUPPORTED_INTERIOR_RINGS"),
            (_xml().replace(b"/footPrint", b"/roofEdge", 1), "UNVERIFIED_GEOMETRY_DESIGNATION"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(gml.AlkisError, reason):
                gml._parse(_capture(raw))

    def test_wrong_feature_count_or_non_finite_coordinates(self):
        for raw, reason in (
            (_xml().replace(b'numberMatched="2"', b'numberMatched="3"'), "WFS_MEMBER_COUNT_MISMATCH"),
            (_xml().replace(b"499998.00", b"NaN", 1), "NONFINITE_OR_UNSUPPORTED_COORDINATE"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(gml.AlkisError, reason):
                gml._parse(_capture(raw))

    def test_collection_envelope_matches_metadata_and_independent_geometry(self):
        with self.assertRaisesRegex(gml.AlkisError, "COLLECTION_ENVELOPE_METADATA_MISMATCH"):
            gml._parse(_capture(envelope=("499997", *_ENVELOPE[1:])))
        raw = _xml().replace(b"<g:lowerCorner>499998.00", b"<g:lowerCorner>499997.00", 1)
        with self.assertRaisesRegex(gml.AlkisError, "COLLECTION_ENVELOPE_COORDINATE_MISMATCH"):
            gml._parse(_capture(raw, envelope=("499997", *_ENVELOPE[1:])))

    def test_decimal_order_query_extent_and_inert_xml_metadata(self):
        row = intake._build_input(_capture())
        self.assertEqual(row["members"][0]["source_ring_decimal_xy"][:2],
                         [["499998.00", "6000001.00"], ["500004.00", "6000001.00"]])
        self.assertEqual(row["spatial"]["query_extent_xy_m"], list(_QUERY))
        self.assertEqual(row["spatial"]["collection_envelope_decimal_xy_m"], list(_ENVELOPE))
        self.assertEqual([x["crosses_query_boundary"] for x in row["members"]], [True, False])
        self.assertEqual(row["spatial"]["coverage_status"], "PARTIAL")
        self.assertEqual(row["spatial"]["positional_accuracy"],
                         {"status": "UNKNOWN", "value": None, "unit": None, "source": "UNPOPULATED_IN_ARCHIVED_GML"})

    def test_cli_rejects_paths_and_urls_without_running_the_audit(self):
        for path in ("other.gml", "https://invalid.example/other.gml"):
            with patch.object(intake, "audit_archive") as audit, redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit) as stopped:
                    intake.main([path])
                self.assertEqual(stopped.exception.code, 2)
                audit.assert_not_called()


@unittest.skipUnless(HAS_GEOMETRY, "Optional Polygon geometry dependencies unavailable")
class AlkisGeometryAuditTests(unittest.TestCase):
    def test_crossing_is_not_clipped_and_geometric_results_preserve_exact_values(self):
        report = intake._audit(_capture())
        row, = report["buildings"]
        self.assertEqual(row["actual_footprint_area_m2"], 18.0)
        self.assertEqual(row["math_area_centroid_xy_m"], [500001.0, 6000002.5])
        self.assertEqual(row["diagnostic_bbox_xy_m"], [499998.0, 6000001.0, 500004.0, 6000004.0])
        self.assertEqual(row["diagnostic_envelope_area_m2"], 18.0)
        self.assertEqual(row["grid"]["500"], {"cell": [1000, 12000], "crosses_grid_line": True})
        self.assertEqual(row["grid"]["1000"], {"cell": [500, 6000], "crosses_grid_line": True})
        self.assertEqual(report["grid"]["use"], "DIAGNOSTIC_ONLY")
        account = report["source_accounting"][0]
        self.assertTrue(account["crosses_query_boundary"])
        self.assertNotEqual(account["original_geometry_fingerprint"], account["validated_geometry_fingerprint"])
        self.assertEqual(row["original_ring_ref"], "/input/members/0/source_ring_decimal_xy")

    def test_combined_record_remains_visible_with_original_fingerprint(self):
        report = intake._audit(_capture())
        self.assertEqual(report["counts"], {"source": 2, "official_footprint": 1, "qualified": 1, "excluded": 1,
                                             "query_edge_crossing": 1, "qualified_query_edge_crossing": 1,
                                             "thermal_calculation_population": 0})
        combined = report["source_accounting"][1]
        self.assertEqual(combined["source_feature_id"], "synthetic-b")
        self.assertEqual(combined["geometry_designation"], gml.COMBINED)
        self.assertEqual(combined["disposition"], "EXCLUDED")
        self.assertEqual(combined["exclusion_reason"], "UNVERIFIED_FOOTPRINT_REFERENCE")
        self.assertEqual(len(combined["original_geometry_fingerprint"]), 64)
        self.assertIsNone(combined["validated_geometry_fingerprint"])

    def test_correct_label_but_wrong_reference_flag_is_explicitly_excluded(self):
        capture = _capture(_xml([_member("synthetic-a", _CROSSING, reference="false"),
                                  _member("synthetic-b", _INNER, designation=gml.COMBINED)]))
        report = intake._audit(capture)
        self.assertEqual(report["counts"]["qualified"], 0)
        self.assertEqual(report["source_accounting"][0]["exclusion_reason"], "UNVERIFIED_REFERENCE_GEOMETRY_FLAG")

    def test_self_intersection_has_exclusion_and_no_diagnostics(self):
        bowtie = "499998 6000001 500004 6000004 499998 6000004 500004 6000001 499998 6000001"
        capture = _capture(_xml([_member("synthetic-a", bowtie), _member("synthetic-b", _INNER)]))
        report = intake._audit(capture)
        self.assertEqual(report["source_accounting"][0]["exclusion_reason"], "INVALID_POLYGON")
        self.assertEqual([row["source_feature_id"] for row in report["buildings"]], ["synthetic-b"])

    def test_evidence_matching_and_all_thermal_paths_are_out_of_scope(self):
        report = intake._audit(_capture())
        self.assertEqual(report["input"]["evidence_points"], [])
        self.assertEqual(report["science"]["real_world_ownership"], "UNAVAILABLE")
        self.assertEqual(report["science"]["real_evidence_matching"], "NOT_VERIFIED")
        self.assertEqual(report["science"]["statistical_fallback"], "DISABLED")
        self.assertEqual(report["science"]["real_heat_execution"], "BLOCKED")
        self.assertEqual(report["counts"]["thermal_calculation_population"], 0)
        self.assertIsNone(report["buildings"][0]["thermal_area_m2"])
        self.assertEqual(report["buildings"][0]["matching_route"], "NOT_RUN")

    def test_geometry_lineage_rejects_relabelled_or_modified_rings_even_with_valid_source_hash(self):
        capture = _capture()
        old = intake._build_input(capture)
        input_schema, _ = intake._validators()
        for key, changed in (
            ("source_ring_decimal_xy", old["members"][0]["source_ring_decimal_xy"][::-1]),
            ("source_ring_decimal_xy", [["499998.01", "6000001.00"], *old["members"][0]["source_ring_decimal_xy"][1:]]),
            ("geometry_designation", gml.COMBINED), ("source_feature_id", "synthetic-b"),
            ("original_geometry_fingerprint", "0" * 64),
        ):
            with self.subTest(key=key):
                record = deepcopy(old)
                record["members"][0][key] = changed
                self.assertEqual(record["source"]["sha256"], sha256(capture.raw).hexdigest())
                with self.assertRaisesRegex(gml.AlkisError, "ORIGINAL_GML_LINEAGE_MISMATCH"):
                    intake._verify_input(record, capture, input_schema)
        record = deepcopy(old)
        record["spatial"]["collection_envelope_xy_m"] = list(_QUERY)
        with self.assertRaisesRegex(gml.AlkisError, "ORIGINAL_GML_LINEAGE_MISMATCH"):
            intake._verify_input(record, capture, input_schema)

    def test_output_verification_rejects_schema_valid_changes_to_results_or_ledger(self):
        capture = _capture()
        result = intake._audit(capture)
        for block, key, value in (("buildings", "actual_footprint_area_m2", 12),
                                  ("source_accounting", "crosses_query_boundary", False),
                                  ("source_accounting", "validated_geometry_fingerprint", "f" * 64)):
            with self.subTest(block=block, key=key):
                tampered = deepcopy(result)
                tampered[block][0][key] = value
                with self.assertRaisesRegex(gml.AlkisError, "AUDIT_DERIVATION_OR_LINEAGE_MISMATCH"):
                    intake._verify_output(tampered, capture)

    def test_closed_contract_and_version_and_finite_values(self):
        capture = _capture()
        record = intake._audit(capture)
        for override in ({"schema_version": "polygon-spatial-audit/2.0.0"}, {"unapproved": True}):
            with self.subTest(override=override), self.assertRaisesRegex(gml.AlkisError, "SCHEMA_VALIDATION_FAILED"):
                intake._verify_output(record | override, capture)
        tampered = deepcopy(record)
        tampered["buildings"][0]["actual_footprint_area_m2"] = float("nan")
        with self.assertRaisesRegex(gml.AlkisError, "AUDIT_DERIVATION_OR_LINEAGE_MISMATCH"):
            intake._verify_output(tampered, capture)

    def test_repeat_runs_and_independent_verification_emit_identical_json(self):
        capture = _capture(_xml([_member("synthetic-a", _CROSSING), _member("synthetic-b", _INNER)]))
        old = intake._audit(capture)
        intake._verify_output(json.loads(_encoded(old)), capture)
        self.assertEqual(_encoded(old), _encoded(intake._audit(capture)))
        self.assertEqual(old["overlap_inventory"],
                         [{"feature_ids": ["synthetic-a", "synthetic-b"], "relation": "DISJOINT",
                           "intersection_area_m2": 0.0}])
        with patch.object(intake, "audit_archive", return_value=old), redirect_stdout(StringIO()) as stdout:
            self.assertEqual(intake.main([]), 0)
            self.assertEqual(stdout.getvalue().strip().encode("ascii"), _encoded(old))

    def test_overlap_area_is_diagnostic_and_does_not_change_qualification(self):
        overlapping = "500002 6000003 500004 6000003 500004 6000009 500002 6000009 500002 6000003"
        capture = _capture(_xml([_member("synthetic-b", _CROSSING), _member("synthetic-a", overlapping)]))
        report = intake._audit(capture)
        self.assertEqual(report["overlap_inventory"], [
            {"feature_ids": ["synthetic-a", "synthetic-b"], "relation": "POSITIVE_AREA_OVERLAP",
             "intersection_area_m2": 2.0},
        ])
        self.assertEqual(report["counts"]["qualified"], 2)
        self.assertEqual([r["matching_route"] for r in report["buildings"]], ["NOT_RUN", "NOT_RUN"])

    def test_legacy_fixture_contracts_keep_frozen_canonical_bytes(self):
        from product_app.polygon_audit import audit_fixture

        checksums = {
            "1.0.0": "71302e1ffa399f6141a34dfb7b20933fd3a21e2fa4f86041a30739ad41cd241b",
            "2.0.0": "dd41479cc6d71d1359e097fa06b3f7998ca0cf03169c553ee3b82a741b931bd3",
        }
        # The 1E v2 envelope binds runtime versions. Exact version-matched byte parity
        # for all four fixtures also runs in the independent Windows acceptance.
        old = audit_fixture("concave")
        current = audit_fixture("concave", contract="2.0.0")
        self.assertEqual(old["input"]["dataset_kind"], "synthetic")
        self.assertEqual(current["input"]["dataset_kind"], "synthetic")
        self.assertEqual(old["buildings"][0], {key: current["buildings"][0][key] for key in old["buildings"][0]})
        expected_versions = {"shapely": "2.2.0", "geos": "3.14.1", "pyproj": "3.8.0",
                             "proj": "9.8.1", "proj_epsg_database": "v12.029", "jsonschema": "4.26.0"}
        if current["backend"] == expected_versions:
            for version, payload in (("1.0.0", old), ("2.0.0", current)):
                # The published 1E Windows stdout hashes include the trailing CRLF.
                self.assertEqual(sha256(_encoded(payload) + b"\r\n").hexdigest(), checksums[version])
