# Evidence-aware Geospatial Decision Copilot

A local decision-support prototype for urban energy planning and spatial data auditing. It shows what a result means, which evidence supports it, and what a person should review.

[中文简介](README.zh-CN.md) · [Product case study](PRODUCT_CASE_STUDY.md) · [Architecture](docs/architecture.md)

![Streamlit home page with the synthetic heat explorer, user CSV analysis and optional real geometry audit](screenshots/01-product-overview.png)

*The running Streamlit workbench. Start with the two bundled synthetic workflows. The geometry view uses a separately provisioned archive.*

## Why this exists

GIS analysts and urban energy planners need to explain where a result came from before they can use it in a decision. A map can show a heat estimate while leaving its scenario, input quality and uncertainty unclear. The workbench makes those details available alongside each result. It serves GIS analysts, energy planners, research teams and technical decision-support users.

## Three workflows

| Workflow | What you can do | Input and scope |
| --- | --- | --- |
| **Heat Demand Explorer** | Select buildings, compare Existing, Usual and Advanced, view B0/B1 and aggregate B2, ask the offline Copilot and download results. | Ten fictional buildings on a local metre grid. |
| **User Data Analysis** | Upload canonical CSVs, review quality and warnings, start an explicit calculation, inspect maps and field-level sources, ask the Copilot and export. | Verified axis-aligned rectangular footprints in projected metres with compatible reference intensities. Gemini is available for the five bundled synthetic files after explicit consent. |
| **Real Geometry Audit** | Load an approved local Flensburg ALKIS archive to review original polygons, area, mathematical centroids, extents, exclusions, touches and overlaps. | Geometry only. The optional runtime and the exact reviewed archive are required. The archive is outside this package. |

[Demo map](screenshots/02-heat-demand-explorer.png) · [Scenario comparison](screenshots/03-building-scenarios.png) · [CSV validation](screenshots/04-csv-validation.png) · [CSV results](screenshots/05-csv-analysis-results.png)

## Architecture and evidence

The Streamlit app uses the frozen Python engine for thermal calculations. Snapshot 1.1.0 carries selected synthetic evidence. Snapshot 2.0.0 records a confirmed CSV run, its input revision, lineage and result scope. The independent Polygon audit has its own contract and local exports. [Data flow and source modules](docs/architecture.md)

**Offline Mode is the default.** Supported questions select deterministic response rules. Cited values resolve locally against the current run and allowlisted Snapshot fields. Changing the building, scenario, input or workflow removes stale answers. Missing values remain unavailable. Unsupported questions can be refused, and human review suggestions are shown separately from results.

**Gemini AI Mode** is optional for a completed run using all five unchanged bundled synthetic CSVs. Users can ask in their own words about heat demand, matching, data quality, evidence risk, dataset summaries and aggregate B2. Gemini proposes a structured interpretation. The app validates its schema and semantics, then resolves citations and renders values and units locally. A failed request offers an explicit Offline fallback. [Gemini pilot and privacy](#optional-gemini-ai-mode)

The scenario named in a question governs its response. A question without a scenario uses **Existing**, even if the current view shows another scenario. Check the cited scenario before using an answer.

[Grounded answer](screenshots/06-grounded-answer.png) · [Source evidence](screenshots/07-expanded-source-evidence.png) · [Refusal](screenshots/08-unsupported-question.png)

## Reliability and evaluation

The V1.1 functionality freeze (`86e700c`) passed the Windows offline regression with **21 research tests** and **266 product tests**, including **54 Polygon tests**. The subsequent release documentation update leaves that tested code intact. Existing Evals passed **25 user-data**, **5 numeric**, **20 Demo** and **20 Fake Planner** cases. These are coverage counts for different suites, and some Evals also run within product discovery. They are reported separately to avoid counting the same cases twice. The research and synthetic CSV CLI outputs matched their frozen SHA-256 baselines. [Research reproducibility](docs/reproducibility.md) · [Regression commands](docs/product/STREAMLIT_MVP.md)

## Quick start

Use **Python 3.12** for the product runtime. Install dependencies once, then run locally. The launcher binds to loopback and disables Streamlit telemetry and PROJ networking. Basic workflows run offline and do not require Docker. The optional Gemini route uses the Google API only after explicit request approval.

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

## Optional Gemini AI Mode

1. Start the local app in an environment with `GEMINI_API_KEY` set for the app process. The default model is `gemini-3.8-flash`. Set `GEMINI_MODEL=gemini-3.5-flash-lite` in the same process environment to select Flash-Lite explicitly. Use a project with Free Tier access and quota for the selected model and confirm the provider data terms. Keep the key in the local process environment. [Google terms](https://ai.google.dev/gemini-api/terms)
2. In **User Data Analysis**, complete a run with all five bundled CSVs under **Synthetic CSV test**. Select **Gemini AI Mode**, write your question and preview it. For example, *How much useful heat does this building need under the usual scenario?*
3. Review the disclosure, question and exact request body. Confirm the terms and select **Send one request to Gemini**. A validated interpretation appears alongside the locally grounded answer and evidence when local evidence is available. If the provider fails, select **Ask offline instead** or switch modes.

The first independent Gemini 3.8 Flash pilot case, G-01, recorded HTTP 200, completed inference, a valid local plan and an exact four-field selector match. Its browser request returned HTTP 503. The seven separately recorded cases returned four HTTP 503 responses and three response-read timeouts.

The reviewed Flash-Lite G-03 browser interaction passed and displayed five local evidence references. The reviewed G-04 data-quality evaluation passed with seven local evidence citations. The spatial-matching and aggregate B2 cases in that batch returned HTTP 503.

Mocked transport tests cover the free-text entry. The final live attempt with a new free-text question returned HTTP 503 before a model output could be validated or local evidence could be resolved. Provider availability varied across the recorded attempts. The successful cases document specific synthetic interactions. General model accuracy, production availability and real-city thermal accuracy remain unmeasured.

Both models use the Interactions endpoint. Flash-Lite uses a 20-second response-read timeout. Both models retain a 5-second connection cap and a 25-second overall deadline. Model selection is manual.

Google receives the exact question you approve and a static list of capabilities. Keep names, identifiers, credentials, addresses and other private details out of the question. Local checks catch some patterns, and the user reviews the exact request before each send. The app never attaches CSVs, geometries, snapshots or calculated results. User-owned uploads and the Real Geometry Audit remain offline. The app allows one send per approval and at most eight sends per browser session for the configured model. It does not retry automatically.

## Data and model limits

B0 estimates annual useful space-heating demand from an area proxy and reference intensities. B1 shows area sensitivity. B2 summarizes specified attribute uncertainty at dataset scope under independent and spatially grouped assumptions. B2 intervals are empirical simulation quantiles. Building-level B2 quantiles and real-city heat validation are outside this release. The product also excludes general GIS upload and public hosting. Live planning is restricted to the bundled synthetic CSV workflow.

## Licence and attribution

The [licence and asset notice](ASSET_LICENSES.md) lists the original and newly authored software covered by MIT, separate terms for documentation and screenshots, and attribution for the optional CC BY 4.0 geographic source. The approved local ALKIS capture and its per-feature results and maps are absent from this package. Third-party Python packages retain their own licences.

## Research background

The workbench draws on Jianing Zhang's TUM ESPACE master's research on evidence-conditioned residential heat-demand mapping in Flensburg. This workbench adapts selected research concepts for evidence review and reproducibility. The author led the product scoping and acceptance with AI-assisted implementation and documentation. [Case study](PRODUCT_CASE_STUDY.md)
