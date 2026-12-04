"""Connect numeric results to local source rows and engine calls."""

from collections import defaultdict

from .models import Provenance
from .research import FALLBACK_CELL_M, SCENARIOS, cell_index


def collect_provenance(inputs, estimates, baseline, b2):
    entries = {}
    points = {point.id: point.fields for point in inputs.evidence}
    intensities = {row.pair: row.fields for row in inputs.intensities}
    grids = defaultdict(list)
    weights = defaultdict(list)
    for row in inputs.grid:
        grids[row.cell].extend(row.fields)
    for row in inputs.year_weights:
        weights[row.building_id].extend(row.fields)

    def add(path, unit, rule, engine, *, sources=(), dependencies=(), scenario=None, candidates=()):
        entries[path] = Provenance(path, unit, rule, engine, tuple(sources), tuple(dependencies), scenario, tuple(candidates))

    context = "/dataset/analysis_crs"
    add(context, None, "Confirmed common projected metre CRS; model coordinates were not transformed.",
        "product_app.ingestion.manifest.read_manifest", sources=(inputs.manifest.field(None, "analysis_crs"),))
    for field in ("seed", "draws"):
        add(f"/dataset/{field}", "count" if field == "draws" else None, "Explicit test or local run parameter.",
            "src/uncertainty.py:simulate", sources=(inputs.manifest.field(None, field),))

    contributors = defaultdict(list)
    estimate_paths = []
    eligible_ids = []
    b2_alternative_sources = []
    for index, (building, estimate) in enumerate(zip(inputs.buildings, estimates)):
        path = f"/buildings/{index}"
        estimate_paths.append(f"{path}/status")
        if estimate.b0_mwh is not None:
            eligible_ids.append(index)
            b2_alternative_sources.extend(weights[building.id])
            if building.accepted_size is not None:
                b2_alternative_sources.append(building.fields["accepted_size"])

        bounds = tuple(building.fields[field] for field in ("xmin_m", "ymin_m", "xmax_m", "ymax_m"))
        area = f"{path}/floor_area_m2"
        add(area, "m²", "Rectangle width × rectangle height × storeys; null when storeys are missing.",
            "src/matching.py:Footprint.floor_area_m2", sources=(*bounds, building.fields["storeys"]),
            dependencies=(context,))
        evidence = [field for point_id in estimate.point_ids for field in points[point_id]]
        if estimate.route == "statistical_fallback":
            cell = cell_index(estimate.building.centroid, FALLBACK_CELL_M)
            evidence.extend((*grids[cell], building.fields["fallback_size"], inputs.manifest.field(None, "grid_support")))
        add(f"{path}/assignment_route", None, "Ownership, point assignment and the existing fallback route.",
            "src/matching.py:point_owners | assign_building; src/heat_demand.py:estimate_building",
            sources=(*bounds, *evidence), dependencies=(context,), candidates=estimate.archetypes)
        add(f"{path}/status", None, f"Engine outcome: {estimate.status}.",
            "src/heat_demand.py:estimate_building", sources=(building.fields["building_id"],),
            dependencies=(area, f"{path}/assignment_route"), candidates=estimate.archetypes)
        for model in ("b0", "b1"):
            base = f"{path}/{model}_mwh_a"
            if estimate.b0_mwh is None:
                add(base, "MWh/a", "Engine result is unavailable for this building.",
                    "src/heat_demand.py:building_result", dependencies=(f"{path}/status",))
                continue
            for scenario_index, scenario in enumerate(SCENARIOS):
                value_path = f"{base}/{scenario}"
                sources = tuple(field for pair in estimate.archetypes
                                for field in (*intensities[pair][:2], intensities[pair][2 + scenario_index])) if model == "b0" else ()
                rule = ("Use the retained intensity on the baseline area, allocated across candidates by the engine."
                        if model == "b0" else "Apply the engine's fixed area sensitivity to B0.")
                dependencies = (area, f"{path}/assignment_route") if model == "b0" else (f"{path}/b0_mwh_a/{scenario}",)
                add(value_path, "MWh/a", rule, "src/heat_demand.py:estimate_building | building_result",
                    sources=sources, dependencies=dependencies, scenario=scenario, candidates=estimate.archetypes)
                contributors[(scenario, model)].append(value_path)

    for name in ("eligible_buildings", "excluded_buildings"):
        add(f"/{name}", "buildings", "Count non-null or null B0, including genuine zero as eligible.",
            "product_app.ingestion.engine_bridge.execute", dependencies=estimate_paths)
    for status in ("calculated", "missing_floor", "unresolved"):
        add(f"/status_counts/{status}", "buildings", "Count the exact engine outcomes.",
            "product_app.ingestion.engine_bridge.execute", dependencies=estimate_paths)
    for scenario, totals in baseline.items():
        for key in totals:
            add(f"/baseline/{scenario}/{key}", "GWh/a", "Aggregate the engine's calculated buildings for this scenario.",
                "src/heat_demand.py:aggregate_baseline", dependencies=contributors[(scenario, key[:2])], scenario=scenario)

    # Reference lookup rows once at aggregate scope, and reference that lineage from each summary value.
    lookup_fields = [field for row in inputs.intensities for field in row.fields]
    b2_inputs = [
        f"/buildings/{index}/b0_mwh_a/{scenario}"
        for index in eligible_ids for scenario in SCENARIOS
    ]
    add("/b2", None, "Full ordered estimate list; the engine samples non-null B0 contributors on its native grids.",
        "src/uncertainty.py:simulate", sources=(*b2_alternative_sources, *lookup_fields),
        dependencies=("/eligible_buildings", "/excluded_buildings", "/dataset/seed", "/dataset/draws", context, *b2_inputs))
    for setting, summary in b2.items():
        add(f"/b2/{setting}/unsupported_lookup_building_draws", "building-draws",
            "Count sampled lookup misses that used B0.", "src/uncertainty.py:simulate", dependencies=("/b2",))
        for scenario, statistics in summary["scenarios"].items():
            for statistic in statistics:
                add(f"/b2/{setting}/scenarios/{scenario}/{statistic}", "GWh/a",
                    "Empirical aggregate simulation statistic.", "src/uncertainty.py:summarise",
                    dependencies=("/b2",), scenario=scenario)
    return entries
