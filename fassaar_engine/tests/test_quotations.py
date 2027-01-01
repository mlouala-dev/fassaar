import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fassaar_engine.report_v2.lexicon import retrieve_catalogue
from fassaar_engine.report_v2.quotations import MAX_QUERIES, align, excerpt
from fassaar_engine.report_v2.selection import fit_catalogue
from fassaar_engine.tests.test_report_index import create_search_fixture


def find(source, definition):
    return align(source, lambda query: [{"meaning_id": 1, "definition": definition}])


class QuotationTests(unittest.TestCase):
    def test_offsets_and_verbatim_gloss(self):
        source = "إذا بَدَا حَاجِبُ الشَّمْسِ فأخروا الصلاة"
        definition = "وفي الحديث «بدا حاجب الشمس» أي حرفها. كلام آخر."
        [(hit, _)] = find(source, definition)
        self.assertEqual(source[hit["start"]:hit["end"]], "بَدَا حَاجِبُ الشَّمْسِ")
        self.assertEqual(excerpt(definition, hit, 70), "… بدا حاجب الشمس» أي حرفها. …")
        self.assertEqual(excerpt(definition, hit, 12), "")

    def test_explanation_after_one_particle(self):
        source = "تدعها تأكل من خشاش الأرض"
        [(hit, _)] = find(source, "«تدعها تأكل من في خشاش الأرض» أي هوامها.")
        self.assertFalse(hit["exact"])
        self.assertEqual(hit["aligned"], 5)

    def test_no_gloss_wrong_reading_and_boilerplate(self):
        for source, definition in [
                ("بدا حاجب الشمس", "بدا حاجب الشمس ثم غاب."),
                ("بدا حاجب الشمس", "بدا حاجب الشمس. أي حرفها."),
                ("بدا حاجب الشمس", "بدا. حاجب الشمس أي حرفها."),
                ("بدا حاجب الشمس", "بدا حاجب الشمس أيّ رجل؟"),
                ("بدا حَاجِب الشمس", "بدا حَاجَب الشمس أي حرفها."),
                ("اللهم إني أعوذ بك", "«اللهم إني أعوذ بك» أي أستجير."),
                ("الرؤيا الصالحة جزء من سبعين جزءا من النبوة",
                 "«الرؤيا الصالحة جزء من خمسة وعشرين جزءا من النبوة» أي كذا.")]:
            with self.subTest(definition=definition):
                self.assertFalse(find(source, definition))

    def test_query_cap(self):
        calls = []
        align(" ".join("مفتاح"+chr(0x0621+n) for n in range(34)), lambda q: calls.append(q) or [])
        self.assertLessEqual(len(calls), MAX_QUERIES)
        self.assertTrue(calls)

    def test_fts_scope_screening_and_projection(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"source.sqlite"
            index = Path(folder)/"search.sqlite"
            create_search_fixture(path)
            source = "لا تصحب الملائكة رفقة فيها جرس"
            definition = "في الحديث «لا تصحب الملائكة رفقة فيها جرس» هو الجلجل."
            with closing(sqlite3.connect(path)) as db:
                db.execute("UPDATE meanings SET meaning_text=? WHERE id=105", (definition,))
                db.commit()
            excluded = retrieve_catalogue(path, source, index_path=index, lexicons=["first"])
            self.assertFalse(excluded["retrieval_manifest"]["explained_quotes"])
            cat = retrieve_catalogue(path, source, index_path=index)
            [hit] = cat["retrieval_manifest"]["explained_quotes"]
            self.assertEqual((hit["reference"],hit["aligned"]), ("m-105",6))
            self.assertEqual(next(b["definition"] for b in cat["blocks"] if b["reference"]=="m-105"), definition)
            args = (cat, source, "fr", "", path, 12000)
            selected, messages, size = fit_catalogue(*args, frequency_index=({},100))
            self.assertLessEqual(size, 12000)
            self.assertIn("m-105",selected["supplied_references"])
            self.assertEqual(messages[1]["content"].count("explained passage"),1)
            self.assertIn("هو الجلجل", messages[1]["content"])
            with patch("fassaar_engine.report_v2.preselection.screen",return_value=({"m-105"},{"status":"completed"})):
                selected, messages, _ = fit_catalogue(*args,frequency_index=({},100),preselection={})
                self.assertNotIn("m-105",selected["supplied_references"])
                self.assertNotIn("هو الجلجل", messages[1]["content"])
