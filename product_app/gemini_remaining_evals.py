"""Review the seven remaining synthetic cases before any live dispatch."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from os import environ
from pathlib import Path
import sys

from product_app.gemini_pilot_ledger import _atomic_write, _validate_run, expected_selector
from product_app.gemini_pilot_runner import GeminiPilotRunner
from product_app.gemini_pilot_telemetry import CASE_IDS, CASE_QUESTIONS, MODEL
from product_app.gemini_planner import ENDPOINT, GeminiPlanner, GeminiPlannerError, _build_request

_TERMS = "CONFIRM FREE TIER AND DATA TERMS"
_ROOT = Path(__file__).resolve().parents[1]
_G01_DIGEST = "b59de1814761157e7080c0acf9abfd3c5508973f11fbe4d774f9c882342996a5"
_STOP = {"authentication", "quota", "connect_timeout", "deadline_exceeded"}


def _accepted_run(ledger):
    runs = json.loads(ledger.read_bytes())
    if not isinstance(runs, list) or len(runs) != 1:
        raise ValueError("The original pilot run is required")
    run = runs[0]
    _validate_run(run)
    g01 = run[0]
    if (g01["execution_state"], g01["accuracy_result"], g01["request_digest"]) != ("PASS", "MATCH", _G01_DIGEST):
        raise ValueError("The previously accepted G-01 record is required")
    return run


def _results(run):
    cases = []
    for row in run:
        state = "UNKNOWN" if row["execution_state"] == "DISPATCHING" else row["execution_state"]
        telemetry = row["telemetry"] or {}
        stage = telemetry.get("failed_validation_stage")
        schema = "PASS" if state == "PASS" or stage == "semantic" else "FAIL" if stage == "schema" else "NOT_ASSESSED"
        cases.append({
            "case_id": row["case_id"], "execution_state": state,
            "request_digest": row["request_digest"],
            "expected_selector": expected_selector(row["case_id"]),
            "actual_selector": row["actual_selector"], "accuracy_result": row["accuracy_result"],
            "schema_validation": schema,
            "telemetry": row["telemetry"],
        })
    return {"model": MODEL, "endpoint": ENDPOINT, "data_scope": "reviewed synthetic questions and static catalogue",
            "cases": cases}


def _preview(run):
    return {row["case_id"]: _build_request(CASE_QUESTIONS[row["case_id"]])
            for row in run if row["case_id"] != "G-01" and row["execution_state"] == "NOT_RUN"}


def _show(previews):
    print(f"Google Gemini · {MODEL} · maximum {len(previews)} live calls")
    print("Synthetic questions and static catalogue only. Free Tier without paid billing.")
    print("Review data terms at https://ai.google.dev/gemini-api/terms.")
    for case, request in previews.items():
        print(f"\n{case} · {request.method} {request.endpoint} · SHA-256 {request.digest}")
        print(json.dumps(dict(request.headers)))
        print(request.body.decode("ascii"))
        print("Expected selector:", json.dumps(expected_selector(case)))


def _dispatch(run, ledger, output, maximum):
    if maximum is None or not 1 <= maximum <= len(CASE_IDS) - 1:
        raise ValueError("Set --max-calls between 1 and 7")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise PermissionError("An interactive terminal is required")
    with GeminiPilotRunner(GeminiPlanner.for_https(), ledger) as runner:
        observed = runner.results()
        if observed[0] != run[0]:
            raise ValueError("Accepted G-01 changed")
        remaining = _preview(observed)
        if not remaining:
            return 0
        if len(remaining) > maximum:
            raise ValueError("Approved call budget does not cover the exact preview")
        previews = {case: runner.preview(case) for case in remaining}
        if any(previews[case].request != request for case, request in remaining.items()):
            raise ValueError("Runner preview does not match the reviewed catalogue")
        _show({case: preview.request for case, preview in previews.items()})
        digest = sha256("".join(preview.digest for preview in previews.values()).encode("ascii")).hexdigest()
        print(f"Batch SHA-256 · {digest}")
        confirmation = f"SEND {len(previews)} GEMINI EVALS {digest[:12]}"
        if (input(f"Type {_TERMS}: ") != _TERMS
                or input(f"Type {confirmation}: ") != confirmation):
            return 2
        api_key = environ.get("GEMINI_API_KEY")
        if not api_key:
            return 2
        for case, preview in previews.items():
            runner.arm_send_confirmation(case, preview, free_tier_confirmed=True)
            result = runner.run_case(case, approval_id=preview.authorization_id,
                                     approved_digest=preview.digest, api_key=api_key,
                                     authorize_live=True, free_tier_confirmed=True)
            _atomic_write(output, _results(runner.results()))
            print(f"{case} · {result.validation_result} · {result.error_category or 'validated'}")
            if result.error_category in _STOP:
                break
        return 0 if all(row["accuracy_result"] == "MATCH" for row in runner.results()) else 1


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", required=True, type=Path, help="Existing pilot ledger outside the checkout")
    parser.add_argument("--output", required=True, type=Path, help="External LIVE_GEMINI_EVAL_RESULTS.json path")
    parser.add_argument("--dispatch", action="store_true", help="Request interactive authorization to send")
    parser.add_argument("--max-calls", type=int)
    args = parser.parse_args(argv)
    ledger, output = args.ledger.resolve(), args.output.resolve()
    try:
        if (ledger.is_relative_to(_ROOT) or output.is_relative_to(_ROOT) or output == ledger
                or output.name != "LIVE_GEMINI_EVAL_RESULTS.json" or not output.parent.is_dir()):
            raise ValueError("Use the existing external ledger and a separate external results file")
        run = _accepted_run(ledger)
        if not args.dispatch:
            _show(_preview(run))
            _atomic_write(output, _results(run))
            return 0
        return _dispatch(run, ledger, output, args.max_calls)
    except (OSError, EOFError, ValueError, RuntimeError, GeminiPlannerError):
        print("Eval stopped. Check local paths, authorization, credential and durable case states.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
