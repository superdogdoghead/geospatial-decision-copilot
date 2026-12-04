"""Display existing model results and serialize explicit, local exports."""
import csv
from io import StringIO
import json

import altair as alt
import streamlit as st

SCENARIOS = ("existing", "usual", "advanced")
SETTINGS = {"independent": "Independent", "grouped_500m": "Grouped · 500 m"}
TEAL = "#22796f"


def shown(value):
    return "Unavailable" if value is None else str(value)


def scenario_rows(b0, b1, unit):
    return [{"Scenario": scenario.title(),
             f"B0 ({unit})": shown(None if b0 is None else b0[scenario]),
             f"B1 ({unit})": shown(None if b1 is None else b1[scenario])}
            for scenario in SCENARIOS]


def aggregate_rows(baseline):
    return scenario_rows({s: v["b0_gwh_a"] for s, v in baseline.items()},
                         {s: v["b1_gwh_a"] for s, v in baseline.items()}, "GWh/a")


def b2_interval(settings, scenario):
    rows = [{"Dependence": SETTINGS[setting], **{name: summary["scenarios"][scenario][field]
             for name, field in (("Mean", "mean_gwh_a"), ("P05", "p05_gwh_a"), ("P95", "p95_gwh_a"))}}
            for setting, summary in settings.items()]
    plot = alt.Chart(alt.Data(values=rows)).encode(
        y=alt.Y("Dependence:N", title=None, sort=list(SETTINGS.values())),
        tooltip=["Dependence:N", alt.Tooltip("Mean:Q", title="Mean (GWh/a)"),
                 alt.Tooltip("P05:Q", title="P05 (GWh/a)"), alt.Tooltip("P95:Q", title="P95 (GWh/a)")],
    )
    axis = alt.Axis(format=".4~g")
    intervals = plot.mark_rule(color=TEAL, strokeWidth=3).encode(
        x=alt.X("P05:Q", title="Useful space heat (GWh/a)", scale=alt.Scale(zero=False), axis=axis), x2="P95:Q")
    caps = [plot.mark_tick(color=TEAL, thickness=2, size=11).encode(x=f"{name}:Q") for name in ("P05", "P95")]
    mean = plot.mark_point(filled=True, color="#183844", size=80).encode(x="Mean:Q")
    st.altair_chart((intervals + caps[0] + caps[1] + mean).properties(height=112), width="stretch")
    st.table([{"Setting": row["Dependence"], **{f"{name} (GWh/a)": shown(row[name])
              for name in ("Mean", "P05", "P95")}} for row in rows])


def _spreadsheet_safe(value):
    # Protect spreadsheet consumers while preserving numbers and empty cells.
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def download_csv(label, filename, fields, rows):
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(fields)
    writer.writerows([_spreadsheet_safe(value) for value in row] for row in rows)
    st.download_button(label, stream.getvalue().encode("utf-8-sig"), filename,
                       mime="text/csv", on_click="ignore")


def download_json(label, filename, document):
    body = json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False)
    st.download_button(label, body.encode("utf-8"), filename, mime="application/json", on_click="ignore")


def analysis_exports(*, identity, building_id, status, route, b0, b1, baseline, b2,
                     snapshot, filename_prefix, pointers):
    st.markdown("#### Local exports")
    st.caption("Downloads describe the current record and run. Empty CSV values are unavailable. "
               "Snapshot JSON includes local provenance and should be handled as audit data.")
    download_csv("Download selected building CSV", filename_prefix + "-building.csv",
                 [*identity, "building_id", "status", "matching_route", "scenario", "model", "value", "unit", "source_field"],
                 [(*identity.values(), building_id, status, route, scenario, model,
                   None if values is None else values[scenario], "MWh/a",
                   pointers[model] + (f"/{scenario}" if values is not None else ""))
                  for scenario in SCENARIOS for model, values in (("B0", b0), ("B1", b1))])
    baseline_path = pointers.get("baseline", "/baseline")
    totals = [(*identity.values(), scenario, model, None, "value", baseline[scenario][field],
               "GWh/a", f"{baseline_path}/{scenario}/{field}")
              for scenario in SCENARIOS for model, field in (("B0", "b0_gwh_a"), ("B1", "b1_gwh_a"))]
    for setting, summary in b2.items():
        for scenario, values in summary["scenarios"].items():
            for field in ("mean_gwh_a", "p05_gwh_a", "p95_gwh_a"):
                totals.append((*identity.values(), scenario, "B2", setting, field.removesuffix("_gwh_a"), values[field],
                               "GWh/a", f"{pointers['B2']}/{setting}/scenarios/{scenario}/{field}"))
    download_csv("Download dataset summary CSV", filename_prefix + "-summary.csv",
                 [*identity, "scenario", "model", "dependence", "statistic", "value", "unit", "source_field"], totals)
    download_json("Download Evidence Snapshot JSON", filename_prefix + "-snapshot.json", snapshot)
