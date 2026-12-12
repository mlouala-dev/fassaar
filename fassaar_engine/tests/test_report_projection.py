"""The model receives complete definitions without the surrounding archive."""

from copy import deepcopy
import json
import unittest

from fassaar_engine.report_v2.pipeline import build_messages
from fassaar_engine.report_v2.projection import (INPUT_VERSION, build_translation_input, encode_projection,
                                  render_lexical_entry, render_qualifier_entry,
                                  render_translation_header, render_translation_input)


def fixture():
    meaning = {"reference": "m-1", "headword": "ألف", "lexicon_slug": "first",
               "definition_role": "original_lexicon_definition", "definition": "Original full\ndefinition.",
               "source_rows": [{"page": 22, "raw_html": "<p>source</p>"}],
               "article": {"article_text": "Unrelated large article"},
               "notes": [{"note_id": 20, "note_text": "Unrelated editorial note"}],
               "extraction_method": "archival", "root_text": "root"}
    return {"blocks": [meaning, dict(meaning, reference="m-2", lexicon_slug="second")],
            "matches": [{"id": "t1", "term": "ألف", "start": 0, "end": 3,
                         "frequency_rank": 2000, "context": "report only context",
                         "candidates": [{"match_type": "normalized", "references": ["m-1", "m-2"]}]}],
            "database": {"path": "private-path.sqlite"}, "warnings": ["archive warning"],
            "selection": {"omitted_references": ["large diagnostic" * 1000]}}


class ProjectionTests(unittest.TestCase):
    def test_whitelist_preserves_distinct_definitions_and_original_records(self):
        data = fixture()
        original = deepcopy(data)
        projected = build_translation_input("ألف", "French", data)
        self.assertEqual(projected["version"], INPUT_VERSION)
        self.assertEqual(set(projected), {"version", "target_language", "terms", "meanings", "source_text"})
        self.assertEqual(set(projected["meanings"]), {"m-1", "m-2"})
        self.assertEqual(projected["meanings"]["m-1"]["definition"], data["blocks"][0]["definition"])
        self.assertEqual(set(projected["meanings"]["m-1"]), {"headword", "source", "role", "definition"})
        self.assertEqual(set(projected["terms"][0]), {"id", "surface", "meaning_ids", "match_quality"})
        encoded = encode_projection(projected)
        for excluded in ("private-path", "raw_html", "extraction_method", "frequency_rank", "archive warning",
                         "Unrelated large article", "Unrelated editorial note", "report only context"):
            self.assertNotIn(excluded, encoded)
        self.assertEqual(data, original)

    def test_shared_explicit_qualifiers_are_included_once_but_notes_are_not(self):
        data = fixture()
        qualifier = {"id": "q-4", "text": "A necessary correction.", "page": 77}
        for block in data["blocks"]:
            block["qualifiers"] = [qualifier]
        projected = build_translation_input("ألف", "French", data)
        self.assertEqual(projected["qualifiers"], {"q-4": {"text": "A necessary correction."}})
        for meaning in projected["meanings"].values():
            self.assertEqual(meaning["qualifier_ids"], ["q-4"])
        self.assertEqual(encode_projection(projected).count("A necessary correction."), 1)

    def test_conflicting_shared_qualifier_identity_is_not_silently_overwritten(self):
        data = fixture()
        data["blocks"][0]["qualifiers"] = [{"id": "q1", "text": "first"}]
        data["blocks"][1]["qualifiers"] = [{"id": "q1", "text": "different"}]
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            build_translation_input("ألف", "French", data)

    def test_manifest_filters_meanings_and_terms_without_promoting_archive_only_data(self):
        data = fixture()
        data["supplied_references"] = ["m-2"]
        projected = build_translation_input("ألف", "French", data)
        self.assertEqual(list(projected["meanings"]), ["m-2"])
        self.assertEqual(projected["terms"][0]["meaning_ids"], ["m-2"])
        data["supplied_references"] = []
        projected = build_translation_input("ألف", "French", data)
        self.assertEqual(projected["terms"], [])
        self.assertEqual(projected["meanings"], {})

    def test_duplicate_meaning_ids_are_not_repeated_and_hints_are_not_source_terms(self):
        data = fixture()
        data["blocks"].append(deepcopy(data["blocks"][0]))
        data["matches"].append({"id": "h1", "term": "ب", "has_source_span": False,
                                "origin": "lemma", "candidates": [{"references": ["m-1"]}]})
        projected = build_translation_input("ألف", "French", data)
        self.assertEqual(len(projected["meanings"]), 2)
        self.assertEqual([term["id"] for term in projected["terms"]], ["t1"])

    def test_verified_gloss_keeps_complete_original_and_exact_support_slice(self):
        data = fixture()
        block = data["blocks"][0]
        block.update(evidence_kind="verified_inline_gloss", support_spans=[{"start": 0, "end": 8,
                                                                           "rule": "internal proof"}])
        projected = build_translation_input("ألف", "French", data)["meanings"]["m-1"]
        self.assertEqual(projected["definition"], block["definition"])
        self.assertEqual(projected["glosses"], [{"start": 0, "end": 8, "text": block["definition"][:8]}])
        self.assertNotIn("internal proof", encode_projection(projected))

    def test_preprojected_messages_are_identical_and_source_is_first(self):
        data = fixture()
        projected = build_translation_input("ألف", "French", data)
        messages = build_messages("ألف", "French", data)
        self.assertEqual(messages, build_messages("ألف", "French", {}, translation_input=projected))
        content = messages[1]["content"]
        self.assertIn("Complete Arabic passage:\n~~~text\nألف\n~~~", content)
        self.assertLess(content.index("ألف"), content.index("Optional lexicon references"))
        self.assertNotIn('"terms":', content)

    def test_occurrence_specific_phrase_role_overrides_global_definition_role(self):
        data = fixture()
        data["matches"][0]["candidates"][0]["reference_support"] = {
            "m-1": {"match_type": "phrase_search", "evidence_kind": "phrase_attestation",
                    "vocalization_conflict": True}}
        projected = build_translation_input("ألف", "French", data)
        self.assertEqual(projected["meanings"]["m-1"]["role"], "lexical_definition")
        self.assertEqual(projected["terms"][0]["match_quality"]["m-1"], {
            "match_type": "phrase_search", "evidence_kind": "phrase_attestation",
            "vocalization_conflict": True})

    def test_readable_records_have_additive_exact_cost_and_do_not_repeat_glosses(self):
        data = fixture()
        data["blocks"][0].update(evidence_kind="verified_inline_gloss",
                                  support_spans=[{"start": 0, "end": 8}])
        data["blocks"][0]["qualifiers"] = [{"id": "q1", "text": "Necessary reading."}]
        projected = build_translation_input("ألف", "French", data)
        for include_ids in (False, True):
            rendered = render_translation_input(projected, include_term_ids=include_ids)
            entries = [render_lexical_entry(reference, meaning, projected["terms"],
                                            include_term_ids=include_ids)
                       for reference, meaning in projected["meanings"].items()]
            qualifiers = [render_qualifier_entry(identifier, value)
                          for identifier, value in projected["qualifiers"].items()]
            self.assertEqual(rendered, render_translation_header(projected) + "".join(entries + qualifiers))
            # The same original text belongs to two distinct lexicons, so it
            # appears twice; the extracted gloss never adds a third copy.
            self.assertEqual(rendered.count("Original full"), 2)
            self.assertEqual(rendered.count("Necessary reading."), 1)

    def test_text_input_groups_source_words_and_omits_term_routing_and_lookup_methods(self):
        data = fixture()
        repeated = deepcopy(data["matches"][0])
        repeated.update(id="t2", start=4, end=7)
        data["matches"].append(repeated)
        projected = build_translation_input("ألف ألف", "French", data)
        rendered = render_translation_input(projected, include_term_ids=False)
        self.assertIn("Source wording: ألف\n", rendered)
        self.assertNotIn("t1", rendered)
        self.assertNotIn("normalized", rendered)
        self.assertNotIn("match_quality", rendered)
        self.assertIn("[m-1] first | ألف", rendered)
        rendered_json = render_translation_input(projected, include_term_ids=True)
        self.assertIn("Source wording: ألف [t1, t2]", rendered_json)

    def test_literal_quotes_newlines_and_fence_like_source_are_not_json_escaped(self):
        data = fixture()
        source = 'ألف "قول"\n~~~\nنص'
        data["blocks"][0]["definition"] = 'Definition "quoted"\n~~~~\nunchanged.'
        rendered = render_translation_input(build_translation_input(source, "French", data))
        self.assertIn(source, rendered)
        self.assertIn(data["blocks"][0]["definition"], rendered)
        self.assertIn('~~~~text\n' + source + '\n~~~~', rendered)
        self.assertIn('~~~~~text\n' + data["blocks"][0]["definition"] + '\n~~~~~', rendered)
        self.assertNotIn('\\"', rendered)


if __name__ == "__main__":
    unittest.main()
