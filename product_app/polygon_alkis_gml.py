"""Verify and parse the single approved WFS ALKIS archive, entirely locally."""

from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
from xml.etree.ElementTree import TreeBuilder
from xml.parsers import expat


EXPECTED_SHA = "74948e1544c376c6cfb587f9558becffbba5f2648c4e2b32f52fd42e7eb2e190"
SOURCE_BYTES = 101_212
_MANIFEST_SHA = "859c1140a42f3e36fda385af0f1fa492a4c32860a9881966792fd8b98cb83aca"
_METADATA_SHA = "cc622011c1d2b16a8f73e3a572be0d529094a9db05a2ba38626f000cb93ee83c"
MAX_XML_BYTES = 128 * 1024
MAX_DEPTH = 24
MAX_ELEMENTS = 4_096
MAX_FEATURES = 100
MAX_PAIRS = 12_000
MAX_RING_PAIRS = 2_048
WFS = "{http://www.opengis.net/wfs/2.0}"
GML = "{http://www.opengis.net/gml/3.2}"
CORE = "{http://inspire.ec.europa.eu/schemas/bu-core2d/4.0}"
BUILDING = "{http://inspire.ec.europa.eu/schemas/bu-base/4.0}"
BASE = "{http://inspire.ec.europa.eu/schemas/base/3.3}"
HREF = "{http://www.w3.org/1999/xlink}href"
NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"
NATIVE_CRS = "EPSG:25832"
SOURCE_CRS = "http://www.opengis.net/def/crs/epsg/0/25832"
SOURCE_NAMESPACE = "https://registry.gdi-de.org/id/de.sh.inspire.bu-core2d.alkis"
_REFERENCE_URL = "http://inspire.ec.europa.eu/codelist/HorizontalGeometryReferenceValue/"
FOOTPRINT = _REFERENCE_URL + "footPrint"
COMBINED = _REFERENCE_URL + "combined"
_DECIMAL = re.compile(r"[+-]?[0-9]{1,14}(?:\.[0-9]{1,30})?")
_MEMBER_CHILDREN = frozenset({
    GML + "identifier", CORE + "geometry2D", BUILDING + "inspireId",
    BUILDING + "beginLifespanVersion", BUILDING + "buildingNature",
    BUILDING + "conditionOfConstruction", BUILDING + "currentUse",
    BUILDING + "numberOfFloorsAboveGround",
})
_XML_NAMESPACES = frozenset(namespace[1:] for namespace in (WFS, GML, CORE, BUILDING, BASE))


class AlkisError(ValueError):
    """Stable failure code for the controlled ALKIS route."""


@dataclass(frozen=True)
class _Capture:
    raw: bytes
    source: dict
    query: tuple
    envelope: tuple


def _read(directory, name, limit, checksum, *, size=None):
    if Path(name).name != name or Path(name).is_absolute():
        raise AlkisError("INVALID_ARCHIVE_MEMBER_PATH")
    path = (directory / name).resolve(strict=True)
    if path.parent != directory or not path.is_file():
        raise AlkisError("INVALID_ARCHIVE_MEMBER_PATH")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit or (size is not None and len(raw) != size) or sha256(raw).hexdigest() != checksum:
        raise AlkisError("SOURCE_SIZE_OR_CHECKSUM_MISMATCH")
    return raw


def _load_archive(archive):
    directory = Path(archive).resolve(strict=True)
    manifest = json.loads(_read(directory, "SOURCE_SHA256_MANIFEST.json", 32_768, _MANIFEST_SHA))
    entries = [item for item in manifest["files"] if item["sha256"] == EXPECTED_SHA]
    if len(entries) != 1 or entries[0]["bytes"] != SOURCE_BYTES:
        raise AlkisError("APPROVED_SOURCE_NOT_UNIQUE_IN_MANIFEST")
    entry = entries[0]
    meta = json.loads(_read(directory, "ALKIS_SOURCE_METADATA.json", 32_768, _METADATA_SHA))
    response = meta["source_response"]
    if (response["sha256"], response["bytes"], meta["source_crs"], meta["requested_srs_override"]) != (
        EXPECTED_SHA, SOURCE_BYTES, NATIVE_CRS, False
    ):
        raise AlkisError("ARCHIVE_METADATA_MISMATCH")
    raw = _read(directory, entry["path"], MAX_XML_BYTES, EXPECTED_SHA, size=SOURCE_BYTES)
    source = {
        "filename": entry["path"], "sha256": EXPECTED_SHA, "bytes": SOURCE_BYTES,
        "artifact_encoding": "WFS_2_0_GML_3_2_UTF8", "metadata_sha256": _METADATA_SHA,
        "manifest_sha256": _MANIFEST_SHA, "provider": meta["provider"], "product": meta["product"],
        "dataset_registry": meta["dataset_registry"], "archived_request": response["url"],
        "retrieved_at": response["timestamp_asia_shanghai"], "release_id": meta["release_id"],
        "licence": meta["licence"], "licence_url": "https://creativecommons.org/licenses/by/4.0/",
        "attribution": meta["attribution"],
        "adaptation": "Bounded whole-feature selection, geometry qualification and local spatial diagnostics",
    }
    audited_envelope = meta["source_envelope_status"]
    return _Capture(raw, source, tuple(meta["bbox_25832_xy_m"]),
                    tuple(audited_envelope["lowerCorner"] + audited_envelope["upperCorner"]))


def _xml(raw):
    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_XML_BYTES:
        raise AlkisError("XML_BYTE_LIMIT")
    try:
        # Force UTF-8 before parsing so UTF-16 or a declared legacy encoding cannot hide markup.
        raw.decode("utf-8", errors="strict")
    except UnicodeError as error:
        raise AlkisError("UNAPPROVED_XML_ENCODING") from error
    builder = TreeBuilder()
    parser = expat.ParserCreate(encoding="UTF-8", namespace_separator="}")
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    depth = count = 0

    def reject(*_):
        raise AlkisError("FORBIDDEN_XML_DECLARATION_OR_ENTITY")

    def declare(_version, encoding, _standalone):
        if encoding is not None and encoding.lower() != "utf-8":
            raise AlkisError("UNAPPROVED_XML_ENCODING")

    def start(name, attrs):
        nonlocal depth, count
        depth += 1
        count += 1
        if depth > MAX_DEPTH or count > MAX_ELEMENTS:
            raise AlkisError("XML_STRUCTURE_LIMIT")
        if "}" not in name or name.split("}", 1)[0] + "}" not in _XML_NAMESPACES:
            raise AlkisError("UNAPPROVED_XML_NAMESPACE")
        builder.start("{" + name, {("{" + key if "}" in key else key): value for key, value in attrs.items()})

    def end(name):
        nonlocal depth
        builder.end("{" + name)
        depth -= 1

    parser.StartDoctypeDeclHandler = reject
    parser.EntityDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    parser.SkippedEntityHandler = reject
    parser.ProcessingInstructionHandler = reject
    parser.XmlDeclHandler = declare
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = builder.data
    try:
        parser.Parse(raw, True)
    except expat.ExpatError as error:
        raise AlkisError("MALFORMED_XML") from error
    return builder.close()


def _children(node, expected):
    if [child.tag for child in node] != expected:
        raise AlkisError("UNAPPROVED_GML_STRUCTURE")
    return list(node)


def _one(parent, tag):
    matches = parent.findall(tag)
    if len(matches) != 1:
        raise AlkisError("MISSING_OR_DUPLICATE_GML_FIELD")
    return matches[0]


def _text(node):
    if len(node):
        raise AlkisError("UNAPPROVED_GML_STRUCTURE")
    return (node.text or "").strip()


def _crs(node):
    if node.get("srsName") != SOURCE_CRS or node.get("srsDimension") != "2":
        raise AlkisError("MISSING_OR_CONFLICTING_NATIVE_CRS")
    for field, expected in (("axisLabels", "E N"), ("uomLabels", "m m")):
        if node.get(field, expected) != expected:
            raise AlkisError("CONFLICTING_AXES_OR_UNITS")


def _ordinates(text, *, exact_count=None, limit=MAX_RING_PAIRS * 2):
    tokens = text.split(None, limit)
    if len(tokens) > limit:
        raise AlkisError("XML_COORDINATE_LIMIT")
    if len(tokens) % 2 or (exact_count is not None and len(tokens) != exact_count):
        raise AlkisError("MALFORMED_COORDINATE_LIST")
    if any(_DECIMAL.fullmatch(value) is None for value in tokens):
        raise AlkisError("NONFINITE_OR_UNSUPPORTED_COORDINATE")
    return tokens


def _bounds(ring):
    east, north = zip(*(tuple(map(Decimal, xy)) for xy in ring))
    return min(east), min(north), max(east), max(north)


def _check_unconsumed_metadata(item):
    for field in ("beginLifespanVersion", "buildingNature", "conditionOfConstruction", "numberOfFloorsAboveGround"):
        for node in item.findall(BUILDING + field):
            _text(node)
    for node in item.findall(BUILDING + "currentUse"):
        value, = _children(node, [BUILDING + "CurrentUse"])
        use, fraction = _children(value, [BUILDING + "currentUse", BUILDING + "percentage"])
        _text(use)
        _text(fraction)


def _member(wrapper, number, ids):
    item, = _children(wrapper, [CORE + "Building"])
    if any(child.tag not in _MEMBER_CHILDREN for child in item):
        raise AlkisError("UNAPPROVED_GML_STRUCTURE")
    _check_unconsumed_metadata(item)
    identifier, = _children(_one(item, BUILDING + "inspireId"), [BASE + "Identifier"])
    local, namespace = _children(identifier, [BASE + "localId", BASE + "namespace"])
    local_id, source_namespace = _text(local), _text(namespace)
    gml_id = item.get(GML + "id")
    gml_identifier = _text(_one(item, GML + "identifier"))
    if not local_id or source_namespace != SOURCE_NAMESPACE or gml_id != local_id or (
        gml_identifier != f"{source_namespace}/{local_id}"
    ):
        raise AlkisError("MISSING_OR_INCONSISTENT_SOURCE_ID")
    if local_id in ids:
        raise AlkisError("DUPLICATE_SOURCE_ID")
    ids.add(local_id)
    group, = _children(_one(item, CORE + "geometry2D"), [BUILDING + "BuildingGeometry2D"])
    geometry, reference, designation, accuracy = _children(group, [
        BUILDING + "geometry", BUILDING + "referenceGeometry", BUILDING + "horizontalGeometryReference",
        BUILDING + "horizontalGeometryEstimatedAccuracy",
    ])
    if accuracy.get(NIL) != "true" or _text(accuracy):
        raise AlkisError("UNSUPPORTED_POSITIONAL_ACCURACY_DECLARATION")
    reference_value = _text(reference)
    if reference_value not in {"true", "false"}:
        raise AlkisError("INVALID_REFERENCE_GEOMETRY_FLAG")
    if _text(designation):
        raise AlkisError("UNAPPROVED_GML_STRUCTURE")
    designation_href = designation.get(HREF)
    if designation_href not in {FOOTPRINT, COMBINED}:
        raise AlkisError("UNVERIFIED_GEOMETRY_DESIGNATION")
    polygon, = _children(geometry, [GML + "Polygon"])
    _crs(polygon)
    polygon_id = polygon.get(GML + "id")
    if not polygon_id or polygon_id in ids:
        raise AlkisError("MISSING_OR_DUPLICATE_GEOMETRY_ID")
    ids.add(polygon_id)
    if any(child.tag == GML + "interior" for child in polygon):
        raise AlkisError("UNSUPPORTED_INTERIOR_RINGS")
    exterior, = _children(polygon, [GML + "exterior"])
    linear_ring, = _children(exterior, [GML + "LinearRing"])
    positions, = _children(linear_ring, [GML + "posList"])
    if any(node.attrib for node in (exterior, linear_ring, positions)):
        raise AlkisError("UNAPPROVED_COORDINATE_ATTRIBUTES")
    tokens = _ordinates(_text(positions))
    if not tokens:
        raise AlkisError("MALFORMED_COORDINATE_LIST")
    ring = [list(pair) for pair in zip(tokens[::2], tokens[1::2])]
    return {"source_member": number, "source_feature_id": local_id, "source_namespace": source_namespace,
            "gml_id": gml_id, "gml_identifier": gml_identifier, "geometry_id": polygon_id,
            "declared_crs": SOURCE_CRS, "geometry_type": "Polygon",
            "geometry_designation": designation_href, "reference_geometry": reference_value == "true",
            "source_ring_decimal_xy": ring}


def _parse(capture):
    if (len(capture.raw), sha256(capture.raw).hexdigest()) != (capture.source["bytes"], capture.source["sha256"]):
        raise AlkisError("SOURCE_SIZE_OR_CHECKSUM_MISMATCH")
    root = _xml(capture.raw)
    nodes = list(root)
    if root.tag != WFS + "FeatureCollection" or not nodes or nodes[0].tag != WFS + "boundedBy" or any(
        item.tag != WFS + "member" for item in nodes[1:]
    ) or not 1 <= len(nodes) - 1 <= MAX_FEATURES:
        raise AlkisError("UNAPPROVED_WFS_COLLECTION")
    count = len(nodes) - 1
    if root.get("numberReturned") != str(count) or root.get("numberMatched") != str(count):
        raise AlkisError("WFS_MEMBER_COUNT_MISMATCH")
    env, = _children(nodes[0], [GML + "Envelope"])
    _crs(env)
    lower, upper = _children(env, [GML + "lowerCorner", GML + "upperCorner"])
    bbox = _ordinates(_text(lower), exact_count=2) + _ordinates(_text(upper), exact_count=2)
    extent = tuple(map(Decimal, bbox))
    if extent != tuple(map(Decimal, capture.envelope)) or extent[0] >= extent[2] or extent[1] >= extent[3]:
        raise AlkisError("COLLECTION_ENVELOPE_METADATA_MISMATCH")
    ids = set()
    members = []
    position_count = 0
    bounds = []
    for index, item in enumerate(nodes[1:], 1):
        row = _member(item, index, ids)
        ring = row["source_ring_decimal_xy"]
        position_count += len(ring)
        if position_count > MAX_PAIRS:
            raise AlkisError("XML_COORDINATE_LIMIT")
        members.append(row)
        bounds.append(_bounds(ring))
    actual_extent = (min(b[0] for b in bounds), min(b[1] for b in bounds),
                     max(b[2] for b in bounds), max(b[3] for b in bounds))
    if actual_extent != extent:
        raise AlkisError("COLLECTION_ENVELOPE_COORDINATE_MISMATCH")
    query = tuple(map(Decimal, capture.query))
    if query[0] >= query[2] or query[1] >= query[3]:
        raise AlkisError("INVALID_ARCHIVE_QUERY_EXTENT")
    for row, b in zip(members, bounds, strict=True):
        if b[2] < query[0] or b[3] < query[1] or b[0] > query[2] or b[1] > query[3]:
            raise AlkisError("SOURCE_FEATURE_OUTSIDE_QUERY")
        row["crosses_query_boundary"] = b[0] < query[0] or b[1] < query[1] or b[2] > query[2] or b[3] > query[3]
    return root.get("timeStamp"), bbox, members
