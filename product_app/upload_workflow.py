"""Local staging, prototype intake limits and guarded upload state transitions."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from uuid import uuid4

from product_app.ingestion import FileInspection, PilotSummary, PrototypeLimits
from product_app.ingestion.csv_reader import SYNTHETIC_NOTICE
from product_app.ingestion.models import UserDataRunResult, ValidationReport
from product_app.user_snapshot import EvidenceSnapshot
from product_app.user_copilot_session import UserCopilotSession


FILE_MIB = 1
TOTAL_MIB = 3
LIMITS = PrototypeLimits(buildings=350, points=200, draws=128, supporting_rows=1000)
FILE_LABELS = {
    "buildings": "Building bounds",
    "reference_intensities": "Reference intensities",
    "evidence_points": "Evidence points",
    "grid_counts": "Statistical grid counts",
    "year_weights": "B2 year weights",
}
REQUIRED = {"buildings", "reference_intensities"}


class State(str, Enum):
    EMPTY = "EMPTY"
    INSPECTED = "INSPECTED"
    VALIDATED = "VALIDATED"
    NEEDS_ACK = "NEEDS_ACK"
    READY_TO_RUN = "READY_TO_RUN"
    RUN_COMPLETE = "RUN_COMPLETE"


@dataclass(frozen=True)
class Upload:
    filename: str
    data: bytes

    @property
    def has_test_notice(self):
        marker = f"# {SYNTHETIC_NOTICE}".encode()
        return self.data.removeprefix(b"\xef\xbb\xbf").partition(b"\n")[0].rstrip(b"\r") == marker


def collect_uploads(widgets):
    """Validate widget metadata and byte limits before creating any staging files."""
    uploads, errors = {}, []
    for role, upload in widgets.items():
        if upload is None:
            continue
        name = PureWindowsPath(upload.name).name
        name = "".join(char for char in name if char.isprintable())[:240]
        if not name or Path(name).suffix.casefold() != ".csv":
            errors.append((role, "INPUT_FORMAT_INVALID", "Select a .csv file."))
        elif upload.size == 0:
            errors.append((role, "CSV_EMPTY", "Select a nonempty CSV file."))
        elif upload.size > FILE_MIB * 1024**2:
            errors.append((role, "INPUT_SIZE_LIMIT_EXCEEDED", f"Use a file no larger than {FILE_MIB} MiB."))
        else:
            data = upload.getvalue()
            if len(data) != upload.size or len(data) > FILE_MIB * 1024**2:
                errors.append((role, "INPUT_SIZE_LIMIT_EXCEEDED", "The received bytes do not match the permitted size."))
            else:
                uploads[role] = Upload(name, data)
    if sum(len(upload.data) for upload in uploads.values()) > TOTAL_MIB * 1024**2:
        errors.append(("all", "INPUT_SIZE_LIMIT_EXCEEDED", f"Use no more than {TOTAL_MIB} MiB in total."))
    return uploads, errors


def manifest_bytes(manifest):
    return json.dumps(manifest, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")


def fingerprint(uploads, manifest, errors=()):
    digest = sha256(manifest_bytes(manifest))
    for role, upload in sorted(uploads.items()):
        digest.update(role.encode())
        digest.update(sha256(upload.data).digest())
    digest.update(json.dumps(errors).encode())
    return digest.hexdigest()


@contextmanager
def stage_uploads(uploads, manifest):
    """Use a unique temporary directory and application-generated role paths."""
    with TemporaryDirectory(prefix="heat-demand-upload-") as directory:
        root = Path(directory)
        (root / "dataset_manifest.json").write_bytes(manifest_bytes(manifest))
        for role, upload in uploads.items():
            if role not in FILE_LABELS:
                raise ValueError("Invalid local upload role")
            (root / f"{role}.csv").write_bytes(upload.data)
        yield root


@dataclass
class Workflow:
    dataset_id: str = field(default_factory=lambda: str(uuid4()))
    fingerprint: str | None = None
    state: State = State.EMPTY
    inspection: tuple[ValidationReport, tuple[FileInspection, ...]] | None = None
    report: ValidationReport | None = None
    summary: PilotSummary | None = None
    acknowledgement: str | None = None
    result: UserDataRunResult | None = None
    snapshot: EvidenceSnapshot | None = None
    rectangle_bounds: dict | None = None
    copilot: UserCopilotSession = field(default_factory=UserCopilotSession, repr=False, compare=False)

    def synchronize(self, fingerprint_value):
        if self.fingerprint != fingerprint_value:
            self.copilot.invalidate()
            self.fingerprint = fingerprint_value
            self.state = State.EMPTY
            self.inspection = self.report = self.summary = self.acknowledgement = self.result = self.snapshot = None
            self.rectangle_bounds = None

    def _expect(self, state):
        if self.state is not state:
            raise ValueError(f"{self.state.value} cannot perform an action reserved for {state.value}.")

    def inspect(self, value):
        self._expect(State.EMPTY)
        self.inspection = value
        self.state = State.INSPECTED

    def validate(self, report, summary):
        self._expect(State.INSPECTED)
        self.copilot.invalidate()
        self.report, self.summary = report, summary
        self.state = State.VALIDATED
        if not report.blocking_errors and summary is not None:
            self.state = State.NEEDS_ACK if report.warnings else State.READY_TO_RUN

    def acknowledge(self):
        self._expect(State.NEEDS_ACK)
        self.copilot.invalidate()
        self.acknowledgement = self.report.revision
        self.state = State.READY_TO_RUN

    def complete(self, outcome):
        self._expect(State.READY_TO_RUN)
        self.copilot.invalidate()
        if outcome.validation.revision != self.report.revision or outcome.run is None:
            self.report, self.summary, self.acknowledgement = outcome.validation, None, None
            self.state = State.VALIDATED
            return
        snapshot = outcome.snapshot
        if snapshot is None:
            raise ValueError("A successful upload run must carry its local snapshot")
        payload = snapshot.to_dict()
        if payload["input_revision"] != self.report.revision or payload["dataset"]["dataset_id"] != self.dataset_id:
            raise ValueError("Snapshot belongs to another workspace or revision")
        self.result, self.snapshot = outcome.run, snapshot
        self.state = State.RUN_COMPLETE
