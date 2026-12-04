# Run the local workbench

Install Python 3.12 and the [product dependencies](../../product_app/requirements.txt) into an isolated environment. The [quick start](../../README.md#quick-start) provides commands for Windows PowerShell, Linux and macOS. Then run `python -B run_app.py` from the checkout and open [loopback port 8501](http://127.0.0.1:8501). The launcher supports `--port`, sets PROJ networking off and disables Streamlit usage telemetry. Setup may require access to a package index. Runtime needs no external model, online maps or paid account.

The verified Windows runtime used Python 3.12.10, Streamlit 1.67.0, jsonschema 4.26.0, pyproj 3.8.0, Shapely 2.2.0 and Altair 6.3.0. Use the [optional geometry requirements](../../product_app/requirements-polygon-audit.txt) for the full Polygon suite or the separately provisioned real geometry audit. The synthetic heat explorer and CSV workbench do not need the ALKIS archive.

## Using the workbench

- **Heat Demand Explorer** shows ten fictional buildings, the evidence queue, three scenarios, building B0/B1 and aggregate B2. Click a footprint or use the selector.
- **User Data Analysis** provides canonical CSV upload, preview, validation, warning acknowledgement for the current input revision and a separate Run action. [CSV walkthrough](USER_DATA_STREAMLIT_INGESTION.md)
- **Real Geometry Audit** loads the approved local archive through the existing checksum-verified path, or explains when it is unavailable. Use the separate [synthetic Polygon CLI](POLYGON_SPATIAL_AUDIT.md) to review synthetic geometry without the archive. [Approved archive setup](POLYGON_ALKIS_INTAKE.md)

Use the map controls to zoom, reset and toggle available layers. Pan by dragging or using the arrow keys on a focused map. All maps preserve their native metre coordinates. The two heat workflows offer a selected-building CSV, dataset summary CSV and Evidence Snapshot JSON. A blank numeric CSV cell means unavailable; numeric zero is exported as zero. The geometry route exports its current audit JSON and source ledger CSV.

## Copilot context and recovery

A suggested question runs immediately. Free-text questions use the existing bounded offline routes. When a question omits a scenario, the answer uses **Existing**, independently of the view selector. The source references and scope are available beneath the answer. Explanations stay linked to one current context, and review recommendations are advisory. Input edits clear stale calculation results and exports. If the optional real archive cannot load, return to either synthetic workflow without restarting.

## Regression and Linux status

From the checkout, run:

```sh
python -B -X utf8 ci/run_offline_planner.py
python -B -X utf8 ci/check_local_start.py
```

The Python checks exercise the existing socket guard, research and product tests, numeric and Copilot Evals and frozen research and CSV outputs. Full Polygon coverage requires the optional geometry runtime. The Windows candidate passed. Confirm the tested Linux revision in the [offline workflow run history](https://github.com/superdogdoghead/geospatial-decision-copilot/actions/workflows/planner-offline.yml). The manual [Linux workflow](../../.github/workflows/planner-offline.yml) installs dependencies while building its image, then executes regression and a loopback startup check in a container without external networking. [Docker network isolation](https://docs.docker.com/engine/network/drivers/none/)
