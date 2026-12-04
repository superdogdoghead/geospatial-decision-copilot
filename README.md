# Evidence-aware Geospatial Decision Copilot

A local, AI-ready decision-support prototype for urban energy planning and spatial data auditing. It shows what a result means, which evidence supports it, and what a person should review.

[中文简介](README.zh-CN.md) · [Product case study](PRODUCT_CASE_STUDY.md) · [Architecture](docs/architecture.md)

![Streamlit home page with the synthetic heat explorer, user CSV analysis and optional real geometry audit](screenshots/01-product-overview.png)

*The running Streamlit workbench. Start with the two bundled synthetic workflows. The geometry view uses a separately provisioned archive.*

## Why this exists

GIS analysts and urban energy planners need to explain where a result came from before they can use it in a decision. A map can show a heat estimate while leaving its scenario, input quality and uncertainty unclear. The workbench makes those details available alongside each result. It serves GIS analysts, energy planners, research teams and technical decision-support users.

## Three workflows

| Workflow | What you can do | Input and scope |
| --- | --- | --- |
| **Heat Demand Explorer** | Select buildings, compare Existing, Usual and Advanced, view B0/B1 and aggregate B2, ask the offline Copilot and download results. | Ten fictional buildings on a local metre grid. |
| **User Data Analysis** | Upload canonical CSVs, review quality and warnings, start an explicit calculation, inspect maps and field-level sources, ask the offline Copilot and export. | Verified axis-aligned rectangular footprints in projected metres with compatible reference intensities. A synthetic CSV example is included. |
| **Real Geometry Audit** | Load an approved local Flensburg ALKIS archive to review original polygons, area, mathematical centroids, extents, exclusions, touches and overlaps. | Geometry only. The optional runtime and the exact reviewed archive are required. The archive is outside this package. |

[Demo map](screenshots/02-heat-demand-explorer.png) · [Scenario comparison](screenshots/03-building-scenarios.png) · [CSV validation](screenshots/04-csv-validation.png) · [CSV results](screenshots/05-csv-analysis-results.png)

## Architecture and evidence

The Streamlit app uses the frozen Python engine for thermal calculations. Snapshot 1.1.0 carries selected synthetic evidence. Snapshot 2.0.0 records a confirmed CSV run, its input revision, lineage and result scope. The independent Polygon audit has its own contract and local exports. [Data flow and source modules](docs/architecture.md)

The Copilot is a **deterministic offline explanation module**. Supported questions select existing response rules. With user data, cited values resolve locally against the current run and allowlisted Snapshot fields. Changing building, scenario, input or workflow removes stale answers. Missing values remain unavailable. Unsupported questions can be refused, and human review suggestions are shown separately from results. The future planner seam is exercised with a fake transport.

The scenario named in a question governs its response. A question without a scenario uses **Existing**, even if the current view shows another scenario. Check the cited scenario before using an answer.

[Grounded answer](screenshots/06-grounded-answer.png) · [Source evidence](screenshots/07-expanded-source-evidence.png) · [Refusal](screenshots/08-unsupported-question.png)

## Reliability and evaluation

The clean Windows release candidate passed **21 research tests** and **221 product tests**, including **54 Polygon tests**. Existing Evals passed **25 user-data**, **5 numeric**, **20 Demo** and **20 Fake Planner** cases. These are coverage counts for different suites, and some Evals also run within product discovery. They are reported separately to avoid counting the same cases twice. The research and synthetic CSV CLI outputs matched their frozen SHA-256 baselines. [Research reproducibility](docs/reproducibility.md) · [Regression commands](docs/product/STREAMLIT_MVP.md)

## Quick start

Use **Python 3.12** for the product runtime. Install dependencies once, then run locally. The launcher binds to loopback and disables Streamlit telemetry and PROJ networking. It uses no map tiles or model services. Basic workflows do not require Docker.

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r product_app/requirements.txt
.\.venv\Scripts\python.exe -B run_app.py
```

**Linux and macOS**

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r product_app/requirements.txt
.venv/bin/python -B run_app.py
```

Open [the local app](http://127.0.0.1:8501). Add `--port 8502` to the launch command if needed. Install the [optional geometry requirements](product_app/requirements-polygon-audit.txt) for Polygon checks. The research CLI runs independently with the Python standard library. See [local setup and platform status](docs/product/STREAMLIT_MVP.md).

## Five-minute walkthrough

1. Open **Heat Demand Explorer**, select **S01**, switch to **Usual** and choose its B0 suggestion. Expand the source evidence, then inspect aggregate B2.
2. Open **User Data Analysis** and download the bundled synthetic CSVs. Choose **Synthetic CSV test**, attach each file by role, and confirm the applicable geometry and CRS attestations. Inspect, validate, acknowledge the current warnings and run. Select a record and trace a result. [CSV walkthrough](docs/product/USER_DATA_STREAMLIT_INGESTION.md)
3. Open **Real Geometry Audit**. A checkout without the approved local archive displays a recovery message and keeps both synthetic routes available. Use the bundled [synthetic Polygon CLI](docs/product/POLYGON_SPATIAL_AUDIT.md) to demonstrate geometry diagnostics without the archive. [Approved archive setup](docs/product/POLYGON_ALKIS_INTAKE.md)
4. Use **Local exports** to download results or audit records for the active workflow. Treat exports from user-owned inputs as local audit data.

## Data and model limits

B0 estimates annual useful space-heating demand from an area proxy and reference intensities. B1 shows area sensitivity. B2 summarizes specified attribute uncertainty at dataset scope under independent and spatially grouped assumptions. B2 intervals are empirical simulation quantiles. Building-level B2 quantiles and real-city heat validation are outside this release. The product also excludes general GIS upload, public hosting and live model inference.

## Licence and attribution

The [licence and asset notice](ASSET_LICENSES.md) identifies the preserved MIT material, rights still pending for this candidate, and the separate CC BY 4.0 official data terms. The approved local ALKIS capture and its per-feature results and maps are absent from this package. Third-party Python packages retain their own licences.

## Research background

Jianing Zhang's TUM ESPACE master's thesis, *Urban Building Energy Mapping and the Development of a Baseline Heat Demand Dataset*, examined evidence-conditioned residential heat-demand mapping in Flensburg. This workbench adapts selected research concepts for evidence review and reproducibility. The author led the product scoping and acceptance with AI-assisted implementation and documentation. [Case study](PRODUCT_CASE_STUDY.md)
