"""Shared presentation for read-only answers from the two offline explainers."""
from dataclasses import dataclass
import json

import streamlit as st


SCOPES = {"building": "Building", "dataset_aggregate": "Dataset aggregate", "run": "Dataset run",
          "dataset": "Dataset", "validation_report": "Validation report"}
SETTINGS = {"independent": "Independent", "grouped_500m": "Grouped · 500 m"}
STATUSES = {
    "supported": "Supported answer",
    "partial": "Partial explanation",
    "missing_evidence": "Insufficient evidence",
    "unavailable": "Result unavailable",
    "refused": "Unsupported question",
    "unauthorized_action": "Read-only action declined",
}


@dataclass(frozen=True)
class Citation:
    label: str
    value: object
    unit: str | None
    scope: str
    scenario: str | None = None
    setting: str | None = None
    pointer: str | None = None
    token: str | None = None
    source: str | None = None
    method: str | None = None
    inputs: tuple = ()
    dependencies: tuple = ()
    absent: str = "Unavailable"

    def display_value(self):
        if self.value is None:
            return self.absent
        return json.dumps(self.value, ensure_ascii=False) if isinstance(self.value, (bool, dict, list)) else str(self.value)


def render_context(*, dataset, kind, building, scenario, scope, version=None, details=(),
                   details_label="Dataset and run identifiers", copilot_label="Offline deterministic Copilot"):
    st.subheader("Evidence-grounded Copilot")
    st.caption(copilot_label)
    with st.container(border=True):
        st.markdown("**Current context**")
        st.text(f"Dataset · {dataset} ({kind})")
        if building is not None:
            st.text(f"Building · {building}")
        if scenario is not None:
            st.text(f"View scenario · {scenario.title()}")
        st.text(f"Scope · {scope}")
        if version:
            st.caption(f"Evidence Snapshot {version}")
        if details:
            with st.expander(details_label):
                for label, value in details:
                    st.text(f"{label} · {value}")


def _suggest(key, question):
    st.session_state[key] = question
    st.session_state[key + "_requested"] = question


def question_input(key, label, suggestions, on_change):
    """Return one new request. Reruns alone do not repeat it."""
    if suggestions:
        st.markdown("**Suggested questions**")
        for text, question in suggestions:
            st.button(text, key=key + "_suggest_" + text, on_click=_suggest, args=(key, question), width="stretch")
    st.caption("Ask a read-only question about the current results or evidence. "
               "Name a scenario in the question to use it; questions without one use Existing.")
    pending = st.session_state.pop(key + "_requested", None)
    question = st.text_input(label, key=key, max_chars=500, placeholder="For example: What is Existing B0?",
                             on_change=on_change)
    submitted = st.button("Ask offline Copilot", disabled=not question.strip(), key=key + "_ask")
    if pending and any(pending == example for _, example in suggestions):
        return pending
    return question.strip() if submitted else None


def _trace_label(item):
    details = [item.label]
    if item.scenario:
        details.append(item.scenario.title())
    if item.setting:
        details.append(SETTINGS[item.setting])
    return " · ".join(details)


def render_answer(*, key, status, question, answer, findings, uncertainty, limitations, advice, citations,
                  alternative=None, demo=False, focus=()):
    st.markdown("#### Explanation")
    st.caption(STATUSES[status])
    st.text(question)
    if status in {"refused", "unauthorized_action"}:
        st.warning(f"Cannot answer · {answer}")
        if alternative:
            st.caption(f"Try asking: {alternative}")
    elif status in {"missing_evidence", "unavailable"}:
        st.info("The current evidence cannot supply the requested result.")
        st.text(answer)
        if alternative:
            st.caption(f"Try asking: {alternative}")
    elif demo and status == "supported":
        st.success(answer)
    else:
        st.text(answer)

    direct = [item for item in citations if item.pointer in focus and item.unit and type(item.value) in (float, int)]
    if len(direct) == 1:
        item = direct[0]
        label = f"{item.scenario.title()} {item.label}" if item.scenario else item.label
        st.text(f"{label} · {item.display_value()} {item.unit} · {SCOPES.get(item.scope, item.scope)}")

    with st.expander("Findings", expanded=bool(findings)):
        if findings:
            for finding in findings:
                st.text(finding)
        else:
            st.caption("No findings.")

    if citations:
        with st.expander("Supporting fields and values", expanded=True):
            st.dataframe([{
                "Evidence field": item.label, "Value": item.display_value(), "Unit": item.unit or "—",
                "Context": " · ".join(part for part in (SCOPES.get(item.scope, item.scope),
                                                        item.scenario.title() if item.scenario else None,
                                                        SETTINGS.get(item.setting)) if part),
            } for item in citations], hide_index=True, column_config={"Value": st.column_config.TextColumn(width="small"),
                                                                     "Unit": st.column_config.TextColumn(width=66)})
        with st.expander("Source evidence and technical references"):
            idx = st.selectbox("Inspect source lineage", range(len(citations)), key=key + "_trace",
                               format_func=lambda i: _trace_label(citations[i]))
            item = citations[idx]
            st.text(f"Original value · {item.display_value()}" + (f" {item.unit}" if item.unit else ""))
            for label, value in (("Snapshot field", item.pointer), ("Source reference", item.source),
                                 ("Method", item.method)):
                if value:
                    st.text(f"{label} · {value}")
            if item.inputs:
                st.table([{"Role": source["role"], "Row": source["row"], "Input field": source["original_field"],
                           "Normalized field": source["normalized_field"], "Unit": source["unit"]}
                          for source in item.inputs])
            if item.dependencies:
                st.text("Calculation links · " + ", ".join(item.dependencies))
            st.dataframe([{
                "Evidence field": entry.label, "Snapshot field": entry.pointer or "—",
                "Value": entry.display_value(), "Unit": entry.unit or "—", "Source": entry.source or "—",
                "Method": entry.method or "—", "Evidence reference": entry.token or entry.pointer or "—",
            } for entry in citations], hide_index=True)
    if uncertainty or limitations:
        with st.expander("Uncertainty and limitations"):
            for note in (*uncertainty, *limitations):
                st.text(note)
    with st.expander("Human review recommendations", expanded=bool(advice)):
        if advice:
            st.caption("Advisory only · Review and any follow-up actions remain with you.")
            for note in advice:
                st.text(note)
        else:
            st.caption("No review recommendation.")
