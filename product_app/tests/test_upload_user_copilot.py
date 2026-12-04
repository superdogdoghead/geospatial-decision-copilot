"""Check the Upload Own Data Copilot at its Streamlit entry point."""
import unittest

from product_app.tests import test_upload_app as workbench


class UploadUserCopilotTests(unittest.TestCase):
    def prepare(self):
        helpers = workbench.UploadWorkbenchTests()
        return helpers, helpers.choose_synthetic(helpers.start())

    def ask(self, app, question):
        entry = app.text_input(key=workbench.PREFIX + "copilot_question")
        entry.set_value(question).run()
        workbench._button(app, "Ask offline Copilot").click().run()
        self.assertFalse(app.exception, workbench._values(app.exception))

    def test_selected_answer_refresh_and_mode_reset(self):
        helpers, app = self.prepare()
        helpers.validate(app)
        helpers.run_confirmed(app)
        self.ask(app, "What is Existing B0?")
        label = "The selected record's Existing B0 is 80.8 MWh/a."
        self.assertIn(label, workbench._values(app.text))
        selector = next(widget for widget in app.selectbox if widget.key.endswith("_building_result"))
        selector.select_index(5).run()
        self.assertNotIn(label, workbench._values(app.text))
        workbench._button(app, "Ask offline Copilot").click().run()
        self.assertIn("The selected record's Existing B0 is 0.0 MWh/a.", workbench._values(app.text))
        app.text_input(key=workbench.PREFIX + "copilot_question").set_value("What is Usual B1?").run()
        self.assertNotIn("The selected record's Existing B0 is 0.0 MWh/a.", workbench._values(app.text))
        app.selectbox(key="dataset_mode").select("Demo Dataset").run()
        self.assertFalse(any(widget.key == workbench.PREFIX + "copilot_question_ask" for widget in app.button))
        self.assertNotIn(label, workbench._values(app.text))

    def test_suggested_routes_ground_all_fixture_records(self):
        from product_app.upload_copilot import upload_suggestions
        from product_app.user_copilot import ask_user_copilot
        from product_app.user_copilot_session import capture_view
        from product_app.copilot_evidence import user_citations

        helpers, app = self.prepare()
        helpers.validate(app)
        helpers.run_confirmed(app)
        workflow = app.session_state["upload_workflow"]
        for row in workflow.result.buildings:
            view = capture_view(workflow.dataset_id, workflow.state.value, report=workflow.report,
                                acknowledgement=workflow.acknowledgement, snapshot=workflow.snapshot,
                                building=row["building_id"])
            workflow.copilot.observe(view)
            for scenario in ("existing", "usual", "advanced"):
                for _, question in upload_suggestions(view, scenario):
                    with self.subTest(record=row["building_id"], scenario=scenario, question=question):
                        self.assertTrue(ask_user_copilot(workflow.copilot, question))
                        response = workflow.copilot.current(view)
                        self.assertIn(response["response_status"], {"supported", "missing_evidence", "partial"})
                        self.assertTrue(user_citations(response, view))

    def test_guided_scenario_lineage_and_revision_invalidation(self):
        helpers, app = self.prepare()
        helpers.validate(app)
        helpers.run_confirmed(app)
        workflow = app.session_state["upload_workflow"]
        data = workflow.snapshot.to_dict()
        self.assertIn("Evidence Snapshot 2.0.0", workbench._values(app.caption))
        self.assertIn(f"Input revision · {data['input_revision']}", workbench._values(app.text))
        self.assertIn(f"Run ID · {data['run_id']}", workbench._values(app.text))
        workbench._button(app, "Explain Existing B0").click().run()
        field = "/buildings/0/b0_mwh_a/existing"
        evidence = next(frame.value.set_index("Snapshot field") for frame in app.dataframe
                        if "Evidence reference" in frame.value.columns)
        self.assertEqual(evidence.loc[field, "Value"], str(data["buildings"][0]["b0_mwh_a"]["existing"]))
        self.assertEqual(evidence.loc[field, "Unit"], "MWh/a")
        self.assertEqual(evidence.loc[field, "Source"], data["provenance"][field]["engine_ref"])
        scenario = next(widget for widget in app.selectbox if widget.label == "Heat-demand scenario")
        scenario.select("usual").run()
        self.assertNotIn("Supported answer", workbench._values(app.caption))
        workbench._button(app, "Explain aggregate B2 · Usual").click().run()
        evidence = next(frame.value.set_index("Snapshot field") for frame in app.dataframe
                        if "Evidence reference" in frame.value.columns)
        for setting in ("independent", "grouped_500m"):
            for field in ("mean_gwh_a", "p05_gwh_a", "p95_gwh_a"):
                path = f"/b2/{setting}/scenarios/usual/{field}"
                self.assertEqual(evidence.loc[path, "Value"], str(data["b2"][setting]["scenarios"]["usual"][field]))
                self.assertEqual(evidence.loc[path, "Unit"], "GWh/a")
        seed = next(widget for widget in app.number_input if widget.label == "Seed")
        seed.set_value(29).run()
        self.assertIsNone(workflow.snapshot)
        self.assertNotIn("Supported answer", workbench._values(app.caption))
        self.assertEqual(len(app.get("download_button")), 1)

    def test_blocked_upload_uses_only_the_approved_issue(self):
        helpers, app = self.prepare()
        file = workbench.FIXTURE / "reference_intensities.csv"
        altered = b"".join(row for row in file.read_bytes().splitlines(keepends=True)
                           if not row.startswith(b"older_test,compact_test,"))
        app.file_uploader(key=workbench.PREFIX + "reference_intensities").set_value(
            ("reference_intensities.csv", altered, "text/csv")
        ).run()
        helpers.validate(app)
        helpers.assert_state(app, workbench.State.VALIDATED)
        self.ask(app, "Which validation problem blocks this upload?")
        self.assertIn("The upload is blocked because a required baseline intensity pair is missing.",
                      workbench._values(app.text))
        workflow = app.session_state["upload_workflow"]
        self.assertIsNone(workflow.snapshot)
        self.assertIsNone(workflow.result)
        self.assertTrue(workbench._button(app, "Run calculations").disabled)
