"""One-use preview approval and durable execution for the reviewed Gemini pilot."""

from dataclasses import dataclass, field, replace
from threading import Lock
from time import monotonic
from uuid import uuid4

from product_app.gemini_pilot_ledger import PilotLedger
from product_app.gemini_pilot_telemetry import CASE_QUESTIONS
from product_app.gemini_planner import GeminiPlannerError, GeminiRequest


@dataclass(frozen=True)
class PilotPreview:
    authorization_id: str
    request: GeminiRequest = field(repr=False)
    expires_at: float | None = None

    @property
    def digest(self):
        return self.request.digest


class GeminiPilotRunner:
    """Use one runner as a context manager for the local pilot ledger."""

    def __init__(self, planner, ledger_path, *, new_run=False, human_reviewed=False, authorize_live=False):
        self._planner = planner
        self._previews = {}
        self._lock = Lock()
        self._ledger = PilotLedger(ledger_path, new_run=new_run, human_reviewed=human_reviewed,
                                   authorize_live=authorize_live)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        with self._lock:
            self._previews.clear()
            self._ledger.close()

    def results(self):
        with self._lock:
            return self._ledger.results()

    def export_results(self, path):
        with self._lock:
            self._ledger.export(path)

    def preview(self, case_id):
        with self._lock:
            self._check_pending(case_id)
            request = self._planner._prepare_pilot_case(case_id)
            preview = PilotPreview(uuid4().hex, request)
            self._previews[case_id] = preview
            return preview

    def arm_send_confirmation(self, case_id, preview, *, free_tier_confirmed=False):
        """Start the one-use SEND window after the human completes terms review."""
        if free_tier_confirmed is not True:
            raise PermissionError("Explicit free-tier confirmation required")
        with self._lock:
            self._check_pending(case_id)
            current = self._previews.get(case_id)
            if current is None or current is not preview or current.expires_at is not None:
                raise PermissionError("Current unarmed preview required")
            deadline = self._planner._arm_pilot_case(case_id, current.request)
            armed = replace(current, expires_at=deadline)
            self._previews[case_id] = armed
            return armed

    def run_case(self, case_id, *, authorize_live=False, free_tier_confirmed=False,
                 approval_id="", approved_digest="", api_key=None):
        """Submit the original approved request after its durable dispatch checkpoint."""
        if authorize_live is not True or free_tier_confirmed is not True:
            raise PermissionError("Explicit live authorization and free-tier confirmation required")
        with self._lock:
            self._check_pending(case_id)
            preview = self._previews.get(case_id)
            if preview is None or preview.expires_at is None:
                raise PermissionError("Preview and fresh authorization required")
            if monotonic() >= preview.expires_at:
                del self._previews[case_id]
                raise GeminiPlannerError("preview_expired")
            if (type(approval_id) is not str or approval_id != preview.authorization_id
                    or type(approved_digest) is not str or approved_digest != preview.digest):
                raise PermissionError("Case preview authorization or request digest does not match")
            del self._previews[case_id]
            _, telemetry, selectors = self._planner._submit_pilot_case(
                case_id, preview.request, approved_digest=approved_digest,
                api_key=api_key, checkpoint=lambda: self._ledger.begin(case_id, preview.digest),
            )
            if self._ledger.state(case_id) == "NOT_RUN":
                raise GeminiPlannerError(telemetry.error_category)
            self._ledger.finish(case_id, telemetry, actual_selector=selectors)
            return telemetry

    def _check_pending(self, case_id):
        if type(case_id) is not str or case_id not in CASE_QUESTIONS:
            raise ValueError("Unknown pilot case")
        self._ledger.require_pending(case_id)
