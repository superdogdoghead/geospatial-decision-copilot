"""Local atomic pilot ledger. Only schema-validated execution records reach disk."""

from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from product_app.gemini_pilot_telemetry import CASE_IDS, PilotTelemetry

_CONTRACTS = Path(__file__).with_name("contracts")
_SCHEMA = json.loads((_CONTRACTS / "gemini_pilot_execution.schema.json").read_bytes())
_TELEMETRY_ID = "https://schemas.example.invalid/gemini_pilot_telemetry.schema.json"
_REQUEST_ID = "https://schemas.example.invalid/gemini_planner_request.schema.json"
_REQUEST_SCHEMA = json.loads((_CONTRACTS / "gemini_planner_request.schema.json").read_bytes())
_REGISTRY = Registry().with_resources((
    (_TELEMETRY_ID, Resource.from_contents(json.loads((_CONTRACTS / "gemini_pilot_telemetry.schema.json").read_bytes()))),
    (_REQUEST_ID, Resource.from_contents(_REQUEST_SCHEMA)),
))
_VALIDATOR = Draft202012Validator(_SCHEMA, registry=_REGISTRY, format_checker=FormatChecker())
_CASES_PATH = Path(__file__).with_name("evals") / "gemini_pilot_cases.json"
_ACCURACY_FIELDS = {"actual_selector", "expected_selector", "accuracy_result"}
G01 = "G-01"
_EXPECTED = {row["case"]: row["expected"] for row in json.loads(_CASES_PATH.read_bytes())["cases"]}
assert tuple(_EXPECTED) == CASE_IDS
_selector_validator = Draft202012Validator(_REQUEST_SCHEMA["$defs"]["selector_schema_literal"]["const"])
for _selector in _EXPECTED.values():
    _selector_validator.validate(_selector)


class LedgerLockedError(RuntimeError):
    """Exclusive ownership of the existing pilot ledger could not be acquired."""


class LedgerWriteError(OSError):
    """The ledger or its export could not be written."""


class PilotCaseUnavailable(ValueError):
    """A durable case record already prevents dispatch."""


def expected_g01_selector():
    return expected_selector(G01)


def expected_selector(case_id):
    return deepcopy(_EXPECTED[case_id])


def _accuracy_fields(case_id, actual=None):
    # Keep historical pending and failed rows readable in existing ledgers.
    expected = expected_selector(case_id) if case_id == G01 or actual is not None else None
    result = "NOT_ASSESSED"
    if actual is not None:
        result = "MATCH" if actual == expected else "MISMATCH"
    return {"actual_selector": actual, "expected_selector": expected, "accuracy_result": result}


def _timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _validate_run(run):
    _VALIDATOR.validate(run)
    run_id = run[0]["pilot_run_id"]
    for record in run:
        if record["pilot_run_id"] != run_id:
            raise ValueError("Mixed pilot run identities")
        telemetry = record["telemetry"]
        if telemetry is not None and telemetry["case_id"] != record["case_id"]:
            raise ValueError("Telemetry case does not match ledger")
        accuracy = _accuracy_fields(record["case_id"], record["actual_selector"])
        if any(record[key] != value for key, value in accuracy.items()):
            raise ValueError("Selector accuracy does not match the reviewed fixture")
    return run_id


def _atomic_write(path, value):
    temp_path = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent,
                                prefix=f".{path.name}.", suffix=".tmp", delete=False) as temp:
            temp_path = Path(temp.name)
            json.dump(value, temp, indent=2, allow_nan=False)
            temp.write("\n")
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp_path, path)
        if os.name != "nt":
            fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    except OSError:
        raise LedgerWriteError("ledger_write_failed") from None
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                raise LedgerWriteError("ledger_write_failed") from None


def _lock_file(handle):
    if os.name == "nt":
        from msvcrt import LK_NBLCK, locking
        handle.seek(0)
        locking(handle.fileno(), LK_NBLCK, 1)
    else:
        from fcntl import LOCK_EX, LOCK_NB, flock
        flock(handle, LOCK_EX | LOCK_NB)


class PilotLedger:
    """Hold an OS lock through a run so recovery cannot race a live process."""

    def __init__(self, path, *, new_run=False, human_reviewed=False, authorize_live=False):
        self._path = Path(path).resolve()
        self._lock_path = self._path.with_name(self._path.name + ".lock")
        try:
            self._lock = self._lock_path.open("a+b")
        except OSError:
            raise LedgerWriteError("ledger_write_failed") from None
        self._broken = False
        try:
            try:
                _lock_file(self._lock)
            except OSError:
                raise LedgerLockedError("Pilot ledger is locked or unavailable") from None
            self._runs = self._read()
            runs = deepcopy(self._runs)
            for run in runs:
                for record in run:
                    if record["execution_state"] == "DISPATCHING":
                        record.update(execution_state="UNKNOWN", timestamp=_timestamp())
            if runs != self._runs:
                self._persist(runs)
            if new_run is True and (human_reviewed is not True or authorize_live is not True):
                raise PermissionError("Manual review and new-run authorization required")
            if not self._runs or new_run is True:
                self._persist([*self._runs, self._new_run()])
        except BaseException:
            self.close()
            raise

    def _read(self):
        try:
            with self._path.open(encoding="utf-8") as stream:
                runs = json.load(stream)
        except FileNotFoundError:
            return []
        if type(runs) is not list or not runs:
            raise ValueError("Invalid pilot ledger")
        # Older ledgers contain none of these fields. Preserve their verdicts
        # without inventing selectors for historical results.
        for run in runs:
            if type(run) is list:
                for record in run:
                    if type(record) is dict and _ACCURACY_FIELDS.isdisjoint(record):
                        record.update(_accuracy_fields(record.get("case_id")))
        ids = [_validate_run(run) for run in runs]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate pilot run identity")
        return runs

    @staticmethod
    def _new_run():
        run_id = uuid4().hex
        now = _timestamp()
        return [{"pilot_run_id": run_id, "case_id": case, "request_digest": None,
                 "execution_state": "NOT_RUN", "timestamp": now, "telemetry": None,
                 **_accuracy_fields(case)} for case in CASE_IDS]

    def _ensure_usable(self):
        if self._lock.closed or self._broken:
            raise RuntimeError("Pilot ledger must be reopened")

    def _persist(self, runs):
        self._ensure_usable()
        for run in runs:
            _validate_run(run)
        try:
            _atomic_write(self._path, runs)
        except BaseException:
            self._broken = True
            raise
        self._runs = runs

    def close(self):
        self._lock.close()

    def results(self):
        self._ensure_usable()
        return deepcopy(self._runs[-1])

    def state(self, case_id):
        self._ensure_usable()
        return self._runs[-1][CASE_IDS.index(case_id)]["execution_state"]

    def require_pending(self, case_id):
        if self.state(case_id) != "NOT_RUN":
            raise PilotCaseUnavailable("Pilot case already attempted")
        if any(record["execution_state"] == "DISPATCHING" for record in self._runs[-1]):
            raise RuntimeError("Interrupted dispatch requires reopening the pilot ledger")

    def begin(self, case_id, digest):
        self.require_pending(case_id)
        self._transition(case_id, execution_state="DISPATCHING", request_digest=digest)

    def finish(self, case_id, telemetry: PilotTelemetry, *, actual_selector=None):
        if self.state(case_id) != "DISPATCHING":
            raise ValueError("Pilot case is not dispatching")
        if telemetry.validation_result not in ("PASS", "FAIL"):
            raise ValueError("Pilot case requires a terminal validation result")
        if telemetry.validation_result == "PASS" and actual_selector is None:
            raise ValueError("Successful dispatch requires validated selectors")
        self._transition(case_id, execution_state=telemetry.validation_result, telemetry=telemetry.to_dict(),
                         **_accuracy_fields(case_id, actual_selector))

    def _transition(self, case_id, **updates):
        runs = deepcopy(self._runs)
        runs[-1][CASE_IDS.index(case_id)].update(timestamp=_timestamp(), **updates)
        self._persist(runs)

    def export(self, path):
        destination = Path(path).resolve()
        if destination in (self._path, self._lock_path):
            raise ValueError("Export path must be separate from the pilot ledger")
        run = self.results()
        _validate_run(run)
        _atomic_write(destination, run)
