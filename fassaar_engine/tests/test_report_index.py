"""Local lexical cache and conservative relation extraction."""
from pathlib import Path
from contextlib import closing
import hashlib
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fassaar_engine.report_v2.search_index import explicit_aliases, inline_gloss_spans, open_search_index


def create_search_fixture(path):
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript("""
            PRAGMA user_version=3;
            CREATE TABLE lexicons(id INTEGER,slug TEXT,name TEXT,description TEXT);
            CREATE TABLE roots(id INTEGER,lexicon_id INTEGER,root_text TEXT);
            CREATE TABLE entries(id INTEGER,lexicon_id INTEGER,root_id INTEGER,headword TEXT,entry_type TEXT,position INTEGER);
            CREATE TABLE senses(id INTEGER,entry_id INTEGER,position INTEGER);
            CREATE TABLE meanings(id INTEGER,sense_id INTEGER,meaning_text TEXT,position INTEGER);
            CREATE TABLE sense_references(id INTEGER,sense_id INTEGER,reference_text TEXT,position INTEGER);
            CREATE TABLE article_terms(entry_id INTEGER,role TEXT);
            CREATE TABLE source_sense_units(sense_id INTEGER,entry_id INTEGER,unit_kind TEXT,extraction_method TEXT,
              extraction_metadata_json TEXT,source_book_id INTEGER,article_id INTEGER);
            CREATE TABLE book_articles(id INTEGER,heading TEXT,article_text TEXT);
            CREATE TABLE sense_source_rows(sense_id INTEGER,source_row_id INTEGER,position INTEGER);
            CREATE TABLE book_rows(id INTEGER,source_book_id INTEGER,source_rowid INTEGER,page INTEGER,
              idx INTEGER,row_kind TEXT,content BLOB);
            INSERT INTO lexicons VALUES(1,'first','First',''),(2,'second','Second','');
            INSERT INTO roots VALUES(1,1,'وبر'),(2,1,'حد'),(3,2,'أدى'),(4,2,'لوم'),(5,1,'الم'),(6,1,'ايم'),(7,1,'قول');
            INSERT INTO entries VALUES(1,1,1,'وَبَرٌ','',1),(2,1,2,'حَدٌّ','',2),(3,2,3,'أدى','',1),
              (4,2,4,'لوم','',2),(5,1,5,'أَلُومَةٌ','',3),(6,1,6,'آئِمٌ','',4),(7,1,7,'قَوْلٌ','',5);
            INSERT INTO senses VALUES(1,1,1),(2,2,1),(3,3,1),(4,4,1),(5,4,2),(6,5,1),(7,6,1),(8,7,1);
            INSERT INTO meanings VALUES(101,1,'Camel hair; noun of unity with ة: plural أَوْبَارٌ.',1),
              (102,2,'A prescribed punishment; plural حُدُودٌ.',1),
              (103,3,'الأداء: دفع الحق وتوفيته. إِنَّ اللَّهَ يَأْمُرُكُمْ أَنْ تُؤَدُّوا الْأَماناتِ.',1),
              (104,4,'اللَّوْمَةُ: عذل الإنسان.',1),(105,5,'ولا يخافون لومة لائم',1),
              (106,6,'Baseness.',1),(107,7,'Unmarried.',1),(108,8,'A saying.',1);
            INSERT INTO article_terms VALUES(3,'heading'),(4,'heading');
            INSERT INTO source_sense_units VALUES(3,3,'source_paragraph','source_paragraph','{}',1,1),
              (4,4,'source_paragraph','source_paragraph','{}',1,2),
              (5,4,'source_paragraph','source_paragraph','{}',1,2);
            INSERT INTO book_articles VALUES(1,'أدى','Full performance article.'),(2,'لوم','Full blame article.');
            INSERT INTO sense_source_rows VALUES(3,1,1);
            INSERT INTO book_rows VALUES(1,1,9,2,1,'body',X'3C703E65766964656E63653C2F703E');
        """)
        connection.commit()


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.source = Path(self.directory.name)/"lexicon.sqlite"
        self.index = Path(self.directory.name)/"search.sqlite"
        create_search_fixture(self.source)

    def test_reuses_valid_cache_and_keeps_original_database_unchanged(self):
        before = hashlib.sha256(self.source.read_bytes()).digest()
        with open_search_index(self.source,self.index) as (index,stats,warnings):
            self.assertFalse(stats["cache_hit"])
            self.assertEqual(index.execute("SELECT count(*) FROM meaning_records").fetchone()[0],8)
        with open_search_index(self.source,self.index) as (_,stats,_):
            self.assertTrue(stats["cache_hit"])
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).digest(),before)

    def test_cache_missing_alias_rejections_is_rebuilt(self):
        with open_search_index(self.source, self.index):
            pass
        with closing(sqlite3.connect(self.index)) as connection:
            connection.execute("DROP TABLE alias_rejections")
        with open_search_index(self.source, self.index) as (index, stats, _):
            self.assertFalse(stats["cache_hit"])
            index.execute("SELECT proposed_form FROM alias_rejections LIMIT 0")
        with open_search_index(self.source, self.index) as (_, stats, _):
            self.assertTrue(stats["cache_hit"])

    def test_changed_source_rebuilds_and_source_collision_rejected(self):
        with open_search_index(self.source,self.index):
            pass
        with closing(sqlite3.connect(self.source)) as connection:
            connection.execute("UPDATE meanings SET meaning_text='Changed.' WHERE id=108")
            connection.commit()
        with open_search_index(self.source,self.index) as (index,stats,_):
            self.assertFalse(stats["cache_hit"])
            self.assertEqual(index.execute("SELECT definition FROM meaning_records WHERE meaning_id=108").fetchone()[0],"Changed.")
        with self.assertRaisesRegex(ValueError,"must differ"):
            with open_search_index(self.source,self.source):
                pass

    def test_explicit_relations_do_not_promote_mentions_or_reverse_plural_of(self):
        self.assertEqual(explicit_aliases("حدّ","A statute; plural حُدُودٌ.")[0]["form"],"حدود")
        self.assertEqual(explicit_aliases("وبر","Hair; noun of unity with ة.")[0]["form"],"وبرة")
        self.assertEqual(explicit_aliases("أبواب","A plural of بَابٌ."),[])
        self.assertEqual(explicit_aliases("قول","This mentions حدود and لومة."),[])
        self.assertEqual(explicit_aliases("قول","A saying. For example, a plural حُدُودٌ is mentioned."),[])

    def test_reported_arabic_plural_exposition_does_not_alias_function_words(self):
        rejected = []
        lungs = explicit_aliases("الرِّئَةُ","العضو المنتشر عن القلب، وجمعه من لفظه رِؤُونَ، وأنشد (أبو زيد) :",rejected=rejected)
        guest = explicit_aliases("الضَّيْفُ","من مال إليك نازلا بك، وصارت الضِّيَافَةُ متعارفة في القرى، وأصل الضَّيْفِ مصدرٌ، ولذلك استوى فيه الواحد والجمع في عامّة كلامهم، وقد يجمع فيقال: أَضْيَافٌ، وضُيُوفٌ، وضِيفَانٌ.",rejected=rejected)
        arabs = explicit_aliases("العَرَبُ","وُلْدُ إسماعيلَ، والأَعْرَابُ جمعه في الأصل، وصار ذلك اسما لسكّان البادية.",rejected=rejected)
        forms = {alias["form"] for alias in lungs+guest+arabs}
        self.assertNotIn("من",forms)
        self.assertNotIn("في",forms)
        self.assertIn("رؤون",forms)
        self.assertIn("الأعراب",forms)
        self.assertTrue({"من","في"}.issubset({row["proposed_form"] for row in rejected}))
        self.assertEqual(explicit_aliases("حد","حد من حدود الله؛ والجمع: حدود.")[0]["form"],"حدود")

    def test_custom_index_path_does_not_overwrite_unrelated_file(self):
        self.index.write_text("An unrelated report.",encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"Fassaar search cache"):
            with open_search_index(self.source,self.index,rebuild=True):
                pass
        self.assertEqual(self.index.read_text(encoding="utf-8"),"An unrelated report.")

    def test_hash_invalidates_even_when_source_size_and_mtime_are_restored(self):
        with open_search_index(self.source,self.index):
            pass
        before = self.source.stat()
        with closing(sqlite3.connect(self.source)) as connection:
            connection.execute("UPDATE meanings SET meaning_text='B saying.' WHERE id=108")
            connection.commit()
        self.assertEqual(self.source.stat().st_size,before.st_size)
        os.utime(self.source,ns=(before.st_atime_ns,before.st_mtime_ns))
        with open_search_index(self.source,self.index) as (index,stats,_):
            self.assertFalse(stats["cache_hit"])
            self.assertEqual(index.execute("SELECT definition FROM meaning_records WHERE meaning_id=108").fetchone()[0],"B saying.")

    def test_source_change_during_build_does_not_publish_inconsistent_cache(self):
        with closing(sqlite3.connect(self.source)) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
        original = explicit_aliases
        updated = False

        def update_during_extraction(headword,definition,**kwargs):
            nonlocal updated
            if not updated:
                updated = True
                with closing(sqlite3.connect(self.source)) as writer:
                    writer.execute("UPDATE meanings SET meaning_text='Changed concurrently.' WHERE id=108")
                    writer.commit()
            return original(headword,definition,**kwargs)

        with patch("fassaar_engine.report_v2.search_index.explicit_aliases",side_effect=update_during_extraction):
            with self.assertRaisesRegex(ValueError,"changed while (?:building|fingerprinting)"):
                with open_search_index(self.source,self.index):
                    pass
        self.assertFalse(self.index.exists())

    def test_gloss_spans_reference_unchanged_original_text(self):
        text = "اللَّوْمُ: عذل الإنسان."
        spans = inline_gloss_spans(text,"لوم")
        self.assertEqual(spans[0]["normalized_label"],"لوم")
        self.assertEqual(text[spans[0]["start"]:spans[0]["end"]],text)
        self.assertEqual(inline_gloss_spans("قال: هذا مثال.","قول"),[])
        self.assertEqual(inline_gloss_spans("قال الراوي، الرجل: إني مسافر.","رجل"),[])
        self.assertEqual(inline_gloss_spans("حكى «الرجل: أنا مسافر».","رجل"),[])

    def test_multiple_glosses_survive_a_rejected_reporting_intro(self):
        two = "الأداء: دفع الحق، والحد: المنع"
        spans = inline_gloss_spans(two,"أدى")
        self.assertEqual([span["normalized_label"] for span in spans],["أداء","حد"])
        self.assertEqual(two[spans[0]["start"]:spans[0]["end"]],"الأداء: دفع الحق")
        self.assertEqual(two[spans[1]["start"]:spans[1]["end"]],"والحد: المنع")
        original_style = "ويقال: رجل لُوَمَة: يَلُوم الناسَ، واللَّوْمَةُ: الْمَلَامَةُ، واللَّائِمَةُ: الأمر الذي يلام عليه الإنسان."
        spans = inline_gloss_spans(original_style,"لوم")
        self.assertEqual([span["normalized_label"] for span in spans],["لومة","لائمة"])
        for span in spans:
            self.assertIn(span["label"],original_style[span["start"]:span["end"]])


if __name__ == "__main__":
    unittest.main()
