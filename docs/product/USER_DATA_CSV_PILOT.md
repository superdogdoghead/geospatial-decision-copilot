# Local CSV input contract

User Data Analysis validates and normalizes canonical CSVs, performs engine preflight, and runs an explicit calculation against the accepted input revision. It uses the frozen research calculations for building B0/B1 and dataset B2. Snapshot 2.0.0 preserves exact results, units, validation and source-field lineage. [Architecture](../architecture.md)

| File | Requirement |
| --- | --- |
| `dataset_manifest.json` | Required for CLI; generated in the browser. Declares dataset kind, source rights, CRS and geometry attestations, taxonomy, intensity basis, three scenarios and simulation settings. |
| `buildings.csv` | Required. `building_id,xmin_m,ymin_m,xmax_m,ymax_m,storeys,fallback_size,accepted_size`. The first five columns also form a bounds-only layout for the backend's optional attribute join. |
| `reference_intensities.csv` | Required. `period,size,existing_kwh_m2a,usual_kwh_m2a,advanced_kwh_m2a`. |
| `building_attributes.csv` | Optional in the backend CLI. `building_id,storeys,fallback_size,accepted_size`. The browser expects attributes in the buildings file. |
| `evidence_points.csv` | Optional. `point_id,x_m,y_m,period,size`. |
| `grid_counts.csv` | Optional. `cell_i,cell_j,period,count`. The declared grid uses the fixed supported 1 km placement. |
| `year_weights.csv` | Optional. `building_id,period,probability`. |

Use UTF-8 CSV with exact column names, authoritatively supported axis-aligned rectangles, and a projected CRS whose units are metres. Supply compatible intensity and area definitions. Missing optional numeric values are represented by empty cells as allowed by the contract. The product does not infer footprint geometry from an envelope alone or reproject incoming coordinates. [Synthetic example](../../product_app/tests/fixtures/user_data_csv_synthetic/README.md)

After installing the product dependencies, run the CLI with PROJ network access disabled:

```sh
python -B -X utf8 -m product_app.ingestion product_app/tests/fixtures/user_data_csv_synthetic
```

Review warning details and use the exact returned digest with `--acknowledge-revision` on a subsequent invocation. Exit 0 means the run completed, exit 2 means validation or engine checks blocked it, and exit 3 means the user must review warnings. [Browser walkthrough](USER_DATA_STREAMLIT_INGESTION.md)
