"""Offline composition: real SQLite/index/retrieval through an HTTP boundary."""

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import httpx
import yaml

from fassaar_engine import translate_report
from fassaar_engine.report_v2 import providers
from fassaar_engine.report_v2.pipeline import RESPONSE_SCHEMA


SOURCE = "الكتاب"
DEFINITION = "A book.  Preserve this original whitespace.\n"
TRANSLATION = "Le livre, assurément.\n"
TRANSLATED_DEFINITION = "Un livre. Conserver cet espacement d'origine."


class ReportCliEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="report-e2e-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.db = self.root / "lexicon.sqlite"
        self.index = self.root / "search.sqlite"
        self.config = self.root / "config.yml"
        self.frequency = self.root / "freqlist.txt"
        self.html = self.root / "report.html"
        self.report = self.root / "report.json"
        self.config.write_text(yaml.safe_dump({
            "LLM": {"model": "ollama-e2e", "timeout": 5},
            "OpenAI": {"api_key": "e2e-yaml-secret", "model": "openai-e2e", "reasoning": "high"},
            "General": {"target_language": "french"},
        }), encoding="utf-8")
        self.frequency.write_text("الله\nكتاب\n", encoding="utf-8")
        with contextlib.closing(sqlite3.connect(self.db)) as connection:
            connection.executescript("""
                PRAGMA user_version=3;
                CREATE TABLE lexicons(id INTEGER,slug TEXT,name TEXT,description TEXT);
                CREATE TABLE roots(id INTEGER,lexicon_id INTEGER,root_text TEXT);
                CREATE TABLE entries(id INTEGER,lexicon_id INTEGER,root_id INTEGER,
                    headword TEXT,entry_type TEXT,position INTEGER);
                CREATE TABLE senses(id INTEGER,entry_id INTEGER,position INTEGER);
                CREATE TABLE meanings(id INTEGER,sense_id INTEGER,meaning_text TEXT,position INTEGER);
                CREATE TABLE sense_references(id INTEGER,sense_id INTEGER,reference_text TEXT,position INTEGER);
                CREATE TABLE article_terms(entry_id INTEGER,role TEXT);
                CREATE TABLE source_sense_units(sense_id INTEGER,unit_kind TEXT,
                    extraction_method TEXT,extraction_metadata_json TEXT,source_book_id INTEGER,article_id INTEGER);
                CREATE TABLE book_articles(id INTEGER,heading TEXT,article_text TEXT);
                CREATE TABLE sense_source_rows(sense_id INTEGER,source_row_id INTEGER,position INTEGER);
                CREATE TABLE book_rows(id INTEGER,source_book_id INTEGER,source_rowid INTEGER,
                    page INTEGER,idx INTEGER,row_kind TEXT,content BLOB);
                INSERT INTO lexicons VALUES(1,'e2e','E2E dictionary','');
                INSERT INTO roots VALUES(1,1,'كتب');
                INSERT INTO entries VALUES(1,1,1,'كِتَابٌ','',1);
                INSERT INTO senses VALUES(1,1,1);
            """)
            connection.execute("INSERT INTO meanings VALUES(1,1,?,1)", (DEFINITION,))
            connection.commit()
        self.original_db_hash = hashlib.sha256(self.db.read_bytes()).hexdigest()
        self.model_result = {"translation": TRANSLATION,
                             "annotations": [{"term_id": "t1", "target_text": "livre", "occurrence": 1,
                                              "references": ["m-1"]}], "uncertainties": []}
        self.requests = []
        self.model_text = None
        real_client = httpx.Client

        def respond(request):
            self.requests.append(request)
            self.assertEqual(request.method, "POST")
            payload = json.loads(request.content)
            messages = payload.get("input", payload.get("messages"))
            presented = messages[1]["content"]
            self.assertIsInstance(presented, str)
            self.assertIn(DEFINITION, presented)
            definition_request = 'Translate the entire supplied definition' in messages[0]['content']
            if not definition_request:
                self.assertIn(SOURCE, presented)
                self.assertIn('[m-1]', presented)
            self.assertNotIn('"source_text":', presented)
            self.assertNotIn('"terms":', presented)
            text = self.model_text if self.model_text is not None else json.dumps(self.model_result, ensure_ascii=False)
            if definition_request:
                self.assertNotIn('format', payload)
                self.assertNotIn('text', payload)
                text = TRANSLATED_DEFINITION
            if request.url.host == "api.openai.com":
                body = {"model": "openai-e2e-returned", "status": "completed", "output": [
                    {"type": "message", "status": "completed", "content": [
                        {"type": "output_text", "text": text}]}], "usage": {"input_tokens": 100, "output_tokens": 20}}
            else:
                self.assertEqual(request.url.host, "ollama.e2e.invalid")
                body = {"model": "ollama-e2e-returned", "done": True, "done_reason": "stop",
                        "message": {"content": text}, "prompt_eval_count": 100, "eval_count": 20}
            return httpx.Response(200, json=body)

        transport = httpx.MockTransport(respond)
        client_patch = patch.object(providers.httpx, "Client", side_effect=lambda **kwargs:
                                    real_client(transport=transport, **kwargs))
        client_patch.start()
        self.addCleanup(client_patch.stop)
        environment_patch = patch.dict(os.environ, {"OPENAI_API_KEY": "e2e-env-secret",
                                                    "OLLAMA_HOST": "http://ollama.e2e.invalid:11434"})
        environment_patch.start()
        self.addCleanup(environment_patch.stop)

    def run_cli(self, provider="openai", mode="schema", extra=()):
        flags = ["--text", SOURCE, "--config", str(self.config), "--lexicon-db", str(self.db),
                 "--lexicon-index", str(self.index), "--frequency-list", str(self.frequency),
                 "--html", str(self.html), "--json", str(self.report), "--provider", provider,
                 "--json-mode", mode, "--max-prompt-chars", "12000"] + list(extra)
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = translate_report.main(flags)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_real_pipeline_translates_cited_definition_and_keeps_clickable_postword_notes(self):
        for provider, mode in (("openai", "schema"), ("ollama", "schema"), ("ollama", "prompt")):
            with self.subTest(provider=provider, mode=mode):
                self.requests.clear()
                code, stdout, stderr = self.run_cli(provider, mode)
                self.assertEqual(code, 0, stderr)
                self.assertEqual(stdout, TRANSLATION + "\n")
                self.assertEqual(len(self.requests), 2)
                payload = json.loads(self.requests[0].content)
                messages = payload.get("input", payload.get("messages"))
                presented = messages[1]["content"]
                self.assertIn(SOURCE, presented)
                self.assertEqual('"occurrence"' in presented, mode == 'prompt')
                if provider == "openai":
                    self.assertEqual(payload["text"]["format"]["schema"], RESPONSE_SCHEMA)
                    self.assertEqual(self.requests[0].headers["authorization"], "Bearer e2e-env-secret")
                elif mode == "schema":
                    self.assertEqual(payload["format"], RESPONSE_SCHEMA)
                else:
                    self.assertNotIn("format", payload)
                    self.assertIn('"annotations"', presented)
                report_text = self.report.read_text(encoding="utf-8")
                report = json.loads(report_text)
                self.assertEqual(report["translation"], TRANSLATION)
                self.assertEqual(report["notes"][0]["source_word"], SOURCE)
                self.assertEqual(report["manifests"], {"retrieved": ["m-1"], "supplied": ["m-1"], "cited": ["m-1"]})
                self.assertEqual(report["catalogue"]["blocks"][0]["definition"], DEFINITION)
                self.assertEqual(report['definition_translations'][0]['text'], TRANSLATED_DEFINITION)
                self.assertEqual(report['definition_translations'][0]['lexicon_name'], 'E2E dictionary')
                self.assertEqual(report['definition_translations'][0]['reference'], 'm-1')
                self.assertEqual(report["contracts"]["output"], "fassaar.translation-output/1")
                html = self.html.read_text(encoding="utf-8")
                self.assertIn('href="#m-1"', html)
                self.assertIn('id="m-1"', html)
                self.assertIn(TRANSLATED_DEFINITION.replace("'", '&#x27;'), html)
                self.assertIn('>Le livre<a ', html)
                self.assertIn('[1]</a>, assurément.', html)
                self.assertLess(html.index('>Le livre<a '), html.index('<hr>'))
                for secret in ("e2e-env-secret", "e2e-yaml-secret"):
                    self.assertNotIn(secret, report_text + html + stdout + stderr)
                self.assertEqual(hashlib.sha256(self.db.read_bytes()).hexdigest(), self.original_db_hash)

    def test_prepare_only_makes_no_http_requests_and_reuses_local_index(self):
        for iteration in range(2):
            code, stdout, stderr = self.run_cli(extra=["--prepare-only"])
            self.assertEqual(code, 0, stderr)
            self.assertEqual(stdout, "")
            self.assertEqual(self.requests, [])
            report = json.loads(self.report.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "prepared")
            self.assertNotIn("model_response", report)
            self.assertEqual(report["manifests"]["cited"], [])
            self.assertEqual(report["catalogue"]["retrieval_manifest"]["index"]["cache_hit"], bool(iteration))
            self.assertTrue(self.index.is_file())
            if iteration:
                self.assertEqual(self.index.stat().st_mtime_ns, index_modified)
            index_modified = self.index.stat().st_mtime_ns
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).hexdigest(), self.original_db_hash)

    def test_strict_failed_anchor_never_overwrites_previous_outputs(self):
        self.html.write_text("previous HTML", encoding="utf-8")
        self.report.write_text("previous JSON", encoding="utf-8")
        self.model_result["annotations"][0]["target_text"] = "absent from translation"
        code, stdout, stderr = self.run_cli(extra=["--strict-citations"])
        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("target_text occurrence is absent", stderr)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.html.read_text(encoding="utf-8"), "previous HTML")
        self.assertEqual(self.report.read_text(encoding="utf-8"), "previous JSON")

    def test_default_natural_text_and_definitions_use_no_json_grammar(self):
        self.model_text = 'Le livre[m-1], assurément.\n'
        for provider in ('openai', 'ollama'):
            with self.subTest(provider=provider):
                self.requests.clear()
                code, stdout, stderr = self.run_cli(provider, 'auto')
                self.assertEqual(code, 0, stderr)
                self.assertEqual(stdout, TRANSLATION + '\n')
                self.assertEqual(len(self.requests), 2)
                payload = json.loads(self.requests[0].content)
                self.assertNotIn('format', payload)
                self.assertNotIn('text', payload)
                messages = payload.get('input', payload.get('messages'))
                self.assertNotIn('t1', messages[1]['content'])
                report = json.loads(self.report.read_text(encoding='utf-8'))
                self.assertEqual(report['settings']['output_format'], 'text')
                self.assertNotIn('json_mode', report['settings'])
                self.assertIsNone(report['prompt']['response_schema'])
                self.assertEqual(report['contracts']['output'], 'fassaar.translation-text/1')
                self.assertEqual(report['translation'], TRANSLATION)
                self.assertEqual(report['manifests']['cited'], ['m-1'])
                self.assertEqual(report['notes'][0]['source_word'], SOURCE)
                html = self.html.read_text(encoding='utf-8')
                self.assertIn('[1]</a>, assurément.', html)
                self.assertNotIn('<summary>Structured response schema</summary>', html)

    def test_conflicting_output_modes_fail_before_any_model_request(self):
        code, _, stderr = self.run_cli(extra=['--output-format', 'text'])
        self.assertEqual(code, 1)
        self.assertIn('requires --output-format json', stderr)
        self.assertEqual(self.requests, [])

    def test_optional_definition_model_can_use_an_independent_provider(self):
        code, _, stderr = self.run_cli(extra=['--definitions-provider', 'ollama',
                                            '--definitions-model', 'definition-e2e', '--showcase'])
        self.assertEqual(code, 0, stderr)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[0].url.host, 'api.openai.com')
        self.assertEqual(self.requests[1].url.host, 'ollama.e2e.invalid')
        self.assertEqual(json.loads(self.requests[1].content)['model'], 'definition-e2e')
        report = json.loads(self.report.read_text(encoding='utf-8'))
        self.assertEqual(report['definition_translation_settings']['provider'], 'ollama')
        self.assertEqual(report['definition_translations'][0]['text'], TRANSLATED_DEFINITION)
        html = self.html.read_text(encoding='utf-8')
        self.assertNotIn('id="prompt"', html)
        self.assertIn('E2E dictionary · e2e', html)

    def test_definition_translation_can_be_disabled_independently_of_showcase(self):
        for extra in (['--no-translate-definitions'], ['--no-translate-definitions', '--showcase']):
            self.requests.clear()
            code, _, stderr = self.run_cli(extra=extra)
            self.assertEqual(code, 0, stderr)
            self.assertEqual(len(self.requests), 1)
            report = json.loads(self.report.read_text(encoding='utf-8'))
            self.assertEqual(report['definition_translations'], [])


if __name__ == "__main__":
    unittest.main()
