import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock, patch

from fassaar_engine.report_v2 import screen_cache as cache

from fassaar_engine.report_v2.lexical_segments import segment, refine, choices
from fassaar_engine.report_v2.quotations import align
from fassaar_engine.report_v2.selection import fit_catalogue
from fassaar_engine.tests.test_report_selection import block, catalogue


class CacheTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"test.sqlite"
        env = patch.dict(os.environ, OLLAMA_API_KEY="test", FASSAAR_PRESELECTION_CACHE=str(self.path))
        env.start()
        self.addCleanup(env.stop)
        mock = patch("fassaar_engine.report_v2.preselection._decide", return_value={"m-1":["1"]})
        self.request = mock.start()
        self.addCleanup(mock.stop)

    def fit(self, lang="fr", heading="السفر", text="في الرفقة جرس", gloss="الجلجل"):
        from fassaar_engine.report_v2.preselection import MODEL
        data = catalogue([block(1,"جرس",definition=gloss)])
        return fit_catalogue(data,text,lang,"",Path(__file__),12000,frequency_index=({},100),
                             screen_settings=dict(provider="ollama", route="ollama_cloud", model=MODEL), preselection={"type":"hadith","bab":heading})[0]["selection"]["preselection"]

    def test_persistent_reuse_across_languages_without_credentials(self):
        self.assertEqual(self.fit()["requests"],1)
        os.environ.pop("OLLAMA_API_KEY")
        self.assertEqual(self.fit("en")["cache_hits"],1)
        self.request.assert_called_once()
        self.assertNotIn("الجلجل".encode(), self.path.read_bytes())

    def test_invalidate_context_source_model_guide_and_definition(self):
        self.fit()
        self.fit(heading="غيره")
        self.fit(text="مع الرفقة جرس")
        self.fit(gloss="صوت")
        with patch("fassaar_engine.report_v2.preselection.MODEL","future"):
            self.fit()
        with patch("fassaar_engine.report_v2.preselection.GUIDE","future"):
            self.fit()
        self.assertEqual(self.request.call_count,6)

    def test_corrupt_rows_are_not_trusted(self):
        self.fit()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE gemma_selections SET decisions='{}'")
            db.commit()
        self.assertEqual(self.fit()["requests"],1)
        self.assertEqual(self.fit()["cache_hits"],1)

    def test_reject_all_is_valid_but_invalid_and_failure_are_not_cached(self):
        self.request.side_effect=TimeoutError
        with self.assertWarns(UserWarning):
            self.assertEqual(self.fit()["status"],"fallback")
        self.request.side_effect=None
        self.request.return_value={"m-1":["3"]}
        self.assertEqual(self.fit()["invalid_decisions"],["m-1"])
        self.request.return_value={"m-1":[]}
        self.assertEqual(self.fit()["requests"],1)
        self.assertEqual(self.fit()["cache_hits"],1)
        self.assertEqual(self.request.call_count,3)

    def test_disabled_or_unwritable_cache(self):
        os.environ["FASSAAR_PRESELECTION_CACHE"]="off"
        self.fit()
        self.fit()
        self.assertFalse(self.path.exists())
        os.environ["FASSAAR_PRESELECTION_CACHE"]=str(self.path.parent)
        with self.assertWarns(UserWarning):
            self.assertEqual(self.fit()["status"],"completed")
        self.assertEqual(self.request.call_count,3)


    def test_existing_cache_switches_to_wal_without_losing_decisions(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("CREATE TABLE gemma_selections "
                       "(key TEXT PRIMARY KEY, decisions TEXT NOT NULL) WITHOUT ROWID")
            db.execute("INSERT INTO gemma_selections VALUES('old','{}')")
            db.commit()
        with cache.open_cache() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 15000)
            self.assertEqual(cache.read(db, "old"), {})

    def test_wal_read_and_retry_during_writer_lock(self):
        with cache.open_cache() as writer, cache.open_cache() as other:
            cache.write(writer, "old", {"m-1": ["1"]})
            writer.execute("BEGIN IMMEDIATE")
            other.execute("PRAGMA busy_timeout=0")
            self.assertEqual(cache.read(other, "old"), {"m-1": ["1"]})
            with patch.object(cache.time, "sleep", side_effect=lambda delay: writer.commit()) as sleep:
                cache.write(other, "new", {"m-2": []})
            sleep.assert_called_once()
            self.assertEqual(cache.read(writer, "new"), {"m-2": []})

    def test_bounded_backoff_and_diagnostics(self):
        with cache.open_cache() as writer, cache.open_cache() as other:
            writer.execute("BEGIN IMMEDIATE")
            other.execute("PRAGMA busy_timeout=0")
            with patch.object(cache.time, "sleep") as sleep, self.assertWarnsRegex(
                    UserWarning, r"write failed: SQLITE_BUSY \(5\): database is locked"):
                cache.write(other, "new", {})
            delays = [call.args[0] for call in sleep.call_args_list]
            self.assertEqual(len(delays), 3)
            for i, delay in enumerate(delays):
                self.assertTrue(0.1 * 2**i <= delay <= 0.151 * 2**i)
            writer.rollback()
            self.assertIsNone(cache.read(other, "new"))
            other.execute("PRAGMA query_only=ON")
            with patch.object(cache.time, "sleep") as sleep, self.assertWarnsRegex(
                    UserWarning, r"write failed: SQLITE_READONLY \(8\)"):
                cache.write(other, "new", {})
            sleep.assert_not_called()

    def test_initialization_and_read_retry_extended_locks(self):
        for code in (sqlite3.SQLITE_BUSY_SNAPSHOT, sqlite3.SQLITE_LOCKED_SHAREDCACHE):
            error = sqlite3.OperationalError("locked")
            error.sqlite_errorcode = code
            with patch.object(cache, "_connect", side_effect=[error, cache._connect(self.path)]) as connect, \
                    patch.object(cache.time, "sleep"), cache.open_cache() as db:
                self.assertEqual(connect.call_count, 2)
                cursor = Mock()
                cursor.fetchone.return_value = ('{"m-1":[]}',)
                reader = Mock()
                reader.execute.side_effect = [error, cursor]
                self.assertEqual(cache.read(reader, "x"), {"m-1": []})
                self.assertEqual(reader.execute.call_count, 2)

    def test_six_parallel_connections_keep_every_entry(self):
        start = Barrier(6)

        def worker(n):
            start.wait(timeout=20)
            with cache.open_cache() as db:
                self.assertIsNotNone(db)
                for i in range(40):
                    key = f"{n}-{i}"
                    cache.write(db, key, {"m-1": [str(i)]})
                    self.assertEqual(cache.read(db, key), {"m-1": [str(i)]})

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(worker, range(6)))
        with cache.open_cache() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gemma_selections").fetchone()[0], 240)
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0], "ok")


class VariantTests(unittest.TestCase):
    def test_alternate_reading_requires_attestation(self):
        src = "فمن كانت فترته إلى الكتاب والسنة فلِأُمّ ما هو"
        raw = "«من كانت فترته إلى سنة فلَأَمّ ما هو» أي قصد الطريق المستقيم."
        def find(text):
            return align(src,lambda _: [{"definition":text,"meaning_id":1}])
        self.assertFalse(find(raw))
        [(hit,_)] = find(raw+" وإن كانت الرواية بضم الهمزة.")
        self.assertTrue(hit["alternate_reading"])
        self.assertFalse(hit["exact"])
        self.assertEqual(hit["aligned"],8)

    def test_article_alignment_and_negation(self):
        src="ومن طلب العلم والعمل قصد طريق الخير"
        text="«من طلب العلم والعمل قصد طريق الخير» أي سلكه."
        [(hit,_)] = align(src,lambda _: [{"definition":text,"meaning_id":2}])
        self.assertGreaterEqual(hit["aligned"],6)
        text="«من طلب علم وعمل لا قصد طريق الخير» أي سلكه."
        self.assertFalse(align(src,lambda _: [{"definition":text,"meaning_id":2}]))

    def test_unmarked_parallel_interpretation_and_distinct_definition(self):
        blocks = {"m-1":block(1,"لفظ","a","وهو كناية عن سرعة الإجابة وقبول التوبة والرحمة."),
                  "m-2":block(2,"لفظ","b","سرعة الإجابة وقبول التوبة والرحمة. اللفظ: كلمة.")}
        spans={ref:segment(b,b["definition"]) for ref,b in blocks.items()}
        refine({"source_text":"اختبار لفظ","terms":[]},spans,blocks)
        self.assertEqual(spans["m-2"][0]["parallel"],"m-1")
        self.assertEqual([s["id"] for s in choices(spans["m-2"])],["2"])
