# Synthetic CSV ingestion fixture

**SYNTHETIC CSV INGESTION TEST — NOT REAL BUILDING DATA OR EMPIRICAL HEAT-DEMAND INTENSITIES.**

This standalone test package uses generated rectangular bounds and independently generated points in EPSG:25832, within its declared area of use. Coordinates exercise projected-metre checks. They do not identify actual buildings or describe Flensburg. The invented intensity constants, census-like counts, categories and weights are independent of the existing demo fixture. Seed 19 and 16 draws are explicit test settings.

| Building | Purpose |
| --- | --- |
| 001 | Strict containment and preservation of the leading-zero ID. |
| 002 | Nearer distance band with a geometric owner conflict for T01. |
| 003 | Grid-fallback period and explicit fallback size. |
| 004 | Retained evidence and missing storeys, with null area and heat. |
| 005 | No usable point or grid cell, so it remains unresolved. |
| 006 | Genuine zero reference intensity and a valid zero B0. |
| 007 | Outer distance band with an unowned point. |

The first line of each test CSV is the synthetic notice. Its second line is the canonical header. Physical data-row positions start at line 3. Source bytes are read without modification.
