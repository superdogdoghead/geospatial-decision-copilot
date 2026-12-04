"""Exercise browser-facing upload states with the actual ingestion backend."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from product_app import upload_app
from product_app.ingestion.csv_reader import SYNTHETIC_NOTICE
from product_app.upload_workflow import FILE_LABELS, State, Upload, Workflow, stage_uploads


HERE = Path(__file__).resolve().parent
APP = HERE.parent / "app.py"
FIXTURE = HERE / "fixtures/user_data_csv_synthetic"
PREFIX = "upload_0_"


def _button(app, label):
    return next(button for button in app.button if button.label == label)


def _values(elements):
    return [element.value for element in elements]


class UploadWorkbenchTests(unittest.TestCase):
    def assert_state(self, app, state):
        self.assertFalse(app.exception, _values(app.exception))
        self.assertIs(app.session_state["upload_workflow"].state, state)
        self.assertIn(f"Workflow state · {state.value}", _values(app.caption))

    def start(self):
        app = AppTest.from_file(str(APP)).run()
        app.selectbox(key="dataset_mode").select("Upload Own Data").run()
        self.assert_state(app, State.EMPTY)
        return app

    def choose_synthetic(self, app, roles=tuple(FILE_LABELS)):
        app.radio(key=PREFIX + "designation").set_value("Synthetic CSV test").run()
        for role in roles:
            app.file_uploader(key=PREFIX + role).upload(f"{role}.csv", (FIXTURE / f"{role}.csv").read_bytes(), "text/csv")
        app.run()
        for item in app.checkbox:
            item.check()
        app.run()
        return app

    def validate(self, app):
        _button(app, "Inspect files").click().run()
        self.assert_state(app, State.INSPECTED)
        _button(app, "Validate dataset").click().run()

    def run_confirmed(self, app):
        _button(app, "Acknowledge warnings for this revision").click().run()
        self.assert_state(app, State.READY_TO_RUN)
        _button(app, "Run calculations").click().run()
        self.assert_state(app, State.RUN_COMPLETE)

    def test_demo_mode_and_return_preserve_three_columns(self):
        app = AppTest.from_file(str(APP)).run()
        self.assertEqual(app.selectbox(key="dataset_mode").value, "Overview")
        _button(app, "Open Heat Demand Explorer").click().run()
        self.assertEqual(len(app.radio[0].options), 10)
        _button(app, "What is Existing B0?").click().run()
        self.assertIn("explanation", app.session_state)
        app.selectbox(key="dataset_mode").select("Upload Own Data").run()
        self.assertNotIn("explanation", app.session_state)
        self.assertEqual(len(app.file_uploader), 5)
        self.assertFalse(any("Evidence Queue" == item.value for item in app.subheader))
        app.selectbox(key="dataset_mode").select("Demo Dataset").run()
        self.assertEqual(len(app.radio[0].options), 10)
        self.assertIn("Evidence Queue", _values(app.subheader))
        self.assertNotIn("explanation", app.session_state)
        self.assertFalse(app.file_uploader)

    def test_mandatory_uploads_are_required_for_validation(self):
        app = self.choose_synthetic(self.start(), ("buildings",))
        self.assertIn("Required files missing: Reference intensities.", _values(app.warning))
        self.assertTrue(_button(app, "Validate dataset").disabled)
        _button(app, "Inspect files").click().run()
        self.assert_state(app, State.INSPECTED)
        self.assertTrue(_button(app, "Validate dataset").disabled)

    def test_successful_upload_requires_revision_bound_acknowledgement(self):
        app = self.choose_synthetic(self.start())
        self.validate(app)
        self.assert_state(app, State.NEEDS_ACK)
        self.assertIn(SYNTHETIC_NOTICE, _values(app.info))
        self.assertIn("Baseline intensity coverage · 3/3 required pairs", _values(app.text))
        self.assertTrue(_button(app, "Run calculations").disabled)
        workflow = app.session_state["upload_workflow"]
        self.assertIsNone(workflow.acknowledgement)
        self.run_confirmed(app)
        workflow = app.session_state["upload_workflow"]
        self.assertEqual(workflow.acknowledgement, workflow.report.revision)
        self.assertEqual(workflow.result.revision, workflow.report.revision)
        self.assertEqual(workflow.result.eligible_buildings, 5)
        self.assertEqual(workflow.result.excluded_buildings, 2)
        self.assertIn("Dataset aggregate results", _values(app.subheader))
        self.assertFalse(any(button.label == "What is Existing B0?" for button in app.button))

    def test_invalid_crs_and_bad_csv_block_calculation(self):
        app = self.choose_synthetic(self.start())
        app.text_input(key=PREFIX + "test_Analysis CRS").set_value("EPSG:4326").run()
        self.validate(app)
        self.assert_state(app, State.VALIDATED)
        self.assertIn("CRS_GEOGRAPHIC", {issue.code for issue in app.session_state["upload_workflow"].report.issues})
        self.assertTrue(_button(app, "Run calculations").disabled)
        app.text_input(key=PREFIX + "test_Analysis CRS").set_value("EPSG:25832").run()
        app.file_uploader(key=PREFIX + "buildings").set_value(("bad.csv", b"\xff", "text/csv")).run()
        self.validate(app)
        self.assert_state(app, State.VALIDATED)
        self.assertIn("CSV_ENCODING_INVALID", {issue.code for issue in app.session_state["upload_workflow"].report.issues})
        self.assertTrue(_button(app, "Run calculations").disabled)

    def test_file_replacement_invalidates_warning_acknowledgement(self):
        app = self.choose_synthetic(self.start())
        self.validate(app)
        _button(app, "Acknowledge warnings for this revision").click().run()
        old = app.session_state["upload_workflow"].acknowledgement
        contents = (FIXTURE / "buildings.csv").read_bytes().replace(b"500100", b"500101", 1)
        app.file_uploader(key=PREFIX + "buildings").set_value(("buildings.csv", contents, "text/csv")).run()
        self.assert_state(app, State.EMPTY)
        self.assertIsNone(app.session_state["upload_workflow"].acknowledgement)
        self.assertTrue(_button(app, "Run calculations").disabled)
        self.validate(app)
        self.assert_state(app, State.NEEDS_ACK)
        self.assertNotEqual(app.session_state["upload_workflow"].report.revision, old)

    def test_changed_metadata_clears_all_stale_results(self):
        app = self.choose_synthetic(self.start())
        self.validate(app)
        self.run_confirmed(app)
        app.number_input(key=PREFIX + "test_seed").set_value(20).run()
        self.assert_state(app, State.EMPTY)
        self.assertNotIn("Dataset aggregate results", _values(app.subheader))
        state = app.session_state["upload_workflow"]
        self.assertIsNone(state.result)
        self.assertIsNone(state.report)
        self.assertIsNone(state.acknowledgement)

    def test_provenance_fields_link_to_engine_and_source_rows(self):
        app = self.choose_synthetic(self.start())
        self.validate(app)
        self.run_confirmed(app)
        result = app.session_state["upload_workflow"].result
        entries = [item.value for item in app.dataframe if "Provenance field" in item.value.columns]
        self.assertEqual(len(entries), 3)
        for table in entries:
            for path, unit in zip(table["Provenance field"], table["Unit"]):
                self.assertEqual(unit, result.provenance[path].unit or "—")
        trace = next(box for box in app.selectbox if box.key.endswith("_0_trace"))
        trace.select("/buildings/0/b0_mwh_a/existing").run()
        self.assertIn("/buildings/0/b0_mwh_a/existing", _values(app.code))
        self.assertTrue(any("estimate_building" in value for value in _values(app.text)))
        self.assertTrue(any("Source SHA-256" in item.value.columns for item in app.dataframe))

    def test_stage_safe_names_cleanup_on_failure_and_ui_reset(self):
        payload = {"buildings": Upload(r"C:\private\bad.csv", b"csv")}
        with self.assertRaises(RuntimeError):
            with stage_uploads(payload, {}) as staged:
                self.assertEqual({entry.name for entry in staged.iterdir()}, {"dataset_manifest.json", "buildings.csv"})
                raise RuntimeError("forced validation failure")
        self.assertFalse(staged.exists())
        self.assertNotIn(str(Path(tempfile.gettempdir())), str(payload["buildings"].data))
        app = self.choose_synthetic(self.start())
        self.validate(app)
        self.run_confirmed(app)
        _button(app, "Reset upload").click().run()
        self.assert_state(app, State.EMPTY)
        self.assertFalse(any(uploader.value for uploader in app.file_uploader))

    def test_no_outgoing_http_during_local_execution(self):
        app = self.choose_synthetic(self.start())
        with patch("requests.sessions.Session.request", side_effect=AssertionError("External HTTP")):
            self.validate(app)
            self.run_confirmed(app)

    def test_warning_free_subset_still_requires_an_explicit_run(self):
        app = self.choose_synthetic(self.start(), ("buildings", "reference_intensities", "evidence_points"))
        buildings = b"\n".join((FIXTURE / "buildings.csv").read_bytes().splitlines()[:3]) + b"\n"
        app.file_uploader(key=PREFIX + "buildings").set_value(("subset.csv", buildings, "text/csv")).run()
        self.validate(app)
        self.assert_state(app, State.READY_TO_RUN)
        self.assertIsNone(app.session_state["upload_workflow"].result)
        self.assertFalse(any("Acknowledge warnings" in button.label for button in app.button))
        _button(app, "Run calculations").click().run()
        self.assert_state(app, State.RUN_COMPLETE)
        self.assertEqual(app.session_state["upload_workflow"].result.status_counts["missing_floor"], 0)

    def test_workload_limit_blocks_before_the_engine_simulator(self):
        app = self.choose_synthetic(self.start())
        from product_app.ingestion import PrototypeLimits

        with patch.object(upload_app, "LIMITS", PrototypeLimits(3, 200, 128, 1000)), patch(
            "product_app.ingestion.engine_bridge.simulate", side_effect=AssertionError("Exceeded limit")
        ):
            self.validate(app)
        self.assert_state(app, State.VALIDATED)
        self.assertIn("PROTOTYPE_WORKLOAD_LIMIT", {issue.code for issue in app.session_state["upload_workflow"].report.issues})
        self.assertTrue(_button(app, "Run calculations").disabled)

    def test_current_rectangle_map_and_exports_clear_when_input_changes(self):
        app = self.choose_synthetic(self.start())
        self.validate(app)
        self.run_confirmed(app)
        workflow = app.session_state["upload_workflow"]
        self.assertEqual(set(workflow.rectangle_bounds), {row["building_id"] for row in workflow.result.buildings})
        self.assertEqual(len(app.get("download_button")), 4)
        next(widget for widget in app.number_input if widget.label == "Seed").set_value(29).run()
        self.assert_state(app, State.EMPTY)
        self.assertIsNone(workflow.rectangle_bounds)
        self.assertIsNone(workflow.snapshot)
        self.assertEqual(len(app.get("download_button")), 1)

    def test_explicit_transition_guards(self):
        workflow = Workflow()
        with self.assertRaises(ValueError):
            workflow.acknowledge()
        with self.assertRaises(ValueError):
            workflow.complete(None)
