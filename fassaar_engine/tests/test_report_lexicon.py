"""Source retrieval tests independent of Java, providers and the production DB."""

from pathlib import Path
import hashlib
import sqlite3
import tempfile
import unittest

from fassaar_engine.report_v2.lexicon import build_catalogue, normalize


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "lexicon.sqlite"
        c = sqlite3.connect(self.path)
        c.executescript("""
            PRAGMA user_version=3;
            CREATE TABLE lexicons(id INTEGER,slug TEXT,name TEXT,description TEXT);
            CREATE TABLE roots(id INTEGER,lexicon_id INTEGER,root_text TEXT);
            CREATE TABLE entries(id INTEGER,lexicon_id INTEGER,root_id INTEGER,
                headword TEXT,entry_type TEXT,position INTEGER);
            CREATE TABLE senses(id INTEGER,entry_id INTEGER,position INTEGER);
            CREATE TABLE meanings(id INTEGER,sense_id INTEGER,meaning_text TEXT,position INTEGER);
            CREATE TABLE sense_references(id INTEGER,sense_id INTEGER,reference_text TEXT,position INTEGER);
            CREATE TABLE article_terms(entry_id INTEGER,role TEXT);
            CREATE TABLE source_sense_units(sense_id INTEGER,unit_kind TEXT,
                extraction_method TEXT,extraction_metadata_json TEXT,source_book_id INTEGER,article_id INTEGER);
            CREATE TABLE book_articles(id INTEGER,heading TEXT,article_text TEXT);
            CREATE TABLE sense_source_rows(sense_id INTEGER,source_row_id INTEGER,position INTEGER);
            CREATE TABLE book_rows(id INTEGER,source_book_id INTEGER,source_rowid INTEGER,
                page INTEGER,idx INTEGER,row_kind TEXT,content BLOB);
            INSERT INTO lexicons VALUES(1,'first','First dictionary',''),(2,'second','Second dictionary','');
            INSERT INTO roots VALUES(1,1,'كتب'),(2,2,'كتب'),(3,1,'سلم');
            INSERT INTO entries VALUES
                (1,1,1,'كِتَابٌ','',1),(2,1,1,'كَتَبَ','1',2),
                (3,2,2,'كتب','',1),(4,1,3,'سَلَامٌ','',1),
                (5,1,3,'سِلَامٌ','',2),(6,1,1,'أُمُّ الْكِتَابِ','',3);
            INSERT INTO senses VALUES(1,1,1),(2,2,1),(3,3,1),(4,4,1),(5,5,1),(6,6,1);
            INSERT INTO meanings VALUES(1,1,'A book.  Original whitespace.\n',1),
                (2,2,'He wrote.',1),(3,3,'Original author context.',1),
                (4,4,'Peace.',1),(5,5,'Stones.',1),(6,6,'The mother of the book.',1);
            INSERT INTO sense_references VALUES(1,1,'كَتَبَ',1),(2,2,'كِتَابٌ',1),(3,1,'-1',2);
            INSERT INTO article_terms VALUES(3,'heading');
            INSERT INTO source_sense_units VALUES(3,'source_paragraph','source_paragraph','{}',1,1);
            INSERT INTO book_articles VALUES(1,'كتب','Complete original article.');
            INSERT INTO sense_source_rows VALUES(3,10,1);
            INSERT INTO book_rows VALUES(10,1,70,8,2,'body',X'3C703E68656C6C6F3C2F703E');
        """)
        c.commit()
        c.close()

    def test_multisource_context_and_original_block_are_preserved_read_only(self):
        before = hashlib.sha256(self.path.read_bytes()).hexdigest()
        result = build_catalogue(self.path, "وَالْكِتَابُ", reference_depth=0)
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), before)
        blocks = {block["meaning_id"]: block for block in result["blocks"]}
        self.assertEqual(blocks[1]["definition"], "A book.  Original whitespace.\n")
        self.assertEqual(blocks[3]["definition_role"], "source_context")
        self.assertEqual(blocks[3]["article"]["article_text"], "Complete original article.")
        self.assertEqual(blocks[3]["source_rows"][0]["raw_html"], "<p>hello</p>")
        self.assertEqual(blocks[3]["source_rows"][0]["source_rowid"], 70)
        candidates = result["matches"][0]["candidates"]
        self.assertIn("root_family_context", [item["match_type"] for item in candidates])

    def test_homographs_and_phrase_are_candidates(self):
        result = build_catalogue(self.path, "سلام، أم الكتاب", reference_depth=0)
        references = {block["reference"] for block in result["blocks"]}
        self.assertTrue({"m-4", "m-5", "m-6"}.issubset(references))
        self.assertTrue(any(match["origin"] == "phrase" for match in result["matches"]))
        # Punctuation may not be removed to fabricate a multiword match.
        separate = build_catalogue(self.path, "أم، الكتاب", reference_depth=0)
        self.assertFalse(any(block["reference"] == "m-6" for block in separate["blocks"]))

    def test_reference_expansion_cycles_and_opaque_labels(self):
        result = build_catalogue(self.path, "كتاب", reference_depth=8)
        self.assertEqual(len(result["blocks"]), 3)
        first = next(block for block in result["blocks"] if block["meaning_id"] == 1)
        self.assertEqual(first["references"][0]["target_references"], ["m-2"])
        self.assertEqual(first["references"][1]["text"], "-1")
        self.assertEqual(first["references"][1]["resolved_entry_ids"], [])

    def test_filter_unmatched_and_explicit_cap(self):
        result = build_catalogue(self.path, "كتاب xyz", lexicons=["first"], max_meanings=1)
        self.assertEqual(len(result["blocks"]), 1)
        self.assertEqual([source["slug"] for source in result["sources"]], ["first"])
        self.assertIn("xyz", result["unmatched"])
        self.assertTrue(any("omitted 1" in warning for warning in result["warnings"]))
        with self.assertRaisesRegex(ValueError, "Unknown lexicon"):
            build_catalogue(self.path, "كتاب", lexicons=["missing"])

    def test_normalization_preserves_hamza_and_database_is_not_created(self):
        self.assertEqual(normalize("أَبٌ"), "أب")
        self.assertNotEqual(normalize("أَبٌ"), normalize("اب"))
        missing = self.path.with_name("absent.sqlite")
        with self.assertRaises(FileNotFoundError):
            build_catalogue(missing, "كتاب")
        self.assertFalse(missing.exists())

    def test_accusative_alif_keeps_homographs_and_both_tanwin_orders(self):
        c = sqlite3.connect(self.path)
        c.executescript("""
            INSERT INTO roots VALUES(4,2,'أبا'),(5,2,'أب'),(6,1,'أبب'),(7,2,'أبب');
            INSERT INTO entries VALUES(7,2,4,'أبا','',1),(8,2,5,'الأبّ','',1),
                (9,1,6,'أبّ','',1),(10,2,7,'أبب','',1);
            INSERT INTO senses VALUES(7,7,1),(8,8,1),(9,9,1),(10,10,1);
            INSERT INTO meanings VALUES(7,7,'Father context.',1),(8,8,'Pasture.',1),
                (9,9,'Pasture definition.',1),(10,10,'Pasture family context.',1);
            INSERT INTO article_terms VALUES(7,'heading'),(10,'heading');
            INSERT INTO source_sense_units VALUES
                (7,'source_paragraph','source_paragraph','{}',1,2),
                (8,'explicit_word_definition','explicit_colon_definition','{}',1,2),
                (10,'source_paragraph','source_paragraph','{}',1,3);
            INSERT INTO book_articles VALUES(2,'أبا','Father and pasture.'),(3,'أبب','Pasture family.');
        """)
        c.commit()
        c.close()
        for term, method in (("وأبا", "possible_accusative_alif_candidate"),
                             ("وأبًّا", "accusative_alif_candidate"),
                             ("وأبّاً", "accusative_alif_candidate")):
            with self.subTest(term=term):
                result = build_catalogue(self.path, term, reference_depth=0)
                candidates = {item["entry_id"]: item for item in result["matches"][0]["candidates"]}
                self.assertIn(7, candidates)  # The father homograph stays visible.
                self.assertEqual(candidates[8]["match_type"], method)
                self.assertEqual(candidates[9]["match_type"], method)
                # The same source's direct homograph must not hide another family.
                self.assertEqual(candidates[10]["match_type"], "root_family_context")
                self.assertEqual(next(block for block in result["blocks"]
                                      if block["meaning_id"] == 8)["definition_role"],
                                 "explicit_word_definition")


if __name__ == "__main__":
    unittest.main()
