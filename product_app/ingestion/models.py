"""Internal records for the CSV pilot. These are not Evidence Snapshots."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from product_app.user_snapshot import EvidenceSnapshot

Pair = tuple[str, str]
Cell = tuple[int, int]
Number = int | float
Coordinate = tuple[float, float]


@dataclass(frozen=True)
class SourceField:
    role: str
    sha256: str
    row: int | None
    original_field: str
    normalized_field: str
    unit: str | None = None
    transformation: str = "none"


@dataclass(frozen=True)
class Issue:
    code: str
    severity: str
    role: str
    row: int | None
    record_id: str | None
    field: str
    message: str
    correction: str
    calculation_allowed: bool


@dataclass
class ValidationReport:
    revision: str
    issues: list[Issue] = field(default_factory=list)
    accepted_buildings: int = 0
    is_synthetic: bool | None = None

    def add(self, code, role, field, message, correction, *, row=None, record_id=None, severity="error"):
        self.issues.append(Issue(code, severity, role, row, record_id, field, message, correction, severity != "error"))

    @property
    def blocking_errors(self):
        return sum(issue.severity == "error" for issue in self.issues)

    @property
    def warnings(self):
        return sum(issue.severity == "warning" for issue in self.issues)


@dataclass(frozen=True)
class Source:
    role: str
    data: bytes
    sha256: str

    def field(self, row, original, normalized=None, unit=None, transformation="none"):
        return SourceField(self.role, self.sha256, row, original, normalized or original, unit, transformation)


@dataclass(frozen=True)
class DatasetMetadata:
    dataset_id: str
    dataset_kind: str
    is_synthetic: bool
    analysis_crs: str
    seed: int
    draws: int
    periods: tuple[str, ...]
    sizes: tuple[str, ...]
    source_metadata: dict[str, dict]
    reference_metadata: dict
    geometry_attestation: dict
    scenario_definitions: dict[str, str]
    grid_support: dict | None


@dataclass(frozen=True)
class Building:
    id: str
    bounds: tuple[float, float, float, float]
    storeys: int | None
    fallback_size: str | None
    accepted_size: str | None
    fields: dict[str, SourceField]


@dataclass(frozen=True)
class Evidence:
    id: str
    xy: Coordinate
    archetype: Pair
    fields: tuple[SourceField, ...]


@dataclass(frozen=True)
class GridCount:
    cell: Cell
    period: str
    count: int
    fields: tuple[SourceField, ...]


@dataclass(frozen=True)
class Intensity:
    pair: Pair
    values: tuple[float, float, float]
    fields: tuple[SourceField, ...]


@dataclass(frozen=True)
class YearWeight:
    building_id: str
    period: str
    probability: float
    fields: tuple[SourceField, ...]


@dataclass(frozen=True)
class NormalizedInputs:
    metadata: DatasetMetadata
    manifest: Source
    buildings: tuple[Building, ...]
    evidence: tuple[Evidence, ...]
    grid: tuple[GridCount, ...]
    intensities: tuple[Intensity, ...]
    year_weights: tuple[YearWeight, ...]


@dataclass(frozen=True)
class Provenance:
    field_path: str
    unit: str | None
    rule: str
    engine_ref: str
    sources: tuple[SourceField, ...] = ()
    depends_on: tuple[str, ...] = ()
    scenario: str | None = None
    candidates: tuple[Pair, ...] = ()


@dataclass(frozen=True)
class UserDataRunResult:
    dataset: DatasetMetadata
    revision: str
    buildings: list[dict]
    status_counts: dict[str, int]
    eligible_buildings: int
    excluded_buildings: int
    baseline: dict
    b2: dict
    b2_scope: str
    limitations: tuple[str, ...]
    provenance: dict[str, Provenance]


@dataclass(frozen=True)
class PilotOutcome:
    validation: ValidationReport
    run: UserDataRunResult | None = None
    acknowledgement_required: bool = False
    snapshot: "EvidenceSnapshot | None" = None
