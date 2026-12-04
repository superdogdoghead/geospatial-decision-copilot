"""Verify the Streamlit workbench against the real adapter and Mock."""

from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from product_app import adapter, copilot


ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "product_app" / "app.py"
CONFIG = ROOT / "configs" / "demo.json"
NOTICE = "Synthetic demonstration data — not real Flensburg building calculations."


def _button(app, label):
    return next(button for button in app.button if button.label == label)


def _values(elements):
    return [element.value for element in elements]


class WorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = adapter.load_product_context(CONFIG)
        cls.queue = adapter.build_evidence_queue(cls.context)

    def start(self):
        app = AppTest.from_file(str(APP)).run()
        app.selectbox(key="dataset_mode").select("Demo Dataset").run()
        self.assertFalse(app.exception, _values(app.exception))
        return app

    def select(self, app, building):
        app.radio(key="selected_building").set_value(building).run()
        self.assertFalse(app.exception, _values(app.exception))

    def test_startup_has_three_panels_and_ten_records_in_adapter_order(self):
        app = self.start()
        self.assertIn(NOTICE, _values(app.info))
        self.assertEqual(_values(app.subheader), [
            "Evidence Queue", "Deterministic Evidence Canvas", "Evidence-grounded Copilot",
        ])
        self.assertEqual([label.split(" · ")[0] for label in app.radio[0].options],
                         [entry["building_id"] for entry in self.queue])
        rows = app.dataframe[0].value
        self.assertEqual(list(rows["Building"]), [entry["building_id"] for entry in self.queue])
        self.assertEqual(len(rows), 10)
        self.assertTrue(all(rows["Status"]))
        self.assertEqual(app.radio[0].value, "S09")
        self.assertIn("### S09", _values(app.markdown))

    def test_selection_replaces_snapshot_and_clears_previous_answer(self):
        app = self.start()
        _button(app, "What is Existing B0?").click().run()
        self.assertEqual(app.session_state["explanation"][:2], ("S09", "What is Existing B0?"))
        self.select(app, "S07")
        self.assertIn("### S07", _values(app.markdown))
        self.assertNotIn("### S09", _values(app.markdown))
        self.assertNotIn("explanation", app.session_state)
        self.assertFalse(app.success)
        self.assertIn("Attempted · Cell not found", _values(app.text))
        self.assertIn("Cell · [1, 0]", _values(app.text))
        self.assertIn("Period counts · Unavailable", _values(app.text))
        self.assertIn(
            "Engine reason · no_eligible_point_within_20m; missing_or_tied_grid_period", _values(app.text),
        )
        _button(app, "Why did fallback fail?").click().run()
        expected = copilot.explain(adapter.build_snapshot(self.context, "S07"), "Why did fallback fail?")
        self.assertEqual(app.session_state["explanation"], ("S07", "Why did fallback fail?", expected))
        self.assertIn(expected["answer"]["text"], _values(app.success))
        self.select(app, "S03")
        self.assertNotIn("explanation", app.session_state)
        _button(app, "Was the statistical fallback measured?")
        self.assertIn("Attempted · Applied", _values(app.text))

    @staticmethod
    def technical_evidence(app):
        return next(frame.value.set_index("Snapshot field") for frame in app.dataframe
                    if "Evidence reference" in frame.value.columns)

    def test_missing_values_and_numeric_evidence_preserve_units(self):
        app = self.start()
        snapshot = adapter.build_snapshot(self.context, "S09")
        table = app.table[0].value
        for model in ("B0", "B1"):
            expected = snapshot["object"]["results"][f"{model.lower()}_mwh_a"]
            self.assertEqual(list(table[f"{model} (MWh/a)"]), [str(expected[s]) for s in ("existing", "usual", "advanced")])
        _button(app, "Explain grouped B2 uncertainty.").click().run()
        self.assertFalse(app.exception)
        path = "/aggregate_uncertainty_context/b2/grouped_500m/scenarios/existing/mean_gwh_a"
        evidence = self.technical_evidence(app)
        value = snapshot["aggregate_uncertainty_context"]["b2"]["grouped_500m"]["scenarios"]["existing"]["mean_gwh_a"]
        self.assertEqual(evidence.loc[path, "Value"], str(value))
        self.assertEqual(evidence.loc[path, "Unit"], "GWh/a")
        self.assertTrue(any("empirical simulation quantiles" in note for note in _values(app.caption)))
        self.select(app, "S06")
        self.assertIn("Floor-area proxy · Unavailable", _values(app.text))
        for model in ("B0", "B1"):
            self.assertEqual(list(app.table[0].value[f"{model} (MWh/a)"]), ["Unavailable"] * 3)
        _button(app, "What is Existing B0?").click().run()
        evidence = self.technical_evidence(app)
        self.assertEqual(evidence.loc["/object/results/b0_mwh_a", "Value"], "Unavailable")
        self.assertEqual(evidence.loc["/object/results/b0_mwh_a", "Unit"], "MWh/a")

    def test_displays_snapshot_and_copilot_provenance(self):
        app = self.start()
        _button(app, "What is Existing B0?").click().run()
        path = "/object/results/b0_mwh_a/existing"
        canvas = next(frame.value.set_index("Snapshot field") for frame in app.dataframe if "Source kind" in frame.value.columns)
        for lineage in (canvas, self.technical_evidence(app)):
            self.assertEqual(lineage.loc[path, "Source"], "src/heat_demand.py:building_result")
        self.assertIn("Human review recommendations", [expander.label for expander in app.expander])
        self.assertIn("Uncertainty and limitations", [expander.label for expander in app.expander])

    def test_refusal_and_explanation_error_have_distinct_states(self):
        app = self.start()
        explain = copilot.explain

        def unsupported(snapshot, _question):
            return explain(snapshot, "Give the building-level B2 P95 for S09.")

        with patch.object(copilot, "explain", side_effect=unsupported):
            _button(app, "What is Existing B0?").click().run()
        self.assertFalse(app.success)
        self.assertIn("Cannot answer · Building-level B2 quantiles are unavailable.", _values(app.warning))
        self.assertIn("No findings.", _values(app.caption))
        self.assertIn("No review recommendation.", _values(app.caption))
        with patch.object(copilot, "explain", side_effect=ValueError("test")):
            _button(app, "What is Existing B0?").click().run()
        self.assertIn("The Mock could not produce a validated explanation for this snapshot.", _values(app.error))
        self.assertNotIn("explanation", app.session_state)

    def test_load_failures_empty_queue_and_missing_snapshot(self):
        with patch.object(adapter, "load_product_context", side_effect=OSError("test")):
            app = self.start()
        self.assertTrue(app.error)
        self.assertFalse(app.radio)
        with patch.object(adapter, "build_evidence_queue", return_value=[]):
            app = self.start()
        self.assertIn("No synthetic building records are available.", _values(app.info))
        self.assertFalse(app.radio)
        with patch.object(adapter, "build_snapshot", side_effect=KeyError("test")):
            app = self.start()
        self.assertIn("The selected building snapshot is unavailable.", _values(app.error))
        self.assertFalse(app.button)

    def test_geometry_route_explains_unavailable_archive_without_loading_heat_data(self):
        from product_app.geometry_app import intake
        app = AppTest.from_file(str(APP))
        with patch.object(adapter, "load_product_context", side_effect=AssertionError("heat data loaded")):
            app.session_state["dataset_mode"] = "Real Geometry Audit"
            app.run()
            with patch.object(intake, "audit_archive", side_effect=FileNotFoundError):
                _button(app, "Load approved archive").click().run()
        self.assertFalse(app.exception, _values(app.exception))
        self.assertTrue(any("Geometry only" in message.value for message in app.info))
        self.assertTrue(any("archive unavailable" in message.value for message in app.warning))
        self.assertFalse(app.file_uploader or app.get("download_button"))

    def test_geometry_route_uses_versioned_audit_records(self):
        from product_app.geometry_app import intake
        from product_app.tests.test_polygon_alkis_intake import HAS_GEOMETRY, _capture

        if not HAS_GEOMETRY:
            self.skipTest("Optional Polygon geometry dependencies unavailable")
        report = intake._audit(_capture())
        app = AppTest.from_file(str(APP)).run()
        app.selectbox(key="dataset_mode").select("Real Geometry Audit").run()
        with patch.object(intake, "audit_archive", return_value=report):
            _button(app, "Load approved archive").click().run()
        self.assertFalse(app.exception, _values(app.exception))
        self.assertEqual(app.selectbox(key="geometry_selection").value, report["buildings"][0]["source_feature_id"])
        self.assertEqual(len(app.get("download_button")), 2)
        excluded = next(row["source_feature_id"] for row in report["source_accounting"] if row["exclusion_reason"])
        app.selectbox(key="geometry_selection").select(excluded).run()
        self.assertIn("Excluded from qualified geometry diagnostics.", _values(app.warning))
        self.assertFalse(any(item.label == "Run calculations" for item in app.button))

    def test_overview_and_scenario_change_clear_explanation(self):
        app = AppTest.from_file(str(APP)).run()
        self.assertEqual(app.selectbox(key="dataset_mode").value, "Overview")
        _button(app, "Open Heat Demand Explorer").click().run()
        _button(app, "What is Existing B0?").click().run()
        self.assertIn("explanation", app.session_state)
        app.selectbox(key="demo_scenario").select("usual").run()
        self.assertNotIn("explanation", app.session_state)
        _button(app, "What is Usual B0?").click().run()
        self.assertIn("What is Usual B0?", app.session_state["explanation"])
        self.assertEqual(len(app.get("download_button")), 3)

    def test_guided_questions_are_supported_by_the_actual_selected_snapshot(self):
        from product_app.demo_copilot_panel import demo_suggestions

        for snapshot in adapter.build_all_snapshots(self.context):
            for scenario in ("existing", "usual", "advanced"):
                for _, question in demo_suggestions(snapshot, scenario):
                    with self.subTest(question=question, building=snapshot["object"]["building_id"]):
                        self.assertIsNone(copilot.explain(snapshot, question)["answer"]["refusal_reason"])

    def test_copilot_context_free_text_and_separate_human_review(self):
        app = self.start()
        self.assertIn("Building · S09", _values(app.text))
        self.assertIn("View scenario · Existing", _values(app.text))
        self.assertIn("Evidence Snapshot 1.1.0", _values(app.caption))
        _button(app, "What should I review about this match?").click().run()
        self.assertIn("Human review recommendations", [expander.label for expander in app.expander])
        self.assertTrue(any("Advisory only" in value for value in _values(app.caption)))
        app.text_input(key="demo_copilot_question").set_value("Why is the sky blue?").run()
        _button(app, "Ask offline Copilot").click().run()
        self.assertTrue(any("Cannot answer" in text for text in _values(app.warning)))
        self.assertTrue(any("Try asking:" in text for text in _values(app.caption)))
        self.assertFalse(any(value["unit"] in {"MWh/a", "GWh/a"} for value in app.session_state["explanation"][2]["evidence"]))
        app.selectbox(key="dataset_mode").select("Real Geometry Audit").run()
        self.assertNotIn("explanation", app.session_state)
        self.assertFalse(any(item.label == "Ask offline Copilot" for item in app.button))

    def test_session_reuses_context_without_mutating_sources(self):
        context = deepcopy(self.context)
        snapshots = adapter.build_all_snapshots(context)
        fixture = ROOT / "data" / "synthetic" / "demo.json"
        original = fixture.read_bytes()
        with patch.object(adapter, "load_product_context", return_value=context) as load:
            app = self.start()
            for building in ("S02", "S03", "S06", "S07", "S10"):
                self.select(app, building)
                _button(app, "What should I review about this match?").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(app.session_state["explanation"][0], building)
            load.assert_called_once_with(CONFIG)
        self.assertEqual(adapter.build_all_snapshots(context), snapshots)
        self.assertEqual(fixture.read_bytes(), original)
