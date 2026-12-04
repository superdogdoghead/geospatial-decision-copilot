# Product case study

## From research output to a decision workflow

Jianing Zhang's TUM ESPACE master's research examined how incomplete spatial evidence could support residential heat-demand estimates in Flensburg. The product translates selected parts of that method into a local workflow for inspecting data quality, scenario results and their provenance. The author defined the scope, made product and technical decisions, reviewed the implementation and directed acceptance with AI assistance.

A GIS analyst can usually see where a value was mapped. Explaining why that value was calculated, which input caused a warning and when an estimate became unavailable can require a separate investigation. A general chat interface would still need to distinguish evidence from inference, and could answer smoothly while citing the wrong building or scenario.

## Users and needs

| Intended users | Decision they need to make |
| --- | --- |
| GIS analysts | Check whether building attributes, matching and geometry meet the intended use. |
| Urban energy planners | Review B0/B1 assumptions, scenario values and the scope of B2 before relying on an aggregate estimate. |
| Research teams | Reproduce an analysis and retain testable field-level provenance. |
| Technical decision-support users | Explain omissions, validate inputs before calculating, and identify what needs human review. |

**Product hypothesis.** Showing data quality and exact citations alongside a supported explanation may reduce the effort required to verify a result. V1 tests product behavior and contains no customer-study or time-saving measurement.

## Product choices

- **Use versioned Evidence Snapshots.** Snapshot 1.1.0 supports the synthetic demo. Snapshot 2.0.0 binds confirmed CSV results to one run, input revision, lineage and population. Each answer reads the corresponding contract.
- **Keep the model authoritative.** Deterministic calculations produce the numeric values. Local routing and templates select the supporting evidence and render its original values, units and scope.
- **Require explicit review decisions.** A CSV run begins after validation, current-revision warning acknowledgement where needed, and a user action. A recommendation cannot update that state.
- **Separate real geometry.** The product can inspect an optional reviewed Flensburg capture and explain spatial diagnostics. Real building heat prediction would require different thermal evidence and independent validation, so the geometry route has its own contract and controls.
- **Freeze scope around demonstrable workflows.** The final V1 retains the rectangular CSV input path, three synthetic/reference scenarios and aggregate uncertainty. The product documents where the research model or data cannot support a claim.

## Reliability design

Questions use approved routes and exact evidence references. A new run, selection, view scenario or input revision invalidates stale answers. The UI distinguishes an unavailable value from zero, refuses unsupported requests, and shows human review advice apart from the calculation. B2 quantiles refer to the dataset simulation population. They do not establish measured risk or individual-building intervals. V1.1 adds optional Gemini planning for the bundled synthetic CSV workflow. The user approves the exact question and static catalogue before sending. The Gemini response contains a structured selector. Scope, evidence lookup and numeric rendering remain local. Offline Mode is available by default and supports explicit fallback after a provider failure.

## Results and learning

The V1.1 functionality freeze passed the Windows offline regression with 21 research and 266 product tests, including 54 Polygon tests. The 25 user-data, 5 numeric, 20 Demo and 20 Fake Planner Eval cases passed in their respective suites. Candidate smoke testing exercised both synthetic workflows and the unavailable-archive path; frozen output hashes matched. The reviewed Flash-Lite G-03 browser interaction passed and displayed five local evidence references. The reviewed G-04 data-quality evaluation passed and resolved seven. Two other Flash-Lite requests in that batch returned HTTP 503. The free-text entry passed mocked transport tests. The final live attempt with a new wording returned HTTP 503 before grounding, so its successful live behavior remains unverified. These checks cover prototype behavior on synthetic data.

Scoping a narrow CSV contract and an offline explanation module made it possible to define specific acceptance criteria. The real data review also surfaced the gap between reliable footprint geometry and sufficient thermal evidence. That distinction is a product boundary users can see in the workbench, rather than a complication hidden behind a single map.

[Architecture](docs/architecture.md) · [Run the project](README.md#quick-start)
