# Test-only excerpt from the historical implementation plan

This file preserves the two original fenced JSON blocks from the frozen product implementation plan for contract parity checks. It is a test reference. Current product scope and operating instructions are in the [workbench guide](STREAMLIT_MVP.md) and [architecture](../architecture.md).

## Historical selected evidence schema

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "Evidence-aware Geospatial Decision Copilot Snapshot",
  "type": "object",
  "additionalProperties": false,
  "required": ["schema_version", "snapshot_type", "dataset", "engine", "object", "aggregate_uncertainty_context", "prohibited_inferences"],
  "properties": {
    "schema_version": { "const": "1.0.0" },
    "snapshot_type": { "const": "selected_object_read_only" },
    "dataset": {
      "type": "object",
      "additionalProperties": false,
      "required": ["label", "synthetic", "fixture_path", "coordinate_system", "real_flensburg_calculation"],
      "properties": {
        "label": { "const": "synthetic demonstration" },
        "synthetic": { "const": true },
        "fixture_path": { "const": "data/synthetic/demo.json" },
        "coordinate_system": { "const": "synthetic_local_metres" },
        "real_flensburg_calculation": { "const": false }
      }
    },
    "engine": {
      "type": "object",
      "additionalProperties": false,
      "required": ["numeric_authority", "entrypoint", "modules"],
      "properties": {
        "numeric_authority": { "const": "python_deterministic_engine" },
        "entrypoint": { "const": "src/demo.py:run_demo" },
        "modules": {
          "type": "array",
          "items": { "enum": ["src/matching.py", "src/heat_demand.py", "src/uncertainty.py"] }
        }
      }
    },
    "object": {
      "type": "object",
      "additionalProperties": false,
      "required": ["building_id", "status", "assignment", "floor_area_m2", "archetypes", "results", "evidence_points", "statistical_fallback", "risk", "field_provenance"],
      "properties": {
        "building_id": { "type": "string" },
        "status": { "enum": ["calculated", "missing_floor", "unresolved", "missing_baseline_intensity"] },
        "assignment": {
          "type": "object",
          "additionalProperties": false,
          "required": ["route", "reason", "point_ids", "owner_conflict"],
          "properties": {
            "route": { "enum": ["strict", "multi_candidate", "nearest_10m", "nearest_20m", "statistical_fallback", "unmatched"] },
            "reason": { "type": ["string", "null"] },
            "point_ids": { "type": "array", "items": { "type": "string" } },
            "owner_conflict": { "type": "boolean" }
          }
        },
        "floor_area_m2": { "type": ["number", "null"] },
        "archetypes": {
          "type": "array",
          "items": {
            "type": "object",
            "additionalProperties": false,
            "required": ["period", "size"],
            "properties": {
              "period": { "type": "string" },
              "size": { "type": "string" }
            }
          }
        },
        "results": {
          "type": "object",
          "additionalProperties": false,
          "required": ["b0_mwh_a", "b1_mwh_a"],
          "properties": {
            "b0_mwh_a": { "$ref": "#/$defs/scenario_values_or_null" },
            "b1_mwh_a": { "$ref": "#/$defs/scenario_values_or_null" }
          }
        },
        "evidence_points": {
          "type": "array",
          "items": {
            "type": "object",
            "additionalProperties": false,
            "required": ["point_id", "xy_m", "period", "size", "owner_building_ids"],
            "properties": {
              "point_id": { "type": "string" },
              "xy_m": { "type": "array", "prefixItems": [{ "type": "number" }, { "type": "number" }], "minItems": 2, "maxItems": 2 },
              "period": { "type": "string" },
              "size": { "type": "string" },
              "owner_building_ids": { "type": "array", "items": { "type": "string" } }
            }
          }
        },
        "statistical_fallback": {
          "type": ["object", "null"],
          "additionalProperties": false,
          "required": ["cell_index", "period_counts", "selected_period", "fallback_size", "interpretation"],
          "properties": {
            "cell_index": { "type": "array", "prefixItems": [{ "type": "integer" }, { "type": "integer" }], "minItems": 2, "maxItems": 2 },
            "period_counts": { "type": "object", "additionalProperties": { "type": "integer", "minimum": 0 } },
            "selected_period": { "type": "string" },
            "fallback_size": { "type": "string" },
            "interpretation": { "const": "synthetic_aggregate_fallback_not_measured_building_evidence" }
          }
        },
        "risk": {
          "type": "object",
          "additionalProperties": false,
          "required": ["evidence_flags", "uncertainty_drivers", "building_level_b2_available", "review_priority", "decision_impact"],
          "properties": {
            "evidence_flags": {
              "type": "array",
              "items": { "enum": ["cross_owner_proximity", "proximity_assignment", "multi_candidate", "statistical_fallback", "unmatched", "missing_floor", "missing_reference_intensity"] }
            },
            "uncertainty_drivers": { "type": "array", "items": { "type": "string" } },
            "building_level_b2_available": { "const": false },
            "review_priority": { "enum": ["P1", "P2", "P3"] },
            "decision_impact": {
              "type": "object",
              "additionalProperties": false,
              "required": ["floor_area_m2", "existing_b0_mwh_a", "interpretation"],
              "properties": {
                "floor_area_m2": { "type": ["number", "null"] },
                "existing_b0_mwh_a": { "type": ["number", "null"] },
                "interpretation": { "const": "raw_context_only_not_a_calibrated_impact_score" }
              }
            }
          }
        },
        "field_provenance": {
          "type": "array",
          "items": {
            "type": "object",
            "additionalProperties": false,
            "required": ["field_path", "source_kind", "source_ref", "method_note"],
            "properties": {
              "field_path": { "type": "string" },
              "source_kind": { "enum": ["synthetic_fixture", "python_engine", "adapter_join"] },
              "source_ref": { "type": "string" },
              "method_note": { "type": "string" }
            }
          }
        }
      }
    },
    "aggregate_uncertainty_context": {
      "type": "object",
      "additionalProperties": false,
      "required": ["scope", "seed", "draws", "building_level_quantiles_available", "interpretation", "b2"],
      "properties": {
        "scope": { "const": "city_aggregate" },
        "seed": { "type": "integer" },
        "draws": { "type": "integer", "minimum": 2 },
        "building_level_quantiles_available": { "const": false },
        "interpretation": { "const": "synthetic_aggregate_simulation_quantiles_not_confidence_intervals" },
        "b2": {
          "type": "object",
          "additionalProperties": false,
          "required": ["independent", "grouped_500m"],
          "properties": {
            "independent": { "$ref": "#/$defs/b2_setting" },
            "grouped_500m": { "$ref": "#/$defs/b2_setting" }
          }
        }
      }
    },
    "prohibited_inferences": {
      "type": "array",
      "items": {
        "enum": ["real_flensburg_building_result", "building_level_b2_percentiles", "measured_building_attribute_from_statistical_fallback", "district_heating_connection_or_access_status"]
      }
    }
  },
  "$defs": {
    "b2_setting": {
      "type": "object",
      "additionalProperties": false,
      "required": ["scenarios", "unsupported_lookup_building_draws"],
      "properties": {
        "scenarios": {
          "type": "object",
          "additionalProperties": false,
          "required": ["existing", "usual", "advanced"],
          "properties": {
            "existing": { "$ref": "#/$defs/scenario_statistics" },
            "usual": { "$ref": "#/$defs/scenario_statistics" },
            "advanced": { "$ref": "#/$defs/scenario_statistics" }
          }
        },
        "unsupported_lookup_building_draws": { "type": "integer", "minimum": 0 }
      }
    },
    "scenario_statistics": {
      "type": "object",
      "additionalProperties": false,
      "required": ["mean_gwh_a", "p05_gwh_a", "p95_gwh_a", "p05_p95_width_gwh_a"],
      "properties": {
        "mean_gwh_a": { "type": "number" },
        "p05_gwh_a": { "type": "number" },
        "p95_gwh_a": { "type": "number" },
        "p05_p95_width_gwh_a": { "type": "number", "minimum": 0 }
      }
    },
    "scenario_values_or_null": {
      "oneOf": [
        { "type": "null" },
        {
          "type": "object",
          "additionalProperties": false,
          "required": ["existing", "usual", "advanced"],
          "properties": {
            "existing": { "type": "number" },
            "usual": { "type": "number" },
            "advanced": { "type": "number" }
          }
        }
      ]
    }
  }
}
```

## Frozen read-only Copilot response schema

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "Read-only Copilot Response",
  "type": "object",
  "additionalProperties": false,
  "required": ["summary", "evidence_refs", "uncertainty_notes", "review_recommendations", "limitations", "refusal_reason"],
  "properties": {
    "summary": { "type": "string", "maxLength": 1800 },
    "evidence_refs": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["field_path", "supports"],
        "properties": {
          "field_path": { "type": "string" },
          "supports": { "type": "string", "maxLength": 300 }
        }
      }
    },
    "uncertainty_notes": { "type": "array", "items": { "type": "string", "maxLength": 500 } },
    "review_recommendations": { "type": "array", "items": { "type": "string", "maxLength": 500 } },
    "limitations": { "type": "array", "items": { "type": "string", "maxLength": 500 } },
    "refusal_reason": { "type": ["string", "null"], "maxLength": 500 }
  }
}
```
