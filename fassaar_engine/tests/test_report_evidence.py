"""Evidence repairs return original text; no fuzzy or invented evidence."""

import unittest

from fassaar_engine.report_v2.evidence import canonical_quote, resolve_source_word


class QuoteRecoveryTests(unittest.TestCase):
    def test_case_typography_and_whitespace_restore_original(self):
        definition = "Herbage, whether fresh or dry: one's seed-produce\n increased."
        self.assertEqual(canonical_quote("herbage, whether fresh or dry", definition),
                         "Herbage, whether fresh or dry")
        self.assertEqual(canonical_quote("one’s seed–produce increased", definition),
                         "one's seed-produce\n increased")
        self.assertEqual(canonical_quote('“Herbage, whether fresh or dry”', definition),
                         "Herbage, whether fresh or dry")

    def test_arabic_vowels_and_decomposed_hamza_restore_exact_slice(self):
        definition = "قال: ا\u0654َبٌّ هو الْمَرْعَى."
        self.assertEqual(canonical_quote("أب هو المرعى", definition),
                         "ا\u0654َبٌّ هو الْمَرْعَى")
        self.assertIsNone(canonical_quote("اب هو المرعى", definition))

    def test_normalized_ambiguity_is_not_resolved_by_guessing(self):
        self.assertIsNone(canonical_quote("علم", "عَلِمَ ثم عِلْمٌ"))
        self.assertEqual(canonical_quote("عِلْمٌ", "عَلِمَ ثم عِلْمٌ"), "عِلْمٌ")
        self.assertEqual(canonical_quote("HERBAGE", "herbage; herbage"), "herbage")

    def test_paraphrase_and_stitched_ellipsis_are_not_quotes(self):
        definition = "Herbage, whether fresh or dry: or pasture, not sown by men."
        self.assertIsNone(canonical_quote("Plants eaten by animals", definition))
        self.assertIsNone(canonical_quote("Herbage ... not sown by men", definition))
        self.assertIsNone(canonical_quote("Herbage … not sown by men", definition))
        self.assertEqual(canonical_quote("", definition), "")

    def test_compatibility_expansion_must_match_whole_original_cluster(self):
        self.assertEqual(canonical_quote("office", "oﬃce"), "oﬃce")
        self.assertIsNone(canonical_quote("f", "ﬃ"))
        self.assertIsNone(canonical_quote("ا", "ا\u0654"))
        self.assertIsNone(canonical_quote("ا", "ا\u0653"))
        self.assertIsNone(canonical_quote("ب", "ب\u0654"))


class SourceWordRecoveryTests(unittest.TestCase):
    def catalogue(self, term="وَأَبًّا", origin="surface", references=None):
        return {"matches": [{"term": term, "origin": origin, "candidates": [{
            "headword": "أَبٌّ", "matched_form": "أب", "entry_id": 6003,
            "references": ["m-13518"] if references is None else references,
        }]}]}

    def test_normalized_word_restores_source_vocalization(self):
        self.assertEqual(resolve_source_word("الحكمة", "هذه الْحِكْمَةُ خير", {}, []),
                         "الْحِكْمَةُ")
        self.assertEqual(resolve_source_word("أب", "ا\u0654َبٌّ", {}, []), "ا\u0654َبٌّ")

    def test_lemma_or_article_recovers_only_cited_catalogue_surface(self):
        source = "وَفَاكِهَةً وَأَبًّا"
        for claim in ("أب", "أَبٌّ", "الأب"):
            with self.subTest(claim=claim):
                self.assertEqual(resolve_source_word(claim, source, self.catalogue(), ["m-13518"]),
                                 "وَأَبًّا")
        self.assertIsNone(resolve_source_word("أب", source, self.catalogue(), ["m-999"]))
        self.assertIsNone(resolve_source_word("أب", source, self.catalogue(origin="lemma"), ["m-13518"]))

    def test_no_arbitrary_substrings_or_unsupported_lemma(self):
        self.assertIsNone(resolve_source_word("علم", "مُعَلِّمٌ", {}, []))
        self.assertIsNone(resolve_source_word("حكمة", "الحكمة", {}, []))
        self.assertIsNone(resolve_source_word("أب", "وأبا", self.catalogue(term="invented"), ["m-13518"]))

    def test_ambiguous_source_forms_are_left_unresolved(self):
        self.assertIsNone(resolve_source_word("علم", "عَلِمَ عِلْمٌ", {}, []))
        self.assertEqual(resolve_source_word("عِلْمٌ", "عَلِمَ عِلْمٌ", {}, []), "عِلْمٌ")
        catalogue = self.catalogue(term="وأبا")
        catalogue["matches"].extend(self.catalogue(term="وأب") ["matches"])
        self.assertIsNone(resolve_source_word("أب", "وأبا وأب", catalogue, ["m-13518"]))


if __name__ == "__main__":
    unittest.main()
