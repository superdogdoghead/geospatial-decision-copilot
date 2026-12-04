"""Local workbench for synthetic and user-owned geospatial evidence."""

import json
from pathlib import Path

from jsonschema import ValidationError
import streamlit as st

from product_app import adapter
from product_app.demo_copilot_panel import clear_demo_explanation, render_demo_copilot
from product_app.workbench_map import heat_map, select_on_map
from product_app.workbench_results import SCENARIOS, aggregate_rows, analysis_exports, b2_interval, scenario_rows


CONFIG = Path(__file__).resolve().parents[1] / "configs" / "demo.json"
NOTICE = "Synthetic demonstration data — not real Flensburg building calculations."
WORKFLOWS = ("Overview", "Demo Dataset", "Upload Own Data", "Real Geometry Audit", "About & Methodology")
DESTINATIONS = {
    "Demo Dataset": ("Heat Demand Explorer", "Explore the ten fictional buildings, compare scenarios and inspect aggregate uncertainty."),
    "Upload Own Data": ("User Data Analysis", "Validate your canonical CSVs and trace the results back to your input evidence."),
    "Real Geometry Audit": ("Real Geometry Audit", "Inspect official Flensburg building footprints and geometry diagnostics."),
}
REVIEW_BANDS = {"P1": "Inspect first", "P2": "Review evidence", "P3": "Traceable route"}
ROUTES = {"nearest_10m": "Nearest ≤10 m", "nearest_20m": "Nearest >10–20 m"}
LABELS = {
    "missing_floor": "Missing floor area",
    "missing_baseline_intensity": "Missing reference intensity",
    "cross_owner_proximity": "Owner conflict",
    "cell_not_found": "Cell not found",
}


def _label(value):
    return LABELS.get(value, value.replace("_", " ").capitalize())


def _display(value):
    if value is None:
        return "Unavailable"
    if isinstance(value, (dict, list, bool)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _route(value):
    return ROUTES.get(value, _label(value))


def _render_queue(queue):
    st.subheader("Evidence Queue")
    st.caption("P1 → P2 → P3. Within each band: Existing B0 ↓, unavailable last, then building ID.")
    rows = {row["building_id"]: row for row in queue}

    def option(building_id):
        row = rows[building_id]
        parts = [building_id, row["review_priority"], _route(row["assignment_route"])]
        if row["status"] != "calculated":
            parts.append(_label(row["status"]))
        if row["owner_conflict"]:
            parts.append("Owner conflict")
        if row["fallback_outcome"] not in (None, "applied"):
            parts.append(_label(row["fallback_outcome"]))
        return " · ".join(parts)

    ids = list(rows)
    selected = st.radio(
        "Select a building", ids, index=ids.index("S09") if "S09" in rows else 0,
        format_func=option, key="selected_building", on_change=clear_demo_explanation,
    )
    st.caption("Review bands: P1 Inspect first · P2 Review evidence · P3 Traceable route")
    with st.expander("Queue values and flags"):
        st.dataframe(
            [{
                "Building": row["building_id"],
                "Band": row["review_priority"],
                "Status": _label(row["status"]),
                "Route": _route(row["assignment_route"]),
                "Fallback": "No attempt" if row["fallback_outcome"] is None else _label(row["fallback_outcome"]),
                "Evidence flags": ", ".join(map(_label, row["evidence_flags"])) or "None flagged",
                "Existing B0 (MWh/a)": _display(row["existing_b0_mwh_a"]),
            } for row in queue],
            hide_index=True,
        )
    return selected


def _render_provenance(entries, label):
    with st.expander(label):
        st.dataframe(
            [{
                "Snapshot field": entry["field_path"],
                "Source kind": entry["source_kind"],
                "Source": entry["source_ref"],
                "Method": entry["method_note"],
            } for entry in entries],
            hide_index=True,
        )


def _render_fallback(obj):
    attempt = obj["fallback_attempt"]
    st.markdown("**Statistical fallback**")
    if attempt is None:
        st.caption("No fallback attempted.")
        return
    st.text(f"Attempted · {_label(attempt['outcome'])}")
    for label, key in (
        ("Cell", "cell_index"), ("Selected period", "selected_period"), ("Period counts", "period_counts"),
    ):
        st.text(f"{label} · {_display(attempt[key])}")
    if attempt["outcome"] != "applied" and attempt["reason"] is not None:
        st.text(f"Engine reason · {attempt['reason']}")
    if obj["statistical_fallback"] is not None:
        st.text(f"Supplied size · {obj['statistical_fallback']['fallback_size']}")
        st.caption("Synthetic aggregate evidence. No building measurement was supplied.")


def _render_aggregate(aggregate, scenario):
    with st.expander("Aggregate B2 simulation"):
        st.caption(
            "Whole synthetic fixture · GWh/a. P05 and P95 are empirical simulation quantiles. "
            "These values provide neither confidence intervals nor building-level quantiles."
        )
        st.text(f"Seed · {aggregate['seed']}    Draws · {aggregate['draws']}")
        b2_interval(aggregate["b2"], scenario)
        for setting, summary in aggregate["b2"].items():
            title = "Independent" if setting == "independent" else "Grouped · 500 m"
            st.text(f"{title} · Unsupported lookup building-draws · {summary['unsupported_lookup_building_draws']}")


def _render_canvas(snapshot, building, scenario):
    obj = snapshot["object"]
    assignment = obj["assignment"]
    risk = obj["risk"]
    st.subheader("Deterministic Evidence Canvas")
    st.markdown(f"### {obj['building_id']}")
    st.caption(f"{_label(obj['status'])} · {_route(assignment['route'])}")
    if assignment["owner_conflict"]:
        st.warning("Ownership conflict · Review the geometric owner before relying on the transferred evidence.")

    with st.container(border=True):
        st.markdown("**Decision impact**")
        st.text(f"Floor-area proxy · {_display(obj['floor_area_m2'])}" + (" m²" if obj["floor_area_m2"] is not None else ""))
        if obj["status"] in ("missing_floor", "missing_baseline_intensity", "unresolved"):
            st.info(_label(obj["status"]) + " · Heat-demand values are unavailable.")
        b0, b1 = obj["results"]["b0_mwh_a"], obj["results"]["b1_mwh_a"]
        one, two = st.columns(2)
        for column, model, values in ((one, "B0", b0), (two, "B1", b1)):
            value = None if values is None else values[scenario]
            column.metric(f"{scenario.title()} {model}", "Unavailable" if value is None else f"{value:g} MWh/a")
        st.table(scenario_rows(b0, b1, "MWh/a"))
        st.caption("B1 describes area sensitivity. The table shows original scenario values.")
        with st.expander("Input attributes"):
            st.text(f"Storeys · {_display(building.storeys)}")
            st.text(f"Source bounds (metres) · {building.bounds}")
            st.text("Synthetic fixture · data/synthetic/demo.json")

    with st.container(border=True):
        st.markdown("**Evidence risk**")
        st.text(f"{risk['review_priority']} · {REVIEW_BANDS[risk['review_priority']]}")
        st.text(", ".join(map(_label, risk["evidence_flags"])) or "No evidence flags.")
        st.text(f"Owner conflict · {'Yes' if assignment['owner_conflict'] else 'No'}")
        st.text("Retained point IDs · " + (", ".join(assignment["point_ids"]) or "None"))
        if obj["evidence_points"]:
            st.table([
                {"Point": point["point_id"], "Geometric owners": ", ".join(point["owner_building_ids"]) or "None",
                 "Period": point["period"], "Size": point["size"]}
                for point in obj["evidence_points"]
            ])
        st.markdown("**Candidate archetypes**")
        if obj["archetypes"]:
            st.table([{"Period": item["period"], "Size": item["size"]} for item in obj["archetypes"]])
        else:
            st.caption("No retained archetype.")
        _render_fallback(obj)

    st.markdown("**Uncertainty risk**")
    _render_notes(risk["uncertainty_drivers"], "No drivers listed in this snapshot.")
    _render_provenance(obj["field_provenance"], "Snapshot field provenance")


def _render_notes(notes, empty):
    if notes:
        for note in notes:
            st.text(note)
    else:
        st.caption(empty)


def _reset_mode():
    from product_app.upload_app import reset_upload

    if "upload_workflow" in st.session_state:
        reset_upload(keep_identity=True)
    else:
        clear_demo_explanation()
    st.session_state.pop("geometry_report", None)
    st.session_state.pop("geometry_selection", None)


def _navigate(destination):
    _reset_mode()
    st.session_state["dataset_mode"] = destination


def _overview():
    st.title("Evidence-aware Geospatial Decision Copilot")
    st.write("Explore annual space-heating scenarios, trace results to evidence, and review spatial data quality.")
    left, middle, right = st.columns(3)
    for column, (route, (label, description)), scope in zip(
        (left, middle, right), DESTINATIONS.items(),
        ("Synthetic demo", "User-supplied rectangles", "Real ALKIS geometry only"),
    ):
        with column, st.container(border=True):
            st.caption(scope)
            st.subheader(label, anchor=False)
            st.write(description)
            st.button(f"Open {label}", on_click=_navigate, args=(route,), width="stretch")
    st.markdown("#### How to start")
    st.write("Choose a workflow. Select a building or upload its required files. Inspect the evidence before exporting a result.")
    st.markdown("#### Ask the evidence")
    st.write("In either heat workflow, choose a suggested question to see an answer and the evidence it uses.")
    st.caption("Offline deterministic Copilot · Local processing · B2 uncertainty is a dataset aggregate.")


def _about():
    st.title("About & Methodology")
    st.markdown("""
- **B0** estimates annual useful space-heating demand from an area proxy and reference intensities.
- **B1** applies the existing area sensitivity assumption.
- **B2** propagates specified evidence uncertainty at aggregate scope under independent and 500 m grouped sampling.
- **Evidence Snapshot** records values and sources. Offline explanations quote the current snapshot and make advisory suggestions.
- **Geometry audit** preserves the approved ALKIS footprints in EPSG:25832. The bounded collection has partial coverage and unknown positional accuracy.
""")
    st.info("Synthetic results represent fictional buildings. The CSV engine accepts verified axis-aligned rectangles. "
            "Real ALKIS footprints support geometry diagnostics only.")


def main():
    st.set_page_config(page_title="Evidence-aware Geospatial Decision Copilot", layout="wide", initial_sidebar_state="expanded")
    st.html("""<style>
        [data-testid="stMainBlockContainer"] { max-width: 94rem; padding-top: 1.9rem; }
        [data-testid="stAppDeployButton"] { display: none; }
        [data-testid="stText"] { overflow-wrap: anywhere; }
        [data-testid="stText"] p { white-space: pre-wrap; }
        [data-testid="stMetricValue"] { font-size: clamp(1.05rem, 2.1vw, 1.6rem); }
        [data-testid="stMetricLabel"] { white-space: normal; }
        [data-testid="stSidebar"] { border-right: 1px solid #d5e0e6; }
        .st-key-workbench h2 { font-size: 1.22rem; letter-spacing: -.025em; }
        .st-key-workbench [data-testid="stButton"] button { justify-content: flex-start; text-align: left; }
    </style>""")
    with st.sidebar:
        st.markdown("**Geospatial Decision Copilot**")
        mode = st.selectbox("Workflow", WORKFLOWS, format_func=lambda value: DESTINATIONS.get(value, (value,))[0],
                            key="dataset_mode", on_change=_reset_mode)
        st.caption("Local workbench · Offline deterministic Copilot")
    if mode == "Overview":
        _overview()
        return
    if mode == "About & Methodology":
        _about()
        return
    if mode == "Upload Own Data":
        from product_app.upload_app import render_upload

        render_upload()
        return
    if mode == "Real Geometry Audit":
        from product_app.geometry_app import render_geometry

        render_geometry()
        return
    st.title("Heat Demand Explorer")
    st.info(NOTICE)
    try:
        if "product_context" not in st.session_state:
            st.session_state["product_context"] = adapter.load_product_context(CONFIG)
        context = st.session_state["product_context"]
        queue = adapter.build_evidence_queue(context)
    except (OSError, TypeError, KeyError, ValueError):
        st.error("The synthetic evidence queue could not be loaded. Check the demo configuration and fixture.")
        return
    if not queue:
        st.info("No synthetic building records are available.")
        return
    scenario = st.selectbox("Heat-demand scenario", SCENARIOS, format_func=str.title,
                            key="demo_scenario", on_change=clear_demo_explanation)
    ids = {row["building_id"]: row["building_id"] for row in queue}
    selected = st.session_state.get("selected_building", "S09" if "S09" in ids else next(iter(ids)))
    if selected not in ids:
        selected = next(iter(ids))
    map_col, queue_col = st.columns([2.35, 1], gap="medium")
    with map_col:
        st.markdown("#### Synthetic building map")
        st.caption(f"{scenario.title()} B0 · Local metre grid · Select a footprint or use the evidence queue")
        features, legend = heat_map(
            ((key, record.estimate.building.bounds, record.result["b0_mwh_a"]) for key, record in context.records.items()),
            scenario,
        )
        select_on_map(key="demo_map", revision="synthetic-demo-1", choices=ids, selection_key="selected_building",
                      selected=selected, features=features, legend=legend, on_change=clear_demo_explanation, compact=True)
    with queue_col:
        selected = _render_queue(queue)
    try:
        snapshot = adapter.build_snapshot(context, selected)
    except (ValidationError, KeyError, ValueError):
        clear_demo_explanation()
        st.error("The selected building snapshot is unavailable.")
        return
    with st.container(key="workbench"):
        canvas_col, copilot_col = st.columns([1.35, 1], gap="medium")
        with canvas_col:
            _render_canvas(snapshot, context.records[selected].estimate.building, scenario)
        with copilot_col:
            render_demo_copilot(snapshot, scenario)
    st.markdown("#### Dataset scenario comparison")
    st.table(aggregate_rows(context.baseline))
    _render_aggregate(snapshot["aggregate_uncertainty_context"], scenario)
    obj = snapshot["object"]
    analysis_exports(identity={"dataset": snapshot["dataset"]["label"], "fixture": adapter.FIXTURE_PATH,
                               "seed": context.seed, "draws": context.draws},
                     building_id=selected, status=obj["status"], route=obj["assignment"]["route"],
                     b0=obj["results"]["b0_mwh_a"], b1=obj["results"]["b1_mwh_a"], baseline=context.baseline,
                     b2=context.b2, snapshot=snapshot, filename_prefix="synthetic-demo",
                     pointers={"B0": "/object/results/b0_mwh_a", "B1": "/object/results/b1_mwh_a",
                               "B2": "/aggregate_uncertainty_context/b2", "baseline": "demo-results.json#/baseline"})


if __name__ == "__main__":
    main()
