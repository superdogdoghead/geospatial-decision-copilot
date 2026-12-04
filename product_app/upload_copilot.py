"""Present the active upload Copilot without changing its request or answer contracts."""
import streamlit as st

from product_app.copilot_evidence import user_citations
from product_app.copilot_panel import question_input, render_answer, render_context
from product_app.gemini_panel import GEMINI, OFFLINE, render_gemini_panel, reset_gemini_panel
from product_app.user_copilot import ask_user_copilot
from product_app.user_copilot_session import capture_view


def upload_suggestions(view, scenario):
    if view.snapshot is None:
        return [("Explain the blocking issue", "Which validation problem blocks this upload?")] if view.report_codes else []
    data = view.snapshot.to_dict()
    record = next((row for row in data["buildings"] if row["building_id"] == view.selected_building), None)
    examples = []
    if record is not None:
        if record["b0_mwh_a"] is None:
            reason = "Why is floor area missing?" if record["status"] == "missing_floor" else "Why was this building excluded?"
            examples.append(("Explain the missing result", reason))
        else:
            examples.extend([
                (f"Explain {scenario.title()} B0", f"What is {scenario.title()} B0?"),
                ("Compare B0 scenario values", "Compare Existing, Usual and Advanced B0."),
            ])
        if record["nearest_cross_owner_flag"]:
            examples.append(("Review ownership conflict", "Why is there an ownership conflict?"))
        elif record["fallback_attempt"] is not None:
            attempt = record["fallback_attempt"]
            text = "Explain statistical fallback." if attempt["outcome"] == "applied" else "Why did fallback fail?"
            examples.append(("Inspect statistical fallback", text))
        else:
            examples.append(("Inspect matching evidence", "How was this building matched?"))
    examples.extend([
        ("Review dataset quality", "Summarize data quality and validation warnings."),
        (f"Explain aggregate B2 · {scenario.title()}", f"Show the {scenario.title()} B2 mean, P05 and P95."),
    ])
    return examples


def render_upload_copilot(workflow, building, prefix, scenario, *, synthetic, bundled=False):
    session = workflow.copilot
    view = capture_view(workflow.dataset_id, workflow.state.value, report=workflow.report,
                        acknowledgement=workflow.acknowledgement, snapshot=workflow.snapshot, building=building)
    session.observe(view)
    payload = view.snapshot.to_dict() if view.snapshot is not None else None
    dataset = payload["dataset"] if payload else None
    kind = "Synthetic CSV test" if (dataset["is_synthetic"] if dataset else synthetic) else "User-supplied CSV"
    details = tuple((label, value) for label, value in (
        ("Dataset ID", view.dataset_id), ("Input revision", view.input_revision), ("Run ID", view.run_id),
    ) if value is not None)
    mode = OFFLINE
    if bundled and payload and dataset["is_synthetic"]:
        mode = st.radio("Copilot mode", (OFFLINE, GEMINI), key=prefix + "copilot_mode",
                        horizontal=True, on_change=session.invalidate)
    if mode == OFFLINE:
        reset_gemini_panel()
    render_context(dataset=dataset["label"] if dataset else "Current upload", kind=kind, building=building,
                   scenario=scenario if dataset else None,
                   scope=("Selected building · B2 for the dataset aggregate" if building is not None
                          else "Dataset aggregate" if dataset else "Current validation report"),
                   version=payload["schema_version"] if payload else None, details=details,
                   copilot_label=GEMINI if mode == GEMINI else "Offline deterministic Copilot")
    key = prefix + "copilot_question"
    suggestions = upload_suggestions(view, scenario)
    if mode == GEMINI:
        origin = render_gemini_panel(session, view, scenario, key + "_gemini", bundled=bundled)
        if origin is None:
            return
        source, active_question = origin
    else:
        source = OFFLINE
        question = question_input(key, "Question about this upload", suggestions, session.invalidate)
        if question is not None:
            ask_user_copilot(session, question)
        active_question = st.session_state[key].strip()

    if st.session_state.get("upload_workflow") is not workflow:
        return
    response = session.current(view)
    if response is None:
        st.info("Ask about the selected result, its source evidence or aggregate B2. Name a scenario in result questions."
                if payload else "After a successful run, ask about calculated results. Review validation before calculating.")
        return
    try:
        citations = user_citations(response, view)
    except (TypeError, ValueError, KeyError, IndexError):
        st.error("Supporting evidence could not be verified against the active request.")
        return

    answer = response["answer"]["text"]
    reason = response["refusal_reason"]
    status = response["response_status"]
    if status == "missing_evidence" and reason and reason["code"] == "result_unavailable":
        status = "unavailable"
    alternative = None
    if suggestions:
        alt_index = -1 if reason and reason["code"] == "metric_out_of_scope" else 0
        alternative = suggestions[alt_index][1]
        if status == "unavailable":
            alternative = next((text for label, text in suggestions if label == "Review dataset quality"), None)
    offline_suggestions = source == "Offline fallback" and status == "refused" and suggestions
    if mode == GEMINI:
        st.caption(f"Answer source · {source}")
    render_answer(
        key=key + response["request_id"], status=status, question=active_question,
        answer=answer, citations=citations, alternative=None if offline_suggestions else alternative,
        findings=[row["text"] for row in response["findings"] if row["text"] != answer],
        uncertainty=[row["text"] for row in response["uncertainty"] if row["text"] != answer],
        limitations=[row["text"] for row in response["limitations"] if row["text"] != answer],
        advice=[row["text"] for row in response["recommendations"]],
    )
    if offline_suggestions:
        st.markdown("**Supported offline questions**")
        for _, example in suggestions[:3]:
            st.text(example)
