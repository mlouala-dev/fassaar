import json
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from fassaar.fassaar_jobs import default_options
from fassaar.widgets.fassaar_dialogs import FassaarOptionsDialog, export_report, export_reports, load_report, open_report


def sample_report():
    return {
        "format_version": 2,
        "status": "completed",
        "source_text": "السَّلَامُ عَلَيْكُمْ",
        "target_language": "french",
        "settings": {"output_format": "text", "provider": "ollama", "model": "fixture"},
        "catalogue": {"blocks": [], "matches": [], "warnings": []},
        "model_response": {"text": "Que la paix soit avec vous."},
        "translation": "Que la paix soit avec vous.",
        "segments": [{"text": "Que la paix soit avec vous.", "note_ids": []}],
        "notes": [],
        "warnings": [],
    }


class OptionsDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_options_limit_reasoning_and_collect_selected_sources(self):
        initial = default_options()
        dialog = FassaarOptionsDialog(initial)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.options(), initial)
        fields = dialog.fields
        provider = fields["provider"]
        provider.setCurrentIndex(provider.findData("openai"))
        self.assertGreaterEqual(fields["thinking"].findData("xhigh"), 0)
        self.assertEqual(fields["thinking"].findData("on"), -1)
        self.assertFalse(fields["context_size"].isEnabled())
        fields["translate_definitions"].setChecked(False)
        self.assertFalse(fields["definitions_model"].isEnabled())

        requested = []
        dialog.lexicons_requested.connect(requested.append)
        dialog.load_lexicons_button.click()
        self.assertEqual(requested[0]["lexicon_db"], initial["lexicon_db"])
        dialog.set_lexicons([{"slug": "fixture", "name": "Test Source"}])
        dialog.lexicon_list.item(0).setCheckState(Qt.CheckState.Checked)
        self.assertEqual(dialog.options()["lexicons"], ["fixture"])
        fields["lemma"].setText("كتاب، الكتب, كتاب")
        self.assertEqual(dialog.options()["lemma"], ["كتاب", "الكتب"])


class ReportFileTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def test_full_html_and_json_revalidate_offline_and_showcase_opens(self):
        report = sample_report()
        full = export_report(report, self.directory / "full.html", showcase=False)
        exported_json = export_report(report, self.directory / "rapport.json")
        for path in (full, exported_json):
            replayed = load_report(path)
            self.assertEqual(replayed["translation"], report["translation"])
            self.assertTrue(replayed["revalidation"]["offline"])

        opened = []
        preview = open_report(report, self.directory, showcase=True, opener=opened.append)
        self.assertEqual(opened, [preview])
        self.assertIn('class="showcase"', preview.read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ValueError, "compact showcase"):
            load_report(preview)

    def test_prepared_report_opens_as_preview(self):
        report = sample_report()
        report.update(status="prepared", segments=[])
        report.pop("model_response")
        path = export_report(report, self.directory / "prepared.json")
        self.assertEqual(load_report(path)["status"], "prepared")

    def test_batch_outputs_do_not_overwrite_prior_reports_or_inputs(self):
        report = sample_report()
        existing = self.directory / "block.html"
        existing.write_text("previous file", encoding="utf-8")
        reserved = self.directory / "block-2.json"
        paths = export_reports([("block", report), ("block", report)], self.directory,
                               protected_paths=[existing, reserved])
        self.assertEqual([path.name for path in paths], ["block-3.html", "block-3.json", "block-4.html", "block-4.json"])
        self.assertEqual(existing.read_text(encoding="utf-8"), "previous file")
        self.assertFalse(reserved.exists())
        self.assertEqual(json.loads(paths[1].read_text(encoding="utf-8"))["source_text"], report["source_text"])
        with self.assertRaisesRegex(ValueError, "input file"):
            export_report(report, existing, protected_paths=[existing])
        with self.assertRaisesRegex(ValueError, "Invalid report name"):
            export_reports([("../escaped", report)], self.directory)


if __name__ == "__main__":
    unittest.main()
