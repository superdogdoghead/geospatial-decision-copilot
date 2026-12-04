"""Offline orchestration for user-owned CSV explanations."""
from copy import deepcopy
from uuid import uuid4

from jsonschema.exceptions import ValidationError

from product_app.snapshot_dispatch import consume_snapshot
from product_app.user_copilot_contract import REPORT_CODE
from product_app.user_copilot_grounding import local_notice, render_response
from product_app.user_copilot_planner import classify_question, plan_offline


def _blocked_projection():
    return {"context_id": None, "scenario": None, "facts": {"issue_codes": {
        REPORT_CODE: {"reference": uuid4().hex + ":0", "value": REPORT_CODE,
                      "unit": None, "scenario": None, "scope": "validation_report"},
    }}}


def _preflight(binding, question):
    view = binding.view
    if question.name == "denied":
        return local_notice(binding, "unauthorized_action", question.decline)
    if view.snapshot_error:
        return local_notice(binding, "refused", view.snapshot_error)
    if question.name == "refused":
        return local_notice(binding, "refused", question.decline)
    if view.snapshot is None:
        if question.name == "scope_refusal":
            return local_notice(binding, "refused", question.decline)
        if question.name == "blocked_issue" and view.report_codes == (REPORT_CODE,):
            return None
        return local_notice(binding, "missing_evidence", "validation_blocked" if view.blocked else "no_completed_run")
    if question.intent in {"selected_building", "evidence_risk"} and not any(
        item["building_id"] == view.selected_building for item in view.snapshot.to_dict()["buildings"]
    ):
        return local_notice(binding, "refused", "selection_out_of_scope")
    return None


def ask_user_copilot(session, question_text, *, planner=plan_offline):
    """Submit one request against the observed view. Render only via session.current()."""
    view, generation = session.capture()
    if view is None:
        return False
    question = classify_question(question_text, view.selected_building)
    return execute_classified_question(session, question, expected_view=view, expected_generation=generation,
                                       planner=planner)


def execute_classified_question(session, question, *, expected_view, expected_generation, planner=plan_offline):
    """Run the existing local evidence pipeline for a bound, locally admitted question."""
    view = expected_view
    binding = session.start(question.intent, question.scenarios,
                            expected_view=view, expected_generation=expected_generation)
    if binding is None:
        return False
    response = _preflight(binding, question)
    if response is not None:
        return session._publish(binding, response)

    candidates = []
    try:
        for index, scenario in enumerate(binding.scenarios or (None,)):
            if not session.is_active(binding):
                return False
            if view.snapshot is None:
                context, projection = None, _blocked_projection()
            else:
                selected = view.selected_building if binding.intent in {"selected_building", "evidence_risk"} else None
                context = consume_snapshot(view.snapshot, binding.intent, building_id=selected, scenario=scenario or "existing")
                projection = context.to_dict()
            # The planner sees a disposable copy and cannot mutate the gate's facts.
            planner_input = deepcopy(projection)
            candidate = planner(question, planner_input, primary=index == 0)
            candidates.append((scenario, context, projection, candidate))
        if not session.is_active(binding):
            return False
        response = render_response(binding, question, candidates)
    except (ValidationError, TypeError, ValueError, KeyError, AttributeError):
        response = local_notice(binding, "refused", "invalid_grounding")
    return session._publish(binding, response)
