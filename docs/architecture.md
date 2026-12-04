# Product architecture

The calculation engine, the evidence record and the explanation module have separate responsibilities. Calculations and citation resolution run locally. The optional Gemini route sends only the question that the user approves and a static capability catalogue. The real geometry audit has its own output contract and never enters the heat calculation path.

```mermaid
flowchart TD
    UI["Streamlit workbench"]
    UI --> A["Heat Demand Explorer"]
    UI --> B["User Data Analysis"]
    UI --> C["Real Geometry Audit · geometry only"]

    A --> F["Bundled synthetic fixture"]
    B --> V["CSV intake · metadata, CRS, quality"]
    V --> R["Review warnings · explicitly run"]
    F --> E["Frozen Python engine · B0, B1, dataset B2"]
    R --> E
    E --> D["Demo adapter · selected Snapshot 1.1.0"]
    E --> U["CSV run · Snapshot 2.0.0, revision and lineage"]

    Q["Read-only question"] --> P["Deterministic question routing"]
    D --> P
    U --> P
    P --> G["Validate scope and resolve cited evidence"]
    G --> S["Structured explanation and citations"]
    G --> H["Advisory human checks"]
    G --> X["Unavailable evidence or refusal"]
    S --> UI
    H --> UI
    X --> UI

    C --> L["Checksum-verified local ALKIS archive"]
    L --> J["Independent Polygon audit · area, centroid, contact"]
    J --> C
    D --> O["On-demand local export"]
    U --> O
    J --> O

    Q --> Z["Bundled synthetic only · exact preview and consent"]
    Z --> M["Gemini · four-field interpretation"]
    M --> G

    classDef evidence fill:#e7f3f1,stroke:#16766e,color:#183844;
    classDef optional fill:#edf1f4,stroke:#657982,color:#183844;
    class D,U,G evidence
    class C,L,J,Z,M optional
```

| Responsibility | Main implementation |
| --- | --- |
| Product UI and local downloads | [App](../product_app/app.py) · [Upload view](../product_app/upload_app.py) · [Exports](../product_app/workbench_results.py) |
| Input quality and exact calculation | [Ingestion](../product_app/ingestion) · [Research core](../src) |
| Evidence contracts | [Snapshot 1.1.0](../product_app/contracts/evidence_snapshot.schema.json) · [Snapshot 2.0.0](../product_app/contracts/user_data_evidence_snapshot_2.schema.json) |
| Offline reasoning boundary | [Demo rules](../product_app/copilot.py) · [User-data routing](../product_app/user_copilot_planner.py) · [Grounding](../product_app/user_copilot_grounding.py) · [Session binding](../product_app/user_copilot_session.py) |
| Geometry quality | [ALKIS audit](../product_app/polygon_alkis_intake.py) · [Polygon output contract](../product_app/contracts/polygon_spatial_alkis_output.schema.json) |
| Optional Gemini planning | [Consent with active view binding](../product_app/gemini_workbench.py) · [REST adapter and selector validation](../product_app/gemini_planner.py) · [Focused tests](../product_app/tests/test_gemini_workbench.py) |

Question text cannot change source data, parameters or review decisions. The user-data explanation resolves approved evidence through the active snapshot, then a local template renders values and units. Numeric, scope, provenance and context checks happen locally. Geometry exports include provenance and source attribution alongside the audit.

The Mermaid block above is the editable diagram source.
