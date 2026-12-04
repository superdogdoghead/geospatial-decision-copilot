"""One-use Gemini consent tied to a validated bundled CSV run."""
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from time import monotonic
from uuid import uuid4

from product_app.gemini_planner import GeminiExecution, GeminiPlannerError, GeminiRequest
from product_app.upload_workflow import FILE_LABELS
from product_app.user_copilot import execute_classified_question
from product_app.user_copilot_session import ActiveView

BUNDLED_CSV = Path(__file__).with_name("tests") / "fixtures" / "user_data_csv_synthetic"
_APPROVAL_SECONDS = 120


def is_bundled_csv(uploads, synthetic, errors):
    """The synthetic designation alone does not grant online access."""
    if synthetic is not True or errors or uploads.keys() != FILE_LABELS.keys():
        return False
    try:
        return all(upload.data == (BUNDLED_CSV / f"{role}.csv").read_bytes()
                   for role, upload in uploads.items())
    except OSError:
        return False


@dataclass(frozen=True)
class LivePreview:
    ticket: str
    text: str = field(repr=False)
    request: GeminiRequest = field(repr=False)
    expires: float
    view: ActiveView = field(repr=False)
    generation: int


@dataclass(frozen=True)
class LiveOutcome:
    status: str
    execution: GeminiExecution | None = None
    published: bool = False

    def diagnostics(self, *, expected_selector=None):
        data = {} if self.execution is None else self.execution.diagnostics(expected_selector=expected_selector)
        data["evidence_grounding"] = ("PASS" if self.status == "grounded" else "FAIL"
                                      if self.status == "local_evidence_unavailable" else "NOT_RUN")
        return data


class LiveCopilot:
    def __init__(self, planner, session, *, clock=monotonic):
        self._planner = planner
        self._session = session
        self._clock = clock
        self._lock = Lock()
        self.pending = None
        self._active_ticket = None
        self._in_flight = False

    def clear(self):
        with self._lock:
            self.pending = None
            self._active_ticket = None

    def prepare(self, text, *, bundled):
        with self._lock:
            if self._in_flight:
                raise GeminiPlannerError("busy")
            self.pending = self._active_ticket = None
            view, generation = self._session.capture()
            if (bundled is not True or view is None or view.snapshot is None
                    or view.snapshot.to_dict()["dataset"]["is_synthetic"] is not True):
                raise GeminiPlannerError("scope_not_allowed")
            generation = self._session.reserve_preview(expected_view=view, expected_generation=generation)
            if generation is None:
                raise GeminiPlannerError("stale")
            request = self._planner.prepare_live(text)
            self.pending = LivePreview(uuid4().hex, text, request,
                                       self._clock() + _APPROVAL_SECONDS, view, generation)
            return self.pending

    def confirm(self, preview, *, digest, consent, bundled, api_key):
        with self._lock:
            if preview is None or self.pending is not preview:
                return LiveOutcome("not_approved")
            self.pending = None
            if (consent is not True or bundled is not True or digest != preview.request.digest
                    or self._clock() >= preview.expires):
                return LiveOutcome("not_approved")
            if self._session.capture() != (preview.view, preview.generation):
                return LiveOutcome("stale")
            self._active_ticket = preview.ticket
            self._in_flight = True
        try:
            return self._dispatch(preview, digest, api_key)
        finally:
            with self._lock:
                self._in_flight = False
                self._active_ticket = None

    def _dispatch(self, preview, digest, api_key):
        claimed_generation = None

        def checkpoint():
            nonlocal claimed_generation
            with self._lock:
                if self._active_ticket == preview.ticket and self._clock() < preview.expires:
                    claimed_generation = self._session.reserve_preview(
                        expected_view=preview.view, expected_generation=preview.generation,
                    )
                if claimed_generation is None:
                    raise GeminiPlannerError("stale")

        try:
            result = self._planner.submit_live(
                preview.request, approved_digest=digest, api_key=api_key, checkpoint=checkpoint,
                free_tier_confirmed=True,
            )
        except GeminiPlannerError as error:
            return LiveOutcome(str(error))

        with self._lock:
            if self._active_ticket != preview.ticket:
                return LiveOutcome("stale")
            expected = preview.generation if claimed_generation is None else claimed_generation
            if self._session.capture() != (preview.view, expected):
                return LiveOutcome("stale")
            if result.question is None:
                return LiveOutcome(result.validation_stage or result.telemetry.error_category, result)
            if not execute_classified_question(self._session, result.question, expected_view=preview.view,
                                               expected_generation=expected):
                return LiveOutcome("stale")
            if result.question.name == "refused":
                return LiveOutcome("unsupported", result, published=True)
            response = self._session.current(preview.view)
            if response is None or response["response_status"] not in ("supported", "partial"):
                return LiveOutcome("local_evidence_unavailable", result, published=True)
            return LiveOutcome("grounded", result, published=True)
