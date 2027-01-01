"""Small synthetic fixtures. No inference, downloads, or real lexicon needed."""

import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from fassaar_engine import semantic_index as idx
from fassaar_engine.report_v2.semantic_models import NEMOTRON, LocalJudge, TooLong, validate_answer


def answer(p=0.995):
    scores = {"E": p, "B": 0, "N": 0, "R": 0, "D": 1 - p}
    return {
        "model": NEMOTRON,
        "usage": {"input_tokens": 40},
        "answers": {"p1": {"choice": "E" if p > 0.5 else "D", "probabilities": scores}},
    }


class Fixtures(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "test.sqlite"
        self.src = sqlite3.connect(":memory:")
        self.addCleanup(self.src.close)
        self.src.executescript("""
            CREATE TABLE lexicons(id PRIMARY KEY, slug);
            CREATE TABLE entries(id PRIMARY KEY, headword, lexicon_id);
            CREATE TABLE senses(id PRIMARY KEY,entry_id);
            CREATE TABLE meanings(id INTEGER PRIMARY KEY,sense_id,meaning_text);
            INSERT INTO lexicons VALUES(1,'first'),(2,'second'),(3,'third');
            INSERT INTO entries VALUES (1,'ورد',1),(2,'ورد',2),(3,'ورد',3),(4,'منفرد',1);
            INSERT INTO senses VALUES (1,1),(2,2),(3,3),(4,4);
            INSERT INTO meanings VALUES
              (1,1,'زهرة جميلة.'),(2,2,'زهرة جميلة'),(3,3,'A pretty flower.'),
              (4,2,'نوع من النبات'),(5,4,'وحده'),(6,1,'see art. test');
        """)
        self.db = self.connect()
        idx.start(self.db, {"test": 1})
        idx.extract(self.db, self.src)

    def connect(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        return db

    def prepare(self):
        idx.embed(self.db, lambda texts: [[1.0, 0.0] for _ in texts], 2)
        idx.shortlist(self.db, 2)

    def test_exact_and_provenance(self):
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM origins").fetchone()[0], 6
        )
        self.assertEqual(self.db.execute("SELECT count(*) FROM units").fetchone()[0], 5)
        self.assertEqual(self.db.execute("SELECT count(*) FROM queue").fetchone()[0], 3)
        members = self.db.execute(
            "SELECT unit_id FROM origins WHERE meaning_id IN (1,2)"
        ).fetchall()
        self.assertEqual(members[0], members[1])
        self.assertEqual(
            self.src.execute("SELECT count(*) FROM meanings").fetchone()[0], 6
        )

    def test_embedding_resume(self):
        def broken(texts):
            if len(texts) < 2:
                raise KeyboardInterrupt
            return [[1.0, 0.0]] * len(texts)

        with self.assertRaises(KeyboardInterrupt):
            idx.embed(self.db, broken, 2)
        self.assertEqual(idx.get(self.db, "stage"), "embed")
        self.db.close()
        db = self.connect()
        idx.start(db, {"test": 1})
        calls = []
        idx.embed(db, lambda texts: calls.append(texts) or [[1.0, 0.0]], 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(db.execute("SELECT count(*) FROM vectors").fetchone()[0], 3)

    def test_decision_resume_and_grouping(self):
        self.prepare()
        self.assertEqual(self.db.execute("SELECT count(*) FROM pairs").fetchone()[0], 3)
        calls = []

        def judge(word, a, b):
            self.assertNotIn((word, a, b), calls)
            calls.append((word, a, b))
            record = answer()
            return *validate_answer(record), False, 40

        idx.decide(self.db, judge, 1, 0.99, 0)
        self.assertEqual(idx.get(self.db, "stage"), "decide")
        with self.assertRaises(OSError):
            idx.decide(self.db, lambda *x: (_ for _ in ()).throw(OSError()), 0, 0.99, 0)
        self.db.close()
        db = self.connect()
        idx.start(db, {"test": 1})
        idx.decide(db, judge, 0, 0.99, 0)
        idx.finish(db)
        self.assertEqual(len(calls), 3)
        self.assertEqual(idx.get(db, "stage"), "complete")
        self.assertEqual(
            db.execute("SELECT count(*) FROM pairs WHERE verdict='grouped'").fetchone()[
                0
            ],
            3,
        )
        self.assertEqual(
            db.execute(
                "SELECT count(DISTINCT group_id) FROM semantic_meanings"
            ).fetchone()[0],
            3,
        )
        idx.start(db, {"test": 1})
        self.assertEqual(idx.get(db, "stage"), "complete")

    def test_no_inferred_edges(self):
        self.assertEqual(idx.complete_links([(1, 2), (2, 3)]), {1: 1, 2: 1})
        self.assertEqual(
            idx.complete_links([(2, 3), (1, 3), (1, 2)]), {1: 1, 2: 1, 3: 1}
        )

    def test_review_and_long(self):
        self.prepare()

        def judge(*args):
            raise TooLong

        idx.decide(self.db, judge, 1, 0.99, 0)
        idx.decide(
            self.db, lambda *x: (*validate_answer(answer(0.95)), True, 51), 0, 0.99, 0
        )
        idx.finish(self.db)
        self.assertEqual(
            dict(
                self.db.execute("SELECT verdict,count(*) FROM review GROUP BY verdict")
            ),
            {"too_long": 1, "review": 2},
        )
        self.assertEqual(
            self.db.execute(
                "SELECT count(*) FROM pairs WHERE verdict='grouped'"
            ).fetchone()[0],
            0,
        )

    def test_incompatible_resume(self):
        with self.assertRaisesRegex(ValueError, "changed"):
            idx.start(self.db, {"test": 2})
        with self.assertRaises(ValueError):
            idx.start(self.src, {"test": 1})

    def test_concurrent_writer(self):
        with (
            idx.writer_lock(self.path),
            self.assertRaises(RuntimeError),
            idx.writer_lock(self.path),
        ):
            self.fail("concurrent lock allowed")

    def test_vowels(self):
        idx.ingest(self.db, (7, 1, 1, "first", "أَرْز", "شجر"))
        idx.ingest(self.db, (8, 2, 2, "second", "أُرْز", "غذاء"))
        self.db.execute("INSERT INTO queue SELECT id FROM units WHERE word='أرز'")
        self.prepare()
        self.assertEqual(list(idx.neighbors(self.db, "أرز", 2)), [])

    def test_split_offsets(self):
        for text in (
            "  لَغْطٌ: فناء الباب. ولُغاطٌ: اسم ماء. ",
            "A tree: or a kind of plant.",
        ):
            parts = list(idx.split_gloss(text))
            self.assertEqual(len(parts), 2)
            for a, b, word in parts:
                self.assertEqual(text[a:b], word)
        self.assertEqual(
            len(list(idx.split_gloss("قال الشاعر: هذا مثال. ومنه الحديث"))), 1
        )

    def test_local_and_compact(self):
        judge = LocalJudge(11434, 20)
        with patch.object(
            judge, "request", side_effect=[TooLong(), answer()]
        ) as request:
            self.assertTrue(judge("ورد", "زهرة جميلة", "A flower")[2])
            for call in request.call_args_list:
                self.assertIn("زهرة جميلة", call.args[1]["state"])
                self.assertEqual(call.args[1]["model"], NEMOTRON)
        with (
            patch.object(judge, "request", side_effect=[TooLong(), TooLong()]),
            self.assertRaises(TooLong),
        ):
            judge("a", "b", "c")
        with (
            patch.object(
                judge,
                "request",
                side_effect=[
                    {"models": [{"name": NEMOTRON, "digest": "model"}]},
                    {"remote_model": "forbidden", "capabilities": ["decision"]},
                ],
            ),
            self.assertRaises(RuntimeError),
        ):
            judge.identity()

    def test_invalid_result(self):
        for field in ("D", "E"):
            result = answer()
            result["answers"]["p1"]["probabilities"][field] = float("nan")
            with self.assertRaises(ValueError):
                validate_answer(result)

    def test_cli_resume_without_models(self):
        source = self.root / "source.sqlite"
        target = self.root / "checkpoint.sqlite"
        source_db = sqlite3.connect(source)
        self.src.backup(source_db)
        source_db.close()
        original = source.read_bytes()
        path_args = ["--lexicon", str(source), "--index", str(target)]
        args = path_args + ["--mode", "index"]
        with (
            patch.object(idx, "LocalJudge") as judge,
            patch.object(idx, "bge_identity", return_value={"fake": "fixture"}),
            patch.object(idx, "bge_location", return_value=self.root),
            patch.object(idx, "Encoder") as encoder,
        ):
            judge.return_value.identity.return_value = "fixture"
            judge.return_value.return_value = (*validate_answer(answer()), False, 32)
            encoder.return_value.side_effect = lambda texts: [[1.0, 0.0]] * len(texts)
            idx.main(args + ["--limit", "1"])
            self.assertEqual(judge.return_value.call_count, 1)
            idx.main(path_args + ["--mode", "status"])
            idx.main(args)
            idx.main(args)
            self.assertEqual(judge.return_value.call_count, 3)
            self.assertEqual(encoder.call_count, 1)
            with self.assertRaisesRegex(ValueError, "changed"):
                idx.main(args + ["--top-k", "3"])
        self.assertEqual(source.read_bytes(), original)

    def populate(self, count):
        with self.db:
            for n in range(1, count + 1):
                uid = n + 20
                self.db.execute(
                    "INSERT INTO units(id,word,head,gloss,eligible) VALUES(?,?,?,?,1)",
                    (uid, "word", "head", str(n)),
                )
                self.db.execute("INSERT INTO pairs(a,b,cosine) VALUES(1,?,.7)", (uid,))
            idx.put(self.db, "stage", "decide")

    def test_auto_tuning_saves_every_pair_and_respects_limit(self):
        self.populate(180)
        seen = []

        def judge(word, left, right):
            seen.append(right)
            return *validate_answer(answer()), False, 32

        with patch.object(idx, "fastest", return_value=2) as choose:
            idx.decide(self.db, judge, 155, 0.99, 0)
            self.assertEqual(set(choose.call_args.args[0]), {1, 2, 4})
        self.assertEqual(len(seen), 155)
        self.assertEqual(idx.get(self.db, "stage"), "decide")
        self.assertEqual(json.loads(idx.get(self.db, "nemotron_auto"))["workers"], 2)
        self.db.close()
        db = self.connect()
        idx.start(db, {"test": 1})
        with patch.object(idx, "decisions", wraps=idx.decisions) as pool:
            idx.decide(db, judge, 2, 0.99, 0, "3")
            self.assertEqual(pool.call_args.args[2], 3)
            idx.decide(db, judge, 0, 0.99, 0)
            self.assertEqual(pool.call_args.args[2], 2)
        self.assertEqual(len(seen), 180)
        self.assertEqual(len(set(seen)), 180)
        self.assertEqual(idx.get(db, "stage"), "group")

    def test_worker_limit_and_no_duplicate_dispatch(self):
        self.populate(315)
        barrier = threading.Barrier(4, timeout=5)

        def judge(word, left, right):
            if int(right) <= 4:
                barrier.wait()
            return (
                *validate_answer(answer(0.995 if int(right) % 2 else 0.01)),
                False,
                10,
            )

        idx.decide(self.db, judge, 0, 0.99, 0, "4")
        results = self.db.execute("SELECT b,choice FROM pairs ORDER BY b").fetchall()
        self.assertEqual(
            results, [(i + 20, "E" if i % 2 else "D") for i in range(1, 316)]
        )

    def test_failed_worker_leaves_only_unsaved_pairs_pending(self):
        self.populate(2)
        barrier = threading.Barrier(2, timeout=5)

        def judge(word, left, right):
            barrier.wait()
            if right == "1":
                raise OSError("overload")
            return *validate_answer(answer()), False, 32

        with self.assertRaises(idx.RequestFailure):
            idx.decide(self.db, judge, 0, 0.99, 0, "2")
        self.assertEqual([r[-1] for r in idx.pending_pairs(self.db, 1)], ["1"])
        self.assertEqual(idx.get(self.db, "stage"), "decide")
        idx.decide(
            self.db,
            lambda *args: (*validate_answer(answer()), False, 32),
            0,
            0.99,
            0,
            "1",
        )
        self.assertEqual(idx.get(self.db, "stage"), "group")

    def test_auto_backs_off_and_retries_only_pending_pairs(self):
        self.populate(12)
        idx.put(
            self.db, "nemotron_auto", '{"workers":4,"settings":[11434,0],"rates":{}}'
        )
        calls = []

        def judge(word, left, right):
            calls.append(right)
            if right == "1" and calls.count("1") == 1:
                raise RuntimeError("HTTP 503")
            return *validate_answer(answer()), False, 32

        idx.decide(self.db, judge, 0, 0.99, 0)
        self.assertEqual(len(calls), 13)
        self.assertEqual(json.loads(idx.get(self.db, "nemotron_auto"))["workers"], 2)
        self.assertEqual(idx.get(self.db, "stage"), "group")

    def test_auto_retune_and_near_tie(self):
        self.assertEqual(idx.fastest({1: 1, 2: 2, 4: 2.05}), 2)
        self.assertEqual(idx.fastest({1: 1, 2: 2, 4: 3}), 4)
        self.populate(151)
        idx.put(
            self.db, "nemotron_auto", '{"workers":4,"settings":[11434,0],"rates":{}}'
        )
        with patch.object(idx, "fastest", return_value=1) as choose:
            idx.decide(
                self.db,
                lambda *args: (*validate_answer(answer()), False, 32),
                0,
                0.99,
                0,
                retune=True,
            )
            choose.assert_called_once()
        self.assertEqual(json.loads(idx.get(self.db, "nemotron_auto"))["workers"], 1)
        self.assertEqual(idx.get(self.db, "stage"), "group")

    def test_interrupted_tuning_can_resume_in_manual_mode(self):
        self.populate(165)
        seen = set()

        def judge(word, left, right):
            if len(seen) == 10:
                raise KeyboardInterrupt
            seen.add(right)
            return *validate_answer(answer()), False, 32

        with self.assertRaises(KeyboardInterrupt):
            idx.decide(self.db, judge, 0, 0.99, 0)
        self.assertFalse(idx.get(self.db, "nemotron_auto"))
        self.db.close()
        db = self.connect()
        idx.start(db, {"test": 1})

        def resumed(word, left, right):
            self.assertNotIn(right, seen)
            return *validate_answer(answer()), False, 32

        idx.decide(db, resumed, 0, 0.99, 0, "2")
        self.assertEqual(idx.get(db, "stage"), "group")
