"""Bounded morphology and source-occurrence invariants."""
import unittest

from fassaar_engine.report_v2.analysis import analyse_occurrences, search_hypotheses, vocalization_conflict


class AnalysisTests(unittest.TestCase):
    def test_source_offsets_and_repeated_words_remain_distinct(self):
        text = "القريب والبعيد؛ القريب والبعيد"
        occurrences, _ = analyse_occurrences(text)
        self.assertEqual(len(occurrences),4)
        self.assertNotEqual(occurrences[0]["id"],occurrences[2]["id"])
        self.assertNotEqual(occurrences[0]["clause_id"],occurrences[2]["clause_id"])
        for row in occurrences:
            self.assertEqual(text[row["start"]:row["end"]],row["surface"])

    def test_no_lexical_lam_or_unmarked_final_alif_stripping(self):
        known = {"آئم","ألومة","أدو","أدى","له"}
        for surface in ("لَائِمٍ","لَوْمَةُ","الله","والله","لله"):
            forms = [row["form"] for row in search_hypotheses(surface,known)]
            self.assertNotIn("آئم",forms)
            self.assertNotIn("ألومة",forms)
            self.assertNotIn("له",forms)
        methods = [row["method"] for row in search_hypotheses("أَدُّوا",known)]
        self.assertIn("weak_final_plural_verb_hypothesis",methods)
        self.assertFalse(any("accusative" in method for method in methods))

    def test_vocalization_compares_internal_marks_but_ignores_case(self):
        self.assertTrue(vocalization_conflict("الْمَخِيطَ","مِخْيَطٌ"))
        self.assertFalse(vocalization_conflict("الْكِتَابَ","كِتَابٌ"))
        self.assertFalse(vocalization_conflict("كتاب","كِتَابٌ"))
        self.assertTrue(vocalization_conflict("الْبَرُّ","بُرٌّ"))

    def test_frequency_conjunction_and_optional_stems_are_honest(self):
        rows, unassigned = analyse_occurrences("فَيَقُولُ",{"قول"},["قول"])
        self.assertEqual(rows[0]["frequency_form"],"يقول")
        self.assertEqual(rows[0]["frequency_confidence"],"trusted")
        self.assertEqual(unassigned,["قول"])
        self.assertLessEqual(len(rows[0]["analyses"]),4)


if __name__ == "__main__":
    unittest.main()
