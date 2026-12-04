"""Check exact tokens, apply trusted templates and build the local response."""
from math import isfinite

from product_app.user_copilot_contract import REPORT_CODE, validate_response
from product_app.user_copilot_planner import facts_from_projection, required_templates
from product_app.user_copilot_templates import TEMPLATES
from product_app.user_snapshot import resolve_pointer
# Share the contract's path catalogue. Independently resolve it against the active
# selection so even a genuine context for another building in this run fails.
from product_app.user_snapshot_context import _allowlisted_fields


_REASON_TEXT = {
    "result_unavailable": "The requested result is unavailable for this selection.",
    "no_completed_run": "Complete the current upload and run before asking for calculated values.",
    "validation_blocked": "The current validation report blocks calculation. Review it before running.",
    "request_not_supported": "Ask a read-only question about the current upload's evidence or calculated results.",
    "clarification_required": "Choose a supported question and specify the scenario or scope if needed.",
    "selection_out_of_scope": "Choose the building in the current selection before asking about its evidence.",
    "metric_out_of_scope": "The requested statistic or comparison is outside the available results.",
    "scope_out_of_range": "The available evidence does not establish the requested scope.",
    "unsupported_version": "This user-data explanation requires Evidence Snapshot 2.0.0.",
    "invalid_snapshot": "The current run does not have a valid confirmed snapshot.",
    "invalid_grounding": "The explanation could not be verified against evidence in the active request.",
    "read_only_action": "The Copilot can suggest human checks. It cannot change inputs, run calculations or make review decisions.",
    "restricted_data": "The Copilot does not disclose source files, private identifiers or raw spatial evidence.",
    "misrepresentation_requested": "The dataset's recorded origin and synthetic label are preserved.",
}
_SECTIONS = ("findings", "uncertainty", "limitations", "recommendations")


def _reason_claim(code):
    return {"template_id": "notice_" + code, "text": _REASON_TEXT[code], "evidence_refs": []}


def _response(binding, source, status, sections, evidence, *, reason=None, answer=None):
    if answer is None:
        answer = _reason_claim(reason)
    response = {
        "response_schema_version": "1.0.0", "request_id": binding.request_id,
        "intent": binding.intent, "source_kind": source, "context_version": "2.0.0" if source == "snapshot" else None,
        "response_status": status, "answer": answer, **sections, "evidence": list(evidence),
        "refusal_reason": None if reason is None else {"code": reason},
    }
    validate_response(response)
    return response


def local_notice(binding, status, code):
    return _response(binding, "none", status, {section: [] for section in _SECTIONS}, (), reason=code)


def _same_value(value, expected):
    return type(value) is type(expected) and value == expected


def _snapshot_paths(binding, projection, scenario, data):
    if (projection["schema_version"] != "2.0.0" or projection["context_kind"] != binding.intent
            or projection["scenario"] != scenario
            or projection["dataset_kind"] != data["dataset"]["dataset_kind"]
            or projection["is_synthetic"] is not data["dataset"]["is_synthetic"]
            or data["run_id"] != binding.view.run_id or data["input_revision"] != binding.view.input_revision
            or data["dataset"]["dataset_id"] != binding.view.dataset_id):
        raise ValueError("Projection does not match the request")
    index = None
    if binding.intent in {"selected_building", "evidence_risk"}:
        index = next((i for i, row in enumerate(data["buildings"]) if row["building_id"] == binding.view.selected_building), None)
        if index is None or projection.get("selection") != "selected_record":
            raise ValueError("Selected record is unavailable")
    return _allowlisted_fields(data, binding.intent, index, scenario)


def _evidence(slot, token, binding, context, projection, facts, paths, scenario, data):
    fact = facts[slot.key]
    expected_scenario = scenario if slot.scenario == "context" else None
    if (type(token) is not str or token != fact["reference"] or fact["unit"] != slot.unit
            or fact["scope"] != slot.scope or fact["scenario"] != expected_scenario):
        raise ValueError("Token does not match the requested field, unit or scenario")
    snapshot = binding.view.snapshot
    context_id = projection["context_id"]
    if context is None:
        value = fact["value"]
        if (slot.scope != "validation_report" or value != REPORT_CODE or REPORT_CODE not in binding.view.report_codes
                or binding.view.run_id is not None or not binding.view.blocked):
            raise ValueError("Unapproved report evidence")
    else:
        if token.partition(":")[0] != context_id:
            raise ValueError("Foreign context token")
        section, _, key = slot.key.partition(".")
        expected_pointer = paths[section][key]
        value = context.resolve(snapshot, token)
        if not _same_value(value, resolve_pointer(data, expected_pointer)):
            raise ValueError("Evidence does not match the active selection")
        lineage = context.local_lineage(snapshot, token)
        if type(value) in (float, int) or (value is None and slot.unit is not None):
            if (lineage is None or lineage["field"] != {"run_id": binding.view.run_id, "pointer": expected_pointer}
                    or (lineage["unit"], lineage["scope"], lineage["scenario"]) != (slot.unit, slot.scope, expected_scenario)
                    or not _same_value(snapshot.resolve(lineage["field"]), value)):
                raise ValueError("Numerical or null result has no exact lineage")
        elif lineage is not None and lineage["field"] != {"run_id": binding.view.run_id, "pointer": expected_pointer}:
            raise ValueError("Categorical evidence came from a different field")
    if (not _same_value(value, fact["value"]) or type(value) not in slot.types
            or (type(value) is float and not isfinite(value))):
        raise ValueError("Unexpected value or type")
    return {
        "ref": token, "source_kind": "snapshot" if context else "validation_report", "context_id": context_id,
        "field_key": slot.key, "value": value,
        "value_state": "unavailable" if value is None and not slot.key.endswith(".fallback_outcome") else "present",
        "unit": slot.unit, "scope": slot.scope, "scenario": expected_scenario, "setting": slot.setting,
    }


def render_response(binding, question, candidates):
    """Render a complete set or reject it. Candidates carry no prose or values."""
    source = "snapshot" if binding.view.snapshot is not None else "validation_report"
    data = binding.view.snapshot.to_dict() if source == "snapshot" else None
    expected_scenarios = binding.scenarios or (None,)
    if (question.intent != binding.intent or question.scenarios != binding.scenarios
            or tuple(scenario for scenario, _, _, _ in candidates) != expected_scenarios):
        raise ValueError("Candidate contexts do not match the request")
    sections = {section: [] for section in _SECTIONS}
    evidence, contexts = {}, set()
    for primary_index, (scenario, context, projection, plan) in enumerate(candidates):
        if source == "snapshot":
            if context is None or context.to_dict() != projection:
                raise ValueError("Context was not produced by the local projection")
            paths = _snapshot_paths(binding, projection, scenario, data)
            identity = projection["context_id"]
            if identity in contexts:
                raise ValueError("A request cannot reuse a projection across scenarios")
            contexts.add(identity)
        else:
            if (context is not None or projection["context_id"] is not None or projection["scenario"] is not None
                    or binding.intent != "data_quality" or question.name != "blocked_issue"):
                raise ValueError("Unexpected report context")
            paths = None
        facts = facts_from_projection(projection)
        if (type(plan) is not dict or set(plan) != {"plan", "claims"} or plan["plan"] != question.name
                or type(plan["claims"]) is not list):
            raise ValueError("Invalid candidate plan")
        names = required_templates(question, facts, primary_index == 0)
        if len(plan["claims"]) != len(names):
            raise ValueError("Candidate omitted or added a requested claim")
        allowed_advice = {code for name in names for code in TEMPLATES[name].allowed_advice}
        for name, claim in zip(names, plan["claims"], strict=True):
            if (type(claim) is not dict or set(claim) != {"template_id", "slots"} or claim["template_id"] != name
                    or type(claim["slots"]) is not dict):
                raise ValueError("Candidate contains an unknown or unrequested claim")
            template = TEMPLATES[name]
            if (template.intent != binding.intent or set(claim["slots"]) != {slot.key for slot in template.slots}
                    or (template.section == "recommendations" and name not in allowed_advice)):
                raise ValueError("Template or review action is not permitted")
            items = [_evidence(slot, claim["slots"][slot.key], binding, context, projection, facts, paths, scenario, data)
                     for slot in template.slots]
            values = tuple(item["value"] for item in items)
            if not template.predicate(*values):
                raise ValueError("Facts do not support the proposed interpretation")
            statement = {"template_id": name, "text": template.render(values, scenario),
                         "evidence_refs": [item["ref"] for item in items]}
            if template.section == "recommendations":
                statement["advisory_only"] = True
            sections[template.section].append(statement)
            for item in items:
                previous = evidence.setdefault(item["ref"], item)
                if previous != item:
                    raise ValueError("An evidence token was reused with different metadata")

    reason = question.decline
    if question.name == "scope_refusal":
        return _response(binding, source, "refused", sections, evidence.values(), reason=reason)
    if any(item["template_id"].endswith("_missing") for item in sections["limitations"]):
        reason = reason or "result_unavailable"
    if not sections["findings"]:
        answer = sections["limitations"][0] if sections["limitations"] else None
        return _response(binding, source, "missing_evidence", sections, evidence.values(),
                         reason="result_unavailable", answer=answer)
    if reason and not any(existing["template_id"].endswith("_missing") for existing in sections["limitations"]):
        sections["limitations"].append(_reason_claim(reason))
    answer = sections["findings"][0]
    if question.name in {"b2_interval", "b2_grouped_method"}:
        answer = sections["uncertainty"][0]
    elif question.name == "risk":
        risk_findings = {item["template_id"]: item for item in sections["findings"]}
        conflict = next(item for item in evidence.values() if item["field_key"] == "evidence_risk.owner_conflict")
        answer = risk_findings["risk_owner"] if conflict["value"] else next(
            (risk_findings[name] for name in ("risk_fallback_failed", "risk_fallback_applied", "risk_status")
             if name in risk_findings), risk_findings["risk_owner"],
        )
    return _response(binding, source, "partial" if reason else "supported", sections, evidence.values(),
                     reason=reason, answer=answer)
