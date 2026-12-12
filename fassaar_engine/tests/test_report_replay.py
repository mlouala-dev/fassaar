"""Saved reports can be revalidated locally without changing their model input."""

from copy import deepcopy
from html import escape
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from fassaar_engine.report_v2.pipeline import (RESPONSE_SCHEMA, TEXT_OUTPUT_VERSION,
                                validate_response, validate_text_response)
from fassaar_engine.report_v2.render import render_html
from fassaar_engine.report_v2.replay import load_html_report, revalidate_report


def fixture():
    catalogue = {
        "blocks": [
            {"reference": "m-1", "definition_role": "explicit_word_definition", "definition": "first definition",
             "headword": "ألف", "lexicon_slug": "fixture", "meaning_id": 1},
            {"reference": "m-2", "definition_role": "original_lexicon_definition", "definition": "second definition",
             "headword": "باء", "lexicon_slug": "fixture", "meaning_id": 2}],
        "matches": [
            {"id": "t1", "term": "ألف", "start": 0, "end": 3,
             "candidates": [{"references": ["m-1"]}]},
            {"id": "t2", "term": "باء", "start": 4, "end": 7,
             "candidates": [{"references": ["m-2"]}]}],
        "sources": [{"slug": "fixture", "name": "Original source", "books": [{"metadata": [{"field": "a", "value": "b"}]}]}],
        "database": {"path": "original.sqlite", "schema_version": 3},
        "selection": {"strategy": "relevant_occurrences_rarest_first", "selected_meanings": 2,
                      "omitted_meanings": 1, "prompt_chars": 1000, "prompt_char_limit": 500000},
        "retrieval_manifest": {"index": {"source_sha256": "fixture"}, "supplied_references": ["m-1", "m-2"]},
        "supplied_references": ["m-1", "m-2"], "warnings": ["Provider warning retained"]}
    raw = {"translation": "Le premier, puis le second.\n", "annotations": [
        {"term_id": "t1", "target_text": "premier", "occurrence": 1, "references": ["m-1"]},
        {"term_id": "t2", "target_text": "second", "occurrence": 1, "references": ["m-2"]}],
        "uncertainties": ["Uncertainty preserved."]}
    original_text = " \n" + json.dumps(raw, ensure_ascii=False, indent=2) + "\n  "
    messages = [{"role": "system", "content": "  Original system prompt.\n"},
                {"role": "user", "content": '{"source_text":"ألف باء","data":"<&>"}\n'}]
    report = {"status": "completed", "format_version": 2, "source_text": "ألف باء", "target_language": "French",
              "generated_at": "2026-11-03T12:00:00+00:00", "settings": {"provider": "openai", "model": "fixture-model", "output_format": "json"},
              "catalogue": catalogue, "warnings": ["Provider warning retained"], "timings": {"retrieval_seconds": 0.125},
              "manifests": {"retrieved": ["m-1", "m-2", "m-3"], "supplied": ["m-1", "m-2"], "cited": ["m-1", "m-2"]},
              "model_response": {"text": original_text},
              "prompt": {"messages": messages, "response_schema": RESPONSE_SCHEMA,
                         "request": {"url": "https://example.invalid/v1/responses", "payload": {"input": messages, "store": False}}}}
    report.update(validate_response(original_text, catalogue, report["source_text"]))
    return report


def text_fixture():
    report = fixture()
    report["settings"]["output_format"] = "text"
    report["contracts"] = {"output": TEXT_OUTPUT_VERSION}
    report["model_response"]["text"] = "  Le premier[m-1], puis le second[m-2].\n\n"
    report["prompt"]["response_schema"] = None
    report["prompt"]["messages"] = [{"role": "system", "content": "Translate naturally with inline references.\n"},
                                      {"role": "user", "content": "Arabic passage\nألف باء\n\nOptional glossary\n"}]
    report["prompt"]["request"]["payload"] = {"input": report["prompt"]["messages"], "store": False}
    report.update(validate_text_response(report["model_response"]["text"], report["catalogue"], report["source_text"]))
    return report


class ReplayTests(unittest.TestCase):
    def test_filtered_report_preserves_uncited_archive_and_definition_translations(self):
        original = fixture()
        raw = json.loads(original['model_response']['text'])
        raw['annotations'] = [raw['annotations'][1]]
        original['model_response']['text'] = json.dumps(raw, ensure_ascii=False)
        original.update(validate_response(original['model_response']['text'], original['catalogue'],
                                          original['source_text']))
        original['settings']['referenced_only'] = True
        original['definition_translations'] = [
            {'reference': 'm-2', 'status': 'completed', 'text': 'Deuxième définition.'}]
        original['definition_translation_settings'] = {'provider': 'ollama', 'model': 'second'}
        loaded = self.save(original)
        self.assertEqual(loaded['catalogue']['blocks'], original['catalogue']['blocks'])
        self.assertEqual(loaded['definition_translations'], original['definition_translations'])
        self.assertEqual(loaded['definition_translation_settings'], original['definition_translation_settings'])
        self.assertTrue(loaded['settings']['referenced_only'])
        self.assertEqual(len(revalidate_report(loaded)['notes']), 1)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "saved.html"

    def save(self, report):
        self.path.write_text(render_html(report), encoding="utf-8")
        return load_html_report(self.path)

    def test_roundtrip_preserves_source_archive_raw_response_and_exact_request(self):
        original = fixture()
        loaded = self.save(original)
        before = deepcopy(loaded)
        replayed = revalidate_report(loaded)
        self.assertEqual(replayed["translation"], original["translation"])
        self.assertEqual(replayed["segments"], original["segments"])
        self.assertEqual(replayed["notes"], original["notes"])
        self.assertEqual(replayed["source_text"], original["source_text"])
        self.assertEqual(replayed["model_response"]["text"], original["model_response"]["text"])
        self.assertEqual(replayed["prompt"], original["prompt"])
        for key in ("blocks", "matches", "sources", "database", "selection", "retrieval_manifest", "supplied_references"):
            self.assertEqual(replayed["catalogue"][key], original["catalogue"][key])
        self.assertEqual(replayed["timings"], original["timings"])
        self.assertEqual(replayed["settings"], original["settings"])
        self.assertEqual(replayed["uncertainties"], original["uncertainties"])
        self.assertEqual(replayed["manifests"], original["manifests"])
        self.assertEqual(replayed["generated_at"], original["generated_at"])
        self.assertEqual(loaded, before)
        self.assertTrue(replayed["revalidation"]["offline"])
        self.assertIn('href="#m-1"', render_html(replayed))

    def test_obsolete_annotation_warnings_are_replaced_and_other_warnings_survive(self):
        original = fixture()
        warning = "Annotation 1: no supplied lexical definition or verified inline gloss supports this annotation"
        original.update(status="completed_with_warnings", notes=[],
                        segments=[{"text": original["translation"], "note_ids": []}],
                        validation_warnings=[warning], warnings=["Provider warning retained", warning],
                        unplaced_annotations=[{"annotation": {"term_id": "t1"}, "reason": "old policy"}])
        replayed = revalidate_report(self.save(original))
        self.assertEqual(replayed["warnings"], ["Provider warning retained"])
        self.assertEqual(replayed["status"], "completed")
        self.assertEqual(len(replayed["notes"]), 2)
        self.assertEqual(replayed["unplaced_annotations"], [])
        self.assertNotIn("validation_warnings", replayed)
        self.assertEqual(replayed["revalidation"]["previous_validation_warning_count"], 1)
        self.assertEqual(replayed["revalidation"]["previous_unplaced_annotation_count"], 1)
        self.assertEqual(replayed["revalidation"]["restored_annotation_count"], 2)

    def test_malicious_html_strings_are_inert_escaped_data(self):
        original = fixture()
        malicious = '</pre><script>throw Error("do not execute")</script><details><summary>Original Arabic text</summary>'
        original["source_text"] += malicious
        original["catalogue"]["blocks"][0]["definition"] = malicious
        original["prompt"]["messages"][0]["content"] = malicious
        original["prompt"]["request"]["payload"]["data"] = malicious
        loaded = self.save(original)
        replayed = revalidate_report(loaded)
        self.assertEqual(replayed["source_text"], original["source_text"])
        self.assertEqual(replayed["catalogue"]["blocks"][0]["definition"], malicious)
        self.assertEqual(replayed["prompt"], original["prompt"])
        self.assertNotIn('<script>throw Error', render_html(replayed))
        self.assertIn('&lt;script&gt;throw Error', render_html(replayed))

    def test_missing_critical_disclosures_and_invalid_json_fail_clearly(self):
        html = render_html(fixture())
        changes = [
            re.sub(r'<details><summary>Original Arabic text</summary>.*?</details>', '', html, count=1, flags=re.S),
            re.sub(r'<details><summary>Original model response \(before citation checks\)</summary>.*?</details>', '', html, count=1, flags=re.S),
            re.sub(r'<details><summary>Complete original catalogue record and archived source HTML</summary>.*?</details>', '', html, count=1, flags=re.S),
            html.replace(escape(json.dumps(fixture()["catalogue"]["matches"], ensure_ascii=False, indent=2), quote=True), '{', 1),
        ]
        for changed in changes:
            with self.subTest():
                self.path.write_text(changed, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Cannot replay"):
                    load_html_report(self.path)

    def test_foreign_or_malformed_html_is_not_a_report(self):
        for html in ('<html><body>foreign</body></html>', '<details><summary>broken', ''):
            with self.subTest(html=html):
                self.path.write_text(html, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "not a generated Fassaar"):
                    load_html_report(self.path)

    def test_preview_is_never_revalidated_as_a_model_result(self):
        report = fixture()
        report.update(status="prepared", notes=[], segments=[], annotations=[], uncertainties=[])
        report.pop("model_response")
        report["prompt"].pop("request")
        loaded = self.save(report)
        self.assertEqual(loaded["status"], "prepared")
        self.assertNotIn("model_response", loaded)
        with patch("fassaar_engine.report_v2.replay.validate_response") as validate:
            with self.assertRaisesRegex(ValueError, "preview"):
                revalidate_report(loaded)
        validate.assert_not_called()

    def test_strict_mode_is_forwarded_without_new_provider_or_database_access(self):
        loaded = self.save(fixture())
        with patch("fassaar_engine.report_v2.replay.validate_response", wraps=validate_response) as validate:
            replayed = revalidate_report(loaded, strict=True)
        self.assertEqual(len(replayed["notes"]), 2)
        self.assertTrue(validate.call_args.kwargs["strict_citations"])

    def test_missing_original_model_response_cannot_be_replaced_by_visible_prose(self):
        report = fixture()
        report.pop("model_response")
        with self.assertRaisesRegex(ValueError, "original model response is missing"):
            revalidate_report(report)

    def test_text_report_replays_inline_notes_without_json_schema_or_json_parser(self):
        original = text_fixture()
        loaded = self.save(original)
        self.assertEqual(loaded["settings"]["output_format"], "text")
        self.assertEqual(loaded["contracts"]["output"], TEXT_OUTPUT_VERSION)
        self.assertIsNone(loaded["prompt"]["response_schema"])
        self.assertNotIn("text", loaded["prompt"]["request"]["payload"])
        with patch("fassaar_engine.report_v2.replay.validate_response", side_effect=AssertionError("JSON parser must not run")):
            replayed = revalidate_report(loaded, strict=True)
        self.assertEqual(replayed["translation"], "  Le premier, puis le second.\n\n")
        self.assertEqual(replayed["segments"], original["segments"])
        self.assertEqual(len(replayed["notes"]), 2)
        self.assertEqual(replayed["prompt"], original["prompt"])
        self.assertEqual(replayed["model_response"], original["model_response"])
        self.assertEqual(replayed["catalogue"]["blocks"], original["catalogue"]["blocks"])
        self.assertEqual(replayed["revalidation"]["output_format"], "text")

    def test_output_contract_also_dispatches_saved_text_responses(self):
        report = text_fixture()
        report["settings"].pop("output_format")
        with patch("fassaar_engine.report_v2.replay.validate_response", side_effect=AssertionError("JSON parser must not run")):
            replayed = revalidate_report(report)
        self.assertEqual(replayed["translation"], report["translation"])
        self.assertEqual(len(replayed["notes"]), 2)

    def test_old_html_without_output_format_metadata_keeps_json_replay(self):
        report = fixture()
        report["settings"].pop("output_format")
        html = re.sub(r'<div><dt>Output format</dt><dd dir="auto">.*?</dd></div>', '', render_html(report), flags=re.S)
        self.path.write_text(html, encoding="utf-8")
        loaded = load_html_report(self.path)
        self.assertNotIn("output_format", loaded["settings"])
        with patch("fassaar_engine.report_v2.replay.validate_text_response", side_effect=AssertionError("Text parser must not run")):
            replayed = revalidate_report(loaded)
        self.assertEqual(replayed["translation"], report["translation"])
        self.assertEqual(replayed["model_response"], report["model_response"])
        self.assertEqual(replayed["prompt"], report["prompt"])


if __name__ == "__main__":
    unittest.main()
