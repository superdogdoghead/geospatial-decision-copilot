"""In-memory fake provider and byte capture. Contains no network client."""
from collections import deque
from dataclasses import dataclass
from threading import Lock

_FAILURES = frozenset({"timeout", "connection", "server", "quota", "unavailable", "refusal"})


@dataclass(frozen=True)
class FakeRequest:
    method: str
    destination: str
    content_type: str
    body: bytes


@dataclass(frozen=True)
class FakeOutcome:
    reply: bytes | None = None
    failure: str | None = None
    retry_after: int = 0

    def __post_init__(self):
        if (type(self.reply) is not bytes or self.failure is not None) and not (
            self.reply is None and self.failure in _FAILURES
        ):
            raise ValueError("A fake outcome requires bytes or one known failure")
        if type(self.retry_after) is not int or self.retry_after < 0 or (self.retry_after and self.failure != "quota"):
            raise ValueError("Retry-after is only permitted for a fake quota response")


class CapturingFakeTransport:
    """Capture an immutable request, then release a scripted result outside the session lock."""
    def __init__(self, outcomes=(), *, configured=True):
        self._outcomes = deque(outcomes)
        if any(type(item) is not FakeOutcome and not callable(item) for item in self._outcomes):
            raise ValueError("Fake outcomes must be scripted replies or delayed test callbacks")
        self._configured = configured is True
        self._captured = []
        self._lock = Lock()

    @property
    def configured(self):
        return self._configured

    @property
    def captured(self):
        with self._lock:
            return tuple(self._captured)

    def _capture(self, request):
        with self._lock:
            self._captured.append(request)
            return self._outcomes.popleft() if self._outcomes else FakeOutcome(failure="unavailable")

    @staticmethod
    def completion(scripted):
        """A test callback may delay completion but is given no application state."""
        result = scripted() if callable(scripted) else scripted
        if type(result) is not FakeOutcome:
            return FakeOutcome(failure="server")
        return result
