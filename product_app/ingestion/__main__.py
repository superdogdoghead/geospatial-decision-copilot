"""Run the local CSV pilot and print its validation and calculation summary."""

import argparse
from dataclasses import asdict
import json

from . import run_csv_pilot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", help="Local directory with canonical CSV files and dataset_manifest.json.")
    parser.add_argument("--acknowledge-revision", help="Revision from the reviewed local validation report.")
    options = parser.parse_args()
    outcome = run_csv_pilot(options.directory, acknowledged_revision=options.acknowledge_revision)
    report = outcome.validation
    print("Local CSV ingestion pilot")
    if report.is_synthetic:
        print("SYNTHETIC CSV INGESTION TEST — NOT REAL BUILDING DATA.")
    payload = {
        "revision": report.revision,
        "accepted_buildings": report.accepted_buildings,
        "warnings": report.warnings,
        "blocking_errors": report.blocking_errors,
        "acknowledgement_required": outcome.acknowledgement_required,
        "issues": [asdict(issue) for issue in report.issues],
    }
    run = outcome.run
    if run is not None:
        payload.update({
            "dataset_kind": run.dataset.dataset_kind,
            "seed": run.dataset.seed,
            "draws": run.dataset.draws,
            "status_counts": {status: run.status_counts.get(status, 0)
                              for status in ("calculated", "unresolved", "missing_floor")},
            "eligible_buildings": run.eligible_buildings,
            "excluded_buildings": run.excluded_buildings,
            "buildings": run.buildings,
            "baseline_gwh_a": run.baseline,
            "b2_scope": run.b2_scope,
            "b2": run.b2,
            "provenance_available": bool(run.provenance),
            "limitations": run.limitations,
        })
    print(json.dumps(payload, indent=2, allow_nan=False))
    return 2 if report.blocking_errors else 3 if outcome.acknowledgement_required else 0


if __name__ == "__main__":
    raise SystemExit(main())
