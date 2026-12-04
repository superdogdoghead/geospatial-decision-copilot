"""Inspect, validate and run the local CSV pilot independently of the synthetic Demo."""

from dataclasses import dataclass
from pathlib import Path

from .csv_reader import INTEGER, REAL, parse_table, read_sources
from .engine_bridge import execute, preflight
from .models import PilotOutcome, ValidationReport
from .normalizer import normalize


@dataclass(frozen=True)
class FileInspection:
    role: str
    sha256: str
    records: int
    columns: tuple[str, ...]
    missing: dict[str, int]
    types: dict[str, str]
    preview: tuple[dict[str, str], ...]


@dataclass(frozen=True)
class PilotSummary:
    total: int
    eligible: int
    missing_floor: int
    unresolved: int
    baseline_pairs_required: int
    baseline_pairs_covered: int
    grid_cells: int
    seed: int
    draws: int
    is_synthetic: bool


@dataclass(frozen=True)
class PrototypeLimits:
    buildings: int
    points: int
    draws: int
    supporting_rows: int


def inspect_csv_pilot(directory):
    """Reuse the canonical parser and return bounded previews, without engine work."""
    sources, failures, revision = read_sources(Path(directory))
    report = ValidationReport(revision)
    for role, message in failures:
        if role != "manifest":
            report.add("INPUT_FILE_UNAVAILABLE", role, "file", message, "Choose the required CSV file.")
    result = []
    for role, source in sources.items():
        if role == "manifest":
            continue
        columns, rows = parse_table(source, report, is_synthetic=None)
        missing, types = {}, {}
        for column in columns:
            values = [row[column] for _, row in rows if row[column] != ""]
            missing[column] = len(rows) - len(values)
            if not values:
                inferred = "missing"
            elif column in ("building_id", "point_id"):
                inferred = "text ID"
            elif all(INTEGER.fullmatch(value) for value in values):
                inferred = "integer"
            elif all(REAL.fullmatch(value) for value in values):
                inferred = "number"
            else:
                inferred = "text / mixed"
            types[column] = inferred
        preview = tuple({column: value[:100] for column, value in row.items()} for _, row in rows[:5])
        result.append(FileInspection(role, source.sha256, len(rows), tuple(columns), missing, types, preview))
    return report, tuple(result)


def _prepare(directory, limits, expected_revision, *, capture=None):
    sources, failures, revision = read_sources(Path(directory))
    report = ValidationReport(revision)
    for role, message in failures:
        report.add("INPUT_FILE_UNAVAILABLE", role, "file", message, "Provide the readable canonical input file.")
    if expected_revision is not None and revision != expected_revision:
        report.add("VALIDATION_REVISION_CHANGED", "manifest", "revision", "Input bytes differ from the validated revision.",
                   "Inspect and validate the current inputs again.")
    if report.blocking_errors:
        return report, None, (), {}
    inputs = normalize(sources, report)
    if inputs is None:
        return report, None, (), {}
    if limits is not None:
        for role, size, cap in (
            ("buildings", len(inputs.buildings), limits.buildings),
            ("evidence_points", len(inputs.evidence), limits.points),
            ("manifest", inputs.metadata.draws, limits.draws),
            ("grid_counts", len(inputs.grid), limits.supporting_rows),
            ("reference_intensities", len(inputs.intensities), limits.supporting_rows),
            ("year_weights", len(inputs.year_weights), limits.supporting_rows),
        ):
            if size > cap:
                report.add("PROTOTYPE_WORKLOAD_LIMIT", role, "draws" if role == "manifest" else "records",
                           f"{size} exceeds the local prototype limit of {cap}.",
                           "Reduce the local test workload and validate again.")
    if report.blocking_errors:
        return report, None, (), {}
    if capture is not None:
        capture.bind_inputs(sources, inputs)
    estimates, lookup = preflight(inputs, report, capture=capture)
    return report, inputs, estimates, lookup


def validate_csv_pilot(directory, *, limits=None):
    """Return the quality report and a calculation preview, without running B2."""
    report, inputs, estimates, lookup = _prepare(directory, limits, None)
    if inputs is None:
        return report, None
    status = [estimate.status for estimate in estimates]
    pairs = {
        pair for estimate in estimates if estimate.building.storeys is not None for pair in estimate.archetypes
    }
    meta = inputs.metadata
    return report, PilotSummary(
        len(inputs.buildings), status.count("calculated"), status.count("missing_floor"),
        status.count("unresolved"), len(pairs), len(pairs.intersection(lookup)),
        len({row.cell for row in inputs.grid}), meta.seed, meta.draws, meta.is_synthetic,
    )


def run_csv_pilot(directory, *, acknowledged_revision=None, expected_revision=None, limits=None, dataset_id=None):
    """Validate current bytes and run only when no blocking issues remain.

    Review any warnings and repeat the call with the returned revision to
    acknowledge them. Changed input bytes invalidate an earlier acknowledgement.
    Supply a workspace dataset_id to capture a local Evidence Snapshot.
    """
    capture = None
    if dataset_id is not None:
        from .snapshot_capture import SnapshotCapture

        capture = SnapshotCapture()
    report, inputs, estimates, lookup = _prepare(directory, limits, expected_revision, capture=capture)
    revision = report.revision
    if report.blocking_errors:
        return PilotOutcome(report)
    wrong_revision = acknowledged_revision is not None and acknowledged_revision != revision
    if wrong_revision:
        report.add("VALIDATION_REVISION_CHANGED", "manifest", "revision", "Inputs changed after acknowledgement.",
                   "Review the current validation report before running.", severity="warning")
    if report.warnings and acknowledged_revision != revision:
        return PilotOutcome(report, acknowledgement_required=True)
    run = execute(inputs, report, estimates, lookup)
    if run is None or capture is None:
        return PilotOutcome(report, run)
    from jsonschema.exceptions import ValidationError
    from product_app.user_snapshot import build_user_snapshot

    try:
        snapshot = build_user_snapshot(run, report, capture, dataset_id=dataset_id,
                                       acknowledgement=acknowledged_revision)
    except (ValidationError, ValueError):
        report.add("SNAPSHOT_INTEGRITY_INVALID", "manifest", "snapshot", "The local audit snapshot failed integrity checks.",
                   "Inspect and validate the run again before using its results.")
        return PilotOutcome(report)
    return PilotOutcome(report, run, snapshot=snapshot)
