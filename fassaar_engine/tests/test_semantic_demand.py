"""Exercise the same sqlite checkpoint, scopes and selector with a fake local judge."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fassaar_engine import semantic_index as idx
from fassaar_engine.report_v2.demand import Demand, is_remote, reduce_references
from fassaar_engine.report_v2.selection import fit_catalogue, load_frequency_index
from fassaar_engine.tests.test_report_selection import block, catalogue


class DemandTests(unittest.TestCase):
    def test_scoped_tuning_never_uses_unrelated_work(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TEMP TABLE requested(a,b,PRIMARY KEY(a,b))")
            with db:
                for uid in range(10, 165):
                    db.execute(
                        "INSERT INTO units(id,word,head,gloss,eligible) VALUES(?,?,?,?,1)",
                        (uid, "word", "head", str(uid)),
                    )
                    db.execute("INSERT INTO pairs(a,b,cosine) VALUES(1,?,.7)", (uid,))
                    db.execute("INSERT INTO requested VALUES(1,?)", (uid,))
            idx.decide(db, self.model, 0, 0.99, 0, scoped=True)
            self.assertEqual(self.model.call_count, 155)
            self.assertTrue(idx.get(db, "nemotron_auto"))
            self.assertEqual(idx.get(db, "stage"), "decide")
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM pairs WHERE verdict IS NULL"
                ).fetchone()[0],
                4,
            )

    def test_cache_mode_avoids_model_and_keeps_unresolved_candidates(self):
        d = Demand(self.path, self.source, "cache")
        d.validate()
        d.prepare(self.rows, self.ranks)
        self.model.assert_not_called()
        data, _, _ = fit_catalogue(
            self.cat,
            "كلمة",
            "english",
            "",
            self.source,
            5000,
            semantic_index=d.path,
            output_format="text",
        )
        self.assertEqual(len(data["blocks"]), 3)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "semantic.sqlite"
        self.source = self.root / "fixture"
        self.source.write_text("كلمة\nاسم\n", encoding="utf8")
        self.ranks = load_frequency_index(self.source)
        self.blocks = [block(n, "كلمة", definition=f"sense {n}") for n in range(1, 6)]
        self.cat = catalogue(self.blocks, [("كلمة", ["m-1", "m-2", "m-3"])])
        self.rows = [("كلمة", self.cat)]
        self.identity = {
            "model": idx.NEMOTRON,
            "version": idx.VERSION,
            "threshold": 0.99,
            "lexicon": idx.sha(self.source),
            "digest": "test",
        }
        with closing(sqlite3.connect(self.path)) as db, db:
            idx.start(db, self.identity)
            for i, b in enumerate(self.blocks, 1):
                idx.ingest(db, (i, i, i, "book", "كلمة", b["definition"]))
            for a, b in [(1, 2), (2, 3), (1, 4), (4, 5)]:
                db.execute("INSERT INTO pairs(a,b,cosine) VALUES (?,?,.8)", (a, b))
            idx.put(db, "stage", "decide")
        self.judge = patch.object(idx, "LocalJudge")
        self.model = self.judge.start().return_value
        self.addCleanup(self.judge.stop)
        self.model.identity.return_value = "test"
        self.model.return_value = ("E", {"E": 0.999, "D": 0.001}, False, 10)

    def session(self):
        d = Demand(self.path, self.source)
        self.assertEqual(d.validate(), self.path)
        return d

    def test_scoped_reuse_without_transitive_merges(self):
        d = self.session()
        d.prepare(self.rows, self.ranks)
        self.assertEqual(d.computed, 2)
        again = self.session()
        again.prepare(self.rows, self.ranks)
        self.assertEqual((again.computed, again.reused), (0, 2))
        self.assertEqual(self.model.call_count, 2)
        for language in ("french", "english"):
            selected, _, size = fit_catalogue(
                self.cat,
                "كلمة",
                language,
                "",
                self.source,
                5000,
                semantic_index=self.path,
                output_format="text",
            )
            self.assertLessEqual(size, 5000)
            self.assertEqual(selected["supplied_references"], ["m-1", "m-3"])
        with closing(idx.readonly(self.path)) as db:
            self.assertEqual(idx.get(db, "stage"), "decide")
            self.assertEqual(
                db.execute(
                    "SELECT a,b FROM pairs WHERE verdict IS NULL ORDER BY a,b"
                ).fetchall(),
                [(1, 4), (4, 5)],
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM membership").fetchone()[0], 0
            )

    def test_cancelled_prefetch_resumes_after_completed_decision(self):
        from concurrent.futures import CancelledError
        from threading import Event

        stop = Event()

        def finish_first(*args):
            stop.set()
            return self.model.return_value

        self.model.side_effect = finish_first
        with self.assertRaises(CancelledError):
            self.session().prepare(self.rows, self.ranks, stop=stop)
        self.assertEqual(self.model.call_count, 1)
        self.model.side_effect = None
        d = self.session()
        d.prepare(self.rows, self.ranks)
        self.assertEqual((d.reused, d.computed), (1, 1))

    def test_interruption_preserves_only_completed_pairs(self):
        self.model.side_effect = [self.model.return_value, KeyboardInterrupt]
        with self.assertRaises(KeyboardInterrupt):
            self.session().prepare(self.rows, self.ranks)
        self.model.side_effect = None
        d = self.session()
        d.prepare(self.rows, self.ranks)
        self.assertEqual((d.reused, d.computed), (1, 1))

    def test_shared_fragment_does_not_make_definitions_equivalent(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO origins(meaning_id,part,unit_id) VALUES(2,2,1)")
            blocks = {b["reference"]: b for b in self.blocks[:2]}
            refs = list(blocks)
            self.assertEqual(
                reduce_references(
                    db, refs, blocks, dict.fromkeys(refs, "lexical_definition")
                ),
                (refs, {}),
            )

    def test_model_and_source_validation(self):
        self.model.identity.return_value = "other"
        with self.assertRaisesRegex(ValueError, "Nemotron"):
            self.session().prepare(self.rows, self.ranks)
        self.model.assert_not_called()
        self.source.write_text("different", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "lexicon"):
            self.session()

    def test_local_prepares_all_remote_starts_per_chunk(self):
        self.assertTrue(is_remote("openai", "local"))
        self.assertTrue(is_remote("ollama", "foo:cloud"))
        self.assertTrue(is_remote("ollama", "foo-cloud"))
        self.assertTrue(is_remote("ollama", "foo", "https://ollama.com"))
        self.assertFalse(is_remote("ollama", "foo", "http://127.0.0.1:11434"))
        for remote in (True, False):
            d = self.session()
            with patch.object(d, "prepare") as prep:
                it = d.batches(range(5), lambda chunk: chunk, self.ranks, remote, 2)
                self.assertEqual(next(it), 0)
                self.assertEqual(prep.call_count, 1 if remote else 3)
                self.assertEqual(list(it), [1, 2, 3, 4])

    def test_coverage_before_second_and_bounded_excerpts(self):
        words = [
            block(i, word, definition=(str(i) + " verified meaning. ") * 50)
            for i, word in enumerate(("كلمة", "كلمة", "كلمة", "اسم"), 1)
        ]
        data = catalogue(words, [("كلمة", ["m-1", "m-2", "m-3"]), ("اسم", ["m-4"])])
        sel, _, _ = fit_catalogue(
            data, "كلمة اسم", "english", "", self.source, 5000, 2, output_format="text"
        )
        self.assertEqual(set(sel["supplied_references"]), {"m-1", "m-4"})
        for value in sel["prompt_excerpts"].values():
            self.assertLessEqual(len(value), sel["selection"]["excerpt_limit"])
