"""Prompt fitting preserves complete, traceable blocks and prioritizes rarity."""

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fassaar_engine.report_v2.pipeline import build_messages, prompt_char_count
from fassaar_engine.report_v2.projection import build_translation_input
from fassaar_engine.report_v2.selection import fit_catalogue


def block(number, word, source="first", definition=None, role="original_lexicon_definition"):
    return {"reference": f"m-{number}", "meaning_id": number, "sense_id": number,
            "entry_id": number, "lexicon_slug": source, "lexicon_name": source,
            "headword": word, "definition_role": role,
            "definition": definition if definition is not None else word + " definition. " * 20,
            "references": []}


def catalogue(blocks, terms=None):
    terms = terms or [(item["headword"], [item["reference"]]) for item in blocks]
    by_ref = {item["reference"]: item for item in blocks}
    return {"sources": [{"slug": "first", "name": "First"}, {"slug": "second", "name": "Second"}],
            "blocks": blocks, "matches": [{"term": term, "origin": "surface", "candidates": [
                {"entry_id": by_ref[reference]["entry_id"], "headword": by_ref[reference]["headword"],
                 "matched_form": term, "match_type": "normalized", "references": [reference]}
                for reference in references]} for term, references in terms],
            "unmatched": ["unmatched original word"], "warnings": [],
            "database": {"path": "fixture.sqlite", "schema_version": 3}}


class SelectionTests(unittest.TestCase):
    def setUp(self):
        cache = patch.dict("os.environ", FASSAAR_PRESELECTION_CACHE="off")
        cache.start()
        self.addCleanup(cache.stop)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.frequency = Path(self.directory.name) / "frequency.txt"
        self.frequency.write_text("شائع\nمعروف\nنادر\nشَائِع\nأبا\nالأب\nالله\nله\n", encoding="utf-8")

    def fit(self, data, cap=1000000, max_meanings=0, text="شائع نادر مجهول", **kwargs):
        return fit_catalogue(data, text, "english", "", self.frequency, cap, max_meanings, screen_settings=dict(provider="ollama", route="ollama_cloud", model="gemma4:31b"), **kwargs)

    def test_screen_before_occurrence_cap(self):
        data = catalogue([block(i, "نادر") for i in range(1, 8)],
                         [("نادر", [f"m-{i}" for i in range(1, 8)])])
        def choose(_, payload):
            self.assertEqual(len(payload["references"]), 7)
            return {r: [] if r in {"m-1", "m-2", "m-3"} else ["1"]
                    for r in payload["references"]}
        with patch.dict("os.environ", OLLAMA_API_KEY="test"), patch(
                "fassaar_engine.report_v2.preselection._decide", side_effect=choose):
            kept, _, _ = self.fit(data, preselection={"type": "bab"})
        self.assertEqual(kept["supplied_references"], ["m-4", "m-5", "m-6"])

    def test_named_family_explanation(self):
        from fassaar_engine.report_v2.lexicon import _family_explanation
        for excerpt in ("«نهى عن القزع» هو أن يحلق بعض رأسه", "القَزَعُ: أن يحلق بعض الرأس"):
            span = _family_explanation(excerpt, "قزع")
            self.assertIn("يحلق", excerpt[span["start"]:span["end"]])
        self.assertIsNone(_family_explanation("مر ذكر القزع في الكتاب", "قزع"))
        self.assertIsNone(_family_explanation("المقزع هو كذا", "قزع"))

    def test_vowels_and_alias_ranking(self):
        from fassaar_engine.report_v2.analysis import vowel_agreement
        self.assertEqual(vowel_agreement("الْخُلْعِ", "خُلْعٌ"), 2)
        self.assertEqual(vowel_agreement("الخلع", "خُلْعٌ"), 0)
        self.assertLess(vowel_agreement("الْخُلْعِ", "خِلَعٌ"), 0)
        self.assertGreater(vowel_agreement("السَّلَمِ", "سَلَمٌ"), 0)
        data = catalogue([block(1, "خِلْعَةٌ"), block(2, "خُلْعٌ")],
                         [("الْخُلْعِ", ["m-1", "m-2"])])
        alias, exact = data["matches"][0]["candidates"]
        alias.update(match_type="explicit_plural", alias_support={"meaning_id": 1})
        exact.update(match_type="article_variant", direct_headword=True, vowel_agreement=2)
        kept, _, _ = self.fit(data, text="الْخُلْعِ", meanings_per_term=1)
        self.assertEqual(kept["supplied_references"], ["m-2"])

    def test_context_filter_before_limits(self):
        data = catalogue([block(1, "شائع"), block(2, "نادر")])
        context = {"kitab": "كتاب الطلاق", "type": "bab"}
        with patch.dict("os.environ", OLLAMA_API_KEY="test"), patch(
                "fassaar_engine.report_v2.preselection._decide", return_value={"m-1":["1"], "m-2":[]}) as decide:
            kept, msgs, _ = self.fit(data, max_meanings=1, preselection=context)
        self.assertEqual(decide.call_args.args[1]["context"], context)
        self.assertEqual(kept["supplied_references"], ["m-1"])
        self.assertNotIn("m-2", msgs[1]["content"])
        self.assertEqual(kept["selection"]["omission_reasons"]["m-2"], "context_mismatch")

    def test_context_filter_off_empty_and_fallback(self):
        data = catalogue([block(1, "نادر")])
        with patch.dict("os.environ", OLLAMA_API_KEY="test"), patch(
                "fassaar_engine.report_v2.preselection._decide", return_value={"m-1":[]}) as decide:
            original = self.fit(data)[0]
            decide.assert_not_called()
            self.assertEqual(self.fit(data, preselection={})[0]["blocks"], [])
            decide.side_effect = TimeoutError()
            with self.assertWarns(UserWarning):
                other = self.fit(data, preselection={})[0]
            self.assertEqual(original["blocks"], other["blocks"])
            self.assertEqual(other["selection"]["preselection"]["status"], "fallback")

    def test_note_free_passage_preserves_original_gloss_and_prompt_budget(self):
        gloss = "ولاء العتق"
        data = catalogue([block(1, "الولاء", definition=gloss)])
        selected, messages, size = self.fit(data, cap=5000, text="الولاء",
                                           output_format="text", include_notes=False,
                                           plain_passage=True)
        self.assertIn("only the translated passage", messages[0]["content"])
        self.assertIn("defining relationship", messages[0]["content"])
        self.assertIn(gloss, messages[1]["content"])
        self.assertEqual(selected["supplied_references"], ["m-1"])
        self.assertEqual(size, prompt_char_count(messages, "text"))
        self.assertLessEqual(size, 5000)

    def test_unknown_then_rare_then_common_and_input_unchanged(self):
        original = catalogue([block(1, "شائع"), block(2, "نادر"), block(3, "مجهول")])
        snapshot = deepcopy(original)
        selected, messages, size = self.fit(original)
        self.assertEqual([item["reference"] for item in selected["blocks"]], ["m-3", "m-2", "m-1"])
        self.assertEqual(original, snapshot)
        self.assertEqual(size, prompt_char_count(messages))
        self.assertEqual(selected["selection"]["prompt_chars"], size)
        priority = selected["selection"]["word_priority"]
        self.assertIsNone(priority[0]["frequency_rank"])
        self.assertEqual(priority[1]["frequency_rank"], 3)
        self.assertEqual(priority[2]["frequency_rank"], 1)  # Earliest normalized duplicate wins.

    def test_exact_budget_keeps_archival_definitions_and_shares_excerpts(self):
        data = catalogue([block(1, "شائع", definition="common " * 300),
                          block(2, "نادر", definition="original rare\n" * 300)])
        one, _, exact = self.fit(data, max_meanings=1)
        selected, messages, size = self.fit(data, cap=exact)
        self.assertEqual([item["reference"] for item in selected["blocks"]], ["m-2", "m-1"])
        self.assertEqual(selected["blocks"][0]["definition"], data["blocks"][1]["definition"])
        self.assertLessEqual(size, exact)
        self.assertEqual(size, prompt_char_count(messages))
        self.assertEqual(selected["selection"]["omitted_references"], [])
        self.assertEqual(set(selected["prompt_excerpts"]), {"m-1", "m-2"})
        self.assertNotIn(data["blocks"][1]["definition"], messages[1]["content"])
        self.assertEqual(selected["unmatched"], data["unmatched"])
        self.assertEqual([item["term"] for item in selected["matches"]], ["شائع","نادر"])

    def test_explicit_cap_applies_after_priority_and_prunes_sources(self):
        data = catalogue([block(1, "شائع", "second"), block(2, "نادر"), block(3, "مجهول")])
        selected, _, _ = self.fit(data, max_meanings=2)
        self.assertEqual([item["reference"] for item in selected["blocks"]], ["m-3", "m-2"])
        self.assertEqual([source["slug"] for source in selected["sources"]], ["first"])
        self.assertEqual(selected["selection"]["omitted_meanings"], 1)

    def test_oversized_rare_block_can_fit_as_excerpt(self):
        small = block(2, "شائع", definition="small complete definition")
        _, _, small_size = self.fit(catalogue([small]))
        data = catalogue([block(1, "مجهول", definition="huge " * 30000), small])
        selected, _, size = self.fit(data, cap=small_size + 256, max_meanings=1)
        self.assertEqual([item["reference"] for item in selected["blocks"]], ["m-1"])
        self.assertTrue(selected["prompt_excerpts"]["m-1"].endswith("…"))
        self.assertLessEqual(size, small_size + 256)
        self.assertIn("شائع", selected["selection"]["omitted_words"])

    def test_semantic_blocks_and_source_round_robin(self):
        blocks = [block(1, "نادر", role="source_context"), block(2, "نادر"),
                  block(3, "نادر"), block(4, "نادر", "second"), block(5, "نادر", "second")]
        data = catalogue(blocks, [("نادر", [item["reference"] for item in blocks])])
        selected, _, _ = self.fit(data, max_meanings=3)
        self.assertEqual([item["reference"] for item in selected["blocks"]], ["m-2", "m-4", "m-3"])

    def test_cross_reference_ownership_and_dangling_targets(self):
        rare, common = block(1, "نادر"), block(2, "شائع")
        rare["references"] = [{"text": "شائع", "target_references": ["m-2", "m-999"]}]
        data = catalogue([common, rare], [("نادر", ["m-1"]), ("شائع", ["m-2"])])
        selected, _, _ = self.fit(data, max_meanings=1)
        link = selected["blocks"][0]["references"][0]
        self.assertEqual(link["target_references"], [])
        self.assertEqual(link["omitted_target_references"], ["m-2", "m-999"])
        self.assertEqual(selected["selection"]["word_priority"][0]["omitted_meanings"], 1)
        complete, _, _ = self.fit(data)
        self.assertEqual([item["reference"] for item in complete["blocks"]], ["m-1", "m-2"])

    def test_frequency_conservative_clitics_exact_surface_and_phrases(self):
        data = catalogue([block(1, "وأبا"), block(2, "الله"), block(3, "شائع نادر")])
        # Legacy callers must supply actual lexical support for a prefix
        # analysis; arbitrary generated forms cannot determine frequency.
        data["matches"][0]["candidates"][0].update(headword="أبا", matched_form="أبا",
                                                     match_type="clitic_candidate")
        selected, _, _ = self.fit(data)
        ranks = {item["term"]: item["frequency_rank"] for item in selected["selection"]["word_priority"]}
        self.assertEqual(ranks["وأبا"], 5)  # Do not use weak accusative الأب rank 6.
        self.assertEqual(ranks["الله"], 7)  # Exact surface wins over له rank 8.
        self.assertEqual(ranks["شائع نادر"], 3)

    def test_empty_catalogue_can_fit_and_impossible_baseline_fails(self):
        empty = catalogue([])
        selected, _, size = self.fit(empty)
        self.assertEqual(selected["blocks"], [])
        self.assertEqual(selected["sources"], [])
        self.assertEqual(selected["selection"]["selected_meanings"], 0)
        with self.assertRaisesRegex(ValueError, "even with no lexicon definitions"):
            self.fit(empty, cap=size - 1)

    def test_no_owned_matches_cross_reference_falls_back_to_headword(self):
        common, rare = block(1, "شائع"), block(2, "نادر")
        rare["references"] = [{"target_references": ["m-1"]}]
        data = catalogue([common, rare])
        data["matches"] = []
        selected, _, _ = self.fit(data)
        self.assertEqual([item["reference"] for item in selected["blocks"]], ["m-2", "m-1"])
        rare_priority = selected["selection"]["word_priority"][0]
        self.assertEqual(rare_priority["origin"], "reference")
        self.assertEqual(rare_priority["selected_meanings"], 1)

    def test_zero_definitions_are_valid_when_every_block_is_oversized(self):
        _, _, baseline = self.fit(catalogue([]))
        data = catalogue([block(1, "مجهول", definition="huge" * 100000)])
        selected, _, size = self.fit(data, cap=baseline + 256)
        self.assertEqual(selected["blocks"], [])
        self.assertLessEqual(size, baseline + 256)
        self.assertEqual(selected["selection"]["omitted_meanings"], 1)

    def test_large_cap_does_not_supply_entire_family(self):
        definitions = [block(number, "نادر") for number in range(1, 81)]
        context = block(81, "نادر", role="source_context")
        context["evidence_kind"] = "phrase_attestation"
        family = block(82, "نادر", role="source_context")
        family["evidence_kind"] = "family_context"
        data = catalogue(definitions + [context, family], [("نادر", ["m-1"])])
        data["matches"][0]["candidates"][0]["references"] = [item["reference"] for item in definitions]
        data["matches"][0]["candidates"].extend([
            {"match_type": "fts_phrase", "references": ["m-81"]},
            {"match_type": "root_family_context", "references": ["m-82"]}])
        selected, messages, size = self.fit(data, cap=5000000)
        self.assertEqual(selected["supplied_references"], ["m-1", "m-2", "m-3"])
        self.assertLess(size, 5000000)
        self.assertEqual(len(build_translation_input("نادر", "english", selected)["meanings"]), 3)
        self.assertNotIn('"meaning_ids"', messages[-1]["content"])
        self.assertEqual(selected["selection"]["omitted_meanings"], 79)
        reduced, _, _ = self.fit(data, meanings_per_term=2)
        self.assertEqual(reduced["supplied_references"], ["m-1", "m-2"])

    def test_trusted_canonical_frequency_overrides_rare_surface(self):
        self.frequency.write_text("يقول\nنادر\nفيقول\nقول\nالله\nله\nوأبا\nأبا\nالأب\n", encoding="utf-8")
        data = catalogue([block(1, "فيقول"), block(2, "نادر"), block(3, "الله"), block(4, "وأبا")])
        data["matches"][0].update(frequency_form="يقول", frequency_confidence="trusted")
        data["matches"][2]["candidates"][0].update(headword="له", matched_form="له",
                                                     match_type="clitic_candidate")
        data["matches"][3]["candidates"][0].update(headword="الأب", matched_form="الأب",
                                                     match_type="possible_accusative_alif_candidate")
        selected, _, _ = self.fit(data)
        priority = {item["term"]: item for item in selected["selection"]["word_priority"]}
        self.assertEqual(priority["فيقول"]["frequency_rank"], 1)
        self.assertEqual(priority["فيقول"]["frequency_match"], "يقول")
        self.assertEqual(priority["فيقول"]["surface_frequency_rank"], 3)
        self.assertEqual(priority["فيقول"]["canonical_frequency_rank"], 1)
        self.assertEqual(priority["فيقول"]["canonical_frequency_confidence"], "trusted")
        self.assertEqual(priority["الله"]["frequency_rank"], 5)
        self.assertEqual(priority["وأبا"]["frequency_rank"], 7)
        self.assertNotIn("m-4", selected["supplied_references"])
        self.assertEqual(selected["supplied_references"], ["m-3", "m-2", "m-1"])

    def test_uncertain_lemma_does_not_change_frequency(self):
        self.frequency.write_text("قول\nنادر\nفيقول\n", encoding="utf-8")
        data = catalogue([block(1, "فيقول"), block(2, "نادر")])
        data["matches"][0].update(frequency_form="قول", frequency_confidence="uncertain")
        selected, _, _ = self.fit(data)
        priority = selected["selection"]["word_priority"]
        self.assertEqual(priority[0]["term"], "فيقول")
        self.assertEqual(priority[0]["frequency_rank"], 3)

    def test_occurrences_keep_different_contextual_shortlists(self):
        data = catalogue([block(1, "القريب", definition="القتال العدو"),
                          block(2, "القريب", definition="القرابة العدالة")],
                         [("القريب", ["m-1", "m-2"]), ("القريب", ["m-1", "m-2"])])
        data["matches"][0].update(id="t1", start=0, end=6, clause_id=0, context="القتال العدو")
        data["matches"][1].update(id="t2", start=7, end=13, clause_id=1, context="القرابة العدالة")
        snapshot = deepcopy(data)
        selected, messages, _ = self.fit(data, text="القريب القريب", meanings_per_term=1)
        self.assertEqual(selected["supplied_references"], ["m-1", "m-2"])
        terms = build_translation_input("القريب القريب", "english", selected)["terms"]
        self.assertEqual([(term["id"], term["meaning_ids"]) for term in terms],
                         [("t1", ["m-1"]), ("t2", ["m-2"])])
        self.assertEqual(selected["matches"][1]["clause_id"], 1)
        self.assertEqual(data, snapshot)

    def test_required_dependencies_are_atomic_and_count_toward_limits(self):
        first, target = block(1, "نادر"), block(2, "هدف")
        first["dependency_references"] = ["m-2"]
        data = catalogue([first, target], [("نادر", ["m-1"])])
        omitted, _, _ = self.fit(data, max_meanings=1)
        self.assertEqual(omitted["supplied_references"], [])
        selected, _, _ = self.fit(data, max_meanings=2)
        self.assertEqual(selected["supplied_references"], ["m-1", "m-2"])
        limited, _, _ = self.fit(data, meanings_per_term=1)
        self.assertEqual(limited["supplied_references"], [])
        first["dependency_references"] = ["m-999"]
        missing, _, _ = self.fit(data)
        self.assertEqual(missing["supplied_references"], [])

    def test_rejected_bundle_does_not_break_later_shared_dependency(self):
        huge, target, small = block(1, "نادر", definition="huge" * 100000), block(2, "هدف"), block(3, "نادر")
        huge["dependency_references"] = ["m-2"]
        small["dependency_references"] = ["m-2"]
        fitting = catalogue([target, small], [("نادر", ["m-3"])])
        _, _, budget = self.fit(fitting)
        data = catalogue([huge, target, small], [("نادر", ["m-1", "m-3"])])
        selected, _, size = self.fit(data, cap=budget)
        self.assertEqual(selected["supplied_references"], ["m-3", "m-2"])
        self.assertEqual(size, budget)

    def test_cycles_terminate_and_context_cannot_be_a_semantic_dependency(self):
        first, target = block(1, "نادر"), block(2, "هدف")
        first["dependency_references"] = ["m-2"]
        target["dependency_references"] = ["m-1"]
        data = catalogue([first, target], [("نادر", ["m-1"])])
        selected, _, _ = self.fit(data)
        self.assertEqual(selected["supplied_references"], ["m-1", "m-2"])
        target["evidence_kind"] = "family_context"
        selected, _, _ = self.fit(data)
        self.assertEqual(selected["supplied_references"], [])

    def test_exact_incremental_cost_with_shared_qualifiers_and_escaped_text(self):
        first, second = block(1, "نادر", definition='سطر\n"تعريف" \\ نهاية'), block(2, "شائع")
        qualifier = {"id": "q-1", "text": "شرح لازم\nمع علامات: \"قيد\""}
        first["qualifiers"] = [qualifier]
        second["qualifiers"] = [qualifier]
        data = catalogue([first, second])
        for mode, output_format in (("schema", "json"), ("prompt", "json"),
                                    ("schema", "text"), ("prompt", "text")):
            with self.subTest(mode=mode, output_format=output_format):
                selected, messages, size = self.fit(data, json_mode=mode, output_format=output_format)
                self.assertEqual(size, prompt_char_count(messages, output_format=output_format))
                self.assertEqual(selected["selection"]["prompt_chars"], size)
                payload = build_translation_input("شائع نادر مجهول", "english", selected)
                self.assertEqual(len(payload["qualifiers"]), 1)
                self.assertEqual(messages[-1]["content"].count(qualifier["text"]), 1)
                self.assertEqual(messages[-1]["content"].count(first["definition"]), 1)
                exact, _, exact_size = self.fit(data, cap=size, json_mode=mode, output_format=output_format)
                self.assertEqual(exact["supplied_references"], selected["supplied_references"])
                self.assertEqual(exact_size, size)

    def test_message_serialization_is_not_repeated_for_every_candidate(self):
        definitions = [block(number, "نادر") for number in range(1, 81)]
        data = catalogue(definitions, [("نادر", ["m-1"])])
        data["matches"][0]["candidates"][0]["references"] = [item["reference"] for item in definitions]
        with patch("fassaar_engine.report_v2.selection.build_messages", wraps=build_messages) as build:
            selected, _, _ = self.fit(data, meanings_per_term=10)
        self.assertEqual(len(selected["blocks"]), 3)
        self.assertEqual(build.call_count, 2)  # empty baseline and final provider request

    def test_diagnostics_are_not_part_of_the_prompt_and_manifest_is_explicit(self):
        data = catalogue([block(1, "نادر"), block(2, "شائع")])
        data["blocks"][0]["notes"] = [{"note_text": "archive only" * 10000}]
        data["retrieval_manifest"] = {"index_version": 1, "retrieved_references": ["m-1", "m-2"]}
        selected, messages, _ = self.fit(data, max_meanings=1)
        self.assertEqual(selected["supplied_references"], ["m-1"])
        self.assertEqual(selected["retrieval_manifest"]["supplied_references"], ["m-1"])
        self.assertEqual(selected["retrieval_manifest"]["retrieved_references"], ["m-1", "m-2"])
        self.assertNotIn("archive only", messages[-1]["content"])
        self.assertNotIn("omission_reasons", messages[-1]["content"])

    def test_alias_support_is_specific_to_its_meaning_after_entry_aggregation(self):
        data = catalogue([block(1, "حد"), block(2, "حد")], [("حدود", ["m-1", "m-2"])])
        data["matches"][0]["candidates"] = [{
            "entry_id": 1, "headword": "حد", "match_type": "explicit_plural",
            "references": ["m-1", "m-2"],
            "alias_support": {"meaning_id": 1},
            "reference_support": {
                "m-1": {"match_type": "normalized"},
                "m-2": {"match_type": "explicit_plural", "alias_support": {"meaning_id": 2}},
            }}]
        selected, _, _ = self.fit(data, meanings_per_term=1)
        self.assertEqual(selected["supplied_references"], ["m-2"])
        self.assertEqual(list(selected["matches"][0]["candidates"][0]["reference_support"]), ["m-2"])

    def test_text_prompt_uses_no_schema_allowance_and_retains_rare_evidence_at_exact_cap(self):
        rare = block(1, "نادر", definition="Rare complete definition.\n" * 80)
        common = block(2, "شائع", definition="Common complete definition.\n" * 80)
        data = catalogue([common, rare])
        _, _, cap = self.fit(data, max_meanings=1, output_format="text")
        selected, messages, size = self.fit(data, cap=cap, output_format="text")
        self.assertEqual(selected["supplied_references"], ["m-1","m-2"])
        self.assertLessEqual(size, cap)
        self.assertEqual(size, sum(len(message["content"]) for message in messages))
        self.assertEqual(size, prompt_char_count(messages, output_format="text"))
        self.assertIn(selected["prompt_excerpts"]["m-1"], messages[-1]["content"])
        self.assertEqual(selected["blocks"][0]["definition"], rare["definition"])
        self.assertLess(messages[-1]["content"].index("شائع نادر مجهول"),
                        messages[-1]["content"].index("[m-1]"))
        _, _, empty_size = self.fit(catalogue([]), output_format="text")
        with self.assertRaisesRegex(ValueError, "even with no lexicon definitions"):
            self.fit(catalogue([]), cap=empty_size - 1, output_format="text")

    def test_shared_meaning_is_rendered_once_for_multiple_source_occurrences(self):
        data = catalogue([block(1, "نادر")], [("نادر", ["m-1"]), ("نادر", ["m-1"])])
        data["matches"][0].update(id="t1", start=0, end=4)
        data["matches"][1].update(id="t2", start=5, end=9)
        for output_format in ("text", "json"):
            with self.subTest(output_format=output_format):
                selected, messages, size = self.fit(data, text="نادر نادر", output_format=output_format)
                self.assertEqual(selected["supplied_references"], ["m-1"])
                self.assertEqual(len(selected["matches"]), 2)
                self.assertEqual(messages[-1]["content"].count(data["blocks"][0]["definition"]), 1)
                self.assertEqual(size, prompt_char_count(messages, output_format=output_format))
    def test_vocalization_conflict_is_penalized_without_deleting_real_ambiguity(self):
        data = catalogue([block(1, "المخيط"), block(2, "المخيط")], [("المخيط", ["m-1", "m-2"])])
        data["matches"][0]["candidates"] = [{
            "entry_id": 1, "headword": "المخيط", "match_type": "normalized",
            "references": ["m-1", "m-2"], "vocalization_conflict": True,
            "reference_support": {
                "m-1": {"match_type": "exact", "vocalization_conflict": True},
                "m-2": {"match_type": "normalized", "vocalization_conflict": False},
            }}]
        selected, _, _ = self.fit(data, meanings_per_term=1)
        self.assertEqual(selected["supplied_references"], ["m-2"])
        selected, _, _ = self.fit(data, meanings_per_term=2)
        self.assertEqual(selected["supplied_references"], ["m-2", "m-1"])

    def test_phrase_relations_do_not_inherit_global_semantic_role(self):
        data = catalogue([block(1, "غير مرتبط"), block(2, "غير مرتبط"), block(3, "غير مرتبط")],
                         [("لومة لائم", ["m-1", "m-2", "m-3"])])
        data["matches"][0]["candidates"] = [{
            "match_type": "attested_phrase", "references": ["m-1", "m-2", "m-3"],
            "reference_support": {ref: {"match_type": "attested_phrase", "evidence_kind": "phrase_attestation"}
                                  for ref in ("m-1", "m-2", "m-3")}}]
        selected, _, _ = self.fit(data)
        self.assertEqual(selected["supplied_references"], ["m-1"])
        self.assertEqual(selected["blocks"][0]["definition_role"], "original_lexicon_definition")
        support = selected["matches"][0]["candidates"][0]["reference_support"]["m-1"]
        self.assertEqual(support["evidence_kind"], "phrase_attestation")

    def test_same_reference_keeps_different_evidence_role_per_occurrence(self):
        data = catalogue([block(1, "لوم")], [("لوم", ["m-1"]), ("لومة لائم", ["m-1"])])
        data["matches"][0].update(id="t1", start=0, end=3)
        data["matches"][1].update(id="t2", start=4, end=13)
        data["matches"][1]["candidates"][0].update(
            match_type="attested_phrase",
            reference_support={"m-1": {"match_type": "attested_phrase", "evidence_kind": "phrase_attestation"}})
        selected, _, _ = self.fit(data, text="لوم لومة لائم")
        self.assertEqual(selected["supplied_references"], ["m-1"])
        kinds = [match["candidates"][0]["reference_support"]["m-1"]["evidence_kind"]
                 for match in selected["matches"]]
        self.assertEqual(kinds, ["lexical_definition", "phrase_attestation"])

    def test_semantic_relation_precedes_stronger_attestation_match(self):
        data = catalogue([block(1, "نادر"), block(2, "نادر")], [("نادر", ["m-1", "m-2"])])
        data["matches"][0]["candidates"] = [
            {"match_type": "attested_phrase", "references": ["m-1"],
             "reference_support": {"m-1": {"evidence_kind": "phrase_attestation"}}},
            {"match_type": "definition_text_candidate", "references": ["m-2"]}]
        selected, _, _ = self.fit(data, max_meanings=1)
        self.assertEqual(selected["supplied_references"], ["m-2"])


if __name__ == "__main__":
    unittest.main()
