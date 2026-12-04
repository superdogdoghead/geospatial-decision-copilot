"""Optional fake-only consent and interpretation coordinator."""
from dataclasses import dataclass, field
from threading import Lock
from time import monotonic
from uuid import uuid4

from jsonschema.exceptions import ValidationError

from product_app.planner_fake_transport import CapturingFakeTransport, FakeRequest
from product_app.planner_interpretation import parse_interpretation, to_local_question
from product_app.planner_privacy import request_digest, request_for, reviewed_question
from product_app.user_copilot import execute_classified_question
from product_app.user_copilot_planner import Question, classify_question
from product_app.user_copilot_session import ActiveView

APPROVAL_SECONDS = 120
COMPLETION_SECONDS = 8
MAX_COOLDOWN_SECONDS = 120


@dataclass(frozen=True)
class RequestPreview:
    ticket: str
    request: FakeRequest
    digest: str


@dataclass(frozen=True)
class DispatchResult:
    mode: str
    published: bool = False
    reason: str | None = None


@dataclass(frozen=True)
class _Pending:
    preview: RequestPreview
    expires: float
    question: str
    view: ActiveView = field(repr=False)
    generation: int = field(repr=False)


class AssistedPlanner:
    """Test-only optional route. The default app keeps its existing offline entry point."""
    def __init__(self, session, transport, *, enabled=False, clock=monotonic, max_attempts=10):
        if type(transport) is not CapturingFakeTransport:
            raise TypeError("Only the in-memory capturing fake is approved")
        if type(max_attempts) is not int or max_attempts < 1:
            raise ValueError("Fake attempt limit must be positive")
        self._session = session
        self._transport = transport
        self._enabled = enabled is True
        self._clock = clock
        self._max_attempts = max_attempts
        self._attempts = 0
        self._cooldown = None
        self._lock = Lock()
        self._active = None
        self._in_flight = None

    def prepare(self, text):
        """Return an exact preview for a current synthetic run, with no dispatch."""
        with self._lock:
            self._active = None
            if (not self._enabled or self._attempts >= self._max_attempts
                    or (self._cooldown is not None and self._clock() < self._cooldown)):
                return None
            view, generation = self._session.capture()
            if view is None or view.snapshot is None or view.snapshot.to_dict()["dataset"]["is_synthetic"] is not True:
                return None
            question = reviewed_question(text)
            if question is None:
                return None
            offline = classify_question(question, view.selected_building)
            if offline.name != "refused" or offline.decline != "clarification_required":
                return None
            request = request_for(question)
            generation = self._session.reserve_preview(expected_view=view, expected_generation=generation)
            if generation is None:
                return None
            preview = RequestPreview(uuid4().hex, request, request_digest(request))
            self._active = _Pending(preview, self._clock() + APPROVAL_SECONDS, question, view, generation)
            return preview

    def revoke(self, preview):
        """Discard this ticket before capture, or suppress its delayed completion."""
        with self._lock:
            if self._active is None or self._active.preview != preview:
                return False
            self._active = None
            return True

    def confirm(self, preview, *, approved=False):
        """Capture exactly once after approval. No connection is possible in this stage."""
        with self._lock:
            pending = self._active
            if pending is None or not isinstance(preview, RequestPreview) or pending.preview.ticket != preview.ticket:
                return DispatchResult("offline", reason="not_approved")
            if approved is not True or pending.preview != preview:
                self._active = None
                return DispatchResult("offline", reason="not_approved")
            if self._in_flight is not None:
                return DispatchResult("offline", reason="busy")
            now = self._clock()
            if self._attempts >= self._max_attempts or (self._cooldown is not None and now < self._cooldown):
                self._active = None
                return DispatchResult("offline", reason="rate_limited")
            if now >= pending.expires or request_digest(preview.request) != preview.digest:
                self._active = None
                return DispatchResult("offline", reason="expired_or_changed")
            if not self._transport.configured:
                return self._finish(pending, None, "unavailable")

            # Capture has no I/O and executes at the session's freshness boundary.
            scripted = self._session.capture_fake_if_current(
                expected_view=pending.view, expected_generation=pending.generation,
                ticket=preview.ticket, capture=lambda: self._transport._capture(preview.request),
            )
            if scripted is None:
                self._active = None
                return DispatchResult("offline", reason="stale")
            self._attempts += 1
            self._in_flight = pending
            deadline = now + COMPLETION_SECONDS

        try:
            try:
                result = self._transport.completion(scripted)
            except OSError:
                result = None
            with self._lock:
                if self._clock() >= deadline:
                    return self._finish(pending, None, "timeout")
                if result is None:
                    return self._finish(pending, None, "connection")
                if result.failure == "quota":
                    self._cooldown = self._clock() + min(result.retry_after or 1, MAX_COOLDOWN_SECONDS)
                return self._finish(pending, result.reply, result.failure)
        finally:
            with self._lock:
                self._session.release_fake_capture(preview.ticket)
                self._in_flight = None
                if self._active is pending:
                    self._active = None

    def _finish(self, pending, raw, failure):
        if self._active is not pending:
            return DispatchResult("offline", reason="stale")
        self._active = None
        if self._session.capture() != (pending.view, pending.generation):
            return DispatchResult("offline", reason="stale")
        offline = classify_question(pending.question, pending.view.selected_building)
        mode, question = "offline_fallback", offline
        if failure == "refusal":
            question = Question("refused", None, decline="request_not_supported")
            mode = "refused"
        elif failure is None:
            try:
                question = to_local_question(parse_interpretation(raw), pending.question)
                mode = "interpreted"
            except (TypeError, ValueError, ValidationError):
                failure = "invalid_interpretation"
        published = execute_classified_question(
            self._session, question, expected_view=pending.view, expected_generation=pending.generation,
        )
        return DispatchResult(mode, True, failure) if published else DispatchResult("offline", reason="stale")
