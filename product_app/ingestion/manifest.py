"""Verify declared input context before accepting coordinates."""

import json
from math import isfinite
from pyproj import CRS, Proj, network
from pyproj.exceptions import ProjError

from .csv_reader import SCENARIOS, SYNTHETIC_NOTICE
from .models import DatasetMetadata

SPATIAL_ROLES = ("buildings", "evidence_points", "grid_counts")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _mapping_with_text(value, keys):
    return isinstance(value, dict) and all(_text(value.get(key)) for key in keys)


def _unique_json_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def _read_crs(value, report, role, field):
    try:
        if not _text(value):
            raise ValueError("Missing CRS")
        crs = CRS.from_user_input(value)
    except (ValueError, ProjError):
        report.add("CRS_MISSING_OR_INVALID", role, field, "A recognized, declared CRS is required.",
                   "Give a recognized projected CRS identifier.")
        return None
    if crs.is_geographic:
        report.add("CRS_GEOGRAPHIC", role, field, "Angular coordinates are outside the pilot.",
                   "Prepare the coordinates in the confirmed projected metre CRS.")
    elif not crs.is_projected:
        report.add("CRS_MISSING_OR_INVALID", role, field, "A projected horizontal CRS is required.",
                   "Use a suitable projected CRS.")
    elif len(crs.axis_info) != 2 or any(axis.unit_conversion_factor != 1.0 or
                                        axis.unit_name.casefold() not in ("metre", "meter")
                                        for axis in crs.axis_info):
        report.add("CRS_LINEAR_UNIT_NOT_METRE", role, field, "Both horizontal axes must use metres.",
                   "Prepare the coordinates in the confirmed projected metre CRS.")
    else:
        return crs
    return None


def read_manifest(source, sources, report):
    try:
        value = json.loads(source.data.decode("utf-8-sig"), object_pairs_hook=_unique_json_fields)
        if not isinstance(value, dict):
            raise ValueError("Expected object")
    except (UnicodeDecodeError, ValueError, RecursionError):
        report.add("SOURCE_METADATA_INVALID", "manifest", "manifest", "Manifest must be a UTF-8 JSON object with unique keys.",
                   "Supply the documented dataset manifest.")
        return None, None

    def missing(role, field, message):
        report.add("SOURCE_METADATA_INVALID", role, field, message, "Supply the documented, trusted source metadata.")

    kind = value.get("dataset_kind")
    synthetic = value.get("is_synthetic")
    if (kind, synthetic) not in (("synthetic_test_only", True), ("user_owned", False)) or type(synthetic) is not bool:
        missing("manifest", "dataset_kind", "Dataset kind and synthetic flag must agree.")
    if type(synthetic) is bool:
        report.is_synthetic = synthetic
    if synthetic is True and value.get("notice") != SYNTHETIC_NOTICE:
        missing("manifest", "notice", "The synthetic test notice is required.")
    if not _text(value.get("dataset_id")):
        missing("manifest", "dataset_id", "A nonempty dataset ID is required.")
    if network.is_network_enabled():
        report.add("CRS_NETWORK_ENABLED", "manifest", "analysis_crs", "PROJ network access is enabled.",
                   "Disable PROJ network access before running this local pilot.")
    target = _read_crs(value.get("analysis_crs"), report, "manifest", "analysis_crs")
    if value.get("crs_suitability_confirmed") is not True:
        missing("manifest", "crs_suitability_confirmed", "Confirm the CRS is suitable for the study extent.")

    geometry = value.get("geometry_attestation")
    expected = ("generated_test_rectangles",) if synthetic is True else ("source_declared", "independently_verified")
    if (not _mapping_with_text(geometry, ("method", "source_reference"))
            or geometry["method"] not in expected or geometry.get("support") != "axis_aligned_rectangles"
            or geometry.get("uses_polygon_envelopes") is not False):
        report.add("FOOTPRINT_RECTANGLE_UNVERIFIED", "manifest", "geometry_attestation",
                   "Trusted rectangular support is required and envelope approximation is excluded.",
                   "Provide a verifiable attestation for actual axis-aligned rectangular support.")

    metadata = value.get("sources")
    if not isinstance(metadata, dict):
        missing("manifest", "sources", "Each input file needs source metadata.")
        metadata = {}
    for role in sources:
        if role == "manifest":
            continue
        entry = metadata.get(role)
        if not _mapping_with_text(entry, ("source", "version", "permission")):
            missing(role, "source_metadata", "Source, version and permission must be documented.")
        if role in SPATIAL_ROLES:
            declared = entry.get("crs") if isinstance(entry, dict) else None
            crs = _read_crs(declared, report, role, "crs")
            if target is not None and crs is not None and not target.equals(crs):
                report.add("CRS_MISMATCH", role, "crs", "Spatial inputs must use the confirmed analysis CRS.",
                           "Supply coordinates or grid counts already in the analysis CRS.")

    ref = value.get("reference_intensity")
    if (not _mapping_with_text(ref, ("source", "version", "permission", "area_denominator", "area_basis_evidence"))
            or ref.get("unit") != "kWh/(m²·a)" or ref.get("energy_basis") != "useful_residential_space_heating"):
        missing("reference_intensities", "reference_intensity", "Document useful space heating, units and a compatible area denominator.")
    elif _mapping_with_text(metadata.get("reference_intensities"), ("source", "version", "permission")):
        if any(ref[key] != metadata["reference_intensities"][key] for key in ("source", "version", "permission")):
            missing("reference_intensities", "reference_intensity", "Reference table and manifest source metadata disagree.")

    definitions = value.get("scenario_definitions")
    if not _mapping_with_text(definitions, SCENARIOS):
        missing("manifest", "scenario_definitions", "All three scenario definitions are required.")
    taxonomy = value.get("taxonomy")
    for field in ("periods", "sizes"):
        keys = taxonomy.get(field) if isinstance(taxonomy, dict) else None
        if not isinstance(keys, list) or not keys or not all(_text(key) for key in keys) or len(set(keys)) != len(keys):
            missing("manifest", f"taxonomy.{field}", "Supply distinct, nonempty category labels.")

    grid = value.get("grid_support")
    if "grid_counts" in sources or grid is not None:
        if (not isinstance(grid, dict) or type(grid.get("cell_width_m")) is not int
                or grid["cell_width_m"] != 1000 or grid.get("origin_m") != [0, 0]
                or any(type(axis) is not int for axis in grid["origin_m"])
                or grid.get("index_convention") != "floor_half_open"
                or grid.get("orientation") != "axis_aligned"):
            report.add("GRID_ALIGNMENT_UNSUPPORTED", "grid_counts", "grid_support",
                       "The engine requires the 1 km half-open axis-aligned grid at (0,0).",
                       "Provide counts on the exact native grid or omit this optional file.")
    seed, draws = value.get("seed"), value.get("draws")
    if type(seed) is not int or type(draws) is not int or draws < 2:
        missing("manifest", "seed/draws", "Specify an integer seed and an integer draw count of at least two.")
    if target is not None and target.area_of_use is None:
        report.add("CRS_MISSING_OR_INVALID", "manifest", "analysis_crs", "The pilot needs a CRS with a documented area of use.",
                   "Choose a recognized projected metre CRS with documented coverage.")
    if report.blocking_errors:
        return None, None
    return DatasetMetadata(
        value["dataset_id"], kind, synthetic, target.to_string(), seed, draws,
        tuple(taxonomy["periods"]), tuple(taxonomy["sizes"]), metadata, ref, geometry, definitions, grid,
    ), target


def check_extent(crs, buildings, evidence, report):
    """Use inverse projection to check extent. Model coordinates stay untouched."""
    area = crs.area_of_use
    try:
        projection = Proj(crs)
    except (ValueError, ProjError):
        report.add("CRS_MISSING_OR_INVALID", "manifest", "analysis_crs", "Cannot validate the CRS area of use locally.",
                   "Supply a supported projected metre CRS.")
        return
    for record in (*buildings, *evidence):
        if hasattr(record, "bounds"):
            xs, ys, xe, ye = record.bounds
            coords = ((xs, ys), (xs, ye), (xe, ys), (xe, ye))
            anchor = record.fields["xmin_m"]
        else:
            coords = (record.xy,)
            anchor = record.fields[1]
        try:
            for x, y in coords:
                lon, lat = projection(x, y, inverse=True, errcheck=True)
                lon_inside = area.west <= lon <= area.east if area.west <= area.east else lon >= area.west or lon <= area.east
                if not all(map(isfinite, (lon, lat))) or not lon_inside or not area.south <= lat <= area.north:
                    raise ValueError("Outside declared area")
        except (ValueError, ProjError, OverflowError):
            report.add("CRS_COORDINATE_OUTSIDE_AREA", anchor.role, "geometry",
                       "Coordinate falls outside the declared CRS area of use.",
                       "Verify the supplied coordinates and declared CRS.", row=anchor.row, record_id=record.id)
