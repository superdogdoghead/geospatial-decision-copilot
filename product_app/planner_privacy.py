"""Closed outbound corpus and exact static request serialization for the fake pilot."""
from hashlib import sha256
import json
import re
from types import MappingProxyType

from product_app.planner_fake_transport import FakeRequest
from product_app.planner_interpretation import public_catalogue
from product_app.user_copilot_planner import classify_question

# Every admitted wording is intentionally public and synthetic. An exact reviewed
# catalogue is narrower than a general-purpose English privacy classifier.
REVIEWED_QUESTIONS = (
    "How did the point end up attached to this record?",
    "Can you give a sense of the whole upload?",
    "Is there something I ought to double check on this record?",
    "What is absent from the inputs we used?",
    "Could you unpack the uncertainty when nearby buildings move together?",
    "Could you put the usual and advanced estimates side by side across the upload?",
    "What about this?",
    "Could you tell me the reference estimate for this record?",
)
_REVIEWED = MappingProxyType({text.casefold(): text for text in REVIEWED_QUESTIONS})
_ENGLISH = re.compile(r"[A-Za-z ?]+")
_PRIVATE_TEXT = re.compile(
    r"(?i)(?:[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:https?://|www\.)|"
    r"\b[a-z]:[\\/]|(?:^|\s)[~/\\][\w.-]+[\\/]|"
    r"\b[\w.-]+\.(?:csv|xlsx|geojson|gpkg|shp|zip|pdf|json)\b|"
    r"\b(?:aq\.|aiza|sk-)[a-z0-9._-]{8,}|"
    r"\b(?:api[ -]?key|password|access token|secret key|authorization)\s*[:=]|"
    r"\b(?:my name is|my address is|live at|email me|call me at)\b|"
    r"\b(?:building|record)(?:\s+id)?\s+(?:is\s+)?[#:'\"]*\s*(?:\d{2,}|[a-z]{1,6}\d{2,})\b|"
    r"[-+]?\d{1,3}\.\d{2,}\s*[,;]\s*[-+]?\d{1,3}\.\d{2,}|"
    r"(?<!\w)\+?\d(?:[\s().,-]*\d){6,}(?!\w)|"
    r"\b\d{1,5}\s+(?:[\w.-]+\s+){1,4}(?:street|road|avenue|lane|drive|strasse|straße)\b)"
)
METHOD = "POST"
DESTINATION = "fake://planner/interpret"
CONTENT_TYPE = "application/json; charset=utf-8"


def reviewed_question(text):
    """Return the exact reviewed synthetic wording or fail closed."""
    if not isinstance(text, str) or not 1 <= len(text) <= 500 or not _ENGLISH.fullmatch(text):
        return None
    return _REVIEWED.get(" ".join(text.split()).casefold())


def reviewable_live_question(text):
    """Reject obvious private material without classifying supported wording."""
    if not isinstance(text, str) or not text.strip() or len(text) > 500 or not text.isprintable():
        return None
    if _PRIVATE_TEXT.search(text):
        return None
    local = classify_question(text, None)
    if local.name == "denied" or local.decline == "selection_out_of_scope":
        return None
    return text


def request_for(question):
    """Serialize the exact fake request once with no access to an active view."""
    if question not in REVIEWED_QUESTIONS:
        raise ValueError("Question is outside the reviewed synthetic corpus")
    body = json.dumps({"question": question, **public_catalogue()}, ensure_ascii=True, allow_nan=False,
                      sort_keys=True, separators=(",", ":")).encode("ascii")
    return FakeRequest(METHOD, DESTINATION, CONTENT_TYPE, body)


def request_digest(request):
    digest = sha256()
    for part in (request.method, request.destination, request.content_type):
        digest.update(part.encode("ascii") + b"\n")
    digest.update(request.body)
    return digest.hexdigest()
