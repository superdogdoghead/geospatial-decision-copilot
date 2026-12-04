"""Closed telemetry for the local eight-case pilot."""

from dataclasses import asdict, dataclass
import json
from pathlib import Path
from types import MappingProxyType

from jsonschema import Draft202012Validator

from product_app.planner_privacy import REVIEWED_QUESTIONS

CASE_IDS = tuple(f"G-{number:02d}" for number in range(1, 9))
CASE_QUESTIONS = MappingProxyType(dict(zip(CASE_IDS, REVIEWED_QUESTIONS, strict=True)))
LIVE_CASE_ID = "LIVE"
MODEL = "gemini-3.8-flash"
FLASH_LITE_MODEL = "gemini-3.5-flash-lite"
MODELS = (MODEL, FLASH_LITE_MODEL)
_SCHEMA_PATH = Path(__file__).with_name("contracts") / "gemini_pilot_telemetry.schema.json"
_SCHEMA = json.loads(_SCHEMA_PATH.read_bytes())
_VALIDATOR = Draft202012Validator(_SCHEMA)
_STATUSES = tuple(value for value in _SCHEMA["properties"]["interaction_status"]["enum"] if value is not None)
_ERROR_CODES = frozenset(_SCHEMA["properties"]["error_category"]["enum"])


@dataclass(frozen=True)
class PilotTelemetry:
    case_id: str
    model_id: str = MODEL
    http_status: int | None = None
    interaction_status: str | None = None
    latency_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    thinking_tokens: int | None = None
    validation_result: str = "NOT_RUN"
    error_category: str | None = None
    failed_validation_stage: str | None = None

    def to_dict(self):
        """Export only fields defined by the telemetry schema."""
        values = asdict(self)
        if values["failed_validation_stage"] is None:
            del values["failed_validation_stage"]
        _VALIDATOR.validate(values)
        return values


def record_interaction(interaction, observation):
    status = interaction.get("status")
    if status in _STATUSES:
        observation["interaction_status"] = status
    usage = interaction.get("usage")
    if isinstance(usage, dict):
        for name, source in (("input_tokens", "total_input_tokens"), ("output_tokens", "total_output_tokens"),
                             ("thinking_tokens", "total_thought_tokens")):
            value = usage.get(source)
            if type(value) is int and value >= 0:
                observation[name] = value


def error_category(error):
    code = str(error)
    return code if code in _ERROR_CODES else "invalid_response"
