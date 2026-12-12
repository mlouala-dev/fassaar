"""Translation contracts and standalone CLI integration, without model calls."""

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fassaar_engine import translate_report
from fassaar_engine.report_v2.pipeline import (RESPONSE_SCHEMA, build_messages, prompt_char_count,
                                validate_legacy_response, translation_text)




def catalogue():
    return {"sources": [{"slug": "test", "name": "Test lexicon", "books": []}],
            "blocks": [{"reference": "m-8", "meaning_id": 8, "sense_id": 2,
                        "entry_id": 1, "headword": "حكمة", "lexicon_slug": "test",
                        "lexicon_name": "Test lexicon", "definition_role": "explicit_word_definition",
                        "evidence_kind": "lexical_definition",
                        "definition": "الحِكْمَةُ: معرفة الحق والعمل به.",
                        "article": {"article_id": 4, "article_text": "Original author block"},
                        "source_rows": [{"source_row_id": 5, "raw_html": "<p>original</p>"}]}],
            "matches": [{"id": "t1", "term": "الحكمة", "start": 0, "end": 6,
                         "origin": "surface", "candidates": [{"references": ["m-8"],
                                                                  "match_type": "article_variant"}]}],
            "unmatched": [], "warnings": [], "database": {"schema_version": 3}}


def response():
    return {"translation": "La sagesse est un bien.\n",
            "annotations": [{"term_id": "t1", "target_text": "sagesse", "occurrence": 1,
                             "references": ["m-8"]}], "uncertainties": []}


class ContractTests(unittest.TestCase):
    def test_plain_definition_output_rejects_annotations_and_machine_contracts(self):
        for text in ('A definition[m-8].', 'A definition[1].', '{"translation":"text"}',
                     '```text\ndefinition\n```', '<p>definition</p>', ''):
            with self.subTest(text=text), self.assertRaises(ValueError):
                translate_report._plain_definition(text)
        self.assertEqual(translate_report._plain_definition('Une définition.\n\nUn exemple.'),
                         'Une définition.\n\nUn exemple.')

    def test_schema_removes_source_copy_note_graph_explanations_and_quotes(self):
        self.assertEqual(set(RESPONSE_SCHEMA["properties"]),
                         {"translation", "annotations", "uncertainties"})
        annotation = RESPONSE_SCHEMA["properties"]["annotations"]["items"]
        self.assertEqual(set(annotation["required"]),
                         {"term_id", "target_text", "occurrence", "references"})
        self.assertFalse(annotation["additionalProperties"])
        self.assertEqual(annotation["properties"]["references"]["items"], {"type": "string"})

    def test_schema_only_in_prompt_mode_and_complete_source_precedes_lexicon(self):
        for mode in ("schema", "prompt"):
            with self.subTest(mode=mode):
                messages = build_messages("الحكمة خير", "french", catalogue(), json_mode=mode)
                content = messages[1]["content"]
                self.assertEqual("Required JSON response schema:" in content, mode == "prompt")
                self.assertIn('~~~text\nالحكمة خير\n~~~', content)
                self.assertLess(content.index('الحكمة خير'), content.index('Optional lexicon references'))
                self.assertGreater(prompt_char_count(messages), sum(len(m["content"]) for m in messages))

    def test_rules_are_instructions_and_compact_lexicon_remains_data(self):
        messages = build_messages("الحكمة خير", "french", catalogue(), "Conserver Allah.")
        self.assertIn("Conserver Allah.", messages[0]["content"])
        self.assertNotIn("Conserver Allah.", messages[1]["content"])
        self.assertIn("idiomatic", messages[0]["content"])
        self.assertNotIn("END that", messages[0]["content"])

    def test_legacy_validator_is_explicit_and_old_reports_keep_numbered_text(self):
        old = {"segments": [{"text": "La sagesse", "note_ids": [9]},
                            {"text": " est un bien.\n", "note_ids": []}],
               "notes": [{"id": 9, "source_word": "الحكمة", "explanation": "Sens moral.",
                          "citations": [{"reference": "m-8"}]}],
               "summary": "", "uncertainties": []}
        result = validate_legacy_response(old, catalogue(), "الحكمة خير")
        self.assertEqual(translation_text(result), "La sagesse[1] est un bien.\n")
        self.assertEqual(old["notes"][0]["id"], 9)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="report-test-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.html = self.root / "report.html"
        self.out = self.root / "report.json"
        self.settings = {"provider": "ollama", "model": "test", "timeout": 5,
                         "target_language": "french", "api_key": "private-test-key", "json_mode": "schema"}
        self.flags = ["--text", "الحكمة خير", "--html", str(self.html), "--json", str(self.out),
                      "--output-format", "json", "--no-translate-definitions"]
        self.patches = [patch.object(translate_report, "retrieve_catalogue", return_value=catalogue()),
                        patch.object(translate_report, "hydrate_catalogue", side_effect=lambda _db, value: value),
                        patch.object(translate_report, "load_settings", return_value=self.settings),
                        patch.object(translate_report, "generate", return_value={
                            "text": json.dumps(response(), ensure_ascii=False),
                            "request": {"url": "http://localhost/api/chat", "payload": {"model": "test"}},
                            "usage": {"eval_count": 30}})]
        self.lookup, self.hydrate, self.load, self.generate = [active.start() for active in self.patches]
        for active in self.patches:
            self.addCleanup(active.stop)

    def run_cli(self, flags):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return translate_report.main(flags)

    def test_report_links_original_definition_and_preserves_plain_translation(self):
        self.assertEqual(self.run_cli(self.flags), 0)
        data = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(data["translation"], response()["translation"])
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["prompt"]["request"]["payload"]["model"], "test")
        self.assertEqual(self.generate.call_args.args[2], RESPONSE_SCHEMA)
        self.assertEqual(self.generate.call_count, 1)
        html = self.html.read_text(encoding="utf-8")
        self.assertIn('href="#m-8"', html)
        self.assertIn('id="m-8"', html)
        self.assertNotIn("private-test-key", html + self.out.read_text(encoding="utf-8"))

    def test_preview_does_not_call_model(self):
        self.assertEqual(self.run_cli(self.flags + ["--prepare-only"]), 0)
        self.generate.assert_not_called()
        self.assertFalse(self.load.call_args.kwargs["require_api_key"])
        self.assertEqual(json.loads(self.out.read_text(encoding="utf-8"))["status"], "prepared")

    def test_default_definition_translation_uses_lexicon_evidence_once_per_reference(self):
        self.lookup.return_value['blocks'].append(dict(self.lookup.return_value['blocks'][0],
                                                      reference='m-9', definition='Uncited alternative.'))
        self.lookup.return_value['matches'][0]['candidates'][0]['references'].append('m-9')
        model = response()
        model['translation'] = 'La sagesse et la sagesse.'
        model['annotations'].append(dict(model['annotations'][0], occurrence=2))
        first = dict(self.generate.return_value, text=json.dumps(model, ensure_ascii=False))
        second = {'text': 'Une qualité morale.', 'request': {'payload': {'model': 'test'}}}
        self.generate.side_effect = [first, second]
        flags = [flag for flag in self.flags if flag != '--no-translate-definitions']
        self.assertEqual(self.run_cli(flags), 0)
        data = json.loads(self.out.read_text(encoding='utf-8'))
        self.assertEqual(len(data['notes']), 2)
        self.assertEqual(self.generate.call_count, 2)
        self.assertEqual(len(data['definition_translations']), 1)
        self.assertEqual({block['reference'] for block in data['catalogue']['blocks']}, {'m-8', 'm-9'})
        definition = data['definition_translations'][0]
        self.assertEqual(definition['reference'], 'm-8')
        self.assertEqual(definition['text'], 'Une qualité morale.')
        self.assertEqual(definition['target_language'], 'french')
        self.assertEqual(definition['lexicon_name'], 'Test lexicon')
        self.assertEqual(self.lookup.call_args.args[1], catalogue()['blocks'][0]['definition'])
        request_settings, messages = self.generate.call_args.args
        self.assertEqual(request_settings['model'], 'test')
        self.assertEqual(request_settings['output_format'], 'text')
        self.assertIn('Do not add translation notes', messages[0]['content'])
        self.assertIn(catalogue()['blocks'][0]['definition'], messages[1]['content'])
        self.assertNotIn('private-test-key', self.out.read_text(encoding='utf-8'))

    def test_definition_failure_preserves_main_translation_and_original_definition(self):
        first = self.generate.return_value
        self.generate.side_effect = [first, RuntimeError('definition service unavailable')]
        flags = [flag for flag in self.flags if flag != '--no-translate-definitions']
        self.assertEqual(self.run_cli(flags), 0)
        data = json.loads(self.out.read_text(encoding='utf-8'))
        self.assertEqual(data['translation'], response()['translation'])
        self.assertEqual(data['status'], 'completed_with_warnings')
        self.assertEqual(data['definition_translations'][0]['status'], 'failed')
        self.assertIn('Definition translation unavailable', self.html.read_text(encoding='utf-8'))

    def test_default_prepare_only_does_not_translate_definitions(self):
        flags = [flag for flag in self.flags if flag != '--no-translate-definitions']
        self.assertEqual(self.run_cli(flags + ['--showcase', '--prepare-only']), 0)
        self.generate.assert_not_called()
        data = json.loads(self.out.read_text(encoding='utf-8'))
        self.assertEqual(data['definition_translations'], [])

    def test_no_citations_mean_no_definition_model_requests(self):
        model = response()
        model['annotations'] = []
        self.generate.return_value['text'] = json.dumps(model)
        flags = [flag for flag in self.flags if flag != '--no-translate-definitions']
        self.assertEqual(self.run_cli(flags), 0)
        self.assertEqual(self.generate.call_count, 1)
        self.assertEqual(json.loads(self.out.read_text(encoding='utf-8'))['definition_translations'], [])

    def test_language_override_is_recorded(self):
        self.assertEqual(self.run_cli(self.flags + ["--lang", "english"]), 0)
        data = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(data["target_language"], "english")
        self.assertEqual(data["settings"]["target_language"], "english")

    def test_bad_reference_is_nonfatal_and_never_creates_a_fake_link(self):
        model = response()
        model["annotations"][0]["references"] = ["m-999"]
        raw = json.dumps(model, ensure_ascii=False)
        self.generate.return_value["text"] = raw
        self.assertEqual(self.run_cli(self.flags), 0)
        report = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "completed_with_warnings")
        self.assertEqual(report["translation"], model["translation"])
        self.assertEqual(report["model_response"]["text"], raw)
        self.assertTrue(report["unplaced_annotations"])
        self.assertNotIn('href="#m-999"', self.html.read_text(encoding="utf-8"))

    def test_strict_bad_reference_preserves_existing_outputs(self):
        self.html.write_text("previous report", encoding="utf-8")
        invalid = response()
        invalid["annotations"][0]["references"] = ["m-999"]
        self.generate.return_value["text"] = json.dumps(invalid)
        self.assertEqual(self.run_cli(self.flags + ["--strict-citations"]), 1)
        self.assertEqual(self.html.read_text(encoding="utf-8"), "previous report")
        self.assertFalse(self.out.exists())

    def test_cap_and_output_collision_fail_before_model_call(self):
        self.assertEqual(self.run_cli(self.flags + ["--max-prompt-chars", "5"]), 1)
        self.generate.assert_not_called()
        flags = ["--text", "الحكمة خير", "--html", str(self.html), "--json", str(self.html)]
        self.assertEqual(self.run_cli(flags), 1)
        self.generate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
