"""Read-only browser presentation of the pinned local ALKIS audit."""
from collections import Counter

import altair as alt
import streamlit as st

from product_app import polygon_alkis_intake as intake
from product_app.workbench_map import select_on_map
from product_app.workbench_results import download_csv, download_json

_LAYERS = (
    {"name": "footprint", "label": "Footprints", "shown": True},
    {"name": "query", "label": "Query window", "shown": True},
    {"name": "collection", "label": "Feature extent", "shown": True},
    {"name": "excluded", "label": "Excluded feature", "shown": True},
    {"name": "centroid", "label": "Area centroids", "shown": False},
)
_LEGEND = [
    {"style": "footprint", "label": "Qualified"}, {"style": "crossing", "label": "Crosses query edge"},
    {"style": "excluded", "label": "Excluded"}, {"style": "selected", "label": "Selected"},
    {"style": "query", "label": "Query window"}, {"style": "collection", "label": "Whole-feature extent"},
]


def _map_data(report, buildings):
    fields = report["input"]["spatial"]
    extents = [
        {"style": "collection", "bounds": fields["collection_envelope_xy_m"]},
        {"style": "query", "bounds": fields["query_extent_xy_m"]},
    ]
    features = []
    for row, source in zip(report["source_accounting"], report["input"]["members"], strict=True):
        identifier = row["source_feature_id"]
        building = buildings.get(identifier)
        features.append({
            "id": identifier,
            "ring": [list(map(float, pair)) for pair in source["source_ring_decimal_xy"]],
            "label": row["disposition"].replace("_", " ").title(),
            "style": "excluded" if building is None else "crossing" if row["crosses_query_boundary"] else "normal",
            "centroid": None if building is None else building["math_area_centroid_xy_m"],
        })
    return features, extents


def _selected(report, row, building):
    identifier = row["source_feature_id"]
    st.subheader("Selected feature")
    st.text(identifier)
    st.caption(f"Native CRS · {report['input']['spatial']['crs']} · Source member {row['source_member']}")
    if building is None:
        st.warning("Excluded from qualified geometry diagnostics.")
        st.text(row["exclusion_reason"])
    else:
        area, envelope = st.columns(2)
        area.metric("Footprint area", f"{building['actual_footprint_area_m2']:.2f} m²")
        envelope.metric("Envelope area", f"{building['diagnostic_envelope_area_m2']:.2f} m²")
        st.caption("Envelope area is a geometric diagnostic.")
        x, y = building["math_area_centroid_xy_m"]
        st.text(f"Mathematical centroid · E {x:.3f} m / N {y:.3f} m")
        st.text(f"Bounds (E/N metres) · {building['diagnostic_bbox_xy_m']}")
    st.text(f"Query-edge crossing · {'Yes' if row['crosses_query_boundary'] else 'No'}")
    with st.expander("Source lineage and diagnostic values", expanded=True):
        st.text("Geometry designation · " + row["geometry_designation"])
        st.text(f"Disposition · {row['disposition']}")
        st.text(f"Source pointer · {row['source_feature_ref']}")
        st.text(f"Source SHA-256 · {row['source_artifact_sha256']}")
        st.text(f"Original geometry fingerprint · {row['original_geometry_fingerprint']}")
        if building is not None:
            st.text(f"Exact footprint · {building['actual_footprint_area_m2']} m²")
            st.text(f"Exact envelope · {building['diagnostic_envelope_area_m2']} m²")
            st.text(f"Exact centroid · {building['math_area_centroid_xy_m']} m")
    contacts = [{"Other feature": next(item for item in pair["feature_ids"] if item != identifier),
                 "Relationship": pair["relation"], "Intersection (m²)": pair["intersection_area_m2"]}
                for pair in report["overlap_inventory"] if identifier in pair["feature_ids"]
                and pair["relation"] != "DISJOINT"]
    with st.expander("Touches and overlaps", expanded=bool(contacts)):
        if contacts:
            st.dataframe(contacts, hide_index=True)
        else:
            st.caption("No contact or overlap is recorded in the qualified sample." if building else
                       "Pairwise diagnostics are unavailable for this excluded feature.")


def render_geometry():
    st.title("Real Geometry Audit")
    st.info("Geometry only. Thermal calculation is unavailable and real evidence matching is unverified.")
    with st.expander("Local archive setup"):
        st.write("Install the optional Polygon runtime and place the approved, unmodified 1A archive at "
                 "`../verification-acceptance/flensburg-real-data-pilot-1a` relative to the product checkout. "
                 "The loader validates the manifest, metadata and source bytes. See `docs/product/POLYGON_ALKIS_INTAKE.md`.")
    if st.button("Load approved archive", type="primary"):
        st.session_state.pop("geometry_report", None)
        st.session_state.pop("geometry_selection", None)
        try:
            st.session_state["geometry_report"] = intake.audit_archive()
        except (OSError, ValueError, ImportError):
            st.session_state["geometry_report"] = None
    if "geometry_report" not in st.session_state:
        st.caption("Load the local ALKIS capture to inspect its footprint map and geometry ledger.")
        return
    report = st.session_state["geometry_report"]
    if report is None:
        st.warning("Approved geometry archive unavailable. Check the local archive and optional dependencies, then try again.")
        return

    counts = report["counts"]
    relation = Counter(pair["relation"] for pair in report["overlap_inventory"])
    headline = [("Source records", counts["source"]), ("Qualified footprints", counts["qualified"]),
                ("Excluded features", counts["excluded"]), ("Query-edge crossings", counts["qualified_query_edge_crossing"]),
                ("Boundary contacts", relation["BOUNDARY_TOUCHING"]),
                ("Positive-area overlaps", relation["POSITIVE_AREA_OVERLAP"] + relation["COINCIDENT"])]
    for column, (label, value) in zip(st.columns(len(headline)), headline):
        column.metric(label, value)

    building_index = {row["source_feature_id"]: row for row in report["buildings"]}
    accounting = {row["source_feature_id"]: row for row in report["source_accounting"]}
    picker_options = [*building_index, *(key for key in accounting if key not in building_index)]
    selected = st.session_state.get("geometry_selection", picker_options[0])
    map_col, detail_col = st.columns([1.55, 1], gap="medium")
    with map_col:
        st.subheader("Flensburg building footprints")
        spatial = report["input"]["spatial"]
        st.caption(f"{spatial['crs']} · Easting/northing in metres · {len(report['overlap_inventory'])} pairwise diagnostics")
        features, extents = _map_data(report, building_index)
        select_on_map(key="geometry_map", revision=report["run_id"], selected=selected, selection_key="geometry_selection",
                      choices={key: key for key in accounting}, features=features, extents=extents, layers=_LAYERS, legend=_LEGEND)
    with detail_col:
        identifier = st.selectbox("Select a source feature", picker_options,
                                  key="geometry_selection", format_func=lambda value: value + (
                                      " · Excluded" if value not in building_index else ""))
        _selected(report, accounting[identifier], building_index.get(identifier))

    areas, ledger, source = st.tabs(["Area distribution", "Source ledger and exclusions", "Source and limitations"])
    with areas:
        if building_index:
            values = [{"Footprint area (m²)": row["actual_footprint_area_m2"]} for row in building_index.values()]
            chart = alt.Chart(alt.Data(values=values)).mark_bar(color="#277f76").encode(
                x=alt.X("Footprint area (m²):Q", bin=alt.Bin(maxbins=14)), y=alt.Y("count():Q", title="Qualified footprints"))
            st.altair_chart(chart.properties(height=175), width="stretch")
            st.dataframe([{"Feature": key, "Footprint (m²)": row["actual_footprint_area_m2"],
                           "Envelope (m²)": row["diagnostic_envelope_area_m2"]} for key, row in building_index.items()],
                         hide_index=True)
    metadata = report["input"]["source"]
    with ledger:
        st.caption("The ledger retains every delivered source record, including the excluded combined geometry.")
        st.dataframe([{"Feature": key, "Disposition": row["disposition"], "Exclusion reason": row["exclusion_reason"],
                       "Crosses query": row["crosses_query_boundary"]} for key, row in accounting.items()], hide_index=True)
    with source:
        st.write(f"{metadata['provider']} · {metadata['product']}")
        st.text(f"{metadata['attribution']} · {metadata['licence']} · Captured {metadata['retrieved_at']}")
        st.text(f"Audit changes · {metadata['adaptation']}")
        st.text(f"Query window (E/N metres) · {spatial['query_extent_xy_m']}")
        st.text(f"Complete feature extent (E/N metres) · {spatial['collection_envelope_xy_m']}")
        st.text(f"Coverage · {spatial['coverage_status']} · Positional accuracy · {spatial['positional_accuracy']['status']}")
        st.caption("The bounded capture keeps whole intersecting features. It has no verified attribute-point matches.")
        st.markdown("[Source licence](https://creativecommons.org/licenses/by/4.0/)")
    st.markdown("#### Local exports")
    st.caption("The audit JSON preserves the source lineage, coordinate scope and attribution. Downloads are local.")
    download_json("Download Polygon audit JSON", "flensburg-alkis-audit.json", report)
    download_csv("Download source ledger CSV", "flensburg-alkis-source-ledger.csv",
                 ["feature_id", "source_member", "disposition", "exclusion_reason", "query_edge_crossing", "crs",
                  "source_sha256", "input_revision", "run_id", "provider", "licence", "licence_url", "attribution", "adaptation"],
                 [(key, row["source_member"], row["disposition"], row["exclusion_reason"], row["crosses_query_boundary"],
                   row["declared_crs"], row["source_artifact_sha256"], report["input_revision"], report["run_id"],
                   *(metadata[field] for field in ("provider", "licence", "licence_url", "attribution", "adaptation")))
                  for key, row in accounting.items()])
