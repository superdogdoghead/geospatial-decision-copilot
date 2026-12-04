"""Allowlisted read-only contexts for the separate 2.0.0 consumer."""

from dataclasses import dataclass, field
import json
from uuid import uuid4

from product_app.user_snapshot import EvidenceSnapshot, VERSION, resolve_pointer

INTENTS = ("selected_building", "dataset_summary", "evidence_risk", "data_quality", "aggregate_b2")
_SCENARIOS = ("existing", "usual", "advanced")
_BUILDING_INTENTS = {"selected_building", "evidence_risk"}
_QUALITY_CODES = {"STOREYS_MISSING", "EVIDENCE_UNRESOLVED", "CSV_FORMULA_TEXT_LITERAL"}


@dataclass(frozen=True)
class EvidenceContext:
    """Safe projection with a private local token index. Export only via to_dict()."""

    _payload: bytes = field(repr=False)
    _run_id: str = field(repr=False)
    _references: tuple[tuple[str, str], ...] = field(repr=False)

    def to_dict(self):
        return json.loads(self._payload)

    def _pointer(self, data, token):
        if data["run_id"] != self._run_id:
            raise ValueError("Context reference belongs to a different run")
        pointer = dict(self._references).get(token)
        if pointer is None:
            raise ValueError("Reference is absent from this context")
        return pointer

    def resolve(self, snapshot: EvidenceSnapshot, token):
        data = snapshot.to_dict()
        return resolve_pointer(data, self._pointer(data, token))

    def local_lineage(self, snapshot: EvidenceSnapshot, token):
        """Look up detailed lineage locally for a token issued to this context."""
        data = snapshot.to_dict()
        return data["provenance"].get(self._pointer(data, token))


def _demand_fields(data, *, index, scenario):
    base = f"/buildings/{index}"
    row = data["buildings"][index]
    return {
        "floor_area": f"{base}/floor_area_m2",
        **{
            model[:2]: f"{base}/{model}" if row[model] is None else f"{base}/{model}/{scenario}"
            for model in ("b0_mwh_a", "b1_mwh_a")
        },
    }


def _allowlisted_fields(data, intent, index, scenario):
    """Return only explicit paths. Free-form source metadata is never consulted."""
    if intent in _BUILDING_INTENTS:
        base = f"/buildings/{index}"
        row = data["buildings"][index]
        match = {
            "status": f"{base}/status", "matching_route": f"{base}/assignment_route",
            "owner_conflict": f"{base}/nearest_cross_owner_flag",
            "fallback_outcome": f"{base}/fallback_attempt" if row["fallback_attempt"] is None
            else f"{base}/fallback_attempt/outcome",
        }
        if row["fallback_attempt"] is not None:
            match["fallback_reason"] = f"{base}/fallback_attempt/reason_code"
            match["unmatched_reason"] = f"{base}/fallback_attempt/matching_reason"
        impact = _demand_fields(data, index=index, scenario=scenario)
        if intent == "evidence_risk":
            return {
                "evidence_risk": match,
                "uncertainty_risk": {"building_quantiles_available": "/building_level_quantiles_available"},
                "decision_impact": impact,
            }
        return {"selected_building": {
            **match, **impact,
            **{f"{field}_reason": f"{base}/null_reasons/{field}" for field in
               ("floor_area_m2", "b0_mwh_a", "b1_mwh_a") if field in row["null_reasons"]},
        }}
    if intent == "dataset_summary":
        return {"summary": {
            "accepted": "/validation/accepted_buildings",
            "contributors": "/eligible_buildings", "excluded": "/excluded_buildings",
            "coverage_scope": "/spatial/coverage_scope",
            "b0": f"/baseline/{scenario}/b0_gwh_a", "b1": f"/baseline/{scenario}/b1_gwh_a",
        }}
    if intent == "data_quality":
        indices = {}
        for index, issue in enumerate(data["validation"]["issues"]):
            if issue["code"] in _QUALITY_CODES:
                indices.setdefault(issue["code"], index)
        return {
            "quality": {
                "warnings": "/validation/warning_count", "blockers": "/validation/blocking_errors",
                "missing_floor": "/status_counts/missing_floor", "unresolved": "/status_counts/unresolved",
                "excluded": "/excluded_buildings",
            },
            "issue_codes": {code: f"/validation/issues/{index}/code" for code, index in indices.items()},
        }
    aggregate = {
        "scope": "/b2_scope", "contributors": "/eligible_buildings", "excluded": "/excluded_buildings",
        "seed": "/dataset/seed", "draws": "/dataset/draws",
        "building_quantiles_available": "/building_level_quantiles_available",
    }
    settings = {}
    for setting in ("independent", "grouped_500m"):
        prefix = f"/b2/{setting}"
        settings[setting] = {
            "unsupported_building_draws": f"{prefix}/unsupported_lookup_building_draws",
            **{stat: f"{prefix}/scenarios/{scenario}/{stat}" for stat in
               ("mean_gwh_a", "p05_gwh_a", "p95_gwh_a", "p05_p95_width_gwh_a")},
        }
    return {"aggregate": aggregate, **settings}


def build_user_context(snapshot, intent, *, building_id=None, scenario="existing"):
    """Build one local 2.0.0 context. Identifiers and detailed provenance stay local."""
    if not isinstance(snapshot, EvidenceSnapshot):
        raise TypeError("A validated Evidence Snapshot 2.0.0 is required")
    if intent not in INTENTS or scenario not in _SCENARIOS:
        raise ValueError("Unsupported context intent or scenario")
    data = snapshot.to_dict()
    index = None
    if intent in _BUILDING_INTENTS:
        if building_id is None:
            raise ValueError("Select exactly one building for this context")
        index = next((i for i, row in enumerate(data["buildings"]) if row["building_id"] == building_id), None)
        if index is None:
            raise ValueError("Selected building is unavailable in this run")
    elif building_id is not None:
        raise ValueError("Dataset contexts do not accept a selected building")

    alias = uuid4().hex
    references = []

    def fact(path):
        token = f"{alias}:{len(references)}"
        references.append((token, path))
        value = resolve_pointer(data, path)
        lineage = data["provenance"].get(path)
        # A nullable demand block has no scenario pointer. Its request still
        # names a scenario, and the exact missing block is used as evidence.
        return {
            "value": value,
            "unit": lineage["unit"] if lineage else None,
            "scenario": lineage["scenario"] if lineage else None,
            "scope": lineage["scope"] if lineage else (
                "building" if path.startswith("/buildings/") else
                "dataset_aggregate" if path == "/b2_scope" else "run"
            ),
            "reference": token,
        }

    fields = _allowlisted_fields(data, intent, index, scenario)
    payload = {
        "schema_version": VERSION, "context_kind": intent, "context_id": alias,
        "dataset_kind": data["dataset"]["dataset_kind"], "is_synthetic": data["dataset"]["is_synthetic"],
        "scenario": None if intent == "data_quality" else scenario,
        "facts": {section: {name: fact(path) for name, path in paths.items()} for section, paths in fields.items()},
    }
    if index is not None:
        payload["selection"] = "selected_record"
    return EvidenceContext(json.dumps(payload, allow_nan=False, separators=(",", ":")).encode(),
                           data["run_id"], tuple(references))
