# Local Flensburg ALKIS Polygon audit

The ALKIS audit processes the single approved, archived INSPIRE WFS SH Gebäude – 2D ALKIS capture. In Streamlit, open **Real Geometry Audit** and select **Load approved archive** to use the same validated loader. Explore the native-metre map and source ledger, and optionally download the audit JSON or source ledger CSV with licence and attribution. If the archive or optional runtime is unavailable, the geometry view shows a recovery message and the other workflows remain available. It produces geometry diagnostics for original Polygon footprints. Run it from the product checkout in the existing optional Polygon environment. The command emits one JSON document and will use the fixed archive sibling of the checkout.

```powershell
$env:PROJ_NETWORK = 'OFF'; python -B -X utf8 -m product_app.polygon_alkis_intake
```

For both the browser and CLI, the archive is resolved under `../verification-acceptance/flensburg-real-data-pilot-1a`. The loader checks the pinned manifest, metadata and original source digest before parsing. It accepts no data path, URL or request options. The command reads the archive and writes only to stdout. Keep any local redirection outside the repository. Optional dependencies are already declared for the synthetic Polygon audit. [Polygon runtime requirements](../../product_app/requirements-polygon-audit.txt)

## Contracts and provenance

The independent input and output contracts are `polygon-spatial-alkis-input/1.0.0` and `polygon-spatial-alkis-audit/1.0.0`. The schemas have closed properties and use a local reference registry. The public `verify_input(record)` and `verify_output(report)` functions re-read and reparse verified original GML to reconcile the exact ordered decimal position tokens, source identities, designation, CRS, collection extent and query metadata. Output validation also recomputes all dispositions, diagnostics and lineage. [Input schema](../../product_app/contracts/polygon_spatial_alkis_input.schema.json) · [Output schema](../../product_app/contracts/polygon_spatial_alkis_output.schema.json)

The geometry audit uses EPSG:25832 with easting, northing and metre units. The CRS area-of-use check transforms only a temporary view for verification. GEOS operations receive the original ordered binary64 coordinates. The original source-decimal fingerprint follows the 1C method, and a separate fingerprint identifies the validated binary64 geometry. The audit never clips, repairs, snaps, or substitutes an envelope for the original Polygon.

The input includes the bounded query extent and the independently re-derived envelope of the returned whole features. A query-edge flag indicates an intersecting source geometry has coordinates beyond at least one query edge. Coverage remains `PARTIAL` and positional accuracy `UNKNOWN`. Every original member is recorded, including excluded geometry with a reason and its source reference. The standard library Expat parser uses local bounded UTF-8 bytes and rejects document type declarations, entities and external resolution. It caps byte size, nesting, element count, feature count and coordinate count.

## Scientific scope

The real audit has an empty evidence collection. Real ownership is unavailable and matching is unverified. Only geometry-qualified features have spatial diagnostics. The 500 m and 1 km cells are diagnostic, thermal area remains null, and statistical fallback stays disabled. The thermal calculation population is zero. The synthetic Polygon CLI and its 1.0.0 and 2.0.0 contracts retain their existing behavior. [Synthetic audit](POLYGON_SPATIAL_AUDIT.md)

Source credit **© GeoBasis-DE/LVermGeo SH/CC BY 4.0**. Derived audit outputs describe the bounded selection, qualification and local diagnostics and retain the source and licence links. [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

The archive is separately provisioned. Neither the workbench nor the CLI retrieves it. If you have the exact author-approved package, keep its original manifest, source metadata and GML intact. Use the synthetic audit in this checkout when the package is unavailable. [Official dataset registry](https://registry.gdi-de.org/id/de.sh/2a797ad5-19dc-9d97-bc6a-c853d11769f9)
