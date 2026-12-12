"""Bounded lexical retrieval and selected-only provenance hydration."""
from pathlib import Path
import copy
import hashlib
import tempfile
import unittest
import sqlite3

from fassaar_engine.report_v2.lexicon import retrieve_catalogue, hydrate_catalogue
from fassaar_engine.tests.test_report_index import create_search_fixture


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.source = Path(self.directory.name)/"lexicon.sqlite"
        self.index = Path(self.directory.name)/"search.sqlite"
        create_search_fixture(self.source)

    def retrieve(self,text,**kwargs):
        return retrieve_catalogue(self.source,text,index_path=self.index,**kwargs)

    def test_attested_plural_unity_verb_and_phrase_are_recovered(self):
        catalogue = self.retrieve("الوبرة وحدود؛ أَدُّوا؛ لومة لائم")
        blocks = {block["reference"]:block for block in catalogue["blocks"]}
        self.assertTrue({"m-101","m-102","m-103","m-104","m-105"}.issubset(blocks))
        self.assertEqual(blocks["m-103"]["definition_role"],"source_context")
        self.assertEqual(blocks["m-103"]["evidence_kind"],"verified_inline_gloss")
        self.assertEqual(blocks["m-105"]["evidence_kind"],"phrase_attestation")
        self.assertNotIn("m-106",blocks)
        self.assertNotIn("m-107",blocks)
        for match in catalogue["matches"]:
            if match["has_source_span"]:
                self.assertEqual("الوبرة وحدود؛ أَدُّوا؛ لومة لائم"[match["start"]:match["end"]],match["term"])

    def test_hydrates_only_selected_meanings_and_preserves_manifests(self):
        before = hashlib.sha256(self.source.read_bytes()).digest()
        catalogue = self.retrieve("أَدُّوا؛ الوبرة")
        selected = copy.deepcopy(catalogue)
        selected["blocks"] = [block for block in selected["blocks"] if block["reference"] == "m-103"]
        selected["supplied_references"] = ["m-103"]
        hydrated = hydrate_catalogue(self.source,selected)
        self.assertEqual(hydrated["supplied_references"],["m-103"])
        self.assertEqual(len(hydrated["blocks"]),1)
        self.assertEqual(hydrated["blocks"][0]["definition"],selected["blocks"][0]["definition"])
        self.assertEqual(hydrated["blocks"][0]["source_rows"][0]["raw_html"],"<p>evidence</p>")
        self.assertIn("article",hydrated["blocks"][0])
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).digest(),before)

    def test_manual_hint_is_supplementary_and_repeated_contexts_stay_distinct(self):
        catalogue = self.retrieve("حدود؛ حدود",lemmas=["وبر"])
        surface = [row for row in catalogue["matches"] if row["origin"] == "surface"]
        self.assertEqual(len(surface),2)
        self.assertNotEqual(surface[0]["clause_id"],surface[1]["clause_id"])
        hints = [row for row in catalogue["matches"] if row["origin"] == "lemma"]
        self.assertFalse(hints[0]["has_source_span"])
        self.assertIsNone(hints[0]["start"])

    def test_nested_phrase_keeps_new_evidence_and_neighbors_require_matching_label(self):
        connection = sqlite3.connect(self.source)
        try:
            connection.executescript("""
                INSERT INTO senses VALUES(9,7,2),(10,7,3),(11,4,3);
                INSERT INTO meanings VALUES(109,9,'في الله لومة لائم',1),
                  (110,10,'الشهادة: الإخبار عن العلم.',1),(111,11,'لومة، لائم',1);
                INSERT INTO book_articles VALUES(3,'شهد','An unrelated family.');
                INSERT INTO source_sense_units VALUES(9,7,'source_paragraph','source_paragraph','{}',1,3),
                  (10,7,'source_paragraph','source_paragraph','{}',1,3),
                  (11,4,'source_paragraph','source_paragraph','{}',1,2);
            """)
            connection.commit()
        finally:
            connection.close()
        catalogue = self.retrieve("في الله لومة لائم")
        core = next(match for match in catalogue["matches"] if match["term"] == "لومة لائم")
        references = {ref for candidate in core["candidates"] for ref in candidate["references"]}
        self.assertIn("m-105",references)
        self.assertNotIn("m-110",references)
        self.assertNotIn("m-111",references)

    def test_alias_support_is_specific_to_the_original_supporting_meaning(self):
        connection = sqlite3.connect(self.source)
        try:
            connection.execute("INSERT INTO meanings VALUES(120,2,'The edge of something.',2)")
            connection.commit()
        finally:
            connection.close()
        catalogue = self.retrieve("حدود")
        candidate = next(row for row in catalogue["matches"][0]["candidates"] if row["entry_id"] == 2)
        support = candidate["reference_support"]
        self.assertEqual(support["m-102"]["alias_support"]["meaning_id"],102)
        self.assertNotIn("alias_support",support["m-120"])
        self.assertEqual(support["m-120"]["match_type"],"alias_related_entry")

    def test_fts_applies_source_filter_before_its_limit(self):
        connection = sqlite3.connect(self.source)
        try:
            for position in range(20):
                connection.execute("INSERT INTO meanings VALUES(?,?,?,?)",(200+position,8,"لومة لائم",position+2))
            connection.commit()
        finally:
            connection.close()
        catalogue = self.retrieve("لومة لائم",lexicons=["second"])
        self.assertIn("m-105",{block["reference"] for block in catalogue["blocks"]})
        self.assertTrue(all(block["lexicon_slug"] == "second" for block in catalogue["blocks"]))

    def test_single_word_fts_hit_does_not_promote_unrelated_inline_gloss(self):
        connection = sqlite3.connect(self.source)
        try:
            connection.execute("UPDATE meanings SET meaning_text=meaning_text || ' ثم وردت حشرجة في المثال.' WHERE id=103")
            connection.commit()
        finally:
            connection.close()
        catalogue = self.retrieve("حشرجة")
        match = next(row for row in catalogue["matches"] if row["term"] == "حشرجة")
        details = [detail for candidate in match["candidates"]
                   for detail in candidate["reference_support"].values()]
        self.assertTrue(details)
        self.assertTrue(all(detail["evidence_kind"] == "phrase_attestation" for detail in details))
        self.assertTrue(all(detail["match_confidence"] == "uncertain" for detail in details))

    def test_unresolved_redirect_is_not_a_semantic_definition(self):
        connection = sqlite3.connect(self.source)
        try:
            connection.execute("UPDATE meanings SET meaning_text='see -1.' WHERE id=108")
            connection.execute("INSERT INTO sense_references VALUES(1,8,'-1',1)")
            connection.commit()
        finally:
            connection.close()
        catalogue = self.retrieve("قول")
        block = next(row for row in catalogue["blocks"] if row["reference"] == "m-108")
        self.assertTrue(block["unresolved_pointer"])
        self.assertEqual(block["evidence_kind"],"family_context")

    def test_narrator_honorific_and_name_fragments_do_not_import_random_context(self):
        connection = sqlite3.connect(self.source)
        try:
            connection.executescript("""
                INSERT INTO senses VALUES(9,7,2);
                INSERT INTO meanings VALUES(121,9,'قال ابن أبي خلف صلى الله عليه وسلم سعد بن خولة',1);
                INSERT INTO source_sense_units VALUES(9,7,'source_paragraph','source_paragraph','{}',1,2);
            """)
            connection.commit()
        finally:
            connection.close()
        catalogue = self.retrieve("قال ابن أبي خلف ﷺ سعد بن خولة")
        self.assertNotIn("m-121",{block["reference"] for block in catalogue["blocks"]})
        reasons = catalogue["retrieval_manifest"]["rejection_counts"]
        self.assertTrue(any(reason in reasons for reason in ("personal_name_component","personal_name_only_fragment")))
        self.assertIn("patronymic_reporting_fragment",reasons)
        self.assertIn("honorific_only_fragment",reasons)

    def test_specific_words_and_expressions_still_retrieve_attesting_contexts(self):
        connection = sqlite3.connect(self.source)
        try:
            connection.executescript("""
                INSERT INTO senses VALUES(9,7,2),(10,7,3),(11,7,4),(12,7,5);
                INSERT INTO meanings VALUES(121,9,'وفي حديث سعد يتكففون الناس أي يسألونهم بأكفهم',1),
                  (122,10,'وفي الحديث أتخلف عن هجرتي أي أبقى في بلد هاجرت منه',1),
                  (123,11,'وفيه لا تردهم على أعقابهم أي لا تعكس حالهم',1),
                  (124,12,'أدوا الخيط والمخيط أي الإبرة',1);
                INSERT INTO source_sense_units VALUES(9,7,'source_paragraph','source_paragraph','{}',1,2),
                  (10,7,'source_paragraph','source_paragraph','{}',1,2),
                  (11,7,'source_paragraph','source_paragraph','{}',1,2),
                  (12,7,'source_paragraph','source_paragraph','{}',1,2);
            """)
            connection.commit()
        finally:
            connection.close()
        for text,reference in (("يتكففون الناس","m-121"),("أتخلف عن هجرتي","m-122"),
                               ("لا تردهم على أعقابهم","m-123"),("الخيط والمخيط","m-124"),
                               ("لومة لائم","m-105")):
            with self.subTest(text=text):
                catalogue = self.retrieve(text)
                self.assertIn(reference,{block["reference"] for block in catalogue["blocks"]})

    def test_empty_definitions_are_omitted_with_traceable_diagnostic(self):
        connection = sqlite3.connect(self.source)
        try:
            connection.execute("INSERT INTO meanings VALUES(120,8,'  \n ',2)")
            connection.commit()
        finally:
            connection.close()
        catalogue = self.retrieve("قول")
        self.assertNotIn("m-120",{block["reference"] for block in catalogue["blocks"]})
        rejected = catalogue["retrieval_manifest"]["rejected_candidates"]
        self.assertTrue(any(row["reason"] == "empty_meaning_definition" and row["references"] == ["m-120"] for row in rejected))

    def test_relation_rejection_does_not_ban_direct_function_word_senses(self):
        connection = sqlite3.connect(self.source)
        try:
            connection.executescript("""
                INSERT INTO entries VALUES(8,1,1,'الرِّئَةُ','',6),(9,1,1,'مِنْ','',7);
                INSERT INTO senses VALUES(9,8,1),(10,9,1);
                INSERT INTO meanings VALUES(121,9,'العضو المنتشر عن القلب، وجمعه من لفظه رِؤُونَ.',1),
                  (122,10,'An attested particular sense of the preposition.',1);
            """)
            connection.commit()
        finally:
            connection.close()
        catalogue = self.retrieve("من")
        references = {block["reference"] for block in catalogue["blocks"]}
        self.assertIn("m-122",references)
        self.assertNotIn("m-121",references)
        self.assertTrue(any(row["meaning_id"] == 121 and row["proposed_form"] == "من"
                            for row in catalogue["retrieval_manifest"]["rejected_alias_relations"]))


if __name__ == "__main__":
    unittest.main()
