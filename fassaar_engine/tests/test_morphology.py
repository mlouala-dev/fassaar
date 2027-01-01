import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fassaar_engine import morphology_index as mi
from fassaar_engine.report_v2.analysis import analyse_occurrences
from fassaar_engine.report_v2.morphology import open_reader, validate


class MorphologyTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.out = Path(work.name)/"morphology.sqlite"
        self.stats = dict(source_sha256="lex",index_version=2,normalization_version=1,extractor_version=1)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
        CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
        INSERT INTO meta VALUES('ready','1'),('identity','{"lexicon":"lex"}');
        CREATE TABLE forms(surface TEXT PRIMARY KEY);
        INSERT INTO forms VALUES('الكاتب'),('كتاب'),('كتاباته'),('المسلمون'),('أموالهم'),('غريب');
        CREATE TABLE entry_keys(entry_id INTEGER PRIMARY KEY, normalized, headword, root_text);
        INSERT INTO entry_keys VALUES(1,'كاتب','كَاتِبٌ','كتب'),(2,'كتاب','كِتَابٌ','كتب'),
          (3,'كتاب','كُتَّابٌ','كتب'),(4,'كتابة','كِتَابَةٌ','كتب'),
          (5,'مسلم','مُسْلِمٌ','سلم'),(6,'مال','مَالٌ','مول');
        CREATE TABLE form_aliases(form,target_entry_id,alias_type,meaning_id);
        INSERT INTO form_aliases VALUES('أموال',6,'explicit_plural',123);
        CREATE TABLE gloss_forms(form);
        """)
        self.known = mi.Inventory(self.db).known
        env = patch.dict(os.environ,FASSAAR_MORPHOLOGY_INDEX=str(self.out))
        env.start()
        self.addCleanup(env.stop)

    def build(self):
        return mi.generate(self.db,self.db,self.stats,self.out,batch=2)

    def test_patterns(self):
        self.assertEqual(mi.pattern("مُسْتَمْطِرٌ","مطر"),"مُسْتَفْعِل")
        self.assertEqual(mi.pattern("كِتَابٌ","كتب"),"فِعَال")
        self.assertIsNone(mi.pattern("مَالٌ","مول"))

    def test_marks_compound_and_alias(self):
        self.build()
        with open_reader(self.stats,[]) as reader:
            rows,_ = analyse_occurrences("كتاب كِتَابٌ كِتَابَاتِهِ المسلمون أموالهم مجهول",
                                         self.known,morphology=reader)
            self.assertEqual(len(rows[0]["morphology"]),2)
            self.assertEqual(len(rows[1]["morphology"]),1)
            self.assertEqual(rows[2]["analyses"][-1]["form"],"كتابة")
            self.assertEqual(rows[2]["morphology"][0]["gender"],"feminine")
            self.assertEqual(rows[3]["morphology"][0]["number"],"plural")
            self.assertEqual(rows[4]["morphology"][0]["lemma"],"مَالٌ")
            self.assertNotIn("morphology",rows[5])
            self.assertEqual(reader.analyse("كتاب",self.known)[0][0]["form"],"كتاب")

    def test_resume_and_incremental_refresh(self):
        original = mi.Inventory.analyse
        def stop(inv,word):
            if word == "غريب":
                raise InterruptedError()
            return original(inv,word)
        with patch.object(mi.Inventory,"analyse",stop),self.assertRaises(InterruptedError):
            self.build()
        self.assertFalse(self.out.exists())
        self.assertEqual(self.build()["forms"],"6")
        with self.db:
            self.db.execute("DELETE FROM forms WHERE surface='غريب'")
            self.db.execute("INSERT INTO forms VALUES('كتابة')")
            self.db.execute("UPDATE meta SET v=? WHERE k='identity'",(json.dumps(dict(lexicon='lex',revision=2)),))
        self.assertEqual(self.build()["reused"],"5")
        with closing(mi.readonly(self.out)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM forms WHERE surface='غريب'").fetchone())
            self.assertIsNotNone(db.execute("SELECT 1 FROM forms WHERE surface='كتابة'").fetchone())
            with self.assertRaises(ValueError):
                validate(db,"wrong")

    def test_incompatible_or_missing_index_falls_back(self):
        with open_reader(self.stats,[]) as r:
            self.assertIsNone(r)
        self.build()
        warnings=[]
        with open_reader(dict(self.stats,source_sha256="other"),warnings) as r:
            self.assertIsNone(r)
            self.assertTrue(warnings)

    def test_unrelated_file_not_overwritten(self):
        self.out.write_bytes(b"leave alone")
        with self.assertRaises(sqlite3.DatabaseError):
            self.build()
        self.assertEqual(self.out.read_bytes(),b"leave alone")
