import unittest
from fassaar_engine.report_v2.analysis import analyse_occurrences
from fassaar_engine.report_v2.lexical_policy import formula_positions, review_budget


class Corpus:
    def lookup(self, word):
        raise AssertionError("rank already available")


class PolicyTests(unittest.TestCase):
    def remaining(self, text, kind=None):
        words, _ = analyse_occurrences(text)
        mask = formula_positions(text, words, kind)
        self.assertTrue(all(text[w["start"]:w["end"]] == w["term"] for w in words))
        return [w["normalized"] for i, w in enumerate(words) if i not in mask]

    def test_isolated_and_repeated_occurrences(self):
        self.assertEqual(self.remaining("صلى الله عليه وسلم"), ["صلى","الله","عليه","وسلم"])
        self.assertEqual(self.remaining("نهى رسول الله صَلَّى اللهُ عليه وسلم عن بيع السَّلَمِ"),
                         ["نهى", "عن", "بيع", "السلم"])
        self.assertEqual(self.remaining("قال النبي ﷺ وسلم"), ["قال","وسلم"])
        self.assertEqual(self.remaining("قال رضي الله عنه قولاً"), ["قال","قولا"])
        self.assertEqual(self.remaining("صلى الله. عليه وسلم زيد"), ["صلى","الله","عليه","وسلم","زيد"])

    def test_heading_scope(self):
        self.assertEqual(self.remaining("بَابُ مَا جَاءَ فِي الْخُلْعِ","bab"), ["الخلع"])
        self.assertEqual(self.remaining("باب البيت"), ["باب","البيت"])
        self.assertEqual(self.remaining("كتاب","kitab"), ["كتاب"])

    def test_rarity_and_exceptions(self):
        def cap(word, rank, **kwargs):
            return review_budget(dict(origin="surface",term=word,**kwargs),
                                 "قال عن البيع", Corpus(), rank, 15)
        self.assertEqual(cap("عن",183), 0)
        self.assertEqual(cap("نهى",782), 3)
        self.assertEqual(cap("السَّلَمِ",133), 15)
        self.assertEqual(cap("سلم",133,heading_focus=True), 15)
        self.assertEqual(cap("مال",800,technical_context=True), 15)
        self.assertEqual(cap("غريب",None), 12)
        self.assertEqual(cap("قزع",6739), 15)
        self.assertEqual(review_budget({"origin":"phrase","term":"بيع الغرر"},
                                       "عن بيع الغرر", Corpus(), 100,15), 15)
        self.assertEqual(review_budget({"origin":"surface","term":"عن"},
                                       "قال عن البيع", {}, 5,15), 15)
