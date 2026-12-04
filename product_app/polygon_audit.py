"""Versioned local Polygon spatial audit for a bundled synthetic catalogue."""

from argparse import ArgumentParser
from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations
import json
from math import floor, isfinite, ulp

from src.matching import EvidencePoint, assign_building, cell_index, point_owners

INPUT_VERSION = "polygon-spatial-input/1.0.0"
AUDIT_VERSION = "polygon-spatial-audit/1.0.0"
GEOMETRY_METHOD = "polygon-audit-geos/v1"
MATCHING_POLICY = "polygon-spatial-parity/v1"
REVIEW_POLICY = "polygon-evidence-review/v1"
GRID_POLICY = "polygon-centroid-grid/v1"
CRS_ID = "EPSG:25832"
ORIGIN = (527000, 6072000)
FIXTURES = ("concave", "cross_owner", "grid_edge", "tie")


def _rectangle(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]


def _projected(pairs):
    # Fixed construction of synthetic metre coordinates, with no transformation
    # or adjustment of external data.
    return [[ORIGIN[0] + x, ORIGIN[1] + y] for x, y in pairs]


def _fixture(name):
    def target(identifier, ring):
        return {"id": identifier, "geometry_type": "Polygon", "ring": _projected(ring),
                "reference": "synthetic_footprint"}

    def evidence(identifier, x, y):
        return {"id": identifier, "xy": _projected([(x, y)])[0],
                "observation_meaning": "controlled_fixture_point"}

    if name == "concave":
        targets = [target("L", [(0,0),(10,0),(10,2),(2,2),(2,10),(0,10),(0,0)])]
        points = [evidence("P", 8, 8)]
    elif name == "cross_owner":
        targets = [target("A", _rectangle(0,0,2,1)), target("B", _rectangle(4,0,6,1))]
        points = [evidence("P", 1, .5)]
    elif name == "grid_edge":
        targets = [target("A", _rectangle(499,0,501,2))]
        points = []
    elif name == "tie":
        targets = [target("A", _rectangle(0,0,2,1))]
        points = [evidence("P", -1, .5), evidence("Q", 3, .5)]
    else:
        raise ValueError("Select a bundled synthetic fixture")
    return {"schema_version": INPUT_VERSION, "dataset_kind": "synthetic", "fixture": name,
            "crs": CRS_ID, "coordinate_unit": "m", "axis_order": ["E", "N"],
            "source": {"provider": "project controlled fixture catalogue",
                       "revision": "1", "role": "synthetic fixture", "permission": "local fixture validation"},
            "owner_context": "complete_by_fixture_construction", "accuracy": "exact_fixture_design",
            "targets": targets, "points": points}


def _encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def _digest(value):
    return sha256(_encoded(value)).hexdigest()


def _backend():
    import shapely
    from pyproj import CRS, network
    if network.is_network_enabled():
        raise ValueError("Disable PROJ networking before running the local audit")
    crs = CRS.from_epsg(25832)
    axes = [(axis.direction, axis.unit_name, axis.unit_conversion_factor) for axis in crs.axis_info]
    if not crs.is_projected or axes != [("east", "metre", 1.0), ("north", "metre", 1.0)]:
        raise ValueError("Expected a local EPSG:25832 CRS definition in metres")
    return {"shapely": shapely.__version__, "geos": shapely.geos_version_string}


def _xy(pair):
    return (isinstance(pair, list) and len(pair) == 2
            and all(type(x) in (int, float) and isfinite(x) for x in pair))


@dataclass(frozen=True)
class _Building:
    building_id: str
    geometry: object

    def contains(self, xy):
        from shapely.geometry import Point
        return self.geometry.contains(Point(xy))

    def distance(self, xy):
        from shapely.geometry import Point
        return self.geometry.distance(Point(xy))


def _validate_geometry(record):
    from shapely import get_precision
    from shapely.geometry import Polygon

    ring = record["ring"]
    if (record["geometry_type"] != "Polygon" or record["reference"] != "synthetic_footprint"
            or len(ring) < 4 or not all(map(_xy, ring)) or ring[0] != ring[-1]):
        raise ValueError("Expected one original, closed, hole-free synthetic Polygon")
    if len({tuple(xy) for xy in ring[:-1]}) != len(ring) - 1:
        raise ValueError("Ring repeats a non-closure vertex")
    polygon = Polygon(ring)
    if polygon.is_empty or not polygon.is_valid or not isfinite(polygon.area) or polygon.area <= 0:
        raise ValueError("Invalid or zero-area Polygon")
    if get_precision(polygon) != 0 or polygon.minimum_clearance <= max(ulp(v) for xy in ring for v in xy):
        raise ValueError("Unsupported Polygon precision")
    return _Building(record["id"], polygon)


def _grid(building, width):
    xy = tuple(building.geometry.centroid.coords[0])
    xmin, ymin, xmax, ymax = building.geometry.bounds
    crosses = any((floor(lo / width) + 1) * width < hi
                  for lo, hi in ((xmin, xmax), (ymin, ymax)))
    return {"cell": list(cell_index(xy, width)), "crosses_grid_line": crosses}


def _boundary_ids(buildings, xy):
    from shapely.geometry import Point
    point = Point(xy)
    return [b.building_id for b in buildings if b.geometry.boundary.covers(point)]


def _matching(target, points, owners, boundaries):
    assignment = assign_building(target, points, owners)
    retained = [p.point_id for p in assignment.points]
    candidates = []
    for p in points:
        point_id = p.point_id
        owned, touching = owners[point_id], boundaries[point_id]
        relation = ("INTERIOR" if target.building_id in owned else
                    "BOUNDARY" if target.building_id in touching else "EXTERIOR")
        distance = target.distance(p.xy)
        candidates.append({"point_id": point_id, "distance_m": distance,
                           "interior_owners": list(owned), "boundary_contacts": touching,
                           "target_relation": relation, "retained_by_raw_route": point_id in retained,
                           "eligible_for_nearest": 0 < distance <= 20 and len(owned) <= 1})
    reasons = []
    if assignment.owner_conflict:
        reasons.append("OWNER_CONFLICT")
    if any(boundaries[key] for key in retained):
        reasons.append("RETAINED_POINT_BOUNDARY_CONTACT")
    if assignment.reason == "equal_nearest_distance":
        reasons.append("EQUAL_NEAREST_DISTANCE")
    if assignment.route == "unmatched" and not retained:
        if any(p["target_relation"] == "BOUNDARY" for p in candidates):
            reasons.append("MATERIAL_BOUNDARY_CONTACT")
        if any(len(p["interior_owners"]) > 1 and p["distance_m"] <= 20 for p in candidates):
            reasons.append("MULTIPLE_INTERIOR_OWNERS")
    decision = ("REVIEW_REQUIRED" if reasons else
                "UNMATCHED" if assignment.route == "unmatched" else "BASELINE")
    return {"raw_route": assignment.route, "raw_reason": assignment.reason,
            "retained_point_ids": retained, "owner_conflict": assignment.owner_conflict,
            "candidates": candidates, "decision": decision, "review_reasons": reasons,
            "fallback_status": "DISABLED_BY_SCOPE"}


def _observations(source, buildings):
    points = [EvidencePoint(row["id"], tuple(row["xy"]), ("synthetic", "synthetic"))
              for row in source["points"]]
    owners = point_owners(buildings, points)
    boundaries = {p.point_id: _boundary_ids(buildings, p.xy) for p in points}
    return points, owners, boundaries


def _rows(source, buildings, points, owners, boundaries):
    rows = []
    for index, (original, building) in enumerate(zip(source["targets"], buildings)):
        geom = building.geometry
        centroid = tuple(geom.centroid.coords[0])
        relation = ("INTERIOR" if geom.contains(geom.centroid) else
                    "BOUNDARY" if geom.boundary.covers(geom.centroid) else "EXTERIOR")
        rows.append({"source_feature_id": building.building_id,
                     "source_feature_ref": f"/input/targets/{index}",
                     "geometry_fingerprint": _digest([GEOMETRY_METHOD, "Polygon", CRS_ID, original["ring"]]),
                     "geometry_type": "Polygon", "geometry_validity": "VALID",
                     "actual_footprint_area_m2": geom.area,
                     "diagnostic_bbox_xy_m": list(geom.bounds),
                     "diagnostic_envelope_area_m2": geom.envelope.area,
                     "math_area_centroid_xy_m": list(centroid),
                     "centroid_relation": relation,
                     "thermal_area_m2": None,
                     "thermal_area_reason": "OUTSIDE_SPATIAL_AUDIT_SCOPE",
                     "matching": _matching(building, points, owners, boundaries),
                     "grid": {"500": _grid(building, 500), "1000": _grid(building, 1000)},
                     "lineage": {
                         "area_and_centroid": {"input": f"/input/targets/{index}/ring", "method": GEOMETRY_METHOD},
                         "matching": {"inputs": ["/input/targets", "/input/points"], "method": MATCHING_POLICY},
                         "cells": {"anchor": f"/buildings/{index}/math_area_centroid_xy_m", "method": GRID_POLICY},
                     }})
    return rows


def _report(source, rows, audit_version, backend, policies):
    input_revision = _digest(source)
    run_id = _digest({"input_revision": input_revision, "policies": policies, "backend": backend,
                      "audit_schema": audit_version})
    return {"schema_version": audit_version, "input_revision": input_revision, "run_id": run_id,
            "policies": policies, "backend": backend, "input": source,
            "grid": {"origin_xy": [0, 0], "index_convention": "FLOOR_HALF_OPEN"},
            "authorized_scope": "BUNDLED_SYNTHETIC_SPATIAL_AUDIT", "buildings": rows}


def _policies():
    return {"geometry": GEOMETRY_METHOD, "matching": MATCHING_POLICY,
            "review": REVIEW_POLICY, "grid": GRID_POLICY}


def _controlled_fixture(name):
    from product_app.polygon_validation import INPUT_VERSION as version
    from product_app.polygon_validation import controlled_artifact

    original = _fixture(name)
    source = {key: original[key] for key in ("dataset_kind", "fixture", "crs", "coordinate_unit",
                                             "axis_order", "targets", "points")}
    source["schema_version"] = version
    artifact = controlled_artifact(source)
    source["source"] = {
        "dataset_name": "Polygon Spatial Audit controlled fixture catalogue",
        "publisher": "Project fixture catalogue",
        "official_source_reference": f"product_app.polygon_audit:_fixture/{name}",
        "revision": original["source"]["revision"], "retrieval_date": None,
        "licence": "PROJECT_CONTROLLED_SYNTHETIC_LOCAL_VALIDATION",
        "attribution": "Project controlled synthetic Polygon Spatial Audit fixtures",
        "artifact_encoding": "CONTROLLED_CANONICAL_JSON_V1",
        "original_source_file_sha256": sha256(artifact).hexdigest(),
        "source_crs": original["crs"], "axis_order": original["axis_order"],
        "coordinate_unit": original["coordinate_unit"], "declared_coordinate_precision": None,
    }
    coordinates = [xy for row in source["targets"] for xy in row["ring"]]
    coordinates.extend(row["xy"] for row in source["points"])
    east, north = zip(*coordinates)
    source["spatial_coverage"] = {
        "status": "COMPLETE_VERIFIED",
        "extent_xy_m": [min(east) - 20, min(north) - 20, max(east) + 20, max(north) + 20],
        "basis": "Closed synthetic catalogue containing all designed neighbours in its declared extent.",
    }
    source["positional_accuracy"] = {
        "status": "KNOWN", "value": 0, "unit": "m",
        "definition": "No displacement from the controlled fixture coordinates.",
        "source": "Controlled fixture design", "method": "Exact placement by fixture construction",
    }
    return source, artifact


def _overlap_inventory(buildings):
    rows = []
    ordered = sorted(buildings, key=lambda building: building.building_id)
    for left, right in combinations(ordered, 2):
        area = left.geometry.intersection(right.geometry).area
        if left.geometry.equals(right.geometry):
            relation = "COINCIDENT"
        elif area > 0:
            relation = "POSITIVE_AREA_OVERLAP"
        else:
            relation = "DISJOINT" if left.geometry.disjoint(right.geometry) else "BOUNDARY_TOUCHING"
        rows.append({"feature_ids": [left.building_id, right.building_id],
                     "relation": relation, "intersection_area_m2": area})
    return rows


def _qualify(row, source):
    matching = row["matching"]
    reasons = list(matching["review_reasons"])
    coverage = source["spatial_coverage"]["status"]
    if coverage != "COMPLETE_VERIFIED":
        reasons.append(f"{coverage}_SPATIAL_COVERAGE")
    if source["positional_accuracy"]["status"] == "UNKNOWN":
        reasons.append("UNKNOWN_POSITIONAL_ACCURACY")
    return {
        "real_spatial_assignment": "UNQUALIFIED", "real_world_ownership": "NOT_ASSESSED",
        "evidence_validity": "SYNTHETIC_ONLY" if matching["retained_point_ids"] else "NO_RETAINED_EVIDENCE",
        "review_decision": "REVIEW_REQUIRED" if reasons else matching["decision"], "review_reasons": reasons,
    }


def _point_provenance(points, owners, checksum):
    rows = []
    for index, point in enumerate(points):
        ids = owners[point.point_id]
        uniqueness = {0: "NO_INTERIOR_OWNER", 1: "UNIQUE_IN_SUPPLIED_FEATURES"}.get(len(ids), "MULTIPLE_INTERIOR_OWNERS")
        rows.append({"source_point_id": point.point_id, "source_point_ref": f"/input/points/{index}",
                     "source_artifact_sha256": checksum, "geometric_ownership": uniqueness,
                     "unique_geometric_owner_id": ids[0] if len(ids) == 1 else None})
    return rows


def _audit_controlled(source, artifact):
    from importlib.metadata import version
    from pyproj import __version__ as pyproj_version, proj_version_str, database
    from product_app.polygon_validation import AUDIT_VERSION as audit_version
    from product_app.polygon_validation import validate_input, validate_output_shape

    backend = _backend()
    buildings = validate_input(source, artifact)
    backend.update(pyproj=pyproj_version, proj=proj_version_str,
                   proj_epsg_database=database.get_database_metadata("EPSG.VERSION"),
                   jsonschema=version("jsonschema"))
    points, owners, boundaries = _observations(source, buildings)
    rows = _rows(source, buildings, points, owners, boundaries)
    checksum = source["source"]["original_source_file_sha256"]
    for row in rows:
        row["feature_provenance"] = {
            "original_feature_id": row["source_feature_id"],
            "original_geometry_fingerprint": row["geometry_fingerprint"],
            "normalized_geometry_fingerprint": None,
            "original_geometry_ref": row["lineage"]["area_and_centroid"]["input"],
            "source_manifest_ref": "/input/source", "source_artifact_sha256": checksum,
            "geometry_algorithm": GEOMETRY_METHOD, "validation_disposition": "ACCEPTED",
            "exclusion_reasons": [],
        }
        row["qualification"] = _qualify(row, source)
    policies = _policies() | {"qualification": "polygon-synthetic-qualification/v1",
                              "overlap": "polygon-pair-intersections/v1"}
    report = _report(source, rows, audit_version, backend, policies)
    report["units"] = {"coordinate": "m", "distance": "m", "area": "m²"}
    report["grid"]["use"] = "DIAGNOSTIC_ONLY"
    report["overlap_inventory"] = _overlap_inventory(buildings)
    report["evidence_provenance"] = _point_provenance(points, owners, checksum)
    validate_output_shape(report)
    return report


def audit_fixture(name, *, contract="1.0.0"):
    """Audit a named fixture using the frozen default or the opt-in v2 contract."""
    if contract == "2.0.0":
        return _audit_controlled(*_controlled_fixture(name))
    if contract != "1.0.0":
        raise ValueError("Unsupported Polygon audit contract")
    source = _fixture(name)
    backend = _backend()
    buildings = [_validate_geometry(row) for row in source["targets"]]
    rows = _rows(source, buildings, *_observations(source, buildings))
    return _report(source, rows, AUDIT_VERSION, backend, _policies())


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("fixture", choices=FIXTURES)
    parser.add_argument("--contract", choices=("1.0.0", "2.0.0"), default="1.0.0")
    args = parser.parse_args(argv)
    try:
        report = audit_fixture(args.fixture, contract=args.contract)
    except ImportError as error:
        parser.exit(2, f"Polygon audit dependencies are unavailable: {error.name}\n")
    except ValueError as error:
        parser.exit(2, f"Polygon audit: {error}\n")
    print(_encoded(report).decode("ascii"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

