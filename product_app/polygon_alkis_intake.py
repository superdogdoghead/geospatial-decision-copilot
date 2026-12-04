"""Audit only the approved local Flensburg ALKIS building geometry capture."""

from argparse import ArgumentParser
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from importlib.metadata import version
import json
from math import isfinite, ulp
from pathlib import Path
import platform
from xml.parsers.expat import EXPAT_VERSION

from product_app.polygon_alkis_gml import (
    AlkisError, FOOTPRINT, NATIVE_CRS, _load_archive, _parse,
)
from product_app.polygon_audit import _Building, _backend, _digest, _encoded, _grid, _overlap_inventory


INPUT_VERSION = "polygon-spatial-alkis-input/1.0.0"
AUDIT_VERSION = "polygon-spatial-alkis-audit/1.0.0"
SOURCE_FINGERPRINT = "alkis-polygon-qualification-1c.v1"
VALIDATED_FINGERPRINT = "polygon-alkis-native-binary64/v1"
_ARCHIVE = Path(__file__).resolve().parents[2] / "verification-acceptance" / "flensburg-real-data-pilot-1a"
_CONTRACTS = Path(__file__).with_name("contracts")
_METHODS = {
    "original_geometry_fingerprint": SOURCE_FINGERPRINT,
    "validated_geometry_fingerprint": VALIDATED_FINGERPRINT,
    "geometry": "polygon-alkis-geos-qualification/v1",
    "grid": "polygon-centroid-grid/v1",
    "overlap": "polygon-pair-intersections/v1",
    "xml": "polygon-alkis-bounded-expat/v1",
}


@lru_cache(maxsize=1)
def _validators():
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource

    # Load only the shipped schemas. The registry has no network retrieval callback.
    def schema(role):
        record = json.loads((_CONTRACTS / f"polygon_spatial_alkis_{role}.schema.json").read_bytes())
        Draft202012Validator.check_schema(record)
        return record

    shape = schema("input")
    registry = Registry().with_resource(shape["$id"], Resource.from_contents(shape))
    return Draft202012Validator(shape), Draft202012Validator(schema("output"), registry=registry)


def _check_shape(validator, record):
    error = next(validator.iter_errors(record), None)
    if error is not None:
        raise AlkisError(f"SCHEMA_VALIDATION_FAILED at {error.json_path}")


def _canonical_decimal(value):
    exact = Decimal(value)
    if not exact:
        return "0"
    text = format(exact, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _nominal_ring(row):
    return [list(map(_canonical_decimal, pair)) for pair in row["source_ring_decimal_xy"]]


def _build_input(capture):
    timestamp, declared_extent, rows = _parse(capture)
    try:
        if datetime.fromisoformat(timestamp).utcoffset() is None:
            raise ValueError
    except (ValueError, TypeError) as error:
        raise AlkisError("INVALID_COLLECTION_TIMESTAMP") from error

    for row in rows:
        row["original_geometry_fingerprint"] = _digest([
            SOURCE_FINGERPRINT, row["geometry_type"], NATIVE_CRS, _nominal_ring(row),
        ])
    return {
        "schema_version": INPUT_VERSION, "dataset_kind": "OFFICIAL_ALKIS_ARCHIVE",
        "source": dict(capture.source),
        "spatial": {
            "crs": NATIVE_CRS, "axis_order": ["E", "N"], "coordinate_unit": "m",
            "query_extent_xy_m": list(capture.query),
            "collection_envelope_xy_m": [float(x) for x in declared_extent],
            "collection_envelope_decimal_xy_m": declared_extent,
            "coverage_status": "PARTIAL", "coverage_basis": "WHOLE_FEATURES_INTERSECTING_BOUNDED_QUERY",
            "positional_accuracy": {
                "status": "UNKNOWN", "value": None, "unit": None, "source": "UNPOPULATED_IN_ARCHIVED_GML",
            },
        },
        "source_collection": {"time_stamp": timestamp, "returned_count": len(rows)},
        "source_geometry_fingerprint_method": SOURCE_FINGERPRINT,
        "members": rows, "evidence_points": [],
    }


def _verify_input(record, capture, validator):
    _check_shape(validator, record)
    # Reparse pinned source bytes. Never accept a caller's JSON as source evidence.
    expected = _build_input(capture)
    try:
        if _encoded(record) == _encoded(expected):
            return
    except (TypeError, ValueError):
        pass
    raise AlkisError("ORIGINAL_GML_LINEAGE_MISMATCH")


def _qualified_shape(row, inverse, extent, query):
    from pyproj.exceptions import ProjError
    from shapely import get_precision
    from shapely.geometry import Polygon

    if row["geometry_designation"] != FOOTPRINT:
        return None, "UNVERIFIED_FOOTPRINT_REFERENCE"
    if not row["reference_geometry"]:
        return None, "UNVERIFIED_REFERENCE_GEOMETRY_FLAG"
    nominal = list(map(tuple, _nominal_ring(row)))
    if len(nominal) < 4 or nominal[0] != nominal[-1]:
        return None, "RING_NOT_EXPLICITLY_CLOSED"
    if len(set(nominal[:-1])) != len(nominal) - 1:
        return None, "DUPLICATE_VERTEX"
    pairs = [tuple(map(float, xy)) for xy in nominal]
    if len(set(pairs[:-1])) != len(pairs) - 1:
        return None, "VERTICES_COLLAPSE_AT_BINARY64"
    xs, ys = zip(*pairs)
    try:
        lons, lats = inverse.transform(xs, ys, errcheck=True)
    except ProjError:
        return None, "COORDINATES_OUTSIDE_CRS_DOMAIN"
    if any(not (extent.west <= lon <= extent.east and extent.south <= lat <= extent.north)
           for lon, lat in zip(lons, lats, strict=True)):
        return None, "COORDINATES_OUTSIDE_CRS_AREA_OF_USE"
    shape = Polygon(pairs)
    if not shape.is_valid:
        return None, "INVALID_POLYGON"
    if shape.is_empty or not isfinite(shape.area) or shape.area <= 0:
        return None, "NONPOSITIVE_OR_NONFINITE_AREA"
    if shape.minimum_clearance <= max(ulp(value) for pair in pairs for value in pair):
        return None, "CLEARANCE_AT_BINARY64_RESOLUTION"
    if not shape.intersects(query):
        return None, "SOURCE_POLYGON_DOES_NOT_INTERSECT_QUERY"
    if get_precision(shape) != 0 or list(shape.exterior.coords) != pairs:
        raise AlkisError("GEOMETRY_BACKEND_CHANGED_NATIVE_COORDINATES")
    return shape, None


def _diagnostics(building, member_index):
    shape = building.geometry
    return {
        "source_feature_id": building.building_id, "source_accounting_ref": f"/source_accounting/{member_index}",
        "original_ring_ref": f"/input/members/{member_index}/source_ring_decimal_xy", "crs": NATIVE_CRS,
        "geometry_disposition": "GEOMETRY_QUALIFIED",
        "actual_footprint_area_m2": shape.area, "math_area_centroid_xy_m": list(shape.centroid.coords[0]),
        "diagnostic_bbox_xy_m": list(shape.bounds), "diagnostic_envelope_area_m2": shape.envelope.area,
        "thermal_area_m2": None, "thermal_area_reason": "OUTSIDE_GEOMETRY_AUDIT_SCOPE",
        "evidence_status": "NO_VERIFIED_REAL_EVIDENCE", "matching_route": "NOT_RUN",
        "grid": {"500": _grid(building, 500), "1000": _grid(building, 1000)},
    }


def _derive(record):
    from pyproj import CRS, Transformer, __version__ as pyproj_version, database, proj_version_str
    from shapely.geometry import box

    backend = _backend()
    backend.update(pyproj=pyproj_version, proj=proj_version_str,
                   proj_epsg_database=database.get_database_metadata("EPSG.VERSION"),
                   jsonschema=version("jsonschema"), expat=EXPAT_VERSION, python=platform.python_version())
    crs = CRS.from_epsg(25832)
    inverse = Transformer.from_crs(crs, crs.geodetic_crs, always_xy=True)
    query = box(*record["spatial"]["query_extent_xy_m"])
    accounting = []
    accepted = []
    rows = []
    for index, member in enumerate(record["members"]):
        shape, reason = _qualified_shape(member, inverse, crs.area_of_use, query)
        feature_id = member["source_feature_id"]
        shape_hash = None
        if shape is not None:
            building = _Building(feature_id, shape)
            accepted.append(building)
            rows.append(_diagnostics(building, index))
            shape_hash = _digest([VALIDATED_FINGERPRINT, "Polygon", NATIVE_CRS, list(shape.exterior.coords)])
        accounting.append({
            "source_member": member["source_member"], "source_feature_id": feature_id,
            "source_feature_ref": f"/input/members/{index}", "geometry_designation": member["geometry_designation"],
            "source_artifact_sha256": record["source"]["sha256"], "declared_crs": member["declared_crs"],
            "geometry_type": member["geometry_type"], "original_geometry_fingerprint": member["original_geometry_fingerprint"],
            "validated_geometry_fingerprint": shape_hash,
            "disposition": "GEOMETRY_QUALIFIED" if reason is None else "EXCLUDED", "exclusion_reason": reason,
            "crosses_query_boundary": member["crosses_query_boundary"],
        })
    revision = _digest(record)
    return {
        "schema_version": AUDIT_VERSION, "authorized_scope": "ARCHIVED_ALKIS_GEOMETRY_ONLY", "input": record,
        "input_revision": revision, "run_id": _digest([AUDIT_VERSION, revision, _METHODS, backend]),
        "methods": dict(_METHODS), "backend": backend,
        "counts": {
            "source": len(accounting), "official_footprint": sum(row["geometry_designation"] == FOOTPRINT for row in accounting),
            "qualified": len(accepted), "excluded": len(accounting) - len(accepted),
            "query_edge_crossing": sum(row["crosses_query_boundary"] for row in accounting),
            "qualified_query_edge_crossing": sum(row["crosses_query_boundary"] and row["exclusion_reason"] is None
                                               for row in accounting),
            "thermal_calculation_population": 0,
        },
        "units": {"coordinates": "m", "area": "m²"},
        "grid": {"use": "DIAGNOSTIC_ONLY", "origin_xy": [0, 0], "index_convention": "FLOOR_HALF_OPEN"},
        "science": {
            "real_evidence_matching": "NOT_VERIFIED", "real_world_ownership": "UNAVAILABLE",
            "thermal_area": "UNAVAILABLE", "statistical_fallback": "DISABLED", "real_heat_execution": "BLOCKED",
            "review_reasons": ["PARTIAL_SPATIAL_COVERAGE", "UNKNOWN_POSITIONAL_ACCURACY", "NO_VERIFIED_REAL_EVIDENCE"],
        },
        "source_accounting": accounting, "buildings": rows, "overlap_inventory": _overlap_inventory(accepted),
    }


def _audit(capture):
    input_schema, output_schema = _validators()
    record = _build_input(capture)
    _verify_input(record, capture, input_schema)
    report = _derive(record)
    _check_shape(output_schema, report)
    return report


def _verify_output(report, capture):
    input_schema, output_schema = _validators()
    _check_shape(output_schema, report)
    _verify_input(report["input"], capture, input_schema)
    expected = _derive(report["input"])
    try:
        if _encoded(report) == _encoded(expected):
            return
    except (TypeError, ValueError):
        pass
    raise AlkisError("AUDIT_DERIVATION_OR_LINEAGE_MISMATCH")


def audit_archive():
    """Run the standalone geometry audit on the one approved local archive."""
    return _audit(_load_archive(_ARCHIVE))


def verify_input(record):
    """Independently verify one input against the original approved archive."""
    input_schema, _ = _validators()
    _verify_input(record, _load_archive(_ARCHIVE), input_schema)


def verify_output(report):
    """Independently verify lineage and recompute the audit against the approved archive."""
    _verify_output(report, _load_archive(_ARCHIVE))


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    try:
        report = audit_archive()
    except (ValueError, OSError, ImportError) as error:
        detail = str(error) if isinstance(error, AlkisError) else "LOCAL_ARCHIVE_OR_RUNTIME_UNAVAILABLE"
        parser.exit(2, f"ALKIS Polygon audit: {detail}\n")
    print(_encoded(report).decode("ascii"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
