"""Structure tests for the separate local response contract."""
from copy import deepcopy
import unittest
from uuid import uuid4

from jsonschema import Draft202012Validator, ValidationError

from product_app.user_copilot_contract import SCHEMA, validate_response


def response_with_value(value, *, field="selected_building.b0", unit="MWh/a", scenario="existing"):
    context = uuid4().hex
    token = context + ":0"
    claim = {"template_id": "selected_b0", "text": "Local answer", "evidence_refs": [token]}
    return {
        "response_schema_version": "1.0.0", "request_id": str(uuid4()), "intent": "selected_building",
        "source_kind": "snapshot", "context_version": "2.0.0", "response_status": "supported",
        "answer": claim.copy(), "findings": [claim], "evidence": [{
            "ref": token, "source_kind": "snapshot", "context_id": context, "field_key": field,
            "value": value, "value_state": "present" if value is not None else "unavailable",
            "unit": unit, "scope": "building", "scenario": scenario, "setting": None,
        }], "uncertainty": [], "limitations": [], "recommendations": [], "refusal_reason": None,
    }


class UserCopilotContractTests(unittest.TestCase):
    def test_schema_and_exact_value_types(self):
        Draft202012Validator.check_schema(SCHEMA)
        for value, kwargs in (
            (0.0, {}), (False, {"field": "selected_building.owner_conflict", "unit": None, "scenario": None}),
            (None, {"scenario": None}),
        ):
            with self.subTest(value=value):
                response = response_with_value(value, **kwargs)
                validate_response(response)
                self.assertIs(type(response["evidence"][0]["value"]), type(value))

    def test_invalid_shapes_status_and_relationships(self):
        edits = {
            "extra key": lambda r: r.update(private_run_id="private"),
            "unknown status": lambda r: r.update(response_status="unsure"),
            "unsupported version": lambda r: r.update(response_schema_version="1.1.0"),
            "nonfinite": lambda r: r["evidence"][0].update(value=float("nan")),
            "null state": lambda r: r["evidence"][0].update(value_state="unavailable"),
            "context": lambda r: r["evidence"][0].update(context_id=uuid4().hex),
            "without findings": lambda r: r["findings"].clear(),
            "duplicated ref": lambda r: r["evidence"].append(deepcopy(r["evidence"][0])),
            "wrong reason": lambda r: r.update(response_status="partial", refusal_reason={"code": "read_only_action"}),
        }
        for label, change in edits.items():
            with self.subTest(label=label), self.assertRaises((ValidationError, ValueError)):
                response = response_with_value(0.0)
                change(response)
                validate_response(response)
