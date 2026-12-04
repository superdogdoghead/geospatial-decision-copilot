"""Read the canonical CSV roles from a single byte snapshot."""

import csv
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import StringIO
import re
from math import isfinite

from .models import Source
from .research import SCENARIOS

SYNTHETIC_NOTICE = "SYNTHETIC CSV INGESTION TEST — NOT REAL BUILDING DATA OR EMPIRICAL HEAT-DEMAND INTENSITIES."
ROLES = (
    "buildings", "building_attributes", "evidence_points", "reference_intensities", "grid_counts", "year_weights",
)
REQUIRED_ROLES = {"manifest", "buildings", "reference_intensities"}
BUILDING_KEYS = ("building_id", "xmin_m", "ymin_m", "xmax_m", "ymax_m", "storeys", "fallback_size", "accepted_size")
INTENSITY_KEYS = tuple(f"{scenario}_kwh_m2a" for scenario in SCENARIOS)
HEADERS = {
    "buildings": (BUILDING_KEYS, BUILDING_KEYS[:5]),
    "building_attributes": (("building_id", "storeys", "fallback_size", "accepted_size"),),
    "evidence_points": (("point_id", "x_m", "y_m", "period", "size"),),
    "reference_intensities": (("period", "size", *INTENSITY_KEYS),),
    "grid_counts": (("cell_i", "cell_j", "period", "count"),),
    "year_weights": (("building_id", "period", "probability"),),
}
INTEGER = re.compile(r"[+-]?[0-9]+")
REAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def read_sources(directory):
    sources, read_failures = {}, []
    for role in ("manifest", *ROLES):
        name = "dataset_manifest.json" if role == "manifest" else f"{role}.csv"
        try:
            data = (directory / name).read_bytes()
        except FileNotFoundError:
            if role in REQUIRED_ROLES:
                read_failures.append((role, "Required file is missing."))
        except OSError:
            read_failures.append((role, "The canonical file could not be read."))
        else:
            sources[role] = Source(role, data, sha256(data).hexdigest())
    return sources, read_failures, source_revision({role: source.sha256 for role, source in sources.items()})


def source_revision(hashes):
    """Fingerprint exact role bytes, including the manifest, without embedding its own hash."""
    lines = (f"{role}:{hashes[role]}" for role in ("manifest", *ROLES) if role in hashes)
    return sha256("\n".join(lines).encode()).hexdigest()


def parse_table(source, report, *, is_synthetic):
    role = source.role
    try:
        text = source.data.decode("utf-8-sig")
    except UnicodeDecodeError:
        report.add("CSV_ENCODING_INVALID", role, "file", "CSV bytes are not valid UTF-8.", "Export UTF-8 CSV.")
        return [], []
    stream = StringIO(text, newline="")
    labelled = stream.readline().rstrip("\r\n") == f"# {SYNTHETIC_NOTICE}"
    if not labelled:
        stream.seek(0)
    if is_synthetic is not None and labelled != is_synthetic:
        report.add("SOURCE_METADATA_INVALID", role, "file", "CSV label and manifest dataset kind disagree.",
                   "Use the required notice only on synthetic test CSVs.", row=1)
    reader = csv.reader(stream, delimiter=",", strict=True)
    offset = int(labelled)
    rows = []
    start = offset + 1
    head = []
    try:
        head = next(reader, [])
        if len(set(head)) != len(head):
            report.add("CSV_HEADER_DUPLICATE", role, "header", "Column names must be unique.",
                       "Remove duplicate column names.", row=1 + offset)
            return head, []
        if tuple(head) not in HEADERS[role]:
            report.add("CSV_HEADER_INVALID", role, "header", "CSV does not have the canonical header.",
                       "Use the documented canonical column names and order.", row=1 + offset)
            return head, []
        while True:
            start = offset + reader.line_num + 1
            values = next(reader, None)
            if values is None:
                break
            if len(values) != len(head) or any("\x00" in value for value in values):
                report.add("CSV_RECORD_MALFORMED", role, "record", "Record width or content is invalid.",
                           "Supply one value per canonical column and remove NUL characters.", row=start)
                continue
            rows.append((start, dict(zip(head, values))))
    except csv.Error:
        report.add("CSV_RECORD_MALFORMED", role, "record", "CSV quoting or field structure is malformed.",
                   "Re-export a comma-delimited CSV with standard quoting.", row=start)
    return head, rows


def rows_for(source, report, *, is_synthetic):
    return parse_table(source, report, is_synthetic=is_synthetic)[1]


def numeric(raw, report, source, row, record_id, field, code, *, integer=False, nullable=False):
    if raw == "" and nullable:
        return None
    grammar = INTEGER if integer else REAL
    if not grammar.fullmatch(raw):
        token = raw.lstrip()
        formula = (token.startswith(("=", "+", "-", "@")) and not REAL.fullmatch(token)
                   and token.casefold() not in {"+inf", "-inf", "+infinity", "-infinity", "+nan", "-nan"})
        report.add("CSV_FORMULA_NUMERIC_INVALID" if formula else code, source.role, field,
                   "Expected a finite literal integer." if integer else "Expected a finite literal number.",
                   "Supply a literal number, using a blank only for an allowed null.", row=row, record_id=record_id)
        return None
    try:
        value = int(raw) if integer else float(raw)
        if not integer and value == 0.0 and not Decimal(raw).is_zero():
            value = None
    except (ValueError, InvalidOperation):
        value = None
    if value is None or (not integer and not isfinite(value)):
        report.add(code, source.role, field, "Numeric value is outside the supported finite range.",
                   "Supply a finite value within the supported range.", row=row, record_id=record_id)
        return None
    return value
