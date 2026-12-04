"""Parse CSV literals into model inputs and independent source lineage."""

from .csv_reader import BUILDING_KEYS, INTENSITY_KEYS, ROLES, numeric, rows_for
from .manifest import check_extent, read_manifest
from .models import Building, Evidence, GridCount, Intensity, NormalizedInputs, YearWeight


class _Row:
    def __init__(self, source, line, values, report):
        self.source = source
        self.line = line
        self.values = values
        self.report = report
        self.id = values.get("building_id", values.get("point_id"))

    def issue(self, code, field, message, correction, *, severity="error"):
        self.report.add(code, self.source.role, field, message, correction,
                        row=self.line, record_id=self.id, severity=severity)

    def number(self, name, code, **options):
        return numeric(self.values[name], self.report, self.source, self.line, self.id, name, code, **options)

    def field(self, name, normalized=None, unit=None):
        return self.source.field(self.line, name, normalized, unit)

    def identifier(self, name, code):
        value = self.values[name]
        if not value.strip():
            self.issue(code, name, "A nonempty source identifier is required.", "Supply a unique string ID.")
        elif value.lstrip().startswith(("=", "@", "+", "-")):
            self.issue("CSV_FORMULA_TEXT_LITERAL", name, "This identifier is retained as inert text.",
                       "Use a trusted literal identifier.", severity="info")
        return value

    def category(self, name, valid, code, *, nullable=False):
        value = self.values[name]
        if value == "" and nullable:
            return None
        if value not in valid:
            self.issue(code, name, "Category is missing or not declared in the taxonomy.",
                       "Map the source to an authorized category without inventing evidence.")
        return value


def _unique(row, value, seen, code, field):
    if value in seen:
        row.issue(code, field, "This record key is duplicated.", "Resolve the duplicate in the source files.")
        return False
    seen.add(value)
    return True


def _parse_buildings(rows, attribute_rows, metadata, report):
    attrs = {}
    seen_attrs = set()
    for row in attribute_rows:
        identifier = row.identifier("building_id", "BUILDING_ID_MISSING")
        if _unique(row, identifier, seen_attrs, "BUILDING_ID_DUPLICATE", "building_id"):
            attrs[identifier] = row
    seen = set()
    buildings = []
    geometry_fields = BUILDING_KEYS[1:5]
    for row in rows:
        identifier = row.identifier("building_id", "BUILDING_ID_MISSING")
        if not _unique(row, identifier, seen, "BUILDING_ID_DUPLICATE", "building_id"):
            continue
        attributes = attrs.pop(identifier, None)
        bounds = tuple(row.number(key, "FOOTPRINT_INVALID_GEOMETRY") for key in geometry_fields)
        lineage = {"building_id": row.field("building_id", "id")}
        lineage.update({key: row.field(key, f"bounds[{index}]", "m") for index, key in enumerate(geometry_fields)})
        chosen = {}
        for field in BUILDING_KEYS[5:]:
            inline = row.values.get(field, "")
            separate = attributes.values[field] if attributes else ""
            if inline and separate and inline != separate:
                row.issue("BUILDING_ATTRIBUTE_CONFLICT", field, "Inline and joined attribute values disagree.",
                          "Use a single trusted value for the field.")
            chosen[field] = attributes if separate or (field not in row.values and attributes) else row
            if field in chosen[field].values:
                lineage[field] = chosen[field].field(field, unit="storeys" if field == "storeys" else None)
        sources = chosen["storeys"], chosen["fallback_size"], chosen["accepted_size"]
        storeys = sources[0].number("storeys", "STOREYS_INVALID", integer=True, nullable=True) if "storeys" in lineage else None
        if storeys is not None and storeys < 1:
            sources[0].issue("STOREYS_INVALID", "storeys", "Storeys must be positive.", "Supply a positive integer or a blank.")
        if storeys is None and sources[0].values.get("storeys", "") == "":
            sources[0].issue("STOREYS_MISSING", "storeys", "No storeys are available; heat and area remain null.",
                             "Supply a trusted storey count or acknowledge this exclusion.", severity="warning")
            if "storeys" not in lineage:
                lineage["storeys"] = row.source.field(row.line, "(absent column)", "storeys", "storeys", "missing input")
        sizes = [
            source.category(field, metadata.sizes, "SIZE_CLASS_INVALID", nullable=True) if field in lineage else None
            for source, field in zip(sources[1:], BUILDING_KEYS[6:])
        ]
        if None in bounds:
            continue
        if bounds[0] >= bounds[2] or bounds[1] >= bounds[3]:
            row.issue("FOOTPRINT_INVALID_GEOMETRY", "bounds", "Rectangle must have a positive width and height.",
                      "Correct the metre bounds at the source.")
            continue
        buildings.append(Building(identifier, bounds, storeys, *sizes, lineage))
    for row in attrs.values():
        row.issue("BUILDING_ATTRIBUTE_ORPHAN", "building_id", "Attribute row has no building.",
                  "Correct the join using a declared building ID.")
    if not rows:
        report.add("BUILDINGS_EMPTY", "buildings", "building_id", "No building records are available.",
                   "Supply at least one valid rectangle.")
    return tuple(buildings)


def _parse_evidence(rows, metadata):
    seen = set()
    evidence = []
    for row in rows:
        identifier = row.identifier("point_id", "POINT_ID_MISSING")
        if not _unique(row, identifier, seen, "POINT_ID_DUPLICATE", "point_id"):
            continue
        xy = tuple(row.number(key, "POINT_COORDINATE_INVALID") for key in ("x_m", "y_m"))
        period = row.category("period", metadata.periods, "PERIOD_CLASS_INVALID")
        size = row.category("size", metadata.sizes, "SIZE_CLASS_INVALID")
        if None not in xy:
            evidence.append(Evidence(identifier, xy, (period, size), (
                row.field("point_id", "id"), row.field("x_m", "xy[0]", "m"), row.field("y_m", "xy[1]", "m"),
                row.field("period", "archetype[0]"), row.field("size", "archetype[1]"),
            )))
    return tuple(evidence)


def _parse_grid(rows, metadata):
    seen = set()
    grid = []
    for row in rows:
        cell = tuple(row.number(key, "GRID_KEY_INVALID", integer=True) for key in ("cell_i", "cell_j"))
        period = row.category("period", metadata.periods, "PERIOD_CLASS_INVALID")
        count = row.number("count", "GRID_COUNT_INVALID", integer=True)
        if count is not None and count < 0:
            row.issue("GRID_COUNT_INVALID", "count", "Counts must be nonnegative.", "Use the documented nonnegative count.")
        if None not in cell and count is not None and _unique(row, (*cell, period), seen, "GRID_KEY_DUPLICATE", "cell_i/cell_j/period"):
            grid.append(GridCount(cell, period, count, (row.field("cell_i", "cell[0]"), row.field("cell_j", "cell[1]"),
                                                       row.field("period"), row.field("count", "period_counts", "count"))))
    return tuple(grid)


def _parse_intensities(rows, metadata):
    seen = set()
    intensities = []
    for row in rows:
        pair = (row.category("period", metadata.periods, "PERIOD_CLASS_INVALID"),
                row.category("size", metadata.sizes, "SIZE_CLASS_INVALID"))
        values = tuple(row.number(field, "REFERENCE_INTENSITY_INVALID") for field in INTENSITY_KEYS)
        for field, value in zip(INTENSITY_KEYS, values):
            if value is not None and value < 0:
                row.issue("REFERENCE_INTENSITY_INVALID", field, "Reference intensity must be nonnegative.",
                          "Supply an authorized, nonnegative intensity.")
        if None not in values and _unique(row, pair, seen, "REFERENCE_PAIR_DUPLICATE", "period/size"):
            fields = (row.field("period"), row.field("size")) + tuple(
                row.field(key, key.removesuffix("_kwh_m2a"), "kWh/(m²·a)") for key in INTENSITY_KEYS
            )
            intensities.append(Intensity(pair, values, fields))
    return tuple(intensities)


def _parse_weights(rows, metadata, building_ids):
    seen = set()
    weights = []
    for row in rows:
        identifier = row.identifier("building_id", "BUILDING_ID_MISSING")
        period = row.category("period", metadata.periods, "PERIOD_CLASS_INVALID")
        probability = row.number("probability", "B2_YEAR_WEIGHTS_INVALID")
        if identifier not in building_ids:
            row.issue("B2_WEIGHT_BUILDING_UNKNOWN", "building_id", "Weight refers to an unknown building.",
                      "Join using an existing building ID.")
        if probability is not None and _unique(row, (identifier, period), seen, "B2_YEAR_WEIGHTS_INVALID", "building_id/period"):
            weights.append(YearWeight(identifier, period, probability, (
                row.field("building_id"), row.field("period"), row.field("probability", "year_weights", "fraction"),
            )))
    return tuple(weights)


def normalize(sources, report):
    metadata, crs = read_manifest(sources["manifest"], sources, report)
    if metadata is None:
        return None
    rows = {
        role: [_Row(sources[role], line, values, report)
               for line, values in rows_for(sources[role], report, is_synthetic=metadata.is_synthetic)]
        if role in sources else []
        for role in ROLES
    }
    buildings = _parse_buildings(rows["buildings"], rows["building_attributes"], metadata, report)
    evidence = _parse_evidence(rows["evidence_points"], metadata)
    grid = _parse_grid(rows["grid_counts"], metadata)
    intensities = _parse_intensities(rows["reference_intensities"], metadata)
    weights = _parse_weights(rows["year_weights"], metadata, {building.id for building in buildings})
    check_extent(crs, buildings, evidence, report)
    if report.blocking_errors:
        return None
    report.accepted_buildings = len(buildings)
    return NormalizedInputs(metadata, sources["manifest"], buildings, evidence, grid, intensities, weights)
