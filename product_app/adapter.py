"""Expose a deterministic, traceable product view of the existing research engine."""

from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
import sys

from jsonschema import Draft202012Validator

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = "data/synthetic/demo.json"

# The research modules use sibling imports, as does their own test suite.
sys.path.insert(0, str(REPO_ROOT / "src"))
try:
    from demo import load_fixture, read_json
    from heat_demand import (
        FALLBACK_CELL_M, BuildingEstimate, aggregate_baseline, building_result,
        dominant_period, estimate_building,
    )
    from matching import Assignment, EvidencePoint, assign_building, audit_point_assignment, cell_index, point_owners
    from uncertainty import simulate
finally:
    sys.path.pop(0)

PROXIMITY_ROUTES = {"nearest_10m", "nearest_20m"}
PRIORITY_RANK = {"P1": 0, "P2": 1, "P3": 2}
FIRST_REVIEW_FLAGS = {"missing_floor", "unmatched", "missing_reference_intensity", "cross_owner_proximity"}
HEAT_RESULT_FIELDS = ("b0_mwh_a", "b1_mwh_a")
_SNAPSHOT_VALIDATOR = Draft202012Validator(
    read_json(Path(__file__).with_name("contracts") / "evidence_snapshot.schema.json")
)


@dataclass(frozen=True)
class _Record:
    fixture_row: int
    assignment: Assignment
    estimate: BuildingEstimate
    result: dict
    fallback_attempt: dict | None


@dataclass(frozen=True)
class _ProductContext:
    records: dict[str, _Record]
    points: dict[str, tuple[int, EvidencePoint]]
    owners: dict[str, tuple[str, ...]]
    grid_rows: dict[tuple[int, int], int]
    config_ref: str
    seed: int
    draws: int
    baseline: dict
    point_assignment_audit: dict
    b2: dict


def _fallback_attempt(assignment, estimate, grids):
    if assignment.route != "unmatched":
        return None

    cell = cell_index(estimate.building.centroid, FALLBACK_CELL_M)
    counts = grids.get(cell)
    selected_period = dominant_period(counts or {})
    if estimate.route == "statistical_fallback":
        if selected_period is None or estimate.archetypes != ((selected_period, estimate.building.fallback_size),):
            raise ValueError("Statistical fallback does not reconcile with the engine estimate")
        outcome = "applied"
    elif selected_period is not None:
        raise ValueError("Unapplied fallback has a dominant period in the engine grid")
    elif counts is None:
        outcome = "cell_not_found"
    elif not counts:
        outcome = "empty_period_counts"
    elif not any(counts.values()):
        outcome = "no_positive_period_counts"
    else:
        outcome = "tied_dominant_period"

    return {
        "attempted": True,
        "cell_index": list(cell),
        "outcome": outcome,
        "reason": estimate.reason,
        "period_counts": dict(counts) if counts is not None else None,
        "selected_period": selected_period,
    }


def load_product_context(config_path):
    """Load the demo config and run the engine once, retaining its provenance objects."""
    config_path = Path(config_path).resolve()
    config = read_json(config_path)
    fixture_path = (config_path.parent / config["input_file"]).resolve()
    if fixture_path != (REPO_ROOT / FIXTURE_PATH).resolve():
        raise ValueError(f"The product context requires the canonical fixture {FIXTURE_PATH}")
    seed, draws = config["seed"], config["draws"]
    if type(seed) is not int or type(draws) is not int or draws < 2:
        raise ValueError("Set an integer seed and at least two draws")

    buildings, points, grids, lookup = load_fixture(fixture_path)
    owners = point_owners(buildings, points)
    records = {}
    for index, building in enumerate(buildings):
        assignment = assign_building(building, points, owners)
        estimate = estimate_building(building, assignment, grids, lookup)
        records[building.building_id] = _Record(
            index, assignment, estimate, building_result(estimate),
            _fallback_attempt(assignment, estimate, grids),
        )
    estimates = [record.estimate for record in records.values()]
    config_ref = (
        config_path.relative_to(REPO_ROOT).as_posix()
        if config_path.is_relative_to(REPO_ROOT)
        else "supplied configuration"
    )
    return _ProductContext(
        records=records,
        points={point.point_id: (index, point) for index, point in enumerate(points)},
        owners=owners,
        grid_rows={cell: index for index, cell in enumerate(grids)},
        config_ref=config_ref,
        seed=seed,
        draws=draws,
        baseline=aggregate_baseline(estimates),
        point_assignment_audit=audit_point_assignment(buildings, points, owners),
        b2=simulate(estimates, lookup, seed, draws),
    )


def _evidence_flags(record):
    estimate = record.estimate
    conditions = (
        ("cross_owner_proximity", estimate.owner_conflict),
        ("proximity_assignment", estimate.route in PROXIMITY_ROUTES),
        ("multi_candidate", len(estimate.archetypes) > 1),
        ("statistical_fallback", estimate.route == "statistical_fallback"),
        ("unmatched", estimate.route == "unmatched"),
        ("missing_floor", estimate.status == "missing_floor"),
        ("missing_reference_intensity", estimate.status == "missing_baseline_intensity"),
    )
    return [flag for flag, present in conditions if present]


def _review_priority(flags):
    if FIRST_REVIEW_FLAGS.intersection(flags):
        return "P1"
    return "P2" if flags else "P3"


def _decision_impact(record):
    b0 = record.result["b0_mwh_a"]
    return {
        "floor_area_m2": record.result["floor_area_m2"],
        "existing_b0_mwh_a": None if b0 is None else b0["existing"],
        "interpretation": "raw_context_only_not_a_calibrated_impact_score",
    }


def _queue_sort_key(row):
    b0 = row["existing_b0_mwh_a"]
    descending_b0 = None if b0 is None else -b0
    return PRIORITY_RANK[row["review_priority"]], b0 is None, descending_b0, row["building_id"]


def build_evidence_queue(context):
    """Project and sort all records by review band, Existing B0 and building ID."""
    rows = []
    for record in context.records.values():
        estimate = record.estimate
        flags = _evidence_flags(record)
        impact = _decision_impact(record)
        rows.append({
            "building_id": estimate.building.building_id,
            "status": estimate.status,
            "assignment_route": estimate.route,
            "owner_conflict": estimate.owner_conflict,
            "candidate_count": len(estimate.archetypes),
            "fallback_outcome": record.fallback_attempt["outcome"] if record.fallback_attempt else None,
            "evidence_flags": flags,
            "review_priority": _review_priority(flags),
            "floor_area_m2": impact["floor_area_m2"],
            "existing_b0_mwh_a": impact["existing_b0_mwh_a"],
        })
    return sorted(rows, key=_queue_sort_key)


def _uncertainty_drivers(record):
    estimate = record.estimate
    building = estimate.building
    row = f"{FIXTURE_PATH}#/buildings/{record.fixture_row}"
    drivers = []
    if len(estimate.archetypes) > 1:
        drivers.append(("Multiple joint construction-period and size candidates.",
                        "python_engine", "src/heat_demand.py:estimate_building"))
    if building.year_weights:
        drivers.append(("Supplied construction-period probabilities.",
                        "synthetic_fixture", f"{row}/year_options"))
    if building.accepted_size is not None:
        drivers.append((f"Supplied B2 size alternative: {building.accepted_size}.",
                        "synthetic_fixture", f"{row}/accepted_size"))
    if estimate.route == "statistical_fallback":
        drivers.append(("Construction-period evidence comes from a synthetic aggregate fallback.",
                        "adapter_join", "product_app/adapter.py:_fallback_attempt"))
    return drivers


def _selected_points(context, record):
    points = []
    for point_id in record.estimate.point_ids:
        _, point = context.points[point_id]
        period, size = point.archetype
        points.append({
            "point_id": point_id,
            "xy_m": list(point.xy),
            "period": period,
            "size": size,
            "owner_building_ids": list(context.owners[point_id]),
        })
    return points


def _token(value):
    return str(value).replace("~", "~0").replace("/", "~1")


def _field_provenance(context, record, obj, drivers):
    provenance = []

    def add(path, source_kind, source_ref, method_note):
        provenance.append({
            "field_path": path,
            "source_kind": source_kind,
            "source_ref": source_ref,
            "method_note": method_note,
        })

    estimate_ref = "src/heat_demand.py:estimate_building"
    result_ref = "src/heat_demand.py:building_result"
    attempt_ref = "product_app/adapter.py:_fallback_attempt"
    building_row = f"{FIXTURE_PATH}#/buildings/{record.fixture_row}"
    add("/object/building_id", "synthetic_fixture", f"{building_row}/id", "Fixture building identifier.")
    for field in ("status", "assignment/route", "assignment/reason", "assignment/point_ids",
                  "assignment/owner_conflict", "archetypes"):
        add(f"/object/{field}", "python_engine", estimate_ref, "Retained engine outcome and lineage.")
    add("/object/floor_area_m2", "python_engine", "src/matching.py:Footprint.floor_area_m2",
        "Floor-area proxy in m². Missing storey information yields null.")
    for result_field in HEAT_RESULT_FIELDS:
        path = f"/object/results/{result_field}"
        add(path, "python_engine", result_ref, "Selected-building scenario results in MWh/a or null.")
        for scenario in obj["results"][result_field] or {}:
            add(f"{path}/{scenario}", "python_engine", result_ref, "Scenario demand in MWh/a.")

    add("/object/evidence_points", "adapter_join", "product_app/adapter.py:_selected_points",
        "Join retained point identifiers to the fixture and geometric owners.")
    for index, point in enumerate(obj["evidence_points"]):
        row, _ = context.points[point["point_id"]]
        source = f"{FIXTURE_PATH}#/evidence_points/{row}"
        path = f"/object/evidence_points/{index}"
        for field, source_field in (("point_id", "id"), ("xy_m", "xy_m"), ("period", "period"), ("size", "size")):
            add(f"{path}/{field}", "synthetic_fixture", f"{source}/{source_field}", "Retained point attribute.")
        for axis in range(len(point["xy_m"])):
            add(f"{path}/xy_m/{axis}", "synthetic_fixture", f"{source}/xy_m/{axis}", "Local coordinate in metres.")
        add(f"{path}/owner_building_ids", "python_engine", "src/matching.py:point_owners",
            "Strict interior geometric owners. An empty list indicates no containing footprint.")

    add("/object/fallback_attempt", "adapter_join", attempt_ref,
        f"Raw assignment route: {record.assignment.route}. Only unmatched routes attempt fallback.")
    add("/object/statistical_fallback", "adapter_join", attempt_ref, "Only populated when the fallback applied.")
    attempt = obj["fallback_attempt"]
    if attempt is not None:
        cell = tuple(attempt["cell_index"])
        grid_index = context.grid_rows.get(cell)
        grid_ref = f"{FIXTURE_PATH}#/cells_1km"
        counts_ref = grid_ref if grid_index is None else f"{grid_ref}/{grid_index}/period_counts"
        attempt_path = "/object/fallback_attempt"
        add(f"{attempt_path}/attempted", "python_engine", estimate_ref, "Raw unmatched route invokes the grid fallback.")
        add(f"{attempt_path}/outcome", "adapter_join", attempt_ref, "Distinguishes the applied route and grid failure cases.")
        add(f"{attempt_path}/reason", "python_engine", estimate_ref, "Unedited engine match note, including its suffix if present.")
        add(f"{attempt_path}/selected_period", "python_engine", "src/heat_demand.py:dominant_period",
            "Period from the engine fallback rule, or null if the rule cannot select one.")
        fallback_paths = [attempt_path]
        if obj["statistical_fallback"] is not None:
            success_path = "/object/statistical_fallback"
            fallback_paths.append(success_path)
            add(f"{success_path}/selected_period", "python_engine", estimate_ref, "Period retained in the applied archetype.")
            add(f"{success_path}/fallback_size", "synthetic_fixture", f"{building_row}/fallback_size", "Supplied size assumption.")
        for path in fallback_paths:
            add(f"{path}/cell_index", "python_engine", "src/matching.py:cell_index", "Index of the building centroid's 1 km cell.")
            for axis in range(len(cell)):
                add(f"{path}/cell_index/{axis}", "python_engine", "src/matching.py:cell_index", "Centroid cell coordinate.")
            add(f"{path}/period_counts", "synthetic_fixture", counts_ref, "Grid counts, null only if the cell is absent.")
            for period in attempt["period_counts"] or {}:
                key = _token(period)
                add(f"{path}/period_counts/{key}", "synthetic_fixture", f"{counts_ref}/{key}", "Fictional aggregate period count.")

    add("/object/risk/evidence_flags", "adapter_join", "product_app/adapter.py:_evidence_flags",
        "Flags follow the final route, status, owner conflict and retained candidates.")
    for index, flag in enumerate(obj["risk"]["evidence_flags"]):
        add(f"/object/risk/evidence_flags/{index}", "adapter_join", "product_app/adapter.py:_evidence_flags",
            f"The {flag} rule applies to the engine record.")
    add("/object/risk/review_priority", "adapter_join", "product_app/adapter.py:_review_priority",
        "Frozen review bands use P1 precedence. They express triage only.")
    add("/object/risk/uncertainty_drivers", "adapter_join", "product_app/adapter.py:_uncertainty_drivers",
        "Represented drivers come from the fixture or the retained engine candidates.")
    for index, (_, source_kind, source_ref) in enumerate(drivers):
        add(f"/object/risk/uncertainty_drivers/{index}", source_kind, source_ref, "Source for the stated driver.")
    add("/object/risk/decision_impact/floor_area_m2", "python_engine", "src/matching.py:Footprint.floor_area_m2",
        "Copy the nullable area proxy in m².")
    add("/object/risk/decision_impact/existing_b0_mwh_a", "python_engine", result_ref, "Copy the nullable Existing B0 in MWh/a.")
    add("/object/risk/building_level_b2_available", "python_engine", "src/uncertainty.py:simulate",
        "The simulation returns aggregate summaries.")

    aggregate = "/aggregate_uncertainty_context"
    for field in ("seed", "draws"):
        add(f"{aggregate}/{field}", "python_engine", "src/demo.py:read_json",
            f"Value read from {context.config_ref}#/{field}.")
    add(f"{aggregate}/b2", "python_engine", "src/uncertainty.py:simulate", "Aggregate simulation for the full fixture.")
    for setting, summary in context.b2.items():
        path = f"{aggregate}/b2/{setting}"
        add(f"{path}/unsupported_lookup_building_draws", "python_engine", "src/uncertainty.py:simulate",
            "Aggregate count of unsupported lookup building-draws.")
        for scenario, statistics in summary["scenarios"].items():
            for statistic in statistics:
                add(f"{path}/scenarios/{scenario}/{statistic}", "python_engine", "src/uncertainty.py:summarise",
                    "Aggregate simulation statistic in GWh/a.")
    return provenance


def build_snapshot(context, building_id):
    """Return a fresh JSON-compatible snapshot for a building ID in the context."""
    record = context.records[building_id]
    estimate, result = record.estimate, record.result
    attempt = deepcopy(record.fallback_attempt)
    fallback = None
    if attempt is not None and attempt["outcome"] == "applied":
        fallback = {
            "cell_index": list(attempt["cell_index"]),
            "period_counts": dict(attempt["period_counts"]),
            "selected_period": attempt["selected_period"],
            "fallback_size": estimate.building.fallback_size,
            "interpretation": "synthetic_aggregate_fallback_not_measured_building_evidence",
        }

    flags = _evidence_flags(record)
    drivers = _uncertainty_drivers(record)
    obj = {
        "building_id": building_id,
        "status": result["status"],
        "assignment": {
            "route": estimate.route,
            "reason": estimate.reason,
            "point_ids": list(estimate.point_ids),
            "owner_conflict": estimate.owner_conflict,
        },
        "floor_area_m2": result["floor_area_m2"],
        "archetypes": [{"period": period, "size": size} for period, size in estimate.archetypes],
        "results": {field: deepcopy(result[field]) for field in HEAT_RESULT_FIELDS},
        "evidence_points": _selected_points(context, record),
        "statistical_fallback": fallback,
        "fallback_attempt": attempt,
        "risk": {
            "evidence_flags": flags,
            "uncertainty_drivers": [description for description, _, _ in drivers],
            "building_level_b2_available": False,
            "review_priority": _review_priority(flags),
            "decision_impact": _decision_impact(record),
        },
    }
    obj["field_provenance"] = _field_provenance(context, record, obj, drivers)
    snapshot = {
        "schema_version": "1.1.0",
        "snapshot_type": "selected_object_read_only",
        "dataset": {
            "label": "synthetic demonstration",
            "synthetic": True,
            "fixture_path": FIXTURE_PATH,
            "coordinate_system": "synthetic_local_metres",
            "real_flensburg_calculation": False,
        },
        "engine": {
            "numeric_authority": "python_deterministic_engine",
            "entrypoint": "src/demo.py:run_demo",
            "modules": ["src/matching.py", "src/heat_demand.py", "src/uncertainty.py"],
        },
        "object": obj,
        "aggregate_uncertainty_context": {
            "scope": "city_aggregate",
            "seed": context.seed,
            "draws": context.draws,
            "building_level_quantiles_available": False,
            "interpretation": "synthetic_aggregate_simulation_quantiles_not_confidence_intervals",
            "b2": deepcopy(context.b2),
        },
        "prohibited_inferences": [
            "real_flensburg_building_result",
            "building_level_b2_percentiles",
            "measured_building_attribute_from_statistical_fallback",
            "district_heating_connection_or_access_status",
        ],
    }
    _SNAPSHOT_VALIDATOR.validate(snapshot)
    return snapshot


def build_all_snapshots(context):
    """Return all snapshots in fixture order, using the shared engine context."""
    return [build_snapshot(context, building_id) for building_id in context.records]
