"""Session-local request binding and an atomic display slot."""
from dataclasses import dataclass, field
import json
from threading import RLock
from uuid import uuid4

from jsonschema.exceptions import ValidationError

from product_app.user_copilot_contract import REPORT_CODE, validate_response
from product_app.user_snapshot import EvidenceSnapshot, VERSION


@dataclass(frozen=True)
class ActiveView:
    dataset_id: str | None
    run_id: str | None
    input_revision: str | None
    selected_building: str | None
    workflow_state: str
    acknowledgement: str | None = None
    report_identity: int | None = field(default=None, repr=False)
    blocked: bool = False
    report_codes: tuple[str, ...] = ()
    snapshot_error: str | None = None
    snapshot: EvidenceSnapshot | None = field(default=None, repr=False)
    mode: str = "upload"


def capture_view(dataset_id, state, *, report=None, acknowledgement=None, snapshot=None, building=None):
    """Capture only the active report's approved codes and verify run eligibility."""
    revision = report.revision if report is not None else None
    codes = ()
    blocked = report is not None and report.blocking_errors > 0
    if blocked and state == "VALIDATED" and any(
        item.code == REPORT_CODE and item.severity == "error" and not item.calculation_allowed
        for item in report.issues
    ):
        codes = (REPORT_CODE,)
    run_id = None
    error = None
    if snapshot is not None:
        try:
            if isinstance(snapshot, dict):
                if snapshot.get("schema_version") != VERSION:
                    error = "unsupported_version"
                else:
                    snapshot = EvidenceSnapshot.from_dict(snapshot)
            if error is None:
                if not isinstance(snapshot, EvidenceSnapshot):
                    raise ValueError("Invalid snapshot type")
                data = snapshot.to_dict()
                if (state != "RUN_COMPLETE" or blocked or data["dataset"]["dataset_id"] != dataset_id
                        or revision is None or data["input_revision"] != revision
                        or data["validation"]["warning_acknowledgement_revision"] != acknowledgement):
                    raise ValueError("Snapshot is not the active confirmed run")
                run_id = data["run_id"]
        except (ValidationError, TypeError, ValueError):
            error = "invalid_snapshot"
    elif state == "RUN_COMPLETE":
        error = "invalid_snapshot"
    return ActiveView(dataset_id, run_id, revision, building, state, acknowledgement,
                      id(report) if report is not None else None, blocked, codes, error,
                      snapshot if run_id is not None else None)


@dataclass(frozen=True)
class RequestBinding:
    request_id: str
    intent: str | None
    scenarios: tuple[str, ...]
    selection_generation: int
    view: ActiveView = field(repr=False)


class UserCopilotSession:
    """One current view/request/response per upload workflow. No shared cache."""
    def __init__(self):
        self._lock = RLock()
        self._view = None
        self._generation = 0
        self._binding = None
        self._answer = None
        self._fake_capture = None

    def _clear(self):
        self._generation += 1
        self._binding = self._answer = None

    def invalidate(self):
        with self._lock:
            self._clear()
            self._view = None

    def observe(self, view):
        with self._lock:
            if view.mode != "upload":
                self._clear()
                self._view = None
                return
            if view != self._view:
                self._clear()
                self._view = view

    def start(self, intent, scenarios, *, expected_view, expected_generation):
        with self._lock:
            if self._view != expected_view or self._view is None or self._generation != expected_generation:
                return None
            self._clear()
            binding = RequestBinding(str(uuid4()), intent, tuple(scenarios), self._generation, self._view)
            self._binding = binding
            return binding

    def capture(self):
        with self._lock:
            return self._view, self._generation

    def reserve_preview(self, *, expected_view, expected_generation):
        """Reserve a new local generation for a single pending preview."""
        with self._lock:
            if self._view is None or self._view != expected_view or self._generation != expected_generation:
                return None
            self._clear()
            return self._generation

    def capture_fake_if_current(self, *, expected_view, expected_generation, ticket, capture):
        """Linearize the only in-memory capture in this session against invalidation."""
        with self._lock:
            if (self._view != expected_view or self._generation != expected_generation
                    or self._fake_capture is not None):
                return None
            result = capture()
            self._fake_capture = ticket
            return result

    def release_fake_capture(self, ticket):
        with self._lock:
            if self._fake_capture == ticket:
                self._fake_capture = None

    def is_active(self, binding):
        with self._lock:
            return binding is not None and binding is self._binding and binding.selection_generation == self._generation

    def _publish(self, binding, response):
        with self._lock:
            if not self.is_active(binding) or self._answer is not None:
                return False
            if (response["request_id"] != binding.request_id or response["intent"] != binding.intent
                    or any(item["scenario"] is not None and item["scenario"] not in binding.scenarios
                           for item in response["evidence"])):
                raise ValueError("Response does not match the active request")
            validate_response(response)
            self._answer = json.dumps(response, ensure_ascii=False, allow_nan=False).encode("utf-8")
            return True

    def current(self, view):
        """Read only for the already observed active view. Never resurrect an old view."""
        with self._lock:
            if view != self._view or self._answer is None or not self.is_active(self._binding):
                return None
            return json.loads(self._answer)
