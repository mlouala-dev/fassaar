import json
import os
import unittest
from threading import Event
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication
from test_fassaar_jobs import DesktopJobsTests as _Fixtures
from fassaar.widgets.fassaar_dialogs import FassaarOptionsDialog
from fassaar.widgets.fassaar_setup import Setup
from fassaar import fassaar_jobs as jobs
from fassaar_engine.report_v2 import providers, codex_cli
from fassaar_engine.report_v2.codex import Pending, translate
from fassaar_engine.quran_context import references


class Upgrade(unittest.TestCase):
    setUp = _Fixtures.setUp

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_setup_levels_and_routes(self):
        wizard = Setup(jobs.default_options())
        self.assertEqual(wizard.selection()[:3], ("morphology", "cpu", "off"))
        wizard.level.setCurrentIndex(wizard.level.findData("semantic"))
        self.assertTrue(wizard.device.isEnabled())
        wizard.route.setCurrentIndex(wizard.route.findData("ollama_cloud"))
        self.assertIn("OLLAMA_API_KEY", wizard.privacy.text())
        dialog = FassaarOptionsDialog(dict(provider="codex", screen_provider="ollama_local",
                                            codex_fast=True, batch_size=8))
        self.assertTrue(dialog.fields["codex_fast"].isEnabled())
        self.assertEqual(jobs.arguments(dialog.options()).batch_size, 8)
        self.assertEqual(dialog.options()["screen_provider"], "ollama_local")
        self.assertEqual(dialog.fields["thinking"].findData("on"), -1)

    def test_local_is_explicit_and_credentials_cannot_follow(self):
        with patch.dict(os.environ, OLLAMA_HOST="https://ollama.com", OLLAMA_API_KEY="secret"):
            settings = jobs.engine.report_settings(jobs.arguments(dict(
                self.options, provider="ollama_local", model="gemma4:31b")))
            url, headers, _ = providers.build_request(settings, [])
            self.assertEqual(url, "http://127.0.0.1:11434/api/chat")
            self.assertEqual(headers, {})
            for tag in ("tag:cloud", "gemma4:31b-cloud"):
                with self.assertRaises(ValueError):
                    jobs.engine.report_settings(jobs.arguments(dict(
                        self.options, provider="ollama_local", model=tag)))
            cloud = jobs.engine.report_settings(jobs.arguments(dict(
                self.options, provider="ollama_cloud", model="gemma4:31b")))
            self.assertEqual(providers.build_request(cloud, [])[0], "https://ollama.com/api/chat")

    def test_quran_without_hujja(self):
        result = references("الحمد لله رب العالمين", "french", [
            dict(segments=[(0, 20)], refs=[dict(surah=1, ayah=2, complete=True)])])
        verse = result[0]["verses"][0]
        self.assertEqual((verse["surah"], verse["ayah"]), (1, 2))
        self.assertTrue(verse["arabic"])
        self.assertNotIn("edition", verse)
        self.assertNotIn("translation", verse)

    def batch(self, **kw):
        output = {}
        jobs.run_jobs([(10, "كتاب"), (20, "الكتاب")], dict(
            self.options, batch_size=2, translate_definitions=False, **kw),
            rules="", prepare_only=False, on_result=lambda ident, r, exc: output.update({ident:(r,exc)}),
            on_status=lambda s: None, stop_event=Event())
        self.assertEqual(set(output), {10, 20})
        return output

    def test_codex_h_fast_grouped_and_isolated(self):
        with patch.object(codex_cli, "_codex", return_value=json.dumps(
                dict(R1="Le livre[m-1].", R2="Livre[m-345]."))) as cli:
            results = self.batch(provider="codex", codex_fast=True)
        self.assertEqual(cli.call_count, 1)
        self.assertTrue(cli.call_args.args[0].codex_fast)
        self.assertEqual(cli.call_args.args[0].reasoning_effort, "medium")
        self.assertIsNone(results[10][1])
        self.assertEqual(results[10][0]["prompt"]["profile"], "H")
        self.assertEqual(results[10][0]["translation"], "Le livre.")
        self.assertIn("outside", results[20][1])

    def test_cloud_b_with_local_screen(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,
                FASSAAR_PRESELECTION_CACHE=str(Path(tmp)/'test.sqlite')), patch(
                "fassaar_engine.report_v2.preselection.generate",
                return_value={"text": '{"m-1":["1"]}'}) as screen, patch.object(
                providers, "generate", return_value=dict(text='{"R2":"Le livre.","R1":"Livre."}')) as model:
            results = self.batch(provider="ollama_cloud", model="deepseek-v4.1-flash:1214",
                                 screen_provider="ollama_local", screen_model="gemma4:31b")
        self.assertEqual(screen.call_args.args[0]["route"], "ollama_local")
        self.assertEqual(model.call_args.args[0]["route"], "ollama_cloud")
        self.assertEqual(model.call_count, 1)
        self.assertIsNone(results[10][1])
        self.assertEqual(results[10][0]["prompt"]["profile"], "B")
        self.assertEqual(results[10][0]["translation"], "Livre.")

    @patch.dict(os.environ, FASSAAR_PRESELECTION_CACHE="off")
    def test_openai_screen_and_no_network_preview(self):
        with patch("fassaar_engine.report_v2.preselection.generate",
                   return_value=dict(text='{"m-1":[]}')) as screen, patch.object(
                   jobs.engine, "generate", return_value=dict(text="Livre.", request={})) as model:
            for preview in (True, False):
                got = []
                jobs.run_jobs([(1, "كتاب")], dict(self.options, provider="ollama_local", model="gemma4:31b",
                    screen_provider="openai", screen_model="test-openai", translate_definitions=False),
                    rules="", prepare_only=preview, on_result=lambda *r:got.append(r),
                    on_status=lambda s:None, stop_event=Event())
                self.assertIsNone(got[0][2])
                if preview:
                    screen.assert_not_called()
                    model.assert_not_called()
            self.assertEqual(screen.call_args.args[0]["provider"], "openai")
            self.assertNotIn("yaml-secret", str(got))

    def test_batch_does_not_accept_duplicate_keys(self):
        settings = jobs.engine.report_settings(jobs.arguments(dict(self.options,provider="codex")))
        with patch.object(codex_cli, "_codex", return_value='{"R1":"a","R1":"b"}'):
            item = Pending([{"content":"translate"},{"content":"example"}],set(),lambda x:x)
            self.assertIsInstance(next(translate(settings,[item])), ValueError)


del _Fixtures
