"""Trusted statements and exact evidence slots for the offline user-data Copilot."""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable

from product_app.user_copilot_contract import REPORT_CODE

SELECTED = "selected_building"
SUMMARY = "dataset_summary"
RISK = "evidence_risk"
QUALITY = "data_quality"
B2 = "aggregate_b2"
SCENARIOS = ("existing", "usual", "advanced")
SETTINGS = ("independent", "grouped_500m")
LABELS = {"independent": "Independent", "grouped_500m": "Spatially grouped"}
STATISTICS = {
    "mean": ("mean_gwh_a", "mean"),
    "p05": ("p05_gwh_a", "P05"),
    "p95": ("p95_gwh_a", "P95"),
    "width": ("p05_p95_width_gwh_a", "P05–P95 width"),
}
_NUMBER = (int, float)
_NULL = (type(None),)
_ROUTES = {
    "strict": "Strict containment retained one evidence point.",
    "multi_candidate": "Several contained evidence points were retained as joint candidates.",
    "nearest_10m": "The shorter nearest-neighbour band supplied the retained evidence.",
    "nearest_20m": "The wider nearest-neighbour band supplied the retained evidence.",
    "statistical_fallback": "The estimate uses the selected statistical fallback.",
    "unmatched": "Matching and fallback supplied no usable archetype.",
}
_STATUSES = {
    "calculated": "The engine calculated deterministic demand for this selection.",
    "missing_floor": "Floor area is unavailable because the storeys input is missing.",
    "unresolved": "Usable spatial or fallback evidence is unavailable.",
}
_FALLBACK_REASONS = {
    "cell_not_found": "The attempted cell has no supplied fallback counts.",
    "empty_period_counts": "The attempted cell has no period counts.",
    "no_positive_period_counts": "The attempted cell has no positive period count.",
    "tied_dominant_period": "The largest positive period count is tied.",
    "unavailable": "A more precise fallback reason is unavailable.",
}


@dataclass(frozen=True)
class Slot:
    key: str
    types: tuple[type, ...]
    scope: str
    unit: str | None = None
    scenario: str | None = None
    setting: str | None = None


@dataclass(frozen=True)
class Template:
    intent: str
    section: str
    slots: tuple[Slot, ...]
    render: Callable
    predicate: Callable
    allowed_advice: tuple[str, ...] = ()


def _slot(key, types=(str,), scope="building", unit=None, scenario=None):
    section = key.partition(".")[0]
    return Slot(key, types, scope, unit, scenario, section if section in SETTINGS else None)


def _valid(*_):
    return True


def _fixed(text):
    return lambda *_: text


def _is(*values):
    return lambda *actual: actual == values


def _one_of(values):
    return lambda value: value in values


def _shown(value, unit):
    return str(value) if unit is None else f"{value} {unit}"


def _registry():
    registry = {}

    def add(name, intent, slots, render, *, section="findings", predicate=_valid, advice=()):
        if isinstance(render, str):
            render = _fixed(render)
        registry[name] = Template(intent, section, slots, render, predicate, advice)

    for intent, section, prefix in ((SELECTED, SELECTED, "selected"), (RISK, RISK, "risk")):
        status = _slot(f"{section}.status")
        route = _slot(f"{section}.matching_route")
        conflict = _slot(f"{section}.owner_conflict", (bool,))
        outcome = _slot(f"{section}.fallback_outcome", (str, *_NULL))
        reason = _slot(f"{section}.fallback_reason")
        add(f"{prefix}_status", intent, (status,), lambda values, _: _STATUSES[values[0]],
            predicate=_one_of(_STATUSES), advice=(f"{prefix}_review_floor", f"{prefix}_review_unresolved"))
        add(f"{prefix}_match", intent, (route,),
            lambda values, _: _ROUTES[values[0]] + " This route describes the available evidence, not attribute accuracy.",
            predicate=_one_of(_ROUTES))
        add(f"{prefix}_owner", intent, (conflict, route), lambda values, _: (
            "The nearest evidence has a cross-building ownership warning. This identifies transfer risk."
            if values[0] else "No cross-building ownership warning is flagged for this selection."
        ), predicate=lambda flag, match: match in _ROUTES and (not flag or match in {"nearest_10m", "nearest_20m"}),
            advice=(f"{prefix}_review_owner",))
        add(f"{prefix}_fallback_none", intent, (outcome,), "No statistical fallback was attempted.",
            predicate=_is(None))
        add(f"{prefix}_fallback_applied", intent, (outcome, reason),
            "Statistical fallback used aggregate grid counts and a supplied size to infer the archetype.",
            predicate=_is("applied", "dominant_period_selected"), advice=(f"{prefix}_review_applied",))
        add(f"{prefix}_fallback_failed", intent, (outcome, reason),
            lambda values, _: "The statistical fallback could not provide an archetype. " + _FALLBACK_REASONS[values[1]],
            predicate=lambda result, why: result == why and why in _FALLBACK_REASONS,
            advice=(f"{prefix}_review_failed",))
        add(f"{prefix}_review_floor", intent, (status,),
            "Verify the storeys input against an authoritative record before relying on an estimate.",
            section="recommendations", predicate=_is("missing_floor"))
        add(f"{prefix}_review_unresolved", intent, (status,),
            "Check trusted spatial or fallback evidence for this selection.",
            section="recommendations", predicate=_is("unresolved"))
        add(f"{prefix}_review_owner", intent, (conflict,),
            "Review the geometric ownership and verify the selected building's attributes independently.",
            section="recommendations", predicate=_is(True))
        add(f"{prefix}_review_applied", intent, (outcome,),
            "Check whether the aggregate cell evidence and the supplied size are suitable for this record.",
            section="recommendations", predicate=_is("applied"))
        add(f"{prefix}_review_failed", intent, (reason,),
            "Check grid coverage and the available period counts before relying on fallback for this selection.",
            section="recommendations", predicate=_one_of(_FALLBACK_REASONS))

        fields = SELECTED if intent == SELECTED else "decision_impact"
        for metric, label, unit in (("b0", "B0", "MWh/a"), ("b1", "B1", "MWh/a"), ("floor_area", "floor-area proxy", "m²")):
            key = f"{fields}.{metric}"
            scenario_rule = "context" if metric != "floor_area" else None
            add(f"{prefix}_{metric}", intent, (_slot(key, _NUMBER, unit=unit, scenario=scenario_rule),),
                lambda values, scenario, label=label, unit=unit, rule=scenario_rule:
                f"The selected record's {scenario.title() + ' ' if rule else ''}{label} is {_shown(values[0], unit)}.")
            reason_key = "floor_area_m2_reason" if metric == "floor_area" else f"{metric}_mwh_a_reason"
            extra = (_slot(f"{SELECTED}.{reason_key}"),) if intent == SELECTED else ()
            add(f"{prefix}_{metric}_missing", intent, (_slot(key, _NULL, unit=unit), status, *extra),
                lambda values, _, label=label: f"The selected record's {label} is unavailable. " + _STATUSES[values[1]],
                section="limitations", predicate=lambda _value, why, *typed:
                why in {"missing_floor", "unresolved"} and (not typed or typed == (why,)),
                advice=(f"{prefix}_review_floor", f"{prefix}_review_unresolved"))
    add("selected_floor_reason", SELECTED,
        (_slot(f"{SELECTED}.floor_area", _NULL, unit="m²"), _slot(f"{SELECTED}.floor_area_m2_reason"),
         _slot(f"{SELECTED}.status")),
        _STATUSES["missing_floor"], predicate=_is(None, "missing_floor", "missing_floor"),
        advice=("selected_review_floor",))
    add("risk_quantiles", RISK, (_slot("uncertainty_risk.building_quantiles_available", (bool,), "run"),),
        "Building-level B2 quantiles are unavailable.", section="uncertainty", predicate=_is(False))

    add("dataset_scope", SUMMARY, (_slot("summary.coverage_scope", scope="run"),),
        "The results cover the submitted dataset.", predicate=_is("submitted_dataset_only"))
    add("dataset_scope_limit", SUMMARY, (_slot("summary.coverage_scope", scope="run"),),
        "Submitted-dataset coverage provides no estimate of citywide coverage or heat-network access.",
        section="limitations", predicate=_is("submitted_dataset_only"))
    for name in ("accepted", "contributors", "excluded"):
        scope = "run" if name == "accepted" else "dataset_aggregate"
        add(f"dataset_{name}", SUMMARY, (_slot(f"summary.{name}", (int,), scope, "buildings"),),
            lambda values, _, name=name: f"Dataset {name}: {_shown(values[0], 'buildings')}.")
    for metric in ("b0", "b1"):
        add(f"dataset_{metric}", SUMMARY, (_slot(f"summary.{metric}", _NUMBER, "dataset_aggregate", "GWh/a", "context"),),
            lambda values, scenario, metric=metric:
            f"Submitted-dataset {scenario.title()} {metric.upper()} is {_shown(values[0], 'GWh/a')}.")

    for name in ("warnings", "blockers", "missing_floor", "unresolved", "excluded"):
        scope, unit = ("run", "count") if name in {"warnings", "blockers"} else ("dataset_aggregate", "buildings")
        add(f"quality_{name}", QUALITY, (_slot(f"quality.{name}", (int,), scope, unit),),
            lambda values, _, name=name, unit=unit: f"{name.replace('_', ' ').capitalize()}: {_shown(values[0], unit)}.")
    for code, text in {
        "STOREYS_MISSING": "The validation report records missing storeys.",
        "EVIDENCE_UNRESOLVED": "The validation report records unresolved evidence.",
        "CSV_FORMULA_TEXT_LITERAL": "The validation report records formula-like text treated as literal.",
    }.items():
        add(f"quality_{code}", QUALITY, (_slot(f"issue_codes.{code}", scope="run"),), text, predicate=_is(code))
    report = _slot("issue_codes." + REPORT_CODE, scope="validation_report")
    add("blocked_baseline", QUALITY, (report,), "The upload is blocked because a required baseline intensity pair is missing.",
        predicate=_is(REPORT_CODE), advice=("review_blocked_baseline",))
    add("review_blocked_baseline", QUALITY, (report,), "Check and supply the authorized scenario intensity rows for the missing baseline pair.",
        section="recommendations", predicate=_is(REPORT_CODE))

    scope = _slot("aggregate.scope", scope="dataset_aggregate")
    add("b2_scope", B2, (scope,), "B2 describes the calculated contributors in this dataset aggregate.",
        predicate=_is("dataset_aggregate"))
    for name in ("contributors", "excluded"):
        add(f"b2_{name}", B2, (_slot(f"aggregate.{name}", (int,), "dataset_aggregate", "buildings"),),
            lambda values, _, name=name: f"B2 {name}: {_shown(values[0], 'buildings')}.")
    add("b2_eligibility", B2, (scope,), "A building contributes when B0 is available. A valid zero remains eligible.",
        section="limitations", predicate=_is("dataset_aggregate"))
    for name in ("seed", "draws"):
        unit = None if name == "seed" else "count"
        add(f"b2_{name}", B2, (_slot(f"aggregate.{name}", (int,), "run", unit),),
            lambda values, _, name=name, unit=unit: f"Simulation {name}: {_shown(values[0], unit)}.")
    for setting in SETTINGS:
        base = f"b2_{setting}"
        for stat, (key, label) in STATISTICS.items():
            add(f"{base}_{stat}", B2, (_slot(f"{setting}.{key}", _NUMBER, "dataset_aggregate", "GWh/a", "context"),),
                lambda values, scenario, setting=setting, label=label:
                f"{LABELS[setting]} {scenario.title()} B2 {label}: {_shown(values[0], 'GWh/a')}.")
        counter = _slot(f"{setting}.unsupported_building_draws", (int,), "dataset_aggregate", "building-draws")
        add(f"{base}_counter", B2, (counter,),
            lambda values, _, setting=setting: f"{LABELS[setting]} unsupported lookups: {_shown(values[0], 'building-draws')}.")
        add(f"{base}_substitution", B2, (counter,),
            "The counter records unsupported lookup building-draws for which the engine used B0. A building may be counted on several draws.",
            section="uncertainty")
        quantiles = tuple(_slot(f"{setting}.{STATISTICS[key][0]}", _NUMBER, "dataset_aggregate", "GWh/a", "context")
                          for key in ("p05", "p95"))
        add(f"{base}_interval", B2, (scope, *quantiles),
            "P05 and P95 are empirical aggregate simulation quantiles conditional on the inputs and assumptions. The range is not a confidence interval.",
            section="uncertainty", predicate=lambda kind, low, high: kind == "dataset_aggregate" and low <= high)
    grouped_mean = _slot("grouped_500m.mean_gwh_a", _NUMBER, "dataset_aggregate", "GWh/a", "context")
    add("b2_grouped_method", B2, (scope, grouped_mean),
        "The grouped setting uses a shared rank within each block for applicable weighted period options. It tests dependence sensitivity and does not measure observed correlation.",
        section="uncertainty", predicate=lambda kind, _: kind == "dataset_aggregate")
    return MappingProxyType(registry)


TEMPLATES = _registry()
