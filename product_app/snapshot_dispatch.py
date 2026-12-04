"""Explicit local dispatch to the isolated Demo or user-data consumer."""

from product_app.user_snapshot import EvidenceSnapshot, VERSION
from product_app.user_snapshot_context import build_user_context


def consume_snapshot(snapshot, request, *, building_id=None, scenario="existing"):
    """Explain a Demo question or build a user-data intent context.

    The 2.0.0 branch consumes a named intent and returns a context, not generated
    prose. Unknown and mismatched versions are rejected without fallback dispatch.
    """
    if isinstance(snapshot, EvidenceSnapshot):
        return build_user_context(snapshot, request, building_id=building_id, scenario=scenario)
    if not isinstance(snapshot, dict):
        raise TypeError("Expected a versioned snapshot")
    version = snapshot.get("schema_version")
    if version == VERSION:
        return build_user_context(EvidenceSnapshot.from_dict(snapshot), request,
                                  building_id=building_id, scenario=scenario)
    if version != "1.1.0":
        raise ValueError("Unsupported snapshot version")
    if building_id is not None or scenario != "existing":
        raise ValueError("Use the existing Demo question interface for 1.1.0")
    from product_app.copilot import explain

    return explain(snapshot, request)
