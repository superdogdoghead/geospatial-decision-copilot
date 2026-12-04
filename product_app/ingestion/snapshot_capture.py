"""Capture the actual matching handoff without changing the research engine."""

from collections import defaultdict
from dataclasses import dataclass, field

from .models import SourceField
from .research import FALLBACK_CELL_M, cell_index, dominant_period


@dataclass
class SnapshotCapture:
    hashes: dict[str, str] = field(default_factory=dict)
    point_sources: dict[str, SourceField] = field(default_factory=dict)
    grid_sources: dict[tuple[int, int], list[SourceField]] = field(default_factory=lambda: defaultdict(list))
    grid_count_sources: dict[tuple[tuple[int, int], str], SourceField] = field(default_factory=dict)
    fallback_attempts: dict[str, dict | None] = field(default_factory=dict)

    def bind_inputs(self, sources, inputs):
        self.hashes = {role: source.sha256 for role, source in sources.items()}
        self.point_sources = {point.id: point.fields[0] for point in inputs.evidence}
        for row in inputs.grid:
            self.grid_sources[row.cell].extend(row.fields)
            self.grid_count_sources[(row.cell, row.period)] = row.fields[-1]

    def capture_assignment(self, building, assignment, estimate, grids):
        self.fallback_attempts[building.building_id] = None
        if assignment.route != "unmatched":
            return

        cell = cell_index(building.centroid, FALLBACK_CELL_M)
        counts = grids.get(cell)
        selected = dominant_period(counts or {})
        if estimate.route == "statistical_fallback" and selected is not None:
            outcome, reason = "applied", "dominant_period_selected"
            selected = estimate.archetypes[0][0]
        else:
            if counts is None:
                outcome = "cell_not_found"
            elif not counts:
                outcome = "empty_period_counts"
            elif not any(counts.values()):
                outcome = "no_positive_period_counts"
            elif selected is None:
                outcome = "tied_dominant_period"
            else:
                outcome = "unavailable"
            reason = outcome
            selected = None

        self.fallback_attempts[building.building_id] = {
            "cell_index": list(cell),
            "outcome": outcome,
            "reason_code": reason,
            "matching_reason": assignment.reason,
            "engine_note": estimate.reason,
            "period_counts": None if counts is None else dict(counts),
            "selected_period": selected,
            "selected_size": estimate.archetypes[0][1] if outcome == "applied" else None,
        }
