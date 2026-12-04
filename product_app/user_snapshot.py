"""Build, verify and hold the local Evidence Snapshot 2.0.0."""

from collections import Counter
from dataclasses import asdict, dataclass, field
import json
from math import isfinite
from pathlib import Path
import re
from uuid import uuid4

from jsonschema import Draft202012Validator

from product_app.ingestion.csv_reader import source_revision
from product_app.ingestion.models import SourceField
from product_app.ingestion.research import DEPENDENCE_BLOCK_M, FALLBACK_CELL_M

VERSION = "2.0.0"
SCHEMA_PATH = Path(__file__).with_name("contracts") / "user_data_evidence_snapshot_2.schema.json"
_VALIDATOR = Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))
_POINTER = re.compile(r"(?:/(?:[^~/]|~[01])*)+")
_INDEX = re.compile(r"0|[1-9][0-9]*")
_AREA = "floor_area_m2"
_MODELS = ("b0_mwh_a", "b1_mwh_a")
_SCENARIOS = ("existing", "usual", "advanced")
_STATUSES = ("calculated", "missing_floor", "unresolved")


def _token(value):
    return value.replace("~", "~0").replace("/", "~1")


def resolve_pointer(document, pointer):
    """Resolve a non-root RFC 6901 pointer against decoded local snapshot data."""
    if not isinstance(pointer, str) or not _POINTER.fullmatch(pointer):
        raise ValueError("Invalid snapshot field pointer")
    current = document
    try:
        for encoded in pointer[1:].split("/"):
            token = encoded.replace("~1", "/").replace("~0", "~")
            if isinstance(current, list):
                if not _INDEX.fullmatch(token):
                    raise ValueError("Invalid array index")
                current = current[int(token)]
            elif isinstance(current, dict):
                current = current[token]
            else:
                raise ValueError("Cannot traverse a scalar field")
    except (IndexError, KeyError) as exc:
        raise ValueError("Broken snapshot field pointer") from exc
    return current


def _reference(payload, pointer):
    return {"run_id": payload["run_id"], "pointer": pointer}


def _resolve_reference(payload, reference):
    if reference["run_id"] != payload["run_id"]:
        raise ValueError("Cross-run snapshot reference")
    return resolve_pointer(payload, reference["pointer"])


def _numeric_fields(payload):
    """List displayed values and nullable result blocks with their exact contracts."""
    for pointer, unit in {
        "/dataset/seed": None, "/dataset/draws": "count",
        "/validation/accepted_buildings": "buildings", "/validation/warning_count": "count",
        "/validation/blocking_errors": "count",
        "/spatial/fallback_grid/cell_width_m": "m", "/spatial/grouping_grid/cell_width_m": "m",
    }.items():
        yield pointer, "run", unit, None
    for status in _STATUSES:
        yield f"/status_counts/{status}", "dataset_aggregate", "buildings", None
    for name in ("eligible_buildings", "excluded_buildings"):
        yield f"/{name}", "dataset_aggregate", "buildings", None
    for index, row in enumerate(payload["buildings"]):
        base = f"/buildings/{index}"
        yield f"{base}/{_AREA}", "building", "m²", None
        for model in _MODELS:
            if row[model] is None:
                yield f"{base}/{model}", "building", "MWh/a", None
            else:
                for scenario in _SCENARIOS:
                    yield f"{base}/{model}/{scenario}", "building", "MWh/a", scenario
        attempt = row["fallback_attempt"]
        if attempt is not None:
            for axis in (0, 1):
                yield f"{base}/fallback_attempt/cell_index/{axis}", "building", None, None
            for period in attempt["period_counts"] or {}:
                yield f"{base}/fallback_attempt/period_counts/{_token(period)}", "building", "count", None
    for scenario, totals in payload["baseline"].items():
        for key in totals:
            yield f"/baseline/{scenario}/{key}", "dataset_aggregate", "GWh/a", scenario
    for setting, summary in payload["b2"].items():
        yield f"/b2/{setting}/unsupported_lookup_building_draws", "dataset_aggregate", "building-draws", None
        for scenario, stats in summary["scenarios"].items():
            for stat in stats:
                yield f"/b2/{setting}/scenarios/{scenario}/{stat}", "dataset_aggregate", "GWh/a", scenario


def _check_lineage(payload):
    provenance = payload["provenance"]
    manifest = payload["source_manifest"]

    def check_source(source):
        entry = manifest.get(source["role"])
        if entry is None or entry["sha256"] != source["sha256"]:
            raise ValueError("Lineage source does not match the run manifest")

    for path, entry in provenance.items():
        if entry["field"]["pointer"] != path or path.startswith("/provenance/") or path == "/provenance":
            raise ValueError("Invalid provenance field key")
        _resolve_reference(payload, entry["field"])
        for dependency in entry["depends_on"]:
            _resolve_reference(payload, dependency)
            if dependency["pointer"] not in provenance:
                raise ValueError("Lineage dependency has no provenance entry")
        for source in entry["sources"]:
            check_source(source)

    for row in payload["buildings"]:
        for evidence in row["retained_evidence"]:
            check_source(evidence["source"])
            if evidence["source"]["role"] != "evidence_points" or evidence["source"]["row"] is None:
                raise ValueError("Retained point has no evidence source row")

    visited, active = set(), set()

    def has_source(path):
        if path in active:
            raise ValueError("Cyclic snapshot provenance")
        if path not in visited:
            active.add(path)
            line = provenance[path]
            for ref in line["depends_on"]:
                has_source(ref["pointer"])
            if not line["sources"] and not line["depends_on"]:
                raise ValueError("Snapshot provenance has no source or calculation lineage")
            active.remove(path)
            visited.add(path)

    for pointer, scope, unit, scenario in _numeric_fields(payload):
        value = resolve_pointer(payload, pointer)
        if isinstance(value, float) and not isfinite(value):
            raise ValueError("Nonfinite snapshot result")
        line = provenance.get(pointer)
        if line is None or (line["scope"], line["unit"], line["scenario"]) != (scope, unit, scenario):
            raise ValueError(f"Missing or incompatible numeric provenance: {pointer}")
    for path in provenance:
        has_source(path)


def _check_population(payload):
    buildings = payload["buildings"]
    if len({row["building_id"] for row in buildings}) != len(buildings):
        raise ValueError("Duplicate building identity")
    contributors, excluded = [], []
    for row in buildings:
        expected_nulls = {key: row["status"] for key in (_AREA, *_MODELS) if row[key] is None}
        if row["null_reasons"] != expected_nulls:
            raise ValueError("Building null reasons do not match the result")
        if (row[_AREA] is None) != (row["status"] == "missing_floor"):
            raise ValueError("Floor-area eligibility does not match building status")
        if (row["b0_mwh_a"] is None) != (row["b1_mwh_a"] is None):
            raise ValueError("B0 and B1 availability differ")
        if (row["status"] == "calculated") != (row["b0_mwh_a"] is not None):
            raise ValueError("Building result does not match its status")
        if row["b0_mwh_a"] is None:
            excluded.append({"building_id": row["building_id"], "reason": row["status"]})
        else:
            contributors.append(row["building_id"])
        if [item["point_id"] for item in row["retained_evidence"]] != row["point_ids"]:
            raise ValueError("Retained point lineage does not match engine point IDs")
        fallback = row["fallback_attempt"]
        if fallback is None:
            if row["assignment_route"] in ("statistical_fallback", "unmatched"):
                raise ValueError("Unmatched input is missing a fallback attempt")
            continue
        applied = fallback["outcome"] == "applied"
        if row["assignment_route"] != ("statistical_fallback" if applied else "unmatched"):
            raise ValueError("Fallback outcome and engine route disagree")
        if any((fallback[field] is not None) != applied for field in ("selected_period", "selected_size")):
            raise ValueError("Selected archetype does not match fallback availability")
        counts = fallback["period_counts"]
        if (counts is None) != (fallback["outcome"] == "cell_not_found"):
            raise ValueError("Fallback grid coverage and period counts disagree")
        if applied and fallback["selected_period"] not in counts:
            raise ValueError("Applied fallback lacks its selected period count")
        if fallback["reason_code"] != ("dominant_period_selected" if applied else fallback["outcome"]):
            raise ValueError("Fallback reason and outcome disagree")

    statuses = Counter(row["status"] for row in buildings)
    val = payload["validation"]
    if (payload["population"]["contributors"] != contributors or payload["population"]["excluded"] != excluded
            or payload["eligible_buildings"] != len(contributors) or payload["excluded_buildings"] != len(excluded)
            or val["accepted_buildings"] != len(buildings)
            or payload["status_counts"] != {status: statuses[status] for status in _STATUSES}
            or sum(statuses[status] for status in _STATUSES) != len(buildings)):
        raise ValueError("Snapshot populations do not reconcile with the engine results")


def validate_user_snapshot(payload):
    """Validate schema, revision reconciliation, populations and local lineage."""
    _VALIDATOR.validate(payload)
    dataset = payload["dataset"]
    synthetic = dataset["is_synthetic"]
    if synthetic != (dataset["dataset_kind"] == "synthetic_test_only"):
        raise ValueError("Dataset kind and synthetic flag disagree")
    if synthetic != (payload["spatial"]["geometry_attestation"]["method"] == "generated_test_rectangles"):
        raise ValueError("Geometry attestation and dataset kind disagree")
    manifest = payload["source_manifest"]
    if payload["spatial"]["fallback_grid"]["counts_supplied"] != ("grid_counts" in manifest):
        raise ValueError("Grid availability and source manifest disagree")
    revision = source_revision({role: entry["sha256"] for role, entry in manifest.items()})
    validation = payload["validation"]
    warnings = sum(issue["severity"] == "warning" for issue in validation["issues"])
    if (payload["input_revision"] != revision or validation["revision"] != revision
            or validation["warning_count"] != warnings
            or any(issue["severity"] == "error" for issue in validation["issues"])
            or validation["warning_acknowledgement_revision"] != (revision if warnings else None)):
        raise ValueError("Manifest revision or warning acknowledgement mismatch")
    _check_population(payload)
    _check_lineage(payload)


@dataclass(frozen=True)
class EvidenceSnapshot:
    """Immutable JSON bytes; returned dictionaries and values are independent copies."""

    _payload: bytes = field(repr=False)

    def __post_init__(self):
        if type(self._payload) is not bytes:
            raise TypeError("Snapshot storage requires immutable bytes")
        validate_user_snapshot(self.to_dict())

    @classmethod
    def from_dict(cls, payload):
        return cls(json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"))

    def to_dict(self):
        return json.loads(self._payload)

    def resolve(self, reference):
        """Resolve a local field reference only against its originating run."""
        return _resolve_reference(self.to_dict(), reference)


def build_user_snapshot(run, report, capture, *, dataset_id, acknowledgement):
    """Capture a successful existing engine run without rerunning calculations."""
    dataset = run.dataset
    manifest = {}
    for role, digest in capture.hashes.items():
        meta = dataset.source_metadata.get(role, {})
        manifest[role] = {"sha256": digest, **{key: meta.get(key) for key in ("source", "version", "permission")}}
    payload = {
        "schema_version": VERSION,
        "snapshot_type": "user_data_run_audit",
        "run_id": str(uuid4()),
        "input_revision": run.revision,
        "dataset": {
            "dataset_id": str(dataset_id), "label": dataset.dataset_id, "dataset_kind": dataset.dataset_kind,
            "is_synthetic": dataset.is_synthetic, "analysis_crs": dataset.analysis_crs,
            "seed": dataset.seed, "draws": dataset.draws,
            "scenario_definitions": {name: dataset.scenario_definitions[name] for name in _SCENARIOS},
            "taxonomy": {"periods": dataset.periods, "sizes": dataset.sizes},
            "reference_intensity": {key: dataset.reference_metadata[key] for key in
                                    ("unit", "energy_basis", "area_denominator", "area_basis_evidence")},
        },
        "source_manifest": manifest,
        "spatial": {
            "coordinate_unit": "m", "coverage_scope": "submitted_dataset_only", "reprojected": False,
            "geometry_attestation": {key: dataset.geometry_attestation[key] for key in
                                     ("method", "source_reference", "support", "uses_polygon_envelopes")},
            "fallback_grid": {"cell_width_m": FALLBACK_CELL_M, "origin_m": [0, 0],
                              "index_convention": "floor_half_open", "counts_supplied": "grid_counts" in manifest},
            "grouping_grid": {"cell_width_m": DEPENDENCE_BLOCK_M, "origin_m": [0, 0], "index_convention": "floor_half_open"},
        },
        "validation": {
            "revision": report.revision, "accepted_buildings": report.accepted_buildings,
            "warning_count": report.warnings, "blocking_errors": report.blocking_errors,
            "warning_acknowledgement_revision": acknowledgement if report.warnings else None,
            "issues": [asdict(issue) for issue in report.issues],
        },
        "buildings": [],
        "status_counts": run.status_counts, "eligible_buildings": run.eligible_buildings,
        "excluded_buildings": run.excluded_buildings,
        "population": {"contributors": [], "excluded": []},
        "baseline": run.baseline, "b2_scope": run.b2_scope, "building_level_quantiles_available": False,
        "b2": run.b2, "provenance": {}, "limitations": run.limitations,
    }
    for row in run.buildings:
        identifier = row["building_id"]
        payload["buildings"].append({
            **row, "fallback_attempt": capture.fallback_attempts[identifier],
            "retained_evidence": [{"point_id": point, "source": asdict(capture.point_sources[point])}
                                  for point in row["point_ids"]],
            "null_reasons": {key: row["status"] for key in (_AREA, *_MODELS) if row[key] is None},
        })
        if row["b0_mwh_a"] is None:
            payload["population"]["excluded"].append({"building_id": identifier, "reason": row["status"]})
        else:
            payload["population"]["contributors"].append(identifier)
    _build_lineage(payload, run, capture)
    return EvidenceSnapshot.from_dict(payload)


def _build_lineage(payload, run, capture):
    provenance = payload["provenance"]
    expected = {path: (scope, unit, scenario) for path, scope, unit, scenario in _numeric_fields(payload)}

    def add(path, rule, engine_ref, *, sources=(), dependencies=(), candidates=(), scope="run", unit=None, scenario=None):
        scope, unit, scenario = expected.get(path, (scope, unit, scenario))
        provenance[path] = {
            "field": _reference(payload, path), "scope": scope, "unit": unit, "scenario": scenario,
            "rule": rule, "engine_ref": engine_ref, "sources": [asdict(item) for item in sources],
            "depends_on": [_reference(payload, item) for item in dependencies], "candidates": candidates,
        }

    for path, entry in run.provenance.items():
        scope = "building" if path.startswith("/buildings/") else "dataset_aggregate" if path == "/b2" else "run"
        dependencies = entry.depends_on
        if path == "/b2":
            dependencies += ("/spatial/grouping_grid/cell_width_m",)
        add(path, entry.rule, entry.engine_ref, sources=entry.sources, dependencies=dependencies,
            candidates=entry.candidates, scope=scope, unit=entry.unit, scenario=entry.scenario)
    manifest = SourceField("manifest", capture.hashes["manifest"], None, "dataset_manifest", "run_metadata")
    statuses = tuple(f"/buildings/{i}/status" for i, _ in enumerate(payload["buildings"]))
    for field in ("accepted_buildings", "warning_count", "blocking_errors"):
        add(f"/validation/{field}", "Count from the validated report for this input revision.",
            "product_app.ingestion:run_csv_pilot", sources=(manifest,), dependencies=statuses)
    for grid, method in (("fallback_grid", "src/heat_demand.py:FALLBACK_CELL_M"),
                         ("grouping_grid", "src/uncertainty.py:DEPENDENCE_BLOCK_M")):
        add(f"/spatial/{grid}/cell_width_m", "Use the fixed engine grid in the confirmed analysis CRS.",
            method, sources=(manifest,), dependencies=("/dataset/analysis_crs",))
    for index, row in enumerate(payload["buildings"]):
        base = f"/buildings/{index}"
        route_path = f"{base}/assignment_route"
        add(f"{base}/nearest_cross_owner_flag", "Owner-conflict flag from the original matching result.",
            "src/matching.py:assign_building", dependencies=(route_path,), scope="building")
        attempt = row["fallback_attempt"]
        if attempt is None:
            continue
        path = f"{base}/fallback_attempt"
        cell = tuple(attempt["cell_index"])
        add(f"{path}/outcome", "Captured matching and grid fallback outcome.",
            "product_app.ingestion.snapshot_capture:SnapshotCapture.capture_assignment",
            sources=capture.grid_sources.get(cell, ()), dependencies=(route_path,), scope="building")
        add(f"{path}/reason_code", "Typed decision derived from captured preflight inputs and result.",
            "product_app.ingestion.snapshot_capture:SnapshotCapture.capture_assignment",
            dependencies=(f"{path}/outcome",), scope="building")
        add(f"{path}/matching_reason", "Reason code from the original unmatched assignment.",
            "src/matching.py:assign_building", dependencies=(route_path,), scope="building")
        for axis in (0, 1):
            add(f"{path}/cell_index/{axis}", "Index of the engine's building centroid.",
                "src/matching.py:cell_index", dependencies=(route_path, "/spatial/fallback_grid/cell_width_m"))
        for period in attempt["period_counts"] or {}:
            count = capture.grid_count_sources[(cell, period)]
            add(f"{path}/period_counts/{_token(period)}", "Count read from the preflight cell for this period.",
                "src/heat_demand.py:dominant_period", sources=(count,), dependencies=(f"{path}/outcome",))
