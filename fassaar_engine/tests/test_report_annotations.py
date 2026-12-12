"""Literal target anchors preserve fluent translation and original source spans."""

from copy import deepcopy
import json
import unittest

from fassaar_engine.report_v2.pipeline import validate_response, translation_text


SOURCE = "ألف باء"


def fixture():
    return {"blocks": [
        {"reference": "m-1", "definition_role": "explicit_word_definition", "definition": "first"},
        {"reference": "m-2", "definition_role": "original_lexicon_definition", "definition": "second"}],
        "matches": [
            {"id": "t1", "term": "ألف", "start": 0, "end": 3,
             "candidates": [{"references": ["m-1"]}]},
            {"id": "t2", "term": "باء", "start": 4, "end": 7,
             "candidates": [{"references": ["m-2"]}]}]}


def response():
    return {"translation": "Le proche, puis le proche.\n",
            "annotations": [{"term_id": "t1", "target_text": "proche", "occurrence": 1,
                             "references": ["m-1"]},
                            {"term_id": "t2", "target_text": "proche", "occurrence": 2,
                             "references": ["m-2"]}], "uncertainties": []}


class AnnotationTests(unittest.TestCase):
    def test_literal_occurrences_derive_original_labels_and_keep_prose_exactly(self):
        raw, catalogue = response(), fixture()
        before = deepcopy((raw, catalogue))
        result = validate_response(raw, catalogue, SOURCE)
        self.assertEqual(translation_text(result), raw["translation"])
        self.assertEqual("".join(segment["text"] for segment in result["segments"]), raw["translation"])
        self.assertEqual(result["segments"], [{"text": "Le proche", "note_ids": [1]},
                                             {"text": ", puis le proche", "note_ids": [2]},
                                             {"text": ".\n", "note_ids": []}])
        self.assertEqual([note["source_word"] for note in result["notes"]], ["ألف", "باء"])
        self.assertTrue(all(note["explanation"] == "" for note in result["notes"]))
        self.assertEqual(result["cited_references"], ["m-1", "m-2"])
        self.assertEqual((raw, catalogue), before)

    def test_reordered_translation_numbers_from_target_position_not_source_order(self):
        raw = response()
        raw["annotations"][0]["occurrence"] = 2
        raw["annotations"][1]["occurrence"] = 1
        result = validate_response(raw, fixture(), SOURCE)
        self.assertEqual([note["term_id"] for note in result["notes"]], ["t2", "t1"])

    def test_duplicates_merge_references_and_equal_target_ends_use_source_order(self):
        data = fixture()
        data["matches"][0]["candidates"][0]["references"].append("m-2")
        raw = response()
        raw["annotations"][1]["occurrence"] = 1
        extra = dict(raw["annotations"][0], references=["m-2", "m-1"])
        raw["annotations"] = [raw["annotations"][1], extra, raw["annotations"][0]]
        result = validate_response(raw, data, SOURCE)
        self.assertEqual(len(result["notes"]), 2)
        self.assertEqual(result["segments"][0]["note_ids"], [1, 2])
        self.assertEqual(result["notes"][0]["term_id"], "t1")
        self.assertEqual(len(result["notes"][0]["citations"]), 2)

    def test_bad_annotations_preserve_translation_and_raw_diagnostic(self):
        mutations = [dict(term_id="unknown"), dict(target_text="absent"), dict(occurrence=8),
                     dict(occurrence=True), dict(target_text=" proche"), dict(references=["m-999"]),
                     dict(references=["m-2"])]
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                raw = response()
                raw["annotations"] = [dict(raw["annotations"][0], **mutation)]
                result = validate_response(raw, fixture(), SOURCE)
                self.assertEqual(result["translation"], raw["translation"])
                self.assertEqual(result["notes"], [])
                self.assertTrue(result["validation_warnings"])
                self.assertEqual(result["unplaced_annotations"][0]["annotation"], raw["annotations"][0])
                with self.assertRaises(ValueError):
                    validate_response(raw, fixture(), SOURCE, strict_citations=True)

    def test_reference_present_only_in_archive_is_not_supplied_evidence(self):
        data = fixture()
        data["supplied_references"] = ["m-2"]
        raw = response()
        raw["annotations"] = raw["annotations"][:1]
        result = validate_response(raw, data, SOURCE)
        self.assertEqual(result["notes"], [])
        self.assertTrue(result["unplaced_annotations"])

    def test_invalid_reference_does_not_remove_other_valid_references(self):
        raw = response()
        raw["annotations"] = raw["annotations"][:1]
        raw["annotations"][0]["references"].append("m-999")
        result = validate_response(raw, fixture(), SOURCE)
        self.assertEqual(result["notes"][0]["citations"], [{"reference": "m-1"}])
        self.assertTrue(result["validation_warnings"])

    def test_phrase_and_family_context_are_linked_without_becoming_definitions(self):
        for role in ("phrase_attestation", "family_context"):
            with self.subTest(role=role):
                data = fixture()
                data["blocks"][0]["evidence_kind"] = role
                result = validate_response(response(), data, SOURCE)
                self.assertEqual([note["term_id"] for note in result["notes"]], ["t1", "t2"])
                self.assertEqual(result["notes"][0]["evidence_status"], "contextual_reference")
                self.assertEqual(result["notes"][0]["reference_roles"], {"m-1": role})
                self.assertEqual(result["unplaced_annotations"], [])
                self.assertNotIn("validation_warnings", result)
                self.assertEqual(len(validate_response(response(), data, SOURCE, strict_citations=True)["notes"]), 2)
        data["blocks"][0].update(evidence_kind="verified_inline_gloss", definition_role="source_context")
        result = validate_response(response(), data, SOURCE)
        self.assertEqual(result["notes"][0]["evidence_status"], "lexical_reference")

    def test_source_offsets_and_unaligned_hints_cannot_generate_invented_labels(self):
        for mutation in ({"start": 1}, {"has_source_span": False}, {"id": "h1"}):
            with self.subTest(mutation=mutation):
                data, raw = fixture(), response()
                data["matches"][0].update(mutation)
                raw["annotations"][0]["term_id"] = data["matches"][0]["id"]
                result = validate_response(raw, data, SOURCE)
                self.assertEqual([note["term_id"] for note in result["notes"]], ["t2"])

    def test_phrase_hit_keeps_its_occurrence_role_despite_global_lexical_classification(self):
        data, raw = fixture(), response()
        data["matches"][0]["candidates"][0]["reference_support"] = {
            "m-1": {"evidence_kind": "phrase_attestation", "match_type": "phrase_search"}}
        result = validate_response(raw, data, SOURCE)
        self.assertEqual([note["term_id"] for note in result["notes"]], ["t1", "t2"])
        self.assertEqual(result["notes"][0]["reference_roles"]["m-1"], "phrase_attestation")
        self.assertEqual(result["notes"][0]["evidence_status"], "contextual_reference")
        self.assertEqual(result["unplaced_annotations"], [])
        self.assertEqual(result["translation"], raw["translation"])
        self.assertEqual(len(validate_response(raw, data, SOURCE, strict_citations=True)["notes"]), 2)

    def test_mixed_occurrence_evidence_links_actual_definition_before_phrase_attestation(self):
        data, raw = fixture(), response()
        data["matches"][0]["candidates"][0].update(references=["m-1", "m-2"], reference_support={
            "m-1": {"evidence_kind": "phrase_attestation"},
            "m-2": {"evidence_kind": "lexical_definition"}})
        raw["annotations"] = [dict(raw["annotations"][0], references=["m-1", "m-2"])]
        result = validate_response(raw, data, SOURCE)
        self.assertEqual(result["notes"][0]["citations"], [{"reference": "m-2"}, {"reference": "m-1"}])
        self.assertEqual(result["annotations"][0]["reference_roles"]["m-1"], "phrase_attestation")
        self.assertEqual(result["notes"][0]["evidence_status"], "lexical_reference")

    def test_pure_redirect_is_preserved_as_context_without_autoadding_target(self):
        for definition in ("See باء", "انظر باء", "راجع باء"):
            with self.subTest(definition=definition):
                data, raw = fixture(), response()
                data["blocks"][0].update(definition=definition, dependency_references=["m-2"])
                data["matches"][0]["candidates"][0]["references"].append("m-2")
                raw["annotations"] = raw["annotations"][:1]
                result = validate_response(raw, data, SOURCE)
                self.assertEqual(result["notes"][0]["citations"], [{"reference": "m-1"}])
                self.assertEqual(result["notes"][0]["evidence_status"], "contextual_reference")
                self.assertEqual(result["translation"], raw["translation"])
                self.assertEqual(result["unplaced_annotations"], [])
                self.assertEqual(result["cited_references"], ["m-1"])
                self.assertNotIn("validation_warnings", result)
                self.assertEqual(len(validate_response(raw, data, SOURCE, strict_citations=True)["notes"]), 1)

    def test_redirect_and_actual_cited_target_link_target_first_without_autoadding_it(self):
        data, raw = fixture(), response()
        data["blocks"][0].update(definition="See باء", dependency_references=["m-2"])
        data["matches"][0]["candidates"][0]["references"].append("m-2")
        raw["annotations"] = [dict(raw["annotations"][0], references=["m-1", "m-2"])]
        result = validate_response(raw, data, SOURCE)
        self.assertEqual(result["notes"][0]["citations"], [{"reference": "m-2"}, {"reference": "m-1"}])
        self.assertEqual(result["notes"][0]["evidence_status"], "lexical_reference")
        self.assertEqual(result["unplaced_annotations"], [])
        self.assertNotIn("validation_warnings", result)

    def test_unresolved_redirect_is_a_reference_without_claiming_a_definition(self):
        data, raw = fixture(), response()
        data["blocks"][0].update(definition="See also missing entry")
        raw["annotations"] = raw["annotations"][:1]
        result = validate_response(raw, data, SOURCE)
        self.assertEqual(result["notes"][0]["evidence_status"], "contextual_reference")
        self.assertEqual(result["notes"][0]["citations"], [{"reference": "m-1"}])
        self.assertEqual(result["unplaced_annotations"], [])

    def test_report_four_contextual_annotations_all_consolidate_with_original_roles(self):
        # Compact reproduction of the three actual rejected relations, avoiding
        # a multi-megabyte generated HTML fixture or dependency on the live DB.
        examples = [
            ("t53", "يتكفَّفُونَ", "m-119890", "tendre la main aux gens", "source_context",
             "(هـ) وَمِنْهُ الْحَدِيثُ «أَنَّهُ قَالَ لسَعْدٍ: خَيْرٌ منْ أنْ تَتْرُكَهُم عَالَةً يَتَكَفَّفُون الناسَ» أَيْ يَمُدّون أَكُفَّهم إِلَيْهِمْ يَسْألونَهم."),
            ("t147", "أتَخلَّفُ عن هجرتي", "m-106684", "serai-je laissé en arrière, loin du lieu de mon émigration", "source_context",
             "(س) وَفِي حَدِيثِ سَعْدٍ «أَتَخَلَّفُ عَنْ هجَرتي» يُرِيدُ خوْفَ الْمَوْتِ بِمَكَّةَ، لأنهَّا دَار تَرَكُوهَا لِلَّهِ تَعَالَى وهَاجَرُوا إِلَى المدِينة، فَلَمْ يُحِبُّوا أَنْ يَكُونَ موتُهم بِهَا، وَكَانَ يَوْمَئِذٍ مَرِيضًا."),
            ("t153", "لا تَرُدَّهُم على أعْقَابهم", "m-8962", "ne les fais pas revenir sur leurs pas", "original_lexicon_definition",
             "لَا تَرُدَّهُمْ عَلَى أَعْقَابِهِمْ, occurring in a tradition, means Turn not thou them back to their former condition of not emigrating"),
        ]
        source = " | ".join(example[1] for example in examples)
        translation = "; ".join(example[3] for example in examples) + ".\n"
        data = {"blocks": [], "matches": [], "supplied_references": []}
        raw = {"translation": translation, "annotations": [], "uncertainties": []}
        for term_id, surface, reference, target, role, definition in examples:
            start = source.index(surface)
            data["blocks"].append({"reference": reference, "definition": definition,
                                   "definition_role": role, "evidence_kind": "phrase_attestation"})
            data["matches"].append({"id": term_id, "term": surface, "start": start,
                                    "end": start + len(surface), "candidates": [{"references": [reference],
                                    "reference_support": {reference: {"evidence_kind": "phrase_attestation"}}}]})
            data["supplied_references"].append(reference)
            raw["annotations"].append({"term_id": term_id, "target_text": target,
                                       "occurrence": 1, "references": [reference]})
        before = deepcopy(data)
        for strict in (False, True):
            result = validate_response(raw, data, source, strict_citations=strict)
            self.assertEqual(len(result["notes"]), 3)
            self.assertEqual(result["cited_references"], ["m-119890", "m-106684", "m-8962"])
            self.assertTrue(all(note["evidence_status"] == "contextual_reference" for note in result["notes"]))
            self.assertEqual(result["translation"], translation)
            self.assertEqual("".join(segment["text"] for segment in result["segments"]), translation)
            self.assertEqual(result["unplaced_annotations"], [])
            self.assertNotIn("validation_warnings", result)
            self.assertEqual(data, before)

    def test_anchor_boundaries_include_unicode_marks_and_never_fuzzy_normalize(self):
        for translation, target in (("part", "art"), ("cafe\u0301", "cafe"), ("é", "e\u0301")):
            with self.subTest(translation=translation):
                raw = response()
                raw["translation"] = translation
                raw["annotations"] = [dict(raw["annotations"][0], target_text=target)]
                result = validate_response(raw, fixture(), SOURCE)
                self.assertEqual(result["notes"], [])
                self.assertEqual(result["translation"], translation)

    def test_literal_matches_are_non_overlapping(self):
        raw = response()
        raw["translation"] = "aaa"
        raw["annotations"] = [dict(raw["annotations"][0], target_text="aa", occurrence=2)]
        result = validate_response(raw, fixture(), SOURCE)
        self.assertTrue(result["unplaced_annotations"])

    def test_following_punctuation_is_flagged_without_trimming_or_rewriting(self):
        for target in ("proche,", "proche."):
            with self.subTest(target=target):
                raw = response()
                raw["annotations"] = [dict(raw["annotations"][0], target_text=target)]
                result = validate_response(raw, fixture(), SOURCE)
                self.assertEqual(result["translation"], raw["translation"])
                self.assertEqual(result["notes"], [])
                self.assertIn("punctuation", result["unplaced_annotations"][0]["reason"])

    def test_anchor_cannot_split_joined_emoji_variation_selectors_or_modifiers(self):
        for translation, target in (("👩‍💻", "👩"), ("👩‍💻", "💻"),
                                    ("❤️", "❤"), ("👍🏽", "👍")):
            with self.subTest(translation=translation, target=target):
                raw = response()
                raw["translation"] = translation
                raw["annotations"] = [dict(raw["annotations"][0], target_text=target)]
                result = validate_response(raw, fixture(), SOURCE)
                self.assertEqual(result["translation"], translation)
                self.assertEqual(result["notes"], [])
                self.assertIn("joined", result["unplaced_annotations"][0]["reason"])

    def test_whitespace_apostrophes_and_paragraphs_are_preserved(self):
        raw = response()
        raw["translation"] = "L’affliction\u00a0;\n\nDieu délivre.\n"
        raw["annotations"] = [dict(raw["annotations"][0], target_text="affliction")]
        result = validate_response(raw, fixture(), SOURCE)
        self.assertEqual(result["segments"][0]["text"], "L’affliction")
        self.assertEqual("".join(s["text"] for s in result["segments"]), raw["translation"])

    def test_empty_or_malformed_annotation_arrays_do_not_erase_prose(self):
        for annotations in ([], None, [{"bad": "annotation"}], [None]):
            with self.subTest(annotations=annotations):
                raw = {"translation": "Translation.", "annotations": annotations, "uncertainties": []}
                result = validate_response(raw, fixture(), SOURCE)
                self.assertEqual(result["translation"], raw["translation"])
                self.assertEqual(result["notes"], [])

    def test_invalid_json_or_missing_blank_translation_stays_fatal(self):
        for raw in ("{", {}, {"translation": " "}, {"translation": 9}, []):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                validate_response(raw, fixture(), SOURCE)

    def test_ollama_fences_are_accepted_without_a_repair_request(self):
        raw = "```json\n" + json.dumps(response(), ensure_ascii=False) + "\n```"
        self.assertEqual(validate_response(raw, fixture(), SOURCE)["translation"], response()["translation"])


if __name__ == "__main__":
    unittest.main()
