"""Focused Gemini, privacy, local grounding and Streamlit regressions."""
from contextlib import closing, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from product_app import gemini_panel, gemini_remaining_evals as remaining
from product_app.copilot_evidence import user_citations
from product_app.gemini_pilot_ledger import PilotLedger, expected_selector
from product_app.gemini_pilot_telemetry import CASE_QUESTIONS, PilotTelemetry
from product_app.gemini_planner import GeminiHTTPResponse, GeminiPlanner, GeminiPlannerError
from product_app.gemini_workbench import BUNDLED_CSV, LiveCopilot, is_bundled_csv
from product_app.tests.test_gemini_planner import CapturingFakeTransport, DEMO_AUTH_KEY, response
from product_app.tests import test_upload_app as upload_tests
from product_app.tests.test_upload_app import _button, _values
from product_app.tests.test_user_copilot_evals import confirmed_view, fixture_run
from product_app.upload_workflow import FILE_LABELS, Upload
from product_app.user_copilot_planner import classify_question
from product_app.user_copilot_session import UserCopilotSession

PARAPHRASE = CASE_QUESTIONS["G-03"]
NEW_PARAPHRASE = "How much useful heat does this building need under the usual scenario?"


class GeminiWorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_data = fixture_run()

    def setUp(self):
        self.socket = patch("product_app.gemini_planner.http_client.HTTPSConnection",
                            side_effect=AssertionError("Unexpected external connection")).start()
        self.addCleanup(patch.stopall)
        self.addCleanup(self.socket.assert_not_called)
        self.view = confirmed_view(self.run_data, "001")
        self.session = UserCopilotSession()
        self.session.observe(self.view)
        self.transport = CapturingFakeTransport(response(expected_selector("G-03")))
        self.clock = 10
        self.live = LiveCopilot(GeminiPlanner(self.transport), self.session, clock=lambda: self.clock)

    def send(self, preview, **kwargs):
        options = {"digest": preview.request.digest, "consent": True, "bundled": True,
                   "api_key": DEMO_AUTH_KEY} | kwargs
        return self.live.confirm(preview, **options)

    def test_only_exact_bundled_files_qualify(self):
        uploads = {role: Upload(role + ".csv", (BUNDLED_CSV / (role + ".csv")).read_bytes()) for role in FILE_LABELS}
        self.assertTrue(is_bundled_csv(uploads, True, ()))
        self.assertFalse(is_bundled_csv(uploads, False, ()))
        self.assertFalse(is_bundled_csv(uploads, True, ("bad upload",)))
        self.assertFalse(is_bundled_csv(uploads | {"buildings": Upload("buildings.csv", uploads["buildings"].data + b"\n")},
                                        True, ()))
        with self.assertRaisesRegex(GeminiPlannerError, "scope_not_allowed"):
            self.live.prepare(PARAPHRASE, bundled=False)
        with self.assertRaisesRegex(GeminiPlannerError, "question_not_allowed"):
            self.live.prepare("My private building is 001", bundled=True)
        self.assertEqual(self.transport.requests, [])

    def test_paraphrase_routes_via_gemini_and_existing_grounding(self):
        self.assertEqual(classify_question(PARAPHRASE, "001").name, "refused")
        before = self.view.snapshot.to_dict()
        preview = self.live.prepare(PARAPHRASE, bundled=True)
        self.assertEqual(self.transport.requests, [])
        payload = json.loads(json.loads(preview.request.body)["input"])
        self.assertEqual(payload["question"], PARAPHRASE)
        for field in ("snapshot", "building_id", "dataset_id", "run_id", "coordinates", "input_revision"):
            self.assertNotIn(field, payload)
        outcome = self.send(preview)
        self.assertEqual(outcome.status, "grounded")
        self.assertEqual(self.transport.requests, [preview.request])
        self.assertEqual(outcome.execution.selectors, expected_selector("G-03"))
        diagnostic = outcome.diagnostics(expected_selector=expected_selector("G-03"))
        self.assertEqual((diagnostic["selector_comparison"], diagnostic["evidence_grounding"]), ("MATCH", "PASS"))
        self.assertEqual(diagnostic["canonical_selector"]["scenarios"], ("existing",))
        answer = self.session.current(self.view)
        self.assertEqual(answer["intent"], "evidence_risk")
        self.assertTrue(user_citations(answer, self.view))
        self.assertEqual(before, self.view.snapshot.to_dict())
        self.assertEqual(self.send(preview).status, "not_approved")

    def test_unseen_paraphrase_reaches_provider_and_resolves_named_scenario(self):
        self.assertNotIn(NEW_PARAPHRASE, CASE_QUESTIONS.values())
        self.assertEqual(classify_question(NEW_PARAPHRASE, "001").name, "refused")
        plan = {"intent": "selected_building", "scope": "current_building",
                "scenarios": ["usual"], "template_category": "selected_values"}
        self.transport.reply = response(plan)
        preview = self.live.prepare(NEW_PARAPHRASE, bundled=True)
        self.assertEqual(json.loads(json.loads(preview.request.body)["input"])["question"], NEW_PARAPHRASE)
        self.assertFalse(self.transport.requests)
        result = self.send(preview)
        self.assertEqual(self.transport.requests, [preview.request])
        self.assertEqual(result.status, "grounded")
        answer = self.session.current(self.view)
        citations = user_citations(answer, self.view)
        expected = self.view.snapshot.to_dict()["buildings"][0]["b0_mwh_a"]["usual"]
        self.assertTrue(any(c.value == expected and c.unit == "MWh/a" and c.scenario == "usual" for c in citations))
        self.assertEqual(result.execution.telemetry.to_dict()["case_id"], "LIVE")

    def test_private_input_is_rejected_without_transport(self):
        for text in ("Contact demo@example.invalid", "Reach me at +49 123 456 789.",
                     "Show record 012", "Where is 54.1234, 9.3456?", "Read C:\\local\\demo.csv",
                     "Use API key: synthetic", "Inspect https://example.invalid/", "Delete the result"):
            with self.subTest(text=text):
                with self.assertRaisesRegex(GeminiPlannerError, "question_not_allowed"):
                    self.live.prepare(text, bundled=True)
        self.assertFalse(self.transport.requests)

    def test_unseen_unsupported_writing_is_interpreted_as_refusal(self):
        text = "Could you tell me what makes the sky blue?"
        self.transport.reply = response({"intent": None, "scope": None, "scenarios": [],
                                         "template_category": "unsupported"})
        outcome = self.send(self.live.prepare(text, bundled=True))
        self.assertEqual(outcome.status, "unsupported")
        self.assertEqual(outcome.diagnostics()["evidence_grounding"], "NOT_RUN")
        self.assertEqual(len(self.transport.requests), 1)
        self.assertEqual(self.session.current(self.view)["response_status"], "refused")

    def test_aggregate_b2_values_reuse_existing_metrics_and_units(self):
        text = "What is the grouped average B2 across this dataset?"
        self.transport.reply = response({"intent": "aggregate_b2", "scope": "dataset", "scenarios": [],
                                         "template_category": "b2_values"})
        outcome = self.send(self.live.prepare(text, bundled=True))
        self.assertEqual(outcome.status, "grounded")
        answer = self.session.current(self.view)
        self.assertTrue(any(c.unit == "GWh/a" and c.setting == "grouped_500m" for c in user_citations(answer, self.view)))

    def test_consent_digest_timeout_and_stale_selection_prevent_dispatch(self):
        for invalid in ({"consent": False}, {"digest": "forged"}, {"bundled": False}):
            self.assertEqual(self.send(self.live.prepare(PARAPHRASE, bundled=True), **invalid).status, "not_approved")
        preview = self.live.prepare(PARAPHRASE, bundled=True)
        self.clock = preview.expires
        self.assertEqual(self.send(preview).status, "not_approved")
        preview = self.live.prepare(PARAPHRASE, bundled=True)
        self.session.observe(confirmed_view(self.run_data, "002"))
        self.assertEqual(self.send(preview).status, "stale")
        self.assertFalse(self.transport.requests)

    def test_stale_response_is_discarded_after_dispatch(self):
        preview = self.live.prepare(PARAPHRASE, bundled=True)

        def finish(_request, *, api_key):
            self.session.observe(confirmed_view(self.run_data, "002"))
            return response(expected_selector("G-03"))

        with patch.object(self.transport, "send", side_effect=finish):
            self.assertEqual(self.send(preview).status, "stale")
        self.assertIsNone(self.session.current(self.view))

    def test_provider_and_selector_failures_do_not_render_or_retry(self):
        cases = [
            (GeminiHTTPResponse(401, b""), "authentication"),
            (GeminiHTTPResponse(429, b""), "quota"),
            (GeminiHTTPResponse(503, b""), "http_error"),
            (TimeoutError(), "timeout"),
            (OSError(), "connection"),
            (GeminiHTTPResponse(200, b"{"), "schema"),
            (response(expected_selector("G-03") | {"scope": "dataset"}), "semantic"),
        ]
        for reply, status in cases:
            with self.subTest(status=status):
                transport = CapturingFakeTransport(reply)
                self.live = LiveCopilot(GeminiPlanner(transport), self.session)
                preview = self.live.prepare(PARAPHRASE, bundled=True)
                self.assertEqual(self.send(preview).status, status)
                self.assertEqual(self.send(preview).status, "not_approved")
                self.assertEqual(len(transport.requests), 1)
                self.assertIsNone(self.session.current(self.view))
        preview = self.live.prepare(PARAPHRASE, bundled=True)
        self.assertEqual(self.send(preview, api_key="invalid\nkey").status, "missing_or_invalid_key")
        self.assertEqual(len(transport.requests), 1)

    def test_rejected_model_output_never_opens_evidence(self):
        expected = expected_selector("G-03")
        actual = expected | {"scope": "dataset"}
        self.transport.reply = response(actual)
        preview = self.live.prepare(PARAPHRASE, bundled=True)
        with patch("product_app.gemini_workbench.execute_classified_question") as ground:
            rejected = self.send(preview)
            ground.assert_not_called()
        self.assertEqual(rejected.status, "semantic")
        self.assertFalse(rejected.published)
        diagnostic = rejected.diagnostics(expected_selector=expected)
        self.assertEqual(diagnostic["provider_selector"], actual)
        self.assertEqual(diagnostic["semantic_reason"], "intent_scope_mismatch")
        self.assertEqual(diagnostic["evidence_grounding"], "NOT_RUN")
        self.assertIsNone(self.session.current(self.view))

    def test_eval_previews_resume_after_g01_and_record_accuracy_separately(self):
        with TemporaryDirectory() as temporary:
            ledger_path = Path(temporary) / "ledger.json"
            output = Path(temporary) / "LIVE_GEMINI_EVAL_RESULTS.json"
            with closing(PilotLedger(ledger_path)) as ledger:
                ledger.begin("G-01", remaining._G01_DIGEST)
                ledger.finish("G-01", PilotTelemetry("G-01", http_status=200, interaction_status="completed",
                                                    latency_ms=1, validation_result="PASS"),
                              actual_selector=expected_selector("G-01"))
                accepted = ledger.results()[0]
            before = ledger_path.read_bytes()
            args = ["--ledger", str(ledger_path), "--output", str(output)]
            with redirect_stdout(StringIO()) as out, patch.object(GeminiPlanner, "for_https") as https:
                self.assertEqual(remaining.main(args), 0)
                https.assert_not_called()
            self.assertEqual(ledger_path.read_bytes(), before)
            self.assertEqual(out.getvalue().count("Expected selector:"), 7)
            self.assertNotIn("G-01 ·", out.getvalue())

            def complete(request, *, api_key):
                question = json.loads(json.loads(request.body)["input"])["question"]
                case = next(case for case, text in CASE_QUESTIONS.items() if text == question)
                return response(expected_selector(case if case != "G-03" else "G-01"))

            transport = CapturingFakeTransport(response())
            with redirect_stdout(StringIO()), patch.object(GeminiPlanner, "for_https", return_value=GeminiPlanner(transport)), (
                patch.object(remaining.sys.stdin, "isatty", return_value=True)
            ), patch.object(remaining.sys.stdout, "isatty", return_value=True), patch.object(
                remaining, "environ", {"GEMINI_API_KEY": DEMO_AUTH_KEY}
            ), patch("builtins.input", side_effect=["DECLINE"]):
                self.assertEqual(remaining.main([*args, "--dispatch", "--max-calls", "7"]), 2)
            self.assertFalse(transport.requests)

            def confirm(prompt):
                return prompt.removeprefix("Type ").removesuffix(": ")

            with redirect_stdout(StringIO()), patch.object(GeminiPlanner, "for_https", return_value=GeminiPlanner(transport)), (
                patch.object(remaining.sys.stdin, "isatty", return_value=True)
            ), patch.object(remaining.sys.stdout, "isatty", return_value=True), patch.object(
                remaining, "environ", {"GEMINI_API_KEY": DEMO_AUTH_KEY}
            ), patch("builtins.input", side_effect=confirm), patch.object(transport, "send", side_effect=complete) as send:
                self.assertEqual(remaining.main([*args, "--dispatch", "--max-calls", "7"]), 1)
                self.assertEqual(send.call_count, 7)
            actual_run = remaining._accepted_run(ledger_path)
            self.assertEqual(actual_run[0], accepted)
            results = json.loads(output.read_bytes())["cases"]
            self.assertEqual((results[2]["execution_state"], results[2]["accuracy_result"]), ("PASS", "MISMATCH"))
            self.assertEqual(results[2]["schema_validation"], "PASS")
            self.assertFalse(remaining._preview(actual_run))


class GeminiStreamlitTests(unittest.TestCase):
    def completed_app(self):
        harness = upload_tests.UploadWorkbenchTests()
        app = harness.choose_synthetic(harness.start())
        harness.validate(app)
        harness.run_confirmed(app)
        return app

    def test_offline_defaults_and_live_503_recovers_only_on_explicit_action(self):
        transport = CapturingFakeTransport(GeminiHTTPResponse(503, b""))
        with patch.object(gemini_panel, "environ", {}), patch.object(
            GeminiPlanner, "for_https", side_effect=lambda **config: GeminiPlanner(transport, **config)
        ):
            app = self.completed_app()
            mode = "upload_0_copilot_mode"
            self.assertEqual(app.radio(key=mode).value, "Offline Mode")
            _button(app, "Explain Existing B0").click().run()
            self.assertTrue(any("MWh/a" in text for text in _values(app.text)))
            self.assertFalse(transport.requests)
            app.radio(key=mode).set_value("Gemini AI Mode").run()
            self.assertIn("Credential · Missing", " ".join(_values(app.caption)))
            with patch.object(gemini_panel, "environ", {"GEMINI_API_KEY": DEMO_AUTH_KEY}):
                _button(app, "Preview Gemini request").click().run()
                self.assertTrue(_button(app, "Send one request to Gemini").disabled)
                next(box for box in app.checkbox if box.label.startswith("I confirm Free Tier")).check().run()
                _button(app, "Send one request to Gemini").click().run()
            self.assertEqual(len(transport.requests), 1)
            self.assertIn("HTTP · 503", _values(app.text))
            self.assertNotIn("Answer source · Offline fallback", _values(app.caption))
            _button(app, "Ask offline instead").click().run()
            self.assertIn("Answer source · Offline fallback", _values(app.caption))
            self.assertIn("**Supported offline questions**", _values(app.markdown))
            self.assertIn("What is Existing B0?", _values(app.text))
            self.assertIn("Compare Existing, Usual and Advanced B0.", _values(app.text))
            self.assertEqual(len(transport.requests), 1)
            next(box for box in app.selectbox if box.label == "Heat-demand scenario").select("usual").run()
            self.assertNotIn("HTTP · 503", _values(app.text))
            self.assertNotIn("Answer source · Offline fallback", _values(app.caption))

    def test_validated_gemini_answer_and_building_workflow_invalidation(self):
        model = "gemini-3.5-flash-lite"
        plan = {"intent": "selected_building", "scope": "current_building",
                "scenarios": ["usual"], "template_category": "selected_values"}
        transport = CapturingFakeTransport(response(plan, model=model))
        with patch.object(gemini_panel, "environ", {"GEMINI_API_KEY": DEMO_AUTH_KEY, "GEMINI_MODEL": model}), patch.object(
            GeminiPlanner, "for_https", side_effect=lambda **config: GeminiPlanner(transport, **config)
        ):
            app = self.completed_app()
            app.radio(key="upload_0_copilot_mode").set_value("Gemini AI Mode").run()
            self.assertIn(f"Provider · Google Gemini API  |  Model · {model}", _values(app.text))
            next(field for field in app.text_input if field.label == "Synthetic question for Gemini").set_value(NEW_PARAPHRASE).run()
            _button(app, "Preview Gemini request").click().run()
            next(box for box in app.checkbox if box.label.startswith("I confirm Free Tier")).check().run()
            _button(app, "Send one request to Gemini").click().run()
            self.assertIn("Answer source · Gemini interpretation", _values(app.caption))
            self.assertTrue(any("grounded locally" in text for text in _values(app.success)))
            self.assertNotIn(DEMO_AUTH_KEY, " ".join(_values(app.text)))
            next(widget for widget in app.selectbox if widget.label == "Building").select(1).run()
            self.assertNotIn("Answer source · Gemini interpretation", _values(app.caption))
            app.selectbox(key="dataset_mode").select("Real Geometry Audit").run()
            self.assertFalse(any("Gemini" in item.label for item in app.button))
            self.assertEqual(len(transport.requests), 1)
            body = json.loads(transport.requests[0].body)
            self.assertEqual(body["model"], model)
            self.assertEqual(json.loads(body["input"])["question"], NEW_PARAPHRASE)


if __name__ == "__main__":
    unittest.main()
