from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from fassaar_engine import translate_report as engine
from fassaar.fassaar_jobs import arguments, list_lexicons, lookup_word, public_config, rebuild_index, run_jobs


class DesktopJobsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="fassaar-jobs-")
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        config, lexicon, frequencies = (root / name for name in ("config.yml", "lexicon.sqlite", "ranks.txt"))
        config.write_text(
            "LLM:\n  model: test-model\nOpenAI:\n  model: test-openai\n  api_key: yaml-secret\n",
            encoding="utf-8",
        )
        frequencies.write_text("كتاب\n", encoding="utf-8")
        with closing(sqlite3.connect(lexicon)) as connection, connection:
            connection.executescript("""
                CREATE TABLE lexicons (id INTEGER, slug TEXT, name TEXT);
                CREATE TABLE roots (id INTEGER, lexicon_id INTEGER, root_text TEXT);
                CREATE TABLE entries (id INTEGER, lexicon_id INTEGER, root_id INTEGER,
                    headword TEXT, entry_type TEXT, position INTEGER);
                CREATE TABLE senses (id INTEGER, entry_id INTEGER, position INTEGER);
                CREATE TABLE meanings (id INTEGER, sense_id INTEGER, meaning_text TEXT, position INTEGER);
                CREATE TABLE sense_references (id INTEGER, sense_id INTEGER, reference_text TEXT, position INTEGER);
                INSERT INTO lexicons VALUES (1, 'sample', 'Sample dictionary');
                INSERT INTO roots VALUES (1, 1, 'كتب');
                INSERT INTO entries VALUES (1, 1, 1, 'كِتَابٌ', '', 1);
                INSERT INTO senses VALUES (1, 1, 1);
                INSERT INTO meanings VALUES (1, 1, 'A book.', 1);
            """)
        self.options = dict(config=str(config), lexicon_db=str(lexicon), lexicon_index=str(root / "index.sqlite"),
                            frequency_list=str(frequencies))

    def test_public_config_redacts_both_providers(self):
        options = dict(self.options, definitions_provider="OpenAI")
        settings = public_config(options)
        self.assertEqual(settings["provider"], "ollama")
        self.assertEqual(settings["definition_translation_settings"]["provider"], "openai")
        self.assertNotIn("yaml-secret", json.dumps(settings))
        self.assertNotIn("api_key", json.dumps(settings))

    def test_lookup_and_rebuild_use_the_configured_lexicon(self):
        expected = [{"id": 1, "slug": "sample", "name": "Sample dictionary"}]
        self.assertEqual(list_lexicons(self.options), expected)
        self.assertEqual(rebuild_index(self.options), Path(self.options["lexicon_index"]))
        result = lookup_word(dict(self.options, lexicons=["sample"]), "الكتاب")
        self.assertEqual([block["definition"] for block in result["blocks"]], ["A book."])

    def test_rejects_conflicting_options(self):
        with self.assertRaises(ValueError):
            arguments(dict(self.options, json_mode="prompt"))
        with self.assertRaises(ValueError):
            arguments(dict(self.options, lexicon_index=self.options["lexicon_db"]))
        with self.assertRaises(ValueError):
            arguments(dict(self.options, workers=62))

    def test_spawned_batch_prepares_real_reports_and_isolates_failed_input(self):
        results = {}
        run_jobs(
            [(1, "الكتاب"), (2, ""), (3, "كتاب")], dict(self.options, workers=2),
            rules="Keep the original layout", prepare_only=True,
            on_result=lambda ident, report, error: results.update({ident: (report, error)}),
            on_status=lambda status: None, stop_event=Event(),
        )
        self.assertEqual(set(results), {1, 2, 3})
        self.assertEqual(results[1][0]["status"], "prepared")
        self.assertIn("Keep the original layout", str(results[1][0]["prompt"]))
        self.assertEqual(results[3][0]["status"], "prepared")
        self.assertIsNone(results[2][0])
        self.assertIn("empty", results[2][1])

    def test_translation_keeps_notes_and_uses_independent_definition_model(self):
        results = []
        replies = [
            {"text": "Le livre[m-1].", "request": {}},
            {"text": "Un livre.", "request": {}},
        ]
        with patch.object(engine, "generate", side_effect=replies) as generate:
            run_jobs(
                [(1, "الكتاب")], dict(self.options, definitions_model="definition-model"),
                rules="", prepare_only=False,
                on_result=lambda ident, report, error: results.append((report, error)),
                on_status=lambda status: None, stop_event=Event(),
            )
        report, error = results[0]
        self.assertIsNone(error)
        self.assertEqual(report["translation"], "Le livre.")
        self.assertEqual(report["notes"][0]["citations"][0]["reference"], "m-1")
        self.assertEqual(report["definition_translations"][0]["text"], "Un livre.")
        self.assertEqual([call.args[0]["model"] for call in generate.call_args_list], ["test-model", "definition-model"])

    def test_provider_error_masks_credentials_before_notifying_ui(self):
        results = []
        with patch.dict("os.environ", {"OPENAI_API_KEY": "secret-for-this-test"}):
            with patch.object(engine, "generate", side_effect=ValueError("Failure with secret-for-this-test")):
                run_jobs(
                    [(1, "الكتاب")], dict(self.options, provider="openai"),
                    rules="", prepare_only=False,
                    on_result=lambda ident, report, error: results.append((report, error)),
                    on_status=lambda status: None, stop_event=Event(),
                )
        self.assertEqual(results, [(None, "Failure with [redacted]")])

    def test_cancel_stops_refill_after_in_flight_report(self):
        results = []
        stop = Event()

        def finish(ident, report, error):
            results.append((ident, report, error))
            stop.set()

        run_jobs(
            [(1, "الكتاب"), (2, "كتاب"), (3, "الكتاب")], dict(self.options, workers=1),
            rules="", prepare_only=True, on_result=finish,
            on_status=lambda status: None, stop_event=stop,
        )
        self.assertEqual([ident for ident, _, _ in results], [1])
        self.assertEqual(results[0][1]["status"], "prepared")
        self.assertIsNone(results[0][2])
