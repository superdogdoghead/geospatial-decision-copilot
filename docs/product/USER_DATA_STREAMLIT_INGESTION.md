# Analyze a canonical CSV dataset

Open **User Data Analysis** from the running workbench. The included fixture is fictional and exercises the same input-contract rules as a user upload. [Browser setup](STREAMLIT_MVP.md) · [CSV backend contract](USER_DATA_CSV_PILOT.md)

1. Expand **Try the bundled synthetic example** and download the sample. Choose **Synthetic CSV test**. Attach the required `buildings.csv` and `reference_intensities.csv`. Attach `evidence_points.csv`, `grid_counts.csv` and `year_weights.csv` to match the tested walkthrough.
2. Review metadata and confirm applicable CRS, rectangle and grid attestations. For user-owned inputs, supply actual source and licensing information, analysis CRS, reference definitions and simulation settings.
3. Choose **Inspect files**, then **Validate dataset**. Inspect file preview, fields, warnings and blockers. Fix blocking errors. Review and acknowledge warnings for the current input revision.
4. Choose **Run calculations**. Inspect B0/B1 by scenario and aggregate B2. In **Building records**, select a rectangle from the map or building picker and trace an eligible result to its inputs. Unavailable values remain distinct from zero.
5. In **Evidence-grounded Copilot**, run a suggestion or ask a supported read-only question. The answer's scenario comes from the question. When omitted, it uses Existing. Expand source evidence for exact fields, units and lineage.
6. Use **Local exports** for the selected building, aggregate summary and current Snapshot JSON.

![Synthetic upload validation and warning acknowledgement](../../screenshots/04-csv-validation.png)

Use documented axis-aligned rectangular footprints in projected metres. Public geometry files and arbitrary GIS uploads are outside the CSV contract. A changed input or metadata revision clears prior results, explanations and runs. Uploads are staged in a temporary local directory and removed on completion or handled failure. Local exports can contain user evidence and should remain within the user's authorized workflow.

The prototype limits each CSV to 1 MiB and the combined input to 3 MiB. It accepts up to 350 buildings, 200 evidence points, 1,000 rows for each supporting table and 128 B2 draws. [Synthetic fixture](../../product_app/tests/fixtures/user_data_csv_synthetic/README.md)
