"""Map approved response citations into a local support and lineage view."""
from product_app.copilot_panel import Citation
from product_app.user_snapshot import resolve_pointer
from product_app.user_snapshot_context import _allowlisted_fields

SCENARIOS = {"existing", "usual", "advanced"}
DEPENDENCE = {"independent", "grouped_500m"}
LABELS = {
    "b0": "B0 heat demand", "b0_mwh_a": "B0 heat demand", "b1": "B1 area sensitivity",
    "b1_mwh_a": "B1 area sensitivity", "mean_gwh_a": "B2 mean", "p05_gwh_a": "B2 P05",
    "p95_gwh_a": "B2 P95", "p05_p95_width_gwh_a": "B2 P05–P95 width",
    "floor_area": "Floor-area proxy", "floor_area_m2": "Floor-area proxy", "status": "Calculation status",
    "route": "Matching route", "matching_route": "Matching route", "point_ids": "Retained evidence points",
    "point_id": "Evidence point", "owner_building_ids": "Geometric owners",
    "owner_conflict": "Cross-building ownership flag", "archetypes": "Candidate archetypes",
    "fallback_outcome": "Fallback outcome", "building_quantiles_available": "Building-level B2 availability",
    "building_level_b2_available": "Building-level B2 availability", "scope": "Calculation scope",
}


def _label(field):
    return LABELS.get(field, field.replace("_", " ").capitalize())


def demo_citations(response):
    sources = {entry["field_path"]: entry for entry in response["provenance"]}
    items = []
    for evidence in response["evidence"]:
        path = evidence["field_path"]
        sections = path.split("/")
        scenario = next((part for part in sections if part in SCENARIOS), None)
        setting = next((part for part in sections if part in DEPENDENCE), None)
        field = sections[-2] if sections[-1] in SCENARIOS else sections[-1]
        scope = {"aggregate_uncertainty_context": "dataset_aggregate", "object": "building"}.get(sections[1], "dataset")
        source = sources[path]
        items.append(Citation(_label(field), evidence["value"], evidence["unit"], scope, scenario, setting,
                              pointer=path, source=source["source_ref"], method=source["method_note"],
                              absent="No attempt" if field == "fallback_attempt" else "Unavailable"))
    return items


def user_citations(response, view):
    """Use the existing field catalogue and recheck each actual cited value locally."""
    data = view.snapshot.to_dict() if view.snapshot is not None else None
    intent = response["intent"]
    index = None
    if data is not None and intent in {"selected_building", "evidence_risk"}:
        index = next((i for i, row in enumerate(data["buildings"]) if row["building_id"] == view.selected_building), None)
        if index is None:
            raise ValueError("Selected record is unavailable")
    items = []
    for evidence in response["evidence"]:
        section, _, field = evidence["field_key"].partition(".")
        ptr, lineage = None, {}
        source = "Current validation report"
        if evidence["source_kind"] == "snapshot":
            if data is None or response["context_version"] != data["schema_version"] or view.run_id != data["run_id"]:
                raise ValueError("Citation is outside the active snapshot")
            scenario = evidence["scenario"] or "existing"
            paths = _allowlisted_fields(data, intent, index, scenario)
            ptr = paths[section][field]
            actual = resolve_pointer(data, ptr)
            if type(actual) is not type(evidence["value"]) or actual != evidence["value"]:
                raise ValueError("Citation cannot be resolved to the active value")
            lineage = data["provenance"].get(ptr, {})
            if lineage and (lineage["field"] != {"run_id": view.run_id, "pointer": ptr}
                            or (lineage["unit"], lineage["scenario"], lineage["scope"]) !=
                            (evidence["unit"], evidence["scenario"], evidence["scope"])):
                raise ValueError("Citation lineage does not match the displayed context")
            source = lineage.get("engine_ref", "Evidence Snapshot " + data["schema_version"])
        elif evidence["value"] not in view.report_codes:
            raise ValueError("Citation is outside the active validation report")
        items.append(Citation(_label(field), evidence["value"], evidence["unit"], evidence["scope"],
                              evidence["scenario"], evidence["setting"], pointer=ptr, token=evidence["ref"],
                              source=source, method=lineage.get("rule"), inputs=tuple(lineage.get("sources", ())),
                              dependencies=tuple(ref["pointer"] for ref in lineage.get("depends_on", ())),
                              absent="Unavailable" if evidence["value_state"] == "unavailable" else "No attempt"))
    return items
