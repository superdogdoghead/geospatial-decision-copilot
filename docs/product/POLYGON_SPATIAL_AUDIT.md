# Local Polygon spatial audit

The standalone CLI accepts one built-in synthetic fixture and emits one JSON document. The optional local environment uses Shapely, PyProj and jsonschema. The Windows acceptance environment used Python 3.12.10, Shapely 2.2.0, GEOS 3.14.1, PyProj 3.8.0, PROJ 9.8.1 and jsonschema 4.26.0. [Polygon dependencies](../../product_app/requirements-polygon-audit.txt)

```powershell
$env:PROJ_NETWORK = 'OFF'
python -B -m product_app.polygon_audit concave
python -B -m product_app.polygon_audit concave --contract 2.0.0
python -B -m unittest product_app.tests.test_polygon_audit -v
```

Fixtures are `concave`, `cross_owner`, `grid_edge` and `tie`. The default command preserves the original 1.0.0 input and output. The opt-in 2.0.0 command adds independent Draft 2020-12 contracts, source provenance, spatial qualification and pairwise overlap diagnostics. The 2.0.0 validators reject other contract versions. [Input schema](../../product_app/contracts/polygon_spatial_input.schema.json) · [Output schema](../../product_app/contracts/polygon_spatial_output.schema.json) · [Local validation](../../product_app/polygon_validation.py)

## Matching and grid

The audit uses the original hole-free Polygon for strict point inclusion, boundary detection, minimum planar distance, true footprint area and the mathematical centroid. The frozen selector retains the 10 m and 20 m distance bands and uses the existing absolute `1e-9 m` floating-point tie tolerance. The concave fixture demonstrates a 36 m² footprint, 100 m² envelope and a point 6 m from the true outline. The cross-owner fixture retains the raw proximity candidate and holds it for review.

The 500 m and 1 km cells use the mathematical centroid and zero-origin half-open indexing in E,N metres under EPSG:25832. Both are diagnostic, including when a centroid is exterior or a footprint crosses a cell edge. Thermal area is `null` with `OUTSIDE_SPATIAL_AUDIT_SCOPE`. Statistical fallback is `DISABLED_BY_SCOPE`.

## Input and local verification

The source manifest records the controlled catalogue, publisher, reference, revision, retrieval date, permitted use, attribution, source CRS, axes, units and optional declared precision. A missing retrieval date or precision stays `null`. For this catalogue the original source artifact is the canonical ASCII JSON capture of the CRS, axes, units, ordered feature rings and ordered points. The manifest includes the SHA-256 of those exact bytes. The input revision separately hashes the full input, including its manifest and quality metadata. The run ID binds that revision to the audit schema, policies and runtime versions.

Each feature retains its original ID, ordered-ring fingerprint, local source and ring pointers, validation disposition and derivation method. The normalized fingerprint stays `null` because the geometry is preserved. The output also preserves each point identity, original position reference and owner status within the supplied features. `validate_input` checks the schema, source bytes, quality metadata and actual geometry. `validate_output` independently checks the output schema and rebuilds the result locally using the original bytes and recorded runtime, including lineage, overlap and derived values.

## Coverage, accuracy and review

`COMPLETE_VERIFIED` describes a bounded, closed synthetic catalogue and requires its declared extent to cover each feature's 20 m search neighbourhood. `PARTIAL` and `UNKNOWN` preserve geometry and add their respective review reasons. A `KNOWN` accuracy record carries its value, unit, definition, source and method. The recorded zero for built-in fixtures refers to placement at their designed coordinates. `UNKNOWN` keeps those fields null and adds `UNKNOWN_POSITIONAL_ACCURACY`. The numerical tie tolerance is independent of positional accuracy.

The raw selector result and qualification are distinct fields. Geometric uniqueness applies to supplied features only. Real-world ownership remains `NOT_ASSESSED`, real spatial assignment stays `UNQUALIFIED` and any retained evidence is `SYNTHETIC_ONLY`.

## Overlap inventory

Pairs are ordered lexicographically by original feature ID and classified as `DISJOINT`, `BOUNDARY_TOUCHING`, `POSITIVE_AREA_OVERLAP` or `COINCIDENT`. Boundary touch and disjointness have zero intersection area. Topologically equal shapes are coincident even with different original ring ordering. The pairwise inventory is an independent diagnostic and leaves matching and ownership untouched.

The contract currently covers closed synthetic datasets only. Real geometry intake, field surveys, evidence validity, licensing and thermal execution require separate approval and provenance. The CLI uses local dependencies with PROJ networking disabled and exposes no external input or network endpoint.
