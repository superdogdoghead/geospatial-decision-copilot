"""Structure and cross-field checks for the local user-data response."""
from math import isfinite
import json
from pathlib import Path

from jsonschema import Draft202012Validator

SCHEMA_PATH = Path(__file__).with_name("contracts") / "user_data_copilot_response.schema.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
_VALIDATOR = Draft202012Validator(SCHEMA)

_MISSING = {"result_unavailable", "no_completed_run", "validation_blocked"}
_REFUSED = {"request_not_supported", "clarification_required", "selection_out_of_scope", "metric_out_of_scope",
            "scope_out_of_range", "unsupported_version", "invalid_snapshot", "invalid_grounding"}
_UNAUTHORIZED = {"read_only_action", "restricted_data", "misrepresentation_requested"}
_STATUS_CODES = {
    "supported": set(), "partial": {"result_unavailable", "metric_out_of_scope", "scope_out_of_range"},
    "missing_evidence": _MISSING, "refused": _REFUSED, "unauthorized_action": _UNAUTHORIZED,
}
REPORT_CODE = "BASELINE_INTENSITY_MISSING"


def validate_response(response):
    """Check response structure and internal consistency. Grounding is a separate step."""
    _VALIDATOR.validate(response)
    status = response["response_status"]
    source = response["source_kind"]
    evidence = response["evidence"]
    findings = response["findings"]
    reason = response["refusal_reason"]
    if (reason is None) != (status == "supported"):
        raise ValueError("Response status and reason disagree")
    if reason is not None:
        codes = [reason["code"], *reason.get("additional_codes", ())]
        if len(set(codes)) != len(codes) or set(codes) - _STATUS_CODES[status]:
            raise ValueError("Reason is not allowed for this status")
    if bool(findings) != (status in {"supported", "partial"}) or any(not item["evidence_refs"] for item in findings):
        raise ValueError("Response findings do not match status")
    if status in {"refused", "unauthorized_action"} and (response["recommendations"] or response["uncertainty"]):
        raise ValueError("Refusals do not give recommendations or uncertainty findings")
    if status in {"supported", "partial"} and source == "none":
        raise ValueError("An explanation requires a source")
    if (source == "snapshot") != (response["context_version"] == "2.0.0"):
        raise ValueError("Source and context version disagree")
    if response["intent"] is None and (source != "none" or status not in {"refused", "unauthorized_action"}):
        raise ValueError("An intent is required for this response")
    if source == "validation_report" and (response["intent"] != "data_quality" or not evidence):
        raise ValueError("Report evidence is restricted to data quality")
    if (source == "none" or status == "unauthorized_action") and evidence:
        raise ValueError("Evidence is disallowed for this response")
    if status == "unauthorized_action" and (source != "none" or response["limitations"]):
        raise ValueError("Unauthorized actions are refused without a projection")

    refs = {item["ref"] for item in evidence}
    statements = [response["answer"], *findings, *response["uncertainty"], *response["limitations"],
                  *response["recommendations"]]
    if refs != {ref for item in statements for ref in item["evidence_refs"]} or len(refs) != len(evidence):
        raise ValueError("Evidence references must be present, unique and used")
    if any(not item["evidence_refs"] for item in response["recommendations"]):
        raise ValueError("Review recommendations require evidence")

    for item in evidence:
        value = item["value"]
        if item["source_kind"] != source or (type(value) is float and not isfinite(value)):
            raise ValueError("Invalid evidence source or numeric value")
        if item["value_state"] == "unavailable" and value is not None:
            raise ValueError("Unavailable values must be null")
        if value is None and item["value_state"] == "present" and not item["field_key"].endswith(".fallback_outcome"):
            raise ValueError("Null is only a present value for no fallback attempt")
        if source == "validation_report":
            if (item["scope"] != "validation_report" or value != REPORT_CODE
                    or item["field_key"] != "issue_codes." + REPORT_CODE
                    or any(item[key] is not None for key in ("context_id", "unit", "scenario", "setting"))):
                raise ValueError("Unapproved validation-report evidence")
        elif (item["context_id"] is None or item["scope"] == "validation_report"
              or item["ref"].partition(":")[0] != item["context_id"]):
            raise ValueError("Snapshot evidence requires its originating context")
        if status == "refused" and (type(value) in (int, float) or item["unit"] is not None):
            raise ValueError("A refusal may only cite categorical scope evidence")
        if (item["field_key"].partition(".")[0] in {"independent", "grouped_500m"}
                and item["setting"] != item["field_key"].partition(".")[0]):
            raise ValueError("Evidence does not match the B2 setting")
