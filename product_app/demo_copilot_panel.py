"""Bind the demo panel to an exact selected Snapshot 1.1.0."""
from hashlib import sha256
import json

from jsonschema import ValidationError
import streamlit as st

from product_app import copilot
from product_app.copilot_evidence import demo_citations
from product_app.copilot_panel import question_input, render_answer, render_context


def clear_demo_explanation():
    st.session_state.pop("explanation", None)
    st.session_state.pop("demo_explanation_context", None)


def demo_suggestions(snapshot, scenario):
    obj = snapshot["object"]
    attempt = obj["fallback_attempt"]
    questions = [f"What is {scenario.title()} B0?",
                 "Explain grouped B2 uncertainty." if scenario == "existing" else f"Explain {scenario.title()} grouped B2 uncertainty.",
                 "What should I review about this match?"]
    if attempt is not None:
        questions.append("Was the statistical fallback measured?" if attempt["outcome"] == "applied" else "Why did fallback fail?")
    elif obj["assignment"]["owner_conflict"]:
        questions.append("Why is this an ownership conflict?")
    elif obj["status"] == "missing_floor":
        questions.append(f"Why is floor area missing and what is {scenario.title()} B0?")
    else:
        questions.append(f"How does B1 change the {scenario.title()} result?")
    return [(question, question) for question in questions]


def render_demo_copilot(snapshot, scenario):
    obj = snapshot["object"]
    dataset = snapshot["dataset"]
    building = obj["building_id"]
    # Bind the whole immutable view, including assumptions and settings, to the response.
    fingerprint = sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    context = (fingerprint, scenario)
    if st.session_state.get("demo_explanation_context") != context:
        clear_demo_explanation()
    render_context(dataset=dataset["label"].capitalize(), kind="Synthetic demo", building=building, scenario=scenario,
                   scope="Selected building · B2 for the whole demo", version=snapshot["schema_version"],
                   details=(("Fixture", dataset["fixture_path"]),), details_label="Fixture source")
    suggestions = demo_suggestions(snapshot, scenario)
    question = question_input("demo_copilot_question", "Question about this building or demo", suggestions, clear_demo_explanation)
    if question is not None:
        clear_demo_explanation()
        try:
            response = copilot.explain(snapshot, question)
        except (ValidationError, TypeError, KeyError, ValueError):
            st.error("The Mock could not produce a validated explanation for this snapshot.")
            return
        st.session_state["explanation"] = (building, question, response)
        st.session_state["demo_explanation_context"] = context

    saved = st.session_state.get("explanation")
    if saved is None or st.session_state.get("demo_explanation_context") != context:
        st.info("Ask about the selected result, its source evidence or aggregate B2. Name a scenario in result questions.")
        return
    _, question, response = saved
    refusal = response["answer"]["refusal_reason"]
    findings = response["finding"]
    citations = demo_citations(response)
    unavailable = bool(findings and any(
        item.pointer in findings[0]["field_paths"] and item.value is None and item.unit in {"MWh/a", "m²"}
        for item in citations
    ))
    status = "refused" if refusal else "unavailable" if unavailable else "supported"
    alternative = suggestions[1][1] if refusal == "Building-level B2 quantiles are unavailable." else suggestions[2][1]
    render_answer(
        key="demo_answer", status=status, question=question, answer=response["answer"]["text"],
        findings=[row["text"] for row in findings if row["text"] != response["answer"]["text"]],
        uncertainty=[row["text"] for row in response["uncertainty"]["notes"]],
        limitations=[row["text"] for row in response["uncertainty"]["limitations"] if row["text"] != refusal],
        advice=[row["text"] for row in response["recommendation"]], citations=citations, alternative=alternative, demo=True,
        focus=findings[0]["field_paths"] if findings else (),
    )
