import unittest

from fassaar_engine.report_v2.analysis import analyse_occurrences, search_hypotheses, vowel_agreement


class SegmentationTests(unittest.TestCase):
    def test_examples_are_bounded_and_keep_offsets(self):
        examples = {"وَبِأَمْوَالِهِمْ": "أموال", "فَلِلْمُعْتِقِ": "معتق",
                    "وَشُفْعَتِهِ": "شفعة", "بِخُلْعِهَا": "خلع",
                    "فَاسْتَغْفَرُوا": "استغفر", "وَالْمُكَاتَبُونَ": "مكاتب"}
        text = "، ".join(examples)
        known = (set(examples.values()) - {"استغفر"}) | {"غفر"}
        words, _ = analyse_occurrences(text, known)
        self.assertEqual(len(words), len(examples))
        for word in words:
            term = text[word["start"]:word["end"]]
            self.assertEqual(term, word["term"])
            forms = {a["form"]: a for a in word["analyses"]}
            self.assertLessEqual(len(forms), 4)
            self.assertEqual(len(forms), len(word["analyses"]))
            segment = forms[examples[term]]
            self.assertEqual(segment["confidence"], "uncertain")
            self.assertNotEqual(segment["form"], word["frequency_form"])
        marked = words[1]["analyses"][-1]["vocalized_stem"]
        self.assertLess(vowel_agreement(marked, "مُعْتَقٌ"), 0)
        self.assertGreater(vowel_agreement(marked, "مُعْتِقٌ"), 0)

    def test_no_blind_suffix_or_prefix_stripping(self):
        known = {"هار", "رمض", "سليم", "علي", "يصل", "تاب", "لام", "كتاب", "كلام"}
        for term in ("هارون", "رمضان", "سليمان", "عليكم", "عليه", "يصلي", "اسمها"):
            self.assertFalse(any(a["method"] == "morphological_candidate"
                                 for a in search_hypotheses(term, known)), term)
        self.assertEqual([a["form"] for a in search_hypotheses("كتابه", known)], ["كتابه", "كتاب"])
        self.assertEqual([a["form"] for a in search_hypotheses("كلامه", known)], ["كلامه", "كلام"])
        self.assertEqual(len(search_hypotheses("كتابه", known | {"كتابه"})), 1)

    def test_inflections_and_cache_isolation(self):
        for word, stem in [("بكتابهم", "كتاب"), ("وَبِالْكِتَابِ", "كتاب"),
                           ("سيارات", "سيارة"), ("الكاتبين", "كاتب"),
                           ("الكاتبان", "كاتب"), ("كتبوا", "كتب"), ("كِتَابِي", "كتاب")]:
            self.assertIn(stem, [a["form"] for a in search_hypotheses(word, {stem})], word)
            self.assertNotIn(stem, [a["form"] for a in search_hypotheses(word, {"غير"})])
        self.assertEqual(len(search_hypotheses("بخلعها")), 1)


if __name__ == "__main__":
    unittest.main()
