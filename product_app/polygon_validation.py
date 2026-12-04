"""Strict, local validation for the controlled Polygon audit 2.0.0 contract."""

from datetime import date
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource


INPUT_VERSION = "polygon-spatial-input/2.0.0"
AUDIT_VERSION = "polygon-spatial-audit/2.0.0"
_SCHEMA_DIR = Path(__file__).with_name("contracts")
_ARTIFACT_FIELDS = ("crs", "axis_order", "coordinate_unit", "targets", "points")


class PolygonContractError(ValueError):
    """The input or result contradicts the local audit contract."""


def _validator(role, registry):
    schema = json.loads((_SCHEMA_DIR / f"polygon_spatial_{role}.schema.json").read_bytes())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, registry=registry)


_INPUT = _validator("input", Registry())
_OUTPUT = _validator("output", Registry().with_resource(
    _INPUT.schema["$id"], Resource.from_contents(_INPUT.schema)
))


def canonical_json(value):
    """Canonical representation used by the local controlled fixture catalogue."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def controlled_artifact(source):
    """Encode the original synthetic feature/evidence capture, without its manifest."""
    return canonical_json({key: source[key] for key in _ARTIFACT_FIELDS})


def _check_json_numbers(value):
    if type(value) in (float, int):
        try:
            if isfinite(value):
                return
        except OverflowError:
            pass
        raise PolygonContractError("NON_FINITE_OR_UNREPRESENTABLE_NUMBER")
    if type(value) is list:
        for item in value:
            _check_json_numbers(item)
    elif type(value) is dict:
        if not all(type(key) is str for key in value):
            raise PolygonContractError("NON_STRING_JSON_KEY")
        for item in value.values():
            _check_json_numbers(item)
    elif value is not None and type(value) not in (str, bool):
        raise PolygonContractError("NON_JSON_VALUE")


def _schema_validate(validator, record):
    _check_json_numbers(record)
    error = next(validator.iter_errors(record), None)
    if error is not None:
        raise PolygonContractError(f"SCHEMA_VALIDATION_FAILED at {error.json_path}")


def validate_input(record, source_bytes):
    """Verify exact source bytes and metadata, then return validated footprints."""
    from product_app.polygon_audit import _validate_geometry

    _schema_validate(_INPUT, record)
    source = record["source"]
    if type(source_bytes) is not bytes or sha256(source_bytes).hexdigest() != source["original_source_file_sha256"]:
        raise PolygonContractError("SOURCE_CHECKSUM_MISMATCH")
    if source_bytes != controlled_artifact(record):
        raise PolygonContractError("SOURCE_ARTIFACT_CONTENT_MISMATCH")

    if source["retrieval_date"] is not None:
        try:
            date.fromisoformat(source["retrieval_date"])
        except ValueError as error:
            raise PolygonContractError("INVALID_RETRIEVAL_DATE") from error

    for role in ("targets", "points"):
        ids = [row["id"] for row in record[role]]
        if any(not identifier.strip() for identifier in ids) or len(set(ids)) != len(ids):
            raise PolygonContractError("MISSING_OR_DUPLICATE_FEATURE_ID")

    coverage = record["spatial_coverage"]
    extent = coverage["extent_xy_m"]
    if coverage["status"] != "UNKNOWN" and (extent is None or not (coverage["basis"] or "").strip()):
        raise PolygonContractError("MISSING_COVERAGE_SCOPE_OR_BASIS")
    if extent is not None:
        xmin, ymin, xmax, ymax = extent
        if not (xmin < xmax and ymin < ymax):
            raise PolygonContractError("INVALID_COVERAGE_EXTENT")
        rings = [xy for row in record["targets"] for xy in row["ring"]]
        points = [row["xy"] for row in record["points"]]
        if any(not (xmin <= x <= xmax and ymin <= y <= ymax) for x, y in rings + points):
            raise PolygonContractError("SOURCE_OUTSIDE_DECLARED_COVERAGE")
        if coverage["status"] == "COMPLETE_VERIFIED" and any(
            x - xmin < 20 or xmax - x < 20 or y - ymin < 20 or ymax - y < 20 for x, y in rings
        ):
            raise PolygonContractError("INCOMPLETE_DECLARED_SEARCH_NEIGHBOURHOOD")

    precision = source["declared_coordinate_precision"]
    if precision is not None and not precision["definition"].strip():
        raise PolygonContractError("MISSING_COORDINATE_PRECISION_DEFINITION")
    accuracy = record["positional_accuracy"]
    if accuracy["status"] == "KNOWN" and any(
        not accuracy[key].strip() for key in ("definition", "source", "method")
    ):
        raise PolygonContractError("MISSING_POSITIONAL_ACCURACY_BASIS")
    try:
        return [_validate_geometry(row) for row in record["targets"]]
    except ValueError as error:
        raise PolygonContractError("UNSUPPORTED_OR_INVALID_ORIGINAL_POLYGON") from error


def validate_output_shape(record):
    """Validate the independent output schema using only the local input reference."""
    _schema_validate(_OUTPUT, record)


def validate_output(record, source_bytes):
    """Rebuild the result locally to verify lineage, identities and all derived values."""
    from product_app.polygon_audit import _audit_controlled

    validate_output_shape(record)
    expected = _audit_controlled(record["input"], source_bytes)
    if canonical_json(record) != canonical_json(expected):
        raise PolygonContractError("AUDIT_DERIVATION_OR_LINEAGE_MISMATCH")
