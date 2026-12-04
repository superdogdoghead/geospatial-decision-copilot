"""Local metric maps rendered from accepted coordinates."""
from functools import lru_cache
from pathlib import Path

import streamlit as st

ASSETS = Path(__file__).with_name("workbench_assets")
HEAT_COLORS = ("#d5ebe5", "#9dccc1", "#59aa9a", "#277f76", "#124e54")


@lru_cache(maxsize=1)
def _component():
    return st.components.v2.component(
        "metric_footprints",
        html="""<div class="map-tools">
            <button type="button" data-zoom="out" aria-label="Zoom out">−</button>
            <button type="button" data-zoom="in" aria-label="Zoom in">+</button>
            <button type="button" data-zoom="reset">Reset extent</button>
        </div>
        <svg tabindex="0" role="group" aria-label="Building footprint map"></svg>
        <div class="map-reference"><span class="scale-bar"></span><span class="scale-label"></span><span>↑ North</span></div>
        <div class="map-legend"></div>""",
        js=(ASSETS / "metric_map.js").read_text(encoding="utf-8"),
        css=(ASSETS / "metric_map.css").read_text(encoding="utf-8"),
    )


def rectangle(bounds):
    xmin, ymin, xmax, ymax = bounds
    return [[xmin, ymin], [xmax, ymin], [xmax, ymax], [xmin, ymax], [xmin, ymin]]


def heat_map(buildings, scenario):
    """Style the existing B0 values and retain nulls for unavailable estimates."""
    members = [(identifier, bounds, None if b0 is None else b0[scenario])
               for identifier, bounds, b0 in buildings]
    values = [value for _, _, value in members if value is not None]
    lower, upper = (min(values), max(values)) if values else (0, 0)
    features = []
    for identifier, bounds, value in members:
        index = 2
        if value is not None and lower < upper:
            index = min(4, int((value - lower) / (upper - lower) * 5))
        features.append({"id": identifier, "ring": rectangle(bounds), "style": "unavailable" if value is None else "heat",
                         "fill": None if value is None else HEAT_COLORS[index],
                         "label": "B0 unavailable" if value is None else f"B0 {value} MWh/a"})
    legend = []
    if values:
        legend = [{"label": f"B0 {lower:g} MWh/a", "fill": HEAT_COLORS[2]}] if lower == upper else [
            {"label": f"{lower:g}–{upper:g} MWh/a", "fills": list(HEAT_COLORS)}]
    if any(value is None for _, _, value in members):
        legend.append({"label": "B0 unavailable", "style": "unavailable"})
    return features, [*legend, {"label": "Selected", "style": "selected"}]


def select_on_map(*, key, revision, choices, selection_key, selected, features, legend, on_change=None,
                  layers=(), extents=(), compact=False):
    """Synchronize a map trigger with the picker before its widget is mounted."""
    result = _component()(
        key=key, data={"revision": revision, "features": features, "selected": selected,
                       "legend": legend, "layers": layers, "extents": extents, "compact": compact},
        on_selected_change=lambda: None,
    )
    trigger = result.selected
    if isinstance(trigger, dict) and trigger.get("revision") == revision:
        index = trigger.get("index")
        if type(index) is int and 0 <= index < len(features):
            identifier = features[index]["id"]
            if identifier in choices and identifier != selected:
                st.session_state[selection_key] = choices[identifier]
                if on_change is not None:
                    on_change()
                st.rerun()
