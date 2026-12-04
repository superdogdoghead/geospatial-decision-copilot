"""Import the existing research primitives without using the synthetic Adapter."""

from pathlib import Path
import sys

# The research modules import each other as siblings.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
try:
    from heat_demand import (
        FALLBACK_CELL_M, SCENARIOS, aggregate_baseline, building_result, dominant_period, estimate_building,
    )
    from matching import EvidencePoint, Footprint, assign_building, cell_index, point_owners
    from uncertainty import DEPENDENCE_BLOCK_M, probability_thresholds, simulate
finally:
    sys.path.pop(0)
