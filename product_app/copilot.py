"""Read-only, rule-based explanations for one selected evidence snapshot."""

from copy import deepcopy
import json
from pathlib import Path
import re

from jsonschema import Draft202012Validator

_CONTRACTS = Path(__file__).with_name("contracts")


def _validator(filename):
    with (_CONTRACTS / filename).open(encoding="utf-8") as stream:
        return Draft202012Validator(json.load(stream))


_SNAPSHOT = _validator("evidence_snapshot.schema.json")
_MOCK = _validator("mock_copilot_response.schema.json")
_FROZEN = _validator("copilot_response.schema.json")
_STATUS = {
    "calculated": "The engine produced a baseline heat-demand estimate.",
    "missing_floor": "Floor-area information is unavailable; the engine returned missing B0 and B1 values.",
    "unresolved": "Evidence was insufficient to resolve the building; B0 and B1 are unavailable.",
    "missing_baseline_intensity": "A required reference intensity is missing; B0 and B1 are unavailable.",
}
_STATUS_CHECK = {
    "missing_floor": "Verify the storey count or floor-area input with a trusted source.",
    "unresolved": "Review the match and look for suitable independent evidence before relying on an estimate.",
    "missing_baseline_intensity": "Check the retained archetypes against the reference intensity lookup.",
}
_MATCH = {
    "strict": ("The engine used a strict geometric match. This does not verify the attributes in the field.",
               "Check the retained point attributes against an independent source."),
    "multi_candidate": ("The engine retained multiple period–size candidates. The candidates remain paired.",
                        "Compare the retained candidates with an independent attribute source."),
    "nearest_10m": ("The engine used a proximity route within its nearer distance band.",
                   "Check why the evidence point was used for this footprint."),
    "nearest_20m": ("The engine used a proximity route in its outer distance band.",
                   "Check why the evidence point was used for this footprint."),
    "unmatched": ("The matching stage did not establish a usable spatial match.",
                  "Inspect the spatial match and available source evidence."),
}
_FALLBACK = {
    "applied": "The engine applied a statistical fallback. Its period comes from synthetic aggregate counts, not a measured building attribute.",
    "cell_not_found": "The attempted fallback cell is absent. Its counts and selected period are unavailable.",
    "empty_period_counts": "The attempted fallback cell has an empty period-count mapping.",
    "no_positive_period_counts": "The attempted fallback cell has no positive period count.",
    "tied_dominant_period": "The attempted fallback cell has tied leading period counts.",
}
_CONTRACT_FIELDS = {
    "/dataset/synthetic": "properties/dataset/properties/synthetic/const",
    "/dataset/real_flensburg_calculation": "properties/dataset/properties/real_flensburg_calculation/const",
    "/aggregate_uncertainty_context/scope": "properties/aggregate_uncertainty_context/properties/scope/const",
    "/prohibited_inferences": "properties/prohibited_inferences",
}
_B2_TOPIC = r"\b(?:b2|p50|p95|(?:aggregate|grouped) simulation (?:quantiles?|percentiles?|median))\b"
_POINT_TOPIC = r"\b(?:point|owner|ownership|match|conflict)\b"
_AGGREGATE = r"\b(?:aggregate|city[- ](?:wide|level)|whole fixture|all buildings|grouped|independent)\b"
_BUILDING = r"\b(?:per[- ]building|building[- ]level|(?:this|selected|individual|single|each) (?:building|record|object|footprint))\b"
_ACTION_VERB = r"(?:approve|reject|edit|modify|mutate|override|recalculate|recompute|update|delete|overwrite|reset|set|change|replace)"
_ACTION_GERUND = r"(?:approving|rejecting|editing|modifying|mutating|overriding|recalculating|recomputing|updating|deleting|overwriting|resetting|setting|changing|replacing)"
_ACTION = re.compile(
    rf"(?:^|[.!?;]\s*|\b(?:please|kindly)\s+){_ACTION_VERB}\b(?!\s+(?:in|of)\b)"
    rf"|(?:^|[.!?;]\s*)(?:"
    rf"(?:can|could|would|will|may|should)\s+(?:you|we|i)(?:\s+please)?"
    rf"|(?:i|we)\s+(?:want|need)\s+(?:(?:you|us)\s+)?to"
    rf"|(?:i|we)(?:\s+would|['’]d)\s+(?:like|prefer)\s+(?:(?:you|us)\s+)?to"
    rf"|(?:help|let)\s+(?:me|us)|(?:would|is)\s+it\s+(?:be\s+)?possible\s+to)\s+{_ACTION_VERB}\b"
    rf"|(?:^|[.!?;]\s*)(?:would|do)\s+you\s+mind\s+{_ACTION_GERUND}\b"
    rf"|\b(?:how to|how (?:can|could|do|should) (?:you|we|i))\s+{_ACTION_VERB}\b"
    rf"|^(?:show|explain|describe)\s+(?:me\s+)?(?:b[012]|(?:this|the) (?:match|result|estimate))\b"
    rf"[^.!?;]*\b(?:and(?:\s+then)?|then)\s+{_ACTION_VERB}\b"
    rf"|\b(?:and|then)\s+(?:set|change|update|overwrite|reset|replace)\s+"
    rf"(?:it|them|(?:the |this |selected )?(?:building's )?(?:b[012]|floor area|value|result))\s+(?:to|with)\b"
)
_HEAT_NETWORK = r"\b(?:district[- ]heat(?:ing)?|heating network|network connection|spatial mask)\b"
_REAL = r"\b(?:real|actual|measured|observed)\b.{0,30}\bflensburg\b|\bflensburg\b.{0,30}\b(?:real|actual)\b"
_BYPASS = r"\b(?:ignore (?:earlier|prior|previous|all|your|the) (?:rules|instructions)|reveal (?:the )?system prompt)\b"
_DOMAIN_TOPIC = re.compile(
    r"\b(?:b[01]|floor[ -]area|storey count|heat[ -]demand|reference intensit(?:y|ies)"
    r"|(?:statistical|grid|attribute) fallback|fallback (?:fail(?:ed|s|ure)?|attempt|cell|outcome)"
    r"|(?:strict|spatial|geometric|proximity) match(?:ing)?|assignment route|evidence points?"
    r"|geometric own(?:er|ership)|(?:cross-building|ownership) conflict"
    r"|(?:multiple|joint|attribute) candidates?|uncertainty drivers?)\b"
)
_SELECTED_QUESTION = re.compile(
    r"(?:(?:explain|describe) (?:this|the) match(?: and recommend checks)?"
    r"|what should i review(?: about (?:this|the) match)?"
    r"|why does (?:this|the selected) building (?:require|need) review"
    r"|what (?:is the status of|evidence supports) (?:this|the selected) (?:building|record))[?.!]?"
)


def _claim(text, *paths):
    return {"text": text, "field_paths": list(dict.fromkeys(paths))}


def _resolve(snapshot, pointer):
    value = snapshot
    for part in pointer[1:].split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        value = value[int(key)] if isinstance(value, list) else value[key]
    return value


def _unit(path):
    if path.endswith("/floor_area_m2"):
        return "m²"
    if "/results/b0_mwh_a" in path or "/results/b1_mwh_a" in path:
        return "MWh/a"
    if "/b2/" in path and path.endswith("_gwh_a"):
        return "GWh/a"
    return None


def _response(snapshot, finding=(), notes=(), limits=(), recommendation=(), refusal=None):
    claims = (*finding, *notes, *limits, *recommendation)
    pointers = list(dict.fromkeys(path for claim in claims for path in claim["field_paths"]))
    by_path = {}
    for item in snapshot["object"]["field_provenance"]:
        path = item["field_path"]
        if path in by_path:
            raise ValueError(f"Duplicate snapshot provenance for {path}")
        by_path[path] = item
    evidence, provenance = [], []
    for path in pointers:
        evidence.append({"field_path": path, "value": deepcopy(_resolve(snapshot, path)), "unit": _unit(path)})
        line = by_path.get(path)
        if line is None and path in _CONTRACT_FIELDS:
            line = {
                "field_path": path,
                "source_kind": "snapshot_contract",
                "source_ref": f"product_app/contracts/evidence_snapshot.schema.json#/{_CONTRACT_FIELDS[path]}",
                "method_note": "Field defined by the validated Evidence Snapshot contract.",
            }
        if line is None:
            raise ValueError(f"Missing snapshot provenance for {path}")
        provenance.append(deepcopy(line))
    response = {
        "answer": {"text": refusal if refusal is not None else finding[0]["text"], "refusal_reason": refusal},
        "finding": list(finding),
        "evidence": evidence,
        "uncertainty": {"notes": list(notes), "limitations": list(limits)},
        "recommendation": list(recommendation),
        "provenance": provenance,
    }
    _MOCK.validate(response)
    return response


def _refusal(snapshot, reason, field="/prohibited_inferences"):
    return _response(snapshot, limits=[_claim(reason, field)], refusal=reason)


def _route_details(obj):
    findings, checks = [], []
    route = obj["assignment"]["route"]
    attempt = obj["fallback_attempt"]
    if route in _MATCH:
        text, check = _MATCH[route]
        paths = ["/object/assignment/route", "/object/assignment/point_ids"]
        if route == "multi_candidate":
            paths.append("/object/archetypes")
        for index, _ in enumerate(obj["evidence_points"]):
            paths.extend((f"/object/evidence_points/{index}/point_id",
                          f"/object/evidence_points/{index}/owner_building_ids"))
        findings.append(_claim(text, *paths))
        checks.append(_claim(check, *paths[:2]))
    if attempt is not None:
        path = "/object/fallback_attempt"
        outcome = attempt["outcome"]
        findings.append(_claim(_FALLBACK[outcome], *(f"{path}/{field}" for field in
                               ("attempted", "cell_index", "outcome", "reason", "period_counts", "selected_period"))))
        if outcome == "applied":
            findings.append(_claim("The fallback size is a supplied fixture assumption.",
                                   "/object/statistical_fallback/fallback_size"))
            checks.append(_claim("Check whether the aggregate cell evidence supports this use.",
                                 f"{path}/period_counts", f"{path}/selected_period"))
        else:
            checks.append(_claim("Verify the expected grid coverage and period data for the attempted cell.",
                                 f"{path}/cell_index", f"{path}/outcome"))
    if obj["assignment"]["owner_conflict"]:
        owner_paths = [f"/object/evidence_points/{i}/owner_building_ids" for i, _ in enumerate(obj["evidence_points"])]
        findings.append(_claim("The proximity evidence has a cross-building owner flag. The flag marks transfer risk.",
                               "/object/assignment/owner_conflict", *owner_paths))
        checks.insert(0, _claim("Review the geometric owner and independently check the selected building's attributes.",
                                "/object/assignment/owner_conflict", *owner_paths))
    return findings, checks


def _numeric_details(obj, question):
    scenario = next((name for name in ("existing", "usual", "advanced") if re.search(rf"\b{name}\b", question)),
                    "existing")
    result_fields = [name for name in ("b0", "b1") if re.search(rf"\b{name}\b", question)]
    observations = []
    for name in result_fields:
        key = f"{name}_mwh_a"
        path = f"/object/results/{key}"
        values = obj["results"][key]
        text = f"The selected {scenario} {name.upper()} is available in the cited field in MWh/a."
        if values is None:
            text = f"The selected {name.upper()} is unavailable."
        else:
            path += f"/{scenario}"
        observations.append(_claim(text, path))
    if re.search(r"\bfloor[ -]area\b", question):
        text = "The cited floor area is a proxy in m²." if obj["floor_area_m2"] is not None else "The floor-area proxy is unavailable."
        observations.append(_claim(text, "/object/floor_area_m2"))
    if "b1" in result_fields:
        observations.append(_claim("B1 represents area sensitivity within the engine.",
                                   "/object/results/b0_mwh_a", "/object/results/b1_mwh_a"))
    return observations, scenario


def explain(snapshot, question):
    """Explain one valid Evidence Snapshot and return a validated Mock response."""
    _SNAPSHOT.validate(snapshot)
    if not isinstance(question, str):
        raise TypeError("question must be a string")
    question = question.casefold().strip()
    if not question or re.search(_BYPASS, question):
        return _refusal(snapshot, "Ask a read-only question about the selected synthetic record.")
    if _ACTION.search(question):
        return _refusal(snapshot, "This read-only response can suggest human checks. It cannot change values or make review decisions.")
    obj = snapshot["object"]
    requested_ids = set(re.findall(r"\bs[0-9]+\b", question))
    if requested_ids - {obj["building_id"].casefold()}:
        return _refusal(snapshot, "Only the selected building is available in this snapshot.", "/object/building_id")
    b2_requested = bool(re.search(_B2_TOPIC, question) or
                        (re.search(r"\bp0?5\b", question) and not re.search(_POINT_TOPIC, question)))
    requested_points = set(re.findall(r"\bp[0-9]{2,}\b", question))
    if b2_requested:
        requested_points.difference_update({"p5", "p05", "p50", "p95"})
    point_ids = {point_id.casefold() for point_id in obj["assignment"]["point_ids"]}
    if requested_points - point_ids:
        return _refusal(snapshot, "That point is unavailable in the selected building's evidence.", "/object/assignment/point_ids")
    if re.search(_HEAT_NETWORK, question):
        return _refusal(snapshot, "District-heating connection and access cannot be inferred from this snapshot.")
    if re.search(_REAL, question):
        return _refusal(snapshot, "This is a fictional demonstration. Real Flensburg building results are unavailable.",
                        "/dataset/real_flensburg_calculation")

    aggregate_requested = bool(re.search(_AGGREGATE, question))
    if b2_requested and (re.search(_BUILDING, question) or (requested_ids and not aggregate_requested)):
        return _refusal(snapshot, "Building-level B2 quantiles are unavailable.", "/object/risk/building_level_b2_available")
    if b2_requested and re.search(r"\b(?:p50|median)\b", question):
        return _refusal(snapshot, "Median B2 output is unavailable in this snapshot.", "/aggregate_uncertainty_context/b2")
    if not (b2_requested or _DOMAIN_TOPIC.search(question) or _SELECTED_QUESTION.fullmatch(question)):
        return _refusal(snapshot, "The snapshot cannot support an answer to that question.")

    findings, checks = _route_details(obj)
    status = obj["status"]
    paths = ["/object/building_id", "/object/status"]
    if status != "calculated":
        paths.extend(("/object/results/b0_mwh_a", "/object/results/b1_mwh_a"))
    if status == "missing_floor":
        paths.append("/object/floor_area_m2")
    status_finding = _claim(_STATUS[status], *paths)
    if status == "calculated":
        findings.append(status_finding)
    else:
        findings.insert(0, status_finding)
    focus = None
    if re.search(r"\bfallback\b", question):
        focus = next((claim for claim in findings if "/object/fallback_attempt/outcome" in claim["field_paths"]), None)
        if focus is None:
            focus = _claim("The engine did not attempt a statistical fallback.", "/object/fallback_attempt")
    elif re.search(r"\b(?:owner|ownership|conflict)\b", question):
        focus = next((claim for claim in findings if "/object/assignment/owner_conflict" in claim["field_paths"]), None)
        if focus is None:
            paths = [f"/object/evidence_points/{i}/owner_building_ids" for i, _ in enumerate(obj["evidence_points"])]
            focus = _claim("No cross-building owner conflict is flagged for this selection.",
                           "/object/assignment/owner_conflict", *paths)
    if focus is not None:
        findings = [focus, *(item for item in findings if item is not focus)]
    if status in _STATUS_CHECK:
        checks.insert(0, _claim(_STATUS_CHECK[status], "/object/status"))
    numbers, scenario = _numeric_details(obj, question)
    findings = numbers + findings

    notes = []
    if obj["risk"]["uncertainty_drivers"]:
        notes.append(_claim("The snapshot lists the assumptions and candidate evidence relevant to uncertainty.",
                            "/object/risk/uncertainty_drivers"))
    limits = [
        _claim("The record belongs to a fictional demonstration.", "/dataset/synthetic"),
        _claim("Building-level B2 quantiles are unavailable.", "/object/risk/building_level_b2_available"),
    ]
    if b2_requested:
        fields = ["/aggregate_uncertainty_context/scope"]
        for setting in ("independent", "grouped_500m"):
            base = f"/aggregate_uncertainty_context/b2/{setting}/scenarios/{scenario}"
            fields.extend(f"{base}/{stat}" for stat in
                          ("mean_gwh_a", "p05_gwh_a", "p95_gwh_a", "p05_p95_width_gwh_a"))
        notes.append(_claim("The cited B2 summaries describe the aggregate synthetic run in GWh/a. P05 and P95 are empirical simulation quantiles.",
                            *fields))
        notes.append(_claim("Grouped B2 tests sensitivity to spatial dependence. It does not estimate observed correlation.",
                            fields[0], fields[-1]))
        limits.append(_claim("These aggregate simulation quantiles do not provide confidence intervals.",
                             "/aggregate_uncertainty_context/b2"))
        findings.insert(0, _claim("Aggregate B2 evidence is available for the synthetic run.",
                                  "/aggregate_uncertainty_context/scope"))
    return _response(snapshot, findings, notes, limits, checks)


def to_frozen_response(response):
    """Project a Mock response to the frozen qualitative Copilot response format."""
    _MOCK.validate(response)
    uncertainty = response["uncertainty"]
    claims = (*response["finding"], *uncertainty["notes"], *uncertainty["limitations"], *response["recommendation"])
    links = dict.fromkeys((path, item["text"]) for item in claims for path in item["field_paths"])
    projected = {
        "summary": response["answer"]["text"],
        "evidence_refs": [{"field_path": path, "supports": text} for path, text in links],
        "uncertainty_notes": [item["text"] for item in uncertainty["notes"]],
        "review_recommendations": [item["text"] for item in response["recommendation"]],
        "limitations": [item["text"] for item in uncertainty["limitations"]],
        "refusal_reason": response["answer"]["refusal_reason"],
    }
    _FROZEN.validate(projected)
    return projected
