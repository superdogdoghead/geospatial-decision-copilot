"""Display per-question Gemini review and locally resolved outcomes."""
from os import environ

import streamlit as st

from product_app.gemini_pilot_telemetry import CASE_QUESTIONS, MODEL, MODELS
from product_app.gemini_planner import GeminiPlanner, GeminiPlannerError
from product_app.gemini_workbench import LiveCopilot
from product_app.user_copilot import ask_user_copilot

OFFLINE = "Offline Mode"
GEMINI = "Gemini AI Mode"
_STATE = "gemini_workbench"
_PLANNERS = "gemini_session_planners"
# G-03 is a reviewed natural-language paraphrase unrelated to the completed G-01.
_EXAMPLE = CASE_QUESTIONS["G-03"]
_MESSAGES = {
    "scope_not_allowed": "Gemini is available only for a completed bundled synthetic CSV run.",
    "question_not_allowed": "This question was blocked locally. Remove identifying details or restricted instructions. No request was sent.",
    "missing_or_invalid_key": "The local credential is missing or has an invalid format.",
    "authentication": "Google rejected the credential or project authorization.",
    "quota": "Google rejected the request due to quota or rate limits.",
    "http_error": "Google returned an HTTP error.",
    "connection": "The connection to Google failed.",
    "schema": "Schema validation failed. Gemini did not return a valid structured response.",
    "semantic": "Semantic validation failed. The selectors are outside the approved interpretation contract.",
    "unsupported": "Gemini requested clarification or returned an unsupported interpretation.",
    "local_evidence_unavailable": "Gemini returned a valid interpretation. The current local evidence could not support an answer.",
    "stale": "The review was invalidated by a context change.",
    "not_approved": "The consent or request preview is no longer valid. Prepare a fresh preview.",
    "pilot_stopped": "Live requests are paused in this browser session. Offline Mode is available.",
    "busy": "There is already a live request in progress.",
    "incomplete": "Gemini returned an incomplete response. No continuation was requested.",
    "interaction_not_completed": "Gemini did not complete the interaction.",
}
_TIMEOUTS = {"connect_timeout", "read_timeout", "write_timeout", "deadline_exceeded", "timeout"}


def reset_gemini_panel():
    state = st.session_state.pop(_STATE, None)
    if state is not None:
        state["controller"].clear()


def render_gemini_panel(session, view, scenario, key, *, bundled):
    model = environ.get("GEMINI_MODEL", MODEL)
    if model not in MODELS:
        reset_gemini_panel()
        st.error("Gemini model configuration is outside the supported allowlist. Offline Mode is available.")
        return None
    context = (view, scenario, model)
    state = st.session_state.get(_STATE)
    if state is None or state["context"] != context:
        reset_gemini_panel()
        planners = st.session_state.setdefault(_PLANNERS, {})
        if model not in planners:
            planners[model] = GeminiPlanner.for_https(model=model)
        state = {"context": context, "controller": LiveCopilot(planners[model], session)}
        st.session_state[_STATE] = state
    controller = state["controller"]

    def clear_question():
        controller.clear()
        for field in ("outcome", "error", "origin"):
            state.pop(field, None)
        session.invalidate()

    credential_available = bool(environ.get("GEMINI_API_KEY"))
    st.markdown("#### Gemini configuration")
    st.text(f"Provider · Google Gemini API  |  Model · {model}")
    st.caption("Credential · Available locally" if credential_available else
               "Credential · Missing. Launch the local app with GEMINI_API_KEY in its process environment.")
    st.caption("Use a Free Tier project without paid billing. One request per approval and at most eight per browser session.")
    st.caption("Google receives the exact question you approve and a static capability catalogue. "
               "Do not enter names, contact details, addresses, identifiers, credentials or other private information. "
               "Local checks catch some patterns. Review the full preview yourself. "
               "The app does not attach CSVs, evidence snapshots, coordinates or results.")
    st.markdown("[Google data terms](https://ai.google.dev/gemini-api/terms)")
    with st.expander("Example questions"):
        for question in CASE_QUESTIONS.values():
            st.text(question)
    text = st.text_input("Synthetic question for Gemini", value=_EXAMPLE, key=key,
                         on_change=clear_question, max_chars=500)

    if st.button("Preview Gemini request", key=key + "_preview"):
        for field in ("outcome", "error", "origin"):
            state.pop(field, None)
        try:
            controller.prepare(text.strip(), bundled=bundled)
        except GeminiPlannerError as error:
            state["error"] = str(error)

    preview = controller.pending
    if preview is not None:
        st.markdown("#### Review one outbound request")
        st.text(f"Question · {preview.text}")
        st.text(f"{preview.request.method} {preview.request.endpoint}")
        st.text(f"Request SHA-256 · {preview.request.digest}")
        with st.expander("Exact outbound request body"):
            st.code(preview.request.body.decode("ascii"), language="json")
        agreed = st.checkbox(
            "I confirm Free Tier, accept Google’s data terms and consent to send this exact synthetic question.",
            key=preview.ticket,
        )
        if st.button("Send one request to Gemini", disabled=not (agreed and credential_available),
                     key=preview.ticket + "_send"):
            with st.spinner("Waiting for one Gemini response…"):
                state["outcome"] = controller.confirm(
                    preview, digest=preview.request.digest, consent=agreed, bundled=bundled,
                    api_key=environ.get("GEMINI_API_KEY"),
                )
            state["origin"] = ("Gemini interpretation", preview.text) if state["outcome"].published else None

    error = state.get("error")
    outcome = state.get("outcome")
    if error:
        st.warning(_MESSAGES.get(error, "Preview unavailable. Offline Mode remains available."))
    elif outcome is None:
        st.info("Live execution · Waiting for a reviewed request")
    else:
        _show_outcome(outcome)
        if outcome.status != "grounded" and st.button("Ask offline instead", key=key + "_fallback"):
            if ask_user_copilot(session, text):
                state["origin"] = ("Offline fallback", text)
    return state.get("origin")


def _show_outcome(outcome):
    status = outcome.status
    execution = outcome.execution
    if status == "grounded":
        st.success("Live execution · Gemini interpretation validated and grounded locally")
    elif status in _TIMEOUTS:
        st.warning("Provider failure · Request timed out. No retry was sent.")
    else:
        st.warning(_MESSAGES.get(status, "Provider response unavailable. Offline Mode remains available."))
    if execution is None:
        return
    telemetry = execution.telemetry
    if telemetry.http_status is not None:
        st.text(f"HTTP · {telemetry.http_status}")
    if telemetry.interaction_status is not None:
        st.text(f"Inference status · {telemetry.interaction_status}")
    if telemetry.latency_ms is not None:
        st.text(f"Latency · {telemetry.latency_ms} ms")
    if telemetry.input_tokens is not None or telemetry.output_tokens is not None:
        st.text(f"Input tokens · {telemetry.input_tokens if telemetry.input_tokens is not None else 'Unavailable'}")
        st.text(f"Output tokens · {telemetry.output_tokens if telemetry.output_tokens is not None else 'Unavailable'}")
    if execution.selectors is not None:
        with st.expander("Validated Gemini interpretation", expanded=True):
            st.json(execution.selectors)
    with st.expander("Request diagnostics", expanded=status == "semantic"):
        st.json(outcome.diagnostics())
