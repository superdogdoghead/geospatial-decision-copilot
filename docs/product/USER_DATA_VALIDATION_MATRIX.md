# CSV validation and review

The same validator drives the browser preflight and CSV CLI. Inspect the active report before confirming warnings. The confirmation applies to the exact input revision and must be repeated after an input change.

| Input condition | Current behavior |
| --- | --- |
| Missing required files, invalid CSV, incompatible metadata, bounds or CRS | Block calculation and report the input problem. |
| Missing storeys | Keep floor area and thermal values unavailable for the record. Allow other eligible contributors after warning acknowledgement. |
| Unresolved evidence and fallback | Keep the record unresolved, with no B0/B1 contribution. Other valid contributors can proceed after acknowledgement. |
| Missing required baseline intensity pair | Block the run instead of assigning a placeholder value. |
| Documented zero intensity | Keep zero as a valid result. |
| Input edit after validation | Invalidate validation, warning acknowledgement, prior results and the active explanation. |
| Formula-like source text | Keep accepted identifiers literal and notify the user. CSV export protects formula-like text for spreadsheets. |

B2 reports results for the eligible aggregate population. The analytical area-of-use check does not quantify near-threshold projection accuracy. Use source-authorized metadata and measure input suitability for the actual study. [File contract](USER_DATA_CSV_PILOT.md) · [Browser workflow](USER_DATA_STREAMLIT_INGESTION.md)
