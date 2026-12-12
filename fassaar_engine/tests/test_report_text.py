"""Natural prose with inline supplied meaning IDs, without JSON anchoring."""

from copy import deepcopy
import unittest

from fassaar_engine.report_v2.pipeline import (build_messages, prompt_char_count, validate_text_response,
                                TEXT_OUTPUT_VERSION)


SOURCE = "ألف باء"


def fixture():
    return {"blocks": [{"reference": "m-1", "headword": "ألف", "definition": "first",
                        "evidence_kind": "lexical_definition"},
                       {"reference": "m-2", "headword": "باء", "definition": "second",
                        "evidence_kind": "phrase_attestation"}],
            "supplied_references": ["m-1", "m-2"],
            "matches": [{"id": "t1", "term": "ألف", "start": 0, "end": 3,
                         "candidates": [{"references": ["m-1"]}]},
                        {"id": "t2", "term": "باء", "start": 4, "end": 7,
                         "candidates": [{"references": ["m-2"]}]}]}


class TextTranslationTests(unittest.TestCase):
    def test_literal_prose_and_unicode_are_preserved_except_explicit_markers(self):
        raw = "L’affliction[m-1]\u00a0;\n\nle proche[m-2]. [1] \"Citation\"\n"
        result = validate_text_response(raw, fixture(), SOURCE)
        expected = "L’affliction\u00a0;\n\nle proche. [1] \"Citation\"\n"
        self.assertEqual(result["translation"], expected)
        self.assertEqual("".join(segment["text"] for segment in result["segments"]), expected)
        self.assertEqual(result["segments"][0], {"text": "L’affliction", "note_ids": [1]})
        self.assertEqual([note["source_word"] for note in result["notes"]], ["ألف", "باء"])
        self.assertEqual(result["notes"][1]["evidence_status"], "contextual_reference")
        self.assertEqual(result["unplaced_annotations"], [])

    def test_grouped_and_adjacent_markers_share_one_number_and_deduplicate_ids(self):
        for marker in ("[m-2,m-1,m-2]", "[m-2][m-1][m-2]", "[m-2; m-1]"):
            with self.subTest(marker=marker):
                result = validate_text_response("Choix" + marker + ".", fixture(), SOURCE)
                self.assertEqual(result["translation"], "Choix.")
                self.assertEqual(len(result["notes"]), 1)
                self.assertEqual(result["notes"][0]["citations"], [{"reference": "m-1"}, {"reference": "m-2"}])
                self.assertEqual(result["segments"][0]["note_ids"], [1])

    def test_repeated_markers_at_different_positions_keep_separate_note_numbers(self):
        result = validate_text_response("Un[m-1], deux[m-1].", fixture(), SOURCE)
        self.assertEqual([note["id"] for note in result["notes"]], [1, 2])
        self.assertEqual(result["cited_references"], ["m-1"])

    def test_unknown_or_archived_only_references_are_removed_and_reviewed(self):
        for excluded in ("m-999", "m-2"):
            with self.subTest(excluded=excluded):
                data = fixture()
                if excluded == "m-2":
                    data["supplied_references"] = ["m-1"]
                raw = f"Choix[m-1,{excluded}]."
                result = validate_text_response(raw, data, SOURCE)
                self.assertEqual(result["translation"], "Choix.")
                self.assertEqual(result["notes"][0]["citations"], [{"reference": "m-1"}])
                self.assertTrue(result["validation_warnings"])
                self.assertEqual(result["unplaced_annotations"][0]["annotation"]["references"], [excluded])
                with self.assertRaises(ValueError):
                    validate_text_response(raw, data, SOURCE, strict_citations=True)

    def test_only_unknown_marker_keeps_complete_prose_without_a_fake_link(self):
        result = validate_text_response("Texte[m-999].", fixture(), SOURCE)
        self.assertEqual(result["translation"], "Texte.")
        self.assertEqual(result["notes"], [])
        self.assertTrue(result["unplaced_annotations"])

    def test_shared_reference_preserves_all_original_source_occurrences(self):
        data = fixture()
        data["matches"][1]["candidates"][0]["references"] = ["m-1"]
        result = validate_text_response("Choix[m-1].", data, SOURCE)
        note = result["notes"][0]
        self.assertEqual(note["source_attribution"], "multiple_occurrences")
        self.assertEqual(note["source_words"], ["ألف", "باء"])
        self.assertEqual([term["term_id"] for term in note["source_terms"]], ["t1", "t2"])
        self.assertNotIn("term_id", note)
        self.assertNotIn("term_id", result["annotations"][0])

    def test_unaligned_hint_uses_lexicon_label_without_inventing_a_source_span(self):
        data = fixture()
        data["matches"] = [{"id": "h1", "term": "ألف", "has_source_span": False,
                            "candidates": [{"references": ["m-1"]}]}]
        note = validate_text_response("Choix[m-1].", data, SOURCE)["notes"][0]
        self.assertEqual(note["source_attribution"], "lexicon_headword")
        self.assertEqual(note["source_word"], "ألف")
        self.assertFalse(note["source_word_verified"])
        self.assertEqual(note["source_terms"], [])
        self.assertNotIn("term_id", note)

    def test_marker_cannot_split_words_combining_marks_or_joined_characters(self):
        for raw in ("ca[m-1]fé", "cafe[m-1]\u0301", "👩[m-1]‍💻", "[m-1]Texte"):
            with self.subTest(raw=raw):
                result = validate_text_response(raw, fixture(), SOURCE)
                self.assertEqual(result["notes"], [])
                self.assertTrue(result["unplaced_annotations"])
                with self.assertRaises(ValueError):
                    validate_text_response(raw, fixture(), SOURCE, strict_citations=True)

    def test_ordinary_brackets_and_unmarked_translation_remain_unchanged(self):
        for raw in ("Texte [1] et [note].", "Sans annotation.\n", "Texte [m-word]."):
            with self.subTest(raw=raw):
                result = validate_text_response(raw, fixture(), SOURCE)
                self.assertEqual(result["translation"], raw)
                self.assertEqual(result["notes"], [])
                self.assertEqual(result["unplaced_annotations"], [])

    def test_empty_translation_after_removing_markers_stays_fatal(self):
        for raw in ("", "  ", "[m-1]", None):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                validate_text_response(raw, fixture(), SOURCE)

    def test_text_prompt_has_no_json_schema_or_term_ids_and_budget_is_exact(self):
        messages = build_messages(SOURCE, "French", fixture(), output_format="text", json_mode="prompt")
        self.assertIn("[m-123]", messages[0]["content"])
        self.assertNotIn("term_id", messages[1]["content"])
        self.assertNotIn("t1", messages[1]["content"])
        self.assertNotIn("response_schema", messages[1]["content"])
        self.assertNotIn("Required JSON response schema", messages[1]["content"])
        self.assertEqual(prompt_char_count(messages, output_format="text"), sum(len(m["content"]) for m in messages))
        self.assertEqual(TEXT_OUTPUT_VERSION, "fassaar.translation-text/1")

    def test_input_records_are_not_mutated_by_inline_annotation_validation(self):
        data = fixture()
        before = deepcopy(data)
        validate_text_response("Choix[m-2,m-1].", data, SOURCE)
        self.assertEqual(data, before)


if __name__ == "__main__":
    unittest.main()
