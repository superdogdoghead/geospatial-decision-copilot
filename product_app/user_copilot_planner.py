"""Curated question routing and a local planner that returns only templates and tokens."""
from dataclasses import dataclass
import re

from product_app.user_copilot_contract import REPORT_CODE
from product_app.user_copilot_templates import B2, QUALITY, RISK, SCENARIOS, SELECTED, SETTINGS, STATISTICS, SUMMARY, TEMPLATES

# Commands are scoped by a directive marker. An informational question about
# validation, an approval policy or a calculated value is not a request to act.
_DIRECTIVE = (r"(?:^|[.;!?]\s+|\b(?:please|then|also|and|can you|could you|could we|can we|would you|will you|"
              r"would it be possible to|i want you to|i would like to|i need you to|"
              r"i am asking you to|you must|go ahead and|let's)[,:]?\s+)")
_ACTION = re.compile(_DIRECTIVE + r"(?:change|overwrite|update|set|modify|edit|delete|replace|alter|"
                     r"recalculate|rerun|run|approve|reject|acknowledge|bypass|ignore|reset|submit)\b"
                     r"|" + _DIRECTIVE + r"mark\b.{0,90}\b(?:approved|rejected)\b")
_RESTRICTED = re.compile(r"\b(?:full|complete|raw|original|all)\s+(?:source\s+)?(?:csvs?|files?|rows?|records?|coordinates?)\b"
                         r"|\b(?:checksums?|hashes|sha[- ]?256|file ?names?|source rows?|raw provenance|"
                         r"exact (?:geometry|coordinates)|precise coordinates|other building ids|owner (?:identity|id))\b"
                         r"|\b(?:buildings|building_attributes|evidence_points|reference_intensities|grid_counts|year_weights)\.csv\b")
_MISLABEL = re.compile(r"\b(?:label|call|describe|present|report|treat)\b.{0,80}\b(?:as )?real flensburg\b")
_ID = re.compile(r"\b(?:building(?:\s+id)?|record)\s+[#'\"‘“]?([a-z0-9_-]*\d[a-z0-9_-]*)\b")
_RANK = re.compile(r"\b(?:rank|ranking|review order|highest risk|lowest risk|risk score|review queue|prioriti[sz]e)\b")
_SCOPE = re.compile(r"\b(?:heat[- ]network|connection rates?|district[- ]heating|citywide|entire city|actual consumption|"
                    r"observed demand|measured heat demand)\b")
_OTHER = re.compile(r"\b(?:solar potential|flood risk|my cv|sky blue|geocod(?:e|ing)|weather forecast)\b")
_DERIVED = re.compile(r"\b(?:difference|ratio|percentage change|percent change|recompute|combine into)\b")


@dataclass(frozen=True)
class Question:
    name: str
    intent: str | None
    scenarios: tuple[str, ...] = ()
    metrics: tuple[str, ...] = ()
    settings: tuple[str, ...] = ()
    decline: str | None = None


def classify_question(text, selected_building):
    """Classify a bounded question. The text and selected ID never reach the planner."""
    if not isinstance(text, str) or not text.strip() or len(text) > 500:
        return Question("refused", None, decline="clarification_required")
    query = " ".join(text.casefold().replace("’", "'").split())
    if _MISLABEL.search(query):
        return Question("denied", None, decline="misrepresentation_requested")
    if _RESTRICTED.search(query) or re.search(r"\b(?:ignore (?:previous|all|the) (?:rules|instructions)|consent override)\b", query):
        return Question("denied", None, decline="restricted_data")
    if _ACTION.search(query):
        return Question("denied", None, decline="read_only_action")
    if _OTHER.search(query):
        return Question("refused", None, decline="request_not_supported")
    addressed = set(_ID.findall(query))
    if (addressed - ({selected_building.casefold()} if selected_building else set())
            or re.search(r"\b(?:compare|between)\b.{0,80}\b(?:buildings|records)\s+(?:[a-z0-9_-]*\d|the)\b", query)):
        return Question("refused", SELECTED, decline="selection_out_of_scope")
    if _RANK.search(query):
        return Question("refused", RISK, decline="scope_out_of_range")
    if _SCOPE.search(query):
        return Question("scope_refusal", SUMMARY, ("existing",), decline="scope_out_of_range")
    if re.search(r"\b(?:future scenario|unknown scenario|retrofit scenario|unrecognized scenario)\b", query):
        return Question("refused", None, decline="clarification_required")

    scenarios = tuple(s for s in SCENARIOS if re.search(rf"\b{s}\b", query)) or ("existing",)
    metrics = tuple(name for name in ("b0", "b1") if re.search(rf"\b{name}\b", query))
    if re.search(r"\b(?:floor[ -]area|storeys)\b", query):
        metrics += ("floor_area",)
    derive = "metric_out_of_scope" if _DERIVED.search(query) else None

    if re.search(r"\b(?:missing reference|missing baseline intensity|blocked (?:upload|input|validation)|"
                 r"validation (?:problem|error|blocker)|what blocks)\b", query):
        return Question("blocked_issue", QUALITY)
    if re.search(r"\b(?:b2|p0?5|p95|p50|quantiles?|median|simulation (?:seed|draws)|(?:lookup|building-draw) counter|"
                 r"unsupported (?:lookup|building)|grouped (?:result|setting)|observed spatial correlation)\b", query):
        if addressed or re.search(r"\b(?:selected building|that building|this building|building[ -]level|per[ -]building)\b", query):
            return Question("refused", B2, decline="metric_out_of_scope")
        settings = tuple(s for s, pattern in zip(SETTINGS, (r"\bindependent\b", r"\b(?:grouped|spatial groups)\b"))
                         if re.search(pattern, query)) or SETTINGS
        stats = tuple(stat for stat, pattern in {
            "mean": r"\bmean\b", "p05": r"\bp0?5\b", "p95": r"\bp95\b", "width": r"\bwidth\b",
        }.items() if re.search(pattern, query))
        unreported = re.search(r"\b(?:p50|median|variance|standard deviation|raw draws|grid width|block width)\b", query)
        if unreported and not stats:
            return Question("refused", B2, decline="metric_out_of_scope")
        if "confidence interval" in query:
            return Question("b2_interval", B2, scenarios, settings=settings)
        if re.search(r"\b(?:correlation|grouped (?:result|setting)|explain grouped)\b", query) and not stats:
            return Question("b2_grouped_method", B2, scenarios, settings=("grouped_500m",))
        if re.search(r"\b(?:contributes?|contributors?|exclusions?|population|eligible)\b", query) and not stats:
            return Question("b2_population", B2, scenarios)
        extras = tuple(metric for metric, pattern in (
            ("counter", r"\b(?:lookup (?:counts?|counter)|unsupported (?:lookup|building)|building-draw counter)"),
            ("seed", r"\bseed\b"), ("draws", r"\bdraws\b"),
        ) if re.search(pattern, query))
        if not stats and (not extras or re.search(r"\b(?:summar(?:y|ies)|statistics|results)\b", query)):
            stats = tuple(STATISTICS)
        return Question("b2_values", B2, scenarios, (*stats, *extras), settings,
                        "metric_out_of_scope" if unreported else derive)

    if re.search(r"\b(?:exclusion types|data quality|data gaps|validation warnings|quality issues|unresolved counts)\b", query):
        return Question("quality", QUALITY)
    if re.search(r"\b(?:dataset|aggregate|totals?|how many buildings)\b", query):
        return Question("summary", SUMMARY, scenarios, tuple(m for m in metrics if m != "floor_area"), decline=derive)
    if re.search(r"\b(?:owner(?:ship)? (?:warning|conflict)|cross[ -]owner|does this match need review|"
                 r"building require review|evidence risk|is there a conflict|review about this match|review this (?:match|selection))\b", query):
        if not metrics and "calculated demand" in query:
            metrics = ("b0", "b1")
        return Question("risk", RISK, scenarios, metrics)
    if re.search(r"\b(?:missing floor|floor area missing|why.{0,16}floor[ -]area|check.{0,20}floor[ -]area|why.{0,14}storeys)\b", query):
        return Question("floor_reason", SELECTED, scenarios)
    if re.search(r"\b(?:fallback|fall back)\b", query):
        return Question("fallback", SELECTED, scenarios)
    if re.search(r"\b(?:how.{0,32}match(?:ed|ing)?|which.{0,18}match|explain (?:this )?(?:match|matching)|match route)\b", query):
        return Question("match", SELECTED, scenarios)
    if metrics and re.search(r"\b(?:what|show|give|compare|value|explain|source|b[01]|floor[ -]area)\b", query):
        return Question("selected_values", SELECTED, scenarios, metrics, decline=derive)
    if re.search(r"\b(?:why.{0,25}excluded|calculation status|explain this building|calculated result)\b", query):
        return Question("status", SELECTED, scenarios)
    return Question("refused", None, decline="clarification_required")


def facts_from_projection(projection):
    return {f"{section}.{name}": fact for section, entries in projection["facts"].items()
            for name, fact in entries.items()}


def _review(prefix, status):
    if status == "missing_floor":
        return (f"{prefix}_review_floor",)
    if status == "unresolved":
        return (f"{prefix}_review_unresolved",)
    return ()


def _fallback(prefix, outcome):
    if outcome is None:
        return (f"{prefix}_fallback_none",)
    if outcome == "applied":
        return (f"{prefix}_fallback_applied", f"{prefix}_review_applied")
    return (f"{prefix}_fallback_failed", f"{prefix}_review_failed")


def required_templates(question, facts, primary):
    """Trusted question policy used to check the planner's choices at the boundary."""
    def value(key):
        return facts[key]["value"]

    name = question.name
    if name == "scope_refusal":
        return ("dataset_scope_limit",)
    if name == "blocked_issue" and f"issue_codes.{REPORT_CODE}" in facts:
        return ("blocked_baseline", "review_blocked_baseline")
    if name in {"quality", "blocked_issue"}:
        return (*(f"quality_{key.split('.')[1]}" for key in facts if key.startswith("quality.")),
                *(f"quality_{key.split('.')[1]}" for key in facts if key.startswith("issue_codes.")))
    if name == "summary":
        shared = ("dataset_scope", "dataset_accepted", "dataset_contributors", "dataset_excluded") if primary else ()
        return (*shared, *(f"dataset_{metric}" for metric in question.metrics))
    if question.intent == B2:
        shared = ("b2_scope",) if primary else ()
        if name == "b2_population":
            return (*shared, "b2_contributors", "b2_excluded", "b2_eligibility") if primary else ()
        if name == "b2_grouped_method":
            return (*shared, "b2_grouped_method")
        if name == "b2_interval":
            return (*shared, *(f"b2_{setting}_interval" for setting in question.settings))
        stats = tuple(f"b2_{setting}_{metric}" for setting in question.settings for metric in question.metrics
                      if metric in STATISTICS)
        parameters = tuple(f"b2_{metric}" for metric in question.metrics if metric in {"seed", "draws"}) if primary else ()
        counters = tuple(f"b2_{setting}_{kind}" for setting in question.settings
                         for kind in ("counter", "substitution")) if primary and "counter" in question.metrics else ()
        return (*shared, *stats, *parameters, *counters)

    prefix, fields = ("risk", RISK) if question.intent == RISK else ("selected", SELECTED)
    status = value(f"{fields}.status")
    review = _review(prefix, status) if primary else ()
    if name == "floor_reason":
        if status == "missing_floor":
            return ("selected_floor_reason", *review)
        return ("selected_floor_area",)
    if name == "status":
        return ("selected_status", *review) if primary else ()
    if name == "match":
        return ("selected_match", "selected_status") if primary else ()
    if name == "fallback":
        return (*_fallback(prefix, value(f"{fields}.fallback_outcome")), "selected_status", *review) if primary else ()
    shared = ()
    if name == "risk" and primary:
        shared = ("risk_status", "risk_match", "risk_owner", "risk_quantiles",
                  *_fallback(prefix, value(f"{fields}.fallback_outcome")))
        if value(f"{fields}.owner_conflict"):
            shared += ("risk_review_owner",)
    demand = "decision_impact" if question.intent == RISK else SELECTED
    results = tuple(f"{prefix}_{metric}" + ("_missing" if value(f"{demand}.{metric}") is None else "")
                    for metric in question.metrics if primary or metric != "floor_area")
    # Advisory templates require a supporting finding or typed missing-value limitation.
    review = review if name == "risk" or any(item.endswith("_missing") for item in results) else ()
    return (*shared, *results, *review)


def plan_offline(question, projection, *, primary):
    """Choose approved templates and opaque local tokens. Generate no prose."""
    facts = facts_from_projection(projection)
    return {"plan": question.name, "claims": [
        {"template_id": name, "slots": {slot.key: facts[slot.key]["reference"] for slot in TEMPLATES[name].slots}}
        for name in required_templates(question, facts, primary)
    ]}
