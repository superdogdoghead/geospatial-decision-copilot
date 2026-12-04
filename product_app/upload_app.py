"""Streamlit inputs and presentation for the local CSV workflow."""

from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import streamlit as st

from product_app.gemini_panel import reset_gemini_panel
from product_app.gemini_workbench import BUNDLED_CSV, is_bundled_csv
from product_app.ingestion import inspect_csv_pilot, run_csv_pilot, validate_csv_pilot
from product_app.ingestion.csv_reader import SYNTHETIC_NOTICE, read_sources
from product_app.ingestion.models import ValidationReport
from product_app.ingestion.normalizer import normalize
from product_app.upload_copilot import render_upload_copilot
from product_app.workbench_map import heat_map, select_on_map
from product_app.workbench_results import SCENARIOS, aggregate_rows, analysis_exports, b2_interval, scenario_rows
from product_app.upload_workflow import (
    FILE_LABELS, FILE_MIB, LIMITS, REQUIRED, TOTAL_MIB, State, Workflow,
    collect_uploads, fingerprint, stage_uploads,
)


def reset_upload(*, keep_identity=False):
    reset_gemini_panel()
    workflow = st.session_state.pop("upload_workflow", None)
    if workflow is not None:
        workflow.copilot.invalidate()
    if not keep_identity:
        st.session_state.pop("upload_dataset_id", None)
    st.session_state.pop("explanation", None)
    st.session_state["upload_generation"] = st.session_state.get("upload_generation", 0) + 1


def _metadata(uploads, prefix, synthetic):
    def text(label, default=""):
        return st.text_input(label, value=default if synthetic else "", key=prefix + label, max_chars=500)

    def confirm(label):
        return st.checkbox(label, key=prefix + label)

    with st.expander("Dataset and analysis metadata", expanded=True):
        left, right = st.columns(2)
        with left:
            name = text("Dataset name", "Independent synthetic CSV test")
            crs = text("Analysis CRS", "EPSG:25832")
            suitable = confirm("I confirm this projection is suitable for the study extent.")
            geometry_source = text("Geometry source", "Generated rectangular bounds from the synthetic CSV fixture")
            method = "generated_test_rectangles" if synthetic else st.selectbox(
                "Geometry attestation method", ("source_declared", "independently_verified"), key=prefix + "attestation",
            )
            rectangle = confirm("I confirm the records represent verified axis-aligned rectangles, without envelope approximation.")
            if "grid_counts" in uploads:
                grid_confirmed = confirm("I confirm the grid is 1 km, half-open, and anchored at (0,0) in the analysis CRS.")
            else:
                grid_confirmed = False
        with right:
            reference_source = text("Reference intensity source", "Invented intensity constants for pilot tests")
            reference_version = text("Reference intensity version", "pilot-test-v1")
            permission = text("Permission or licence basis", "Generated for local synthetic verification")
            denominator = text("Area denominator", "Rectangle area multiplied by storeys")
            basis = text("Area compatibility evidence", "Declared test units only; no empirical fit")
            energy = st.selectbox("Energy definition", ("Useful residential space-heating demand",),
                                  key=prefix + "energy")
            st.caption("Reference intensity units: kWh/(m²·a).")

        left, right = st.columns(2)
        with left:
            periods = text("Construction periods (comma-separated)", "older_test,newer_test,rare_test,zero_test")
            sizes = text("Size classes (comma-separated)", "compact_test,broad_test")
            scenarios = {key: text(f"{key.title()} scenario definition", f"Invented {key} test condition")
                         for key in ("existing", "usual", "advanced")}
        with right:
            seed = st.number_input("Seed", value=19 if synthetic else None, step=1, key=prefix + "seed")
            draws = st.number_input("Draws", min_value=2, max_value=LIMITS.draws, value=16 if synthetic else None,
                                    step=1, key=prefix + "draws")
            spatial_crs = {role: text(f"{FILE_LABELS[role]} CRS", "EPSG:25832")
                           for role in ("buildings", "evidence_points", "grid_counts") if role in uploads}
            for role in ("evidence_points", "grid_counts", "year_weights"):
                if role in uploads:
                    text(f"{FILE_LABELS[role]} source", f"Independent synthetic {FILE_LABELS[role].lower()} tests")

    def codes(value):
        return [field.strip() for field in value.split(",")] if value else []

    # Filenames are sanitized display names. They never become filesystem paths.
    sources = {}
    for role, upload in uploads.items():
        source_name = {"buildings": geometry_source, "reference_intensities": reference_source}.get(role)
        if source_name is None:
            source_name = st.session_state[prefix + f"{FILE_LABELS[role]} source"]
        meta = {"source": source_name, "version": reference_version if role == "reference_intensities" else "submitted CSV",
                "permission": permission, "filename": upload.filename}
        if role in spatial_crs:
            meta["crs"] = spatial_crs[role]
        sources[role] = meta

    return {
        "dataset_id": name,
        "dataset_kind": "synthetic_test_only" if synthetic else "user_owned",
        "is_synthetic": synthetic,
        "notice": SYNTHETIC_NOTICE if synthetic else None,
        "analysis_crs": crs,
        "crs_suitability_confirmed": suitable,
        "geometry_attestation": {
            "method": method, "source_reference": geometry_source,
            "support": "axis_aligned_rectangles" if rectangle else None, "uses_polygon_envelopes": False,
        },
        "sources": sources,
        "reference_intensity": {
            "source": reference_source, "version": reference_version, "permission": permission,
            "unit": "kWh/(m²·a)", "energy_basis": "useful_residential_space_heating" if energy else None,
            "area_denominator": denominator, "area_basis_evidence": basis,
        },
        "grid_support": {"cell_width_m": 1000, "origin_m": [0, 0],
                         "index_convention": "floor_half_open", "orientation": "axis_aligned"} if grid_confirmed else None,
        "seed": seed, "draws": draws, "taxonomy": {"periods": codes(periods), "sizes": codes(sizes)},
        "scenario_definitions": scenarios,
    }


def _issues(report):
    for severity, heading in (("error", "Blocking errors"), ("warning", "Warnings"), ("info", "Informational notices")):
        items = [issue for issue in report.issues if issue.severity == severity]
        with st.expander(f"{heading} ({len(items)})", expanded=bool(items)):
            if not items:
                st.caption("None.")
                continue
            st.dataframe([{
                "Code": issue.code, "File role": issue.role, "Source row": issue.row,
                "Record": issue.record_id, "Field": issue.field,
                "Explanation": issue.message, "Suggested correction": issue.correction,
            } for issue in items], hide_index=True)


def _inspection(report, files, uploads, manifest):
    st.subheader("File inspection")
    st.text(f"Dataset checksum · {report.revision}")
    st.caption("Record counts exclude malformed rows. Previews show up to five records and 100 characters per field.")
    for item in files:
        with st.expander(FILE_LABELS[item.role]):
            st.text(f"Filename · {uploads[item.role].filename}")
            st.text(f"Records · {item.records}")
            st.text(f"Declared CRS · {manifest['sources'][item.role].get('crs') or 'Unavailable / nonspatial'}")
            st.text(f"File SHA-256 · {item.sha256}")
            if item.columns:
                st.dataframe([{
                    "Column": key, "Missing values": item.missing[key], "Detected type": item.types[key],
                } for key in item.columns], hide_index=True)
            if item.preview:
                st.dataframe(list(item.preview), hide_index=True)
    if report.issues:
        _issues(report)


def _summary(summary):
    st.subheader("Calculation preview")
    st.text(f"Dataset · {'Synthetic test only' if summary.is_synthetic else 'User-owned'}")
    st.text(f"Total buildings · {summary.total}  |  Expected contributors · {summary.eligible}")
    st.text(f"Missing floor · {summary.missing_floor}  |  Unresolved · {summary.unresolved}")
    st.text(f"Baseline intensity coverage · {summary.baseline_pairs_covered}/{summary.baseline_pairs_required} required pairs")
    st.text(f"Grid · {summary.grid_cells} cells supplied")
    st.text(f"Seed · {summary.seed}  |  Draws · {summary.draws}")


def _source_details(lineage):
    st.text(lineage.rule)
    st.text(lineage.engine_ref)
    if lineage.sources:
        st.dataframe([{
            "Role": source.role, "Row": source.row, "Field": source.original_field,
            "Normalized": source.normalized_field, "Unit": source.unit, "Source SHA-256": source.sha256,
        } for source in lineage.sources], hide_index=True)


def _numeric_rows(result, entries, key):
    """Render one field per row, with its exact pointer and original engine unit."""
    st.dataframe([{
        "Result": label, "Value": "Unavailable" if value is None else str(value),
        "Unit": result.provenance[path].unit or "—", "Provenance field": path,
    } for label, value, path in entries], hide_index=True)
    path = st.selectbox("Inspect provenance for a result", [path for _, _, path in entries],
                        format_func={path: label for label, _, path in entries}.__getitem__,
                        key=key, index=None, placeholder="Select a value to trace")
    if path is not None:
        lineage = result.provenance[path]
        st.code(path, language=None)
        _source_details(lineage)
        if lineage.depends_on:
            with st.expander("Input and calculation links"):
                related = st.selectbox("Trace an input field", lineage.depends_on, index=None,
                                       key=key + path + "_source")
                if related is not None:
                    _source_details(result.provenance[related])


def _results(workflow, prefix):
    result = workflow.result
    on_selection_change = workflow.copilot.invalidate
    st.subheader("Dataset aggregate results")
    if result.dataset.is_synthetic:
        st.info(SYNTHETIC_NOTICE)
    counter_fields = [("B2 contributors", result.eligible_buildings, "/eligible_buildings"),
                      ("Excluded buildings", result.excluded_buildings, "/excluded_buildings")]
    counter_fields.extend((label, result.status_counts[status], f"/status_counts/{status}") for status, label in
                          (("missing_floor", "Missing floor"), ("unresolved", "Unresolved")))
    counter_fields.extend((field.title(), getattr(result.dataset, field), f"/dataset/{field}") for field in ("seed", "draws"))
    scenario = st.selectbox("Heat-demand scenario", SCENARIOS, format_func=str.title,
                            key=prefix + "scenario", on_change=on_selection_change)
    baseline, b2, buildings = st.tabs(["B0 and B1", "Aggregate B2", "Building records"])
    with baseline:
        st.table(aggregate_rows(result.baseline))
        _numeric_rows(result, [*counter_fields, *(
            (f"{scenario.title()} · {key[:2].upper()}", value, f"/baseline/{scenario}/{key}")
            for scenario, totals in result.baseline.items() for key, value in totals.items()
        )], prefix + "baseline_trace")
    with b2:
        st.caption("Empirical simulation summaries for the dataset aggregate. Building-level B2 quantiles are unavailable.")
        b2_interval(result.b2, scenario)
        setting = st.selectbox("Dependence setting", list(result.b2), key=prefix + "b2_setting")
        summary = result.b2[setting]
        stat_names = {"mean_gwh_a": "Mean", "p05_gwh_a": "P05", "p95_gwh_a": "P95", "p05_p95_width_gwh_a": "P05–P95 width"}
        _numeric_rows(result, [
            ("Unsupported sampled lookups", summary["unsupported_lookup_building_draws"], f"/b2/{setting}/unsupported_lookup_building_draws"),
            *((f"{scenario.title()} · {stat_names[stat]}", value, f"/b2/{setting}/scenarios/{scenario}/{stat}")
              for scenario, stats in summary["scenarios"].items() for stat, value in stats.items()),
        ], prefix + setting + "_trace")
    with buildings:
        st.dataframe([{"Building ID": row["building_id"], "Status": row["status"], "Route": row["assignment_route"]}
                      for row in result.buildings], hide_index=True)
        key = prefix + "building_result"
        previous = st.session_state.get(key, 0)
        bounds = workflow.rectangle_bounds
        if bounds is not None and bounds.keys() == {row["building_id"] for row in result.buildings}:
            st.markdown("#### Uploaded building rectangles")
            st.caption(f"{scenario.title()} B0 · {result.dataset.analysis_crs} · Coordinates in metres")
            features, legend = heat_map(((row["building_id"], bounds[row["building_id"]], row["b0_mwh_a"])
                                         for row in result.buildings), scenario)
            select_on_map(key=prefix + "map", revision=prefix, features=features, legend=legend,
                          selected=result.buildings[previous]["building_id"], selection_key=key,
                          choices={row["building_id"]: i for i, row in enumerate(result.buildings)},
                          on_change=on_selection_change)
        else:
            st.info("Building coordinates could not be bound to this run. The verified results remain available below.")
        index = st.selectbox("Building", range(len(result.buildings)), format_func=lambda i: result.buildings[i]["building_id"],
                             key=key, on_change=on_selection_change)
        row = result.buildings[index]
        st.table(scenario_rows(row["b0_mwh_a"], row["b1_mwh_a"], "MWh/a"))
        if row["b0_mwh_a"] is None:
            st.info(f"Heat demand unavailable · {row['status'].replace('_', ' ').capitalize()}")
        base = f"/buildings/{index}"
        entries = [("Floor-area proxy", row["floor_area_m2"], base + "/floor_area_m2")]
        for model in ("b0_mwh_a", "b1_mwh_a"):
            label = model[:2].upper()
            if row[model] is None:
                entries.append((label, None, f"{base}/{model}"))
            else:
                entries.extend((f"{label} · {scenario.title()}", value, f"{base}/{model}/{scenario}")
                               for scenario, value in row[model].items())
        _numeric_rows(result, entries, prefix + f"{index}_trace")
    with st.expander("Calculation limitations"):
        for limitation in result.limitations:
            st.text(limitation)
    excluded = [row for row in result.buildings if row["b0_mwh_a"] is None]
    if excluded:
        with st.expander("Excluded buildings"):
            st.dataframe([{"Building": item["building_id"], "Reason": item["status"].replace("_", " "),
                           "Matching route": item["assignment_route"]} for item in excluded], hide_index=True)
    return index, scenario


def _validated_bounds(directory, revision):
    sources, failures, actual_revision = read_sources(directory)
    if failures or actual_revision != revision:
        return None
    report = ValidationReport(revision)
    inputs = normalize(sources, report)
    if inputs is None or report.blocking_errors:
        return None
    return {building.id: building.bounds for building in inputs.buildings}


def _example_archive():
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for role in FILE_LABELS:
            path = BUNDLED_CSV / f"{role}.csv"
            archive.writestr(path.name, path.read_bytes())
    return data.getvalue()


def render_upload():
    st.title("User Data Analysis")
    st.subheader("1. Upload CSV files")
    st.write("Start with **Building bounds** and **Reference intensities**. Add evidence points, 1 km counts or "
             "year weights when available. Spatial inputs must use a supported projected CRS in metres.")
    with st.expander("Try the bundled synthetic example"):
        st.caption("Extract the five CSVs, choose Synthetic CSV test, then attach the files by role.")
        st.download_button("Download synthetic CSV examples", _example_archive(), "synthetic-csv-examples.zip",
                           mime="application/zip", on_click="ignore")
    st.caption(f"Local prototype limits · {FILE_MIB} MiB per CSV, {TOTAL_MIB} MiB combined, "
               f"{LIMITS.buildings} buildings, {LIMITS.points} evidence points and {LIMITS.draws} draws.")
    st.button("Reset upload", on_click=reset_upload)
    prefix = f"upload_{st.session_state.get('upload_generation', 0)}_"
    synthetic = st.radio("Dataset designation", ("User-owned data", "Synthetic CSV test"),
                         key=prefix + "designation", horizontal=True) == "Synthetic CSV test"
    widgets = {}
    columns = st.columns(2)
    for index, (role, label) in enumerate(FILE_LABELS.items()):
        with columns[index % 2]:
            widgets[role] = st.file_uploader(f"{label} ({'required' if role in REQUIRED else 'optional'})",
                                            type="csv", max_upload_size=FILE_MIB, key=prefix + role)
    uploads, intake_errors = collect_uploads(widgets)
    if synthetic or any(upload.has_test_notice for upload in uploads.values()):
        st.info(SYNTHETIC_NOTICE)
    manifest = _metadata(uploads, prefix + ("test_" if synthetic else "own_"), synthetic)

    if "upload_workflow" not in st.session_state:
        identity = st.session_state.get("upload_dataset_id")
        workflow = Workflow(dataset_id=identity) if identity is not None else Workflow()
        st.session_state["upload_dataset_id"] = workflow.dataset_id
        st.session_state["upload_workflow"] = workflow
    workflow = st.session_state["upload_workflow"]
    previous = workflow.fingerprint
    workflow.synchronize(fingerprint(uploads, manifest, intake_errors))
    if workflow.fingerprint != previous:
        reset_gemini_panel()
        st.session_state.pop("explanation", None)

    missing = [FILE_LABELS[role] for role in FILE_LABELS if role in REQUIRED and role not in uploads]
    if missing:
        st.warning("Required files missing: " + ", ".join(missing) + ".")
    for role, code, message in intake_errors:
        st.error(f"{FILE_LABELS.get(role, 'Uploads')} · {code} · {message}")

    st.subheader("2. Inspect and validate")
    left, right = st.columns(2)
    with left:
        inspect = st.button("Inspect files", disabled=not uploads or bool(intake_errors) or workflow.state is not State.EMPTY)
    with right:
        validate = st.button("Validate dataset", disabled=bool(missing) or workflow.state is not State.INSPECTED)
    if inspect or validate:
        try:
            with stage_uploads(uploads, manifest) as staged:
                if inspect:
                    workflow.inspect(inspect_csv_pilot(staged))
                else:
                    workflow.validate(*validate_csv_pilot(staged, limits=LIMITS))
        except OSError:
            st.error("Local temporary staging failed. Check local storage and try again.")
            workflow.synchronize(None)
        else:
            st.rerun()

    st.caption(f"Workflow state · {workflow.state.value}")
    if workflow.inspection is not None:
        _inspection(*workflow.inspection, uploads, manifest)
    if workflow.report is not None:
        st.subheader("Data Quality Report")
        _issues(workflow.report)
        if workflow.report.blocking_errors:
            st.error("Resolve the listed blocking issues before calculations can run.")
    if workflow.summary is not None and not workflow.report.blocking_errors:
        _summary(workflow.summary)
    st.subheader("3. Calculate")
    if workflow.state is State.NEEDS_ACK:
        if st.button("Acknowledge warnings for this revision"):
            workflow.acknowledge()
            st.rerun()
    if st.button("Run calculations", disabled=workflow.state is not State.READY_TO_RUN, type="primary"):
        try:
            with stage_uploads(uploads, manifest) as staged:
                outcome = run_csv_pilot(staged, acknowledged_revision=workflow.acknowledgement,
                                        expected_revision=workflow.report.revision, limits=LIMITS,
                                        dataset_id=workflow.dataset_id)
                workflow.complete(outcome)
                if workflow.state is State.RUN_COMPLETE:
                    workflow.rectangle_bounds = _validated_bounds(staged, outcome.validation.revision)
        except OSError:
            st.error("Local temporary staging failed. Inspect and validate again before running.")
            workflow.synchronize(None)
        else:
            st.rerun()
    selected = None
    scenario = "existing"
    if workflow.state is State.RUN_COMPLETE:
        st.subheader("4. Explore results")
        payload = workflow.snapshot.to_dict()
        key = prefix + payload["run_id"] + "_" + payload["input_revision"] + "_"
        index, scenario = _results(workflow, key)
        row = payload["buildings"][index]
        selected = row["building_id"]
    if workflow.report is not None:
        render_upload_copilot(workflow, selected, prefix, scenario, synthetic=synthetic,
                              bundled=is_bundled_csv(uploads, synthetic, intake_errors))
    if workflow.state is State.RUN_COMPLETE:
        base = f"/buildings/{index}"
        analysis_exports(identity={"dataset_id": payload["dataset"]["dataset_id"], "run_id": payload["run_id"],
                                   "input_revision": payload["input_revision"], "dataset_kind": payload["dataset"]["dataset_kind"]},
                         building_id=selected, status=row["status"], route=row["assignment_route"],
                         b0=row["b0_mwh_a"], b1=row["b1_mwh_a"], baseline=payload["baseline"], b2=payload["b2"],
                         snapshot=payload, filename_prefix="csv-run-" + payload["run_id"][:8],
                         pointers={"B0": base + "/b0_mwh_a", "B1": base + "/b1_mwh_a", "B2": "/b2"})
