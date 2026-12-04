"""In-memory use of the existing rectangle research primitives."""

from collections import Counter, defaultdict
from math import isfinite

from .models import UserDataRunResult
from .provenance import collect_provenance
from .research import (
    FALLBACK_CELL_M, EvidencePoint, Footprint, aggregate_baseline, assign_building,
    building_result, cell_index, dominant_period, estimate_building, point_owners,
    probability_thresholds, simulate,
)


def preflight(inputs, report, *, capture=None):
    grids = {}
    for item in inputs.grid:
        grids.setdefault(item.cell, {})[item.period] = item.count
    lookup = {item.pair: item.values for item in inputs.intensities}
    weights = defaultdict(list)
    for item in inputs.year_weights:
        weights[item.building_id].append(item)
    footprints = [
        Footprint(item.id, item.bounds, item.storeys, item.fallback_size,
                  tuple((weight.period, weight.probability) for weight in weights[item.id]), item.accepted_size)
        for item in inputs.buildings
    ]
    points = [EvidencePoint(item.id, item.xy, item.archetype) for item in inputs.evidence]
    owners = point_owners(footprints, points)

    estimates = []
    for item, building in zip(inputs.buildings, footprints):
        source = item.fields["building_id"]

        def issue(code, field, message, correction, *, severity="error", anchor=source):
            report.add(code, anchor.role, field, message, correction, row=anchor.row, record_id=item.id, severity=severity)

        assignment = assign_building(building, points, owners)
        if assignment.route == "unmatched" and item.fallback_size is None:
            cell = cell_index(building.centroid, FALLBACK_CELL_M)
            if dominant_period(grids.get(cell, {})) is not None:
                issue("FALLBACK_SIZE_REQUIRED", "fallback_size", "Grid fallback can select a period for this building.",
                      "Supply a trusted size for the applicable fallback.", anchor=item.fields.get("fallback_size", source))
                continue

        # Validate B2 metadata even when this record will not contribute heat.
        if len(assignment.points) > 1 and (building.year_weights or building.accepted_size is not None):
            issue("B2_CANDIDATE_OPTIONS_CONFLICT", "year_weights/accepted_size",
                  "Multiple retained tuples cannot be combined with separate B2 options.",
                  "Resolve the conflict using the source evidence.",
                  anchor=weights[item.id][0].fields[-1] if building.year_weights else item.fields["accepted_size"])
        if building.year_weights:
            try:
                probability_thresholds(building.year_weights)
            except ValueError as exc:
                issue("B2_YEAR_WEIGHTS_INVALID", "probability", str(exc),
                      "Provide distinct positive weights that sum to one.", anchor=weights[item.id][0].fields[-1])

        try:
            estimate = estimate_building(building, assignment, grids, lookup)
            area = estimate.building.floor_area_m2
            if (area is not None and not isfinite(area)) or (
                estimate.b0_mwh is not None and not all(map(isfinite, estimate.b0_mwh))
            ):
                raise ValueError("Nonfinite engine output")
        except (OverflowError, ValueError):
            issue("ENGINE_CALCULATION_INVALID", "bounds/storeys/intensities", "Engine inputs exceed a finite calculation range.",
                  "Check the coordinate span, storeys and intensity values.")
            continue

        if estimate.status == "unresolved":
            issue("EVIDENCE_UNRESOLVED", "evidence", "No usable spatial or fallback evidence; demand remains null.",
                  "Supply trusted evidence or acknowledge this exclusion.", severity="warning")
        elif estimate.status == "missing_baseline_intensity":
            absent = [f"{period}/{size}" for period, size in estimate.archetypes if (period, size) not in lookup]
            issue("BASELINE_INTENSITY_MISSING", "period/size", "Missing three-scenario baseline pair(s): " + ", ".join(absent),
                  "Supply the authorized complete rows for the eligible building.")
        if capture is not None:
            capture.capture_assignment(building, assignment, estimate, grids)
        estimates.append(estimate)

    if not report.blocking_errors and not any(item.b0_mwh is not None for item in estimates):
        report.add("NO_VALID_B0_CONTRIBUTORS", "buildings", "b0_mwh_a", "No valid B0 contributor is available for B2.",
                   "Resolve missing floor, evidence or reference inputs before running.")
    return estimates, lookup


def execute(inputs, report, estimates, lookup):
    metadata = inputs.metadata
    try:
        baseline = aggregate_baseline(estimates)
        b2 = simulate(estimates, lookup, metadata.seed, metadata.draws)
        if not all(isfinite(value) for setting in b2.values() for stats in setting["scenarios"].values()
                   for value in stats.values()) or not all(isfinite(value) for stats in baseline.values() for value in stats.values()):
            raise ValueError("Nonfinite aggregate")
    except (OverflowError, ValueError):
        report.add("ENGINE_AGGREGATE_INVALID", "manifest", "simulation", "The engine could not produce finite aggregate results.",
                   "Check the source inputs and run settings.")
        return None

    eligible = sum(estimate.b0_mwh is not None for estimate in estimates)
    status_counts = dict(Counter(estimate.status for estimate in estimates))
    for status in ("calculated", "missing_floor", "unresolved"):
        status_counts.setdefault(status, 0)
    return UserDataRunResult(
        metadata, report.revision, [building_result(estimate) for estimate in estimates],
        status_counts, eligible, len(estimates) - eligible,
        baseline, b2, "dataset_aggregate",
        (
            "Floor area is a rectangular footprint × storeys proxy.",
            "B2 describes only the dataset's calculated contributors and has no building-level quantiles.",
            "B2 is conditional simulation output. Unsupported alternatives use B0 and are counted.",
            "The CRS area-of-use check does not establish a projection distortion tolerance.",
        ),
        collect_provenance(inputs, estimates, baseline, b2),
    )
