"""Build a resumable local side index. Never write to the source lexicon."""

import argparse
import hashlib
import itertools
import json
import re
import sqlite3
import sys
import time
import unicodedata
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing, contextmanager
from pathlib import Path

from .report_v2.analysis import vocalization_conflict
from .report_v2.lexicon import normalize
from .report_v2.semantic_models import (
    NEMOTRON,
    Encoder,
    LocalJudge,
    TooLong,
    bge_identity,
    bge_location,
    sha,
)

from .report_v2.demand import DEFAULT_INDEX

HERE = Path(__file__).resolve().parent
VERSION = 1
SCHEMA = """
CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE units(
 id INTEGER PRIMARY KEY, word TEXT NOT NULL, head TEXT NOT NULL,
 gloss TEXT NOT NULL, exact_key TEXT UNIQUE, eligible INTEGER NOT NULL);
CREATE INDEX unit_word ON units(word,id);
CREATE TABLE origins(
 meaning_id INTEGER, part INTEGER, sense_id INTEGER, entry_id INTEGER,
 source TEXT, first_char INTEGER, end_char INTEGER, unit_id INTEGER REFERENCES units,
 PRIMARY KEY(meaning_id,part));
CREATE INDEX unit_origins ON origins(unit_id,source);
CREATE TABLE queue(id INTEGER PRIMARY KEY REFERENCES units);
CREATE TABLE vectors(id INTEGER PRIMARY KEY REFERENCES units, vector BLOB NOT NULL);
CREATE TABLE pairs(
 a INTEGER REFERENCES units, b INTEGER REFERENCES units, cosine REAL,
 choice TEXT, probabilities TEXT, p_equal REAL, compact INTEGER, tokens INTEGER,
 verdict TEXT, PRIMARY KEY(a,b), CHECK(a<b));
CREATE INDEX unfinished ON pairs(a,b) WHERE verdict IS NULL;
CREATE TABLE membership(unit_id INTEGER PRIMARY KEY REFERENCES units, group_id INTEGER);
CREATE INDEX members ON membership(group_id);
CREATE VIEW semantic_meanings AS
 SELECT o.*,u.word,u.head,u.gloss,m.group_id
 FROM origins o JOIN units u ON u.id=o.unit_id LEFT JOIN membership m ON m.unit_id=u.id;
CREATE VIEW review AS
 SELECT p.*,x.word,x.gloss AS gloss_a,y.gloss AS gloss_b
 FROM pairs p JOIN units x ON p.a=x.id JOIN units y ON p.b=y.id
 WHERE p.verdict IN ('review','too_long','incomplete_link');
"""


def readonly(path):
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)


@contextmanager
def writer_lock(path):
    # The OS releases this lock even when the process is killed.
    with path.with_name(path.name + ".lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Index already running or locked") from exc
        yield


def put(db, key, value):
    db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, str(value)))


def get(db, key, default=""):
    row = db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
    return row[0] if row else default


def start(db, identity):
    encoded = json.dumps(identity, sort_keys=True)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone():
        if db.execute("SELECT 1 FROM sqlite_master").fetchone():
            raise ValueError("Not a Fassaar index. Select a new --index path.")
        with db:
            db.executescript("BEGIN;\n" + SCHEMA)
            put(db, "identity", encoded)
            put(db, "stage", "extract")
    elif get(db, "identity") != encoded:
        raise ValueError(
            "Source, models or indexing settings changed. Restore them or use a new --index."
        )
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")


# Conservative boundaries only. Keep citations, semicolon lists, examples
# and ambiguous continuations with their definition. Offsets refer to raw text.
BOUNDARY = re.compile(
    r"(?<=:)\s+(?=or (?:a |an |the )\w)|"
    r"(?:\n+|(?<=[.؛;])\s+)(?=(?:[وف]?(?:ال)?[\u0621-\u065f]{2,30}\s*[:：]|"
    r"(?:And |Also )?(?:[Oo]r,? |[Aa]lso,? )(?=[A-Z]))|(?:\(?[0-9٠-٩]{1,2}[.)]\s+))"
)
REDIRECT = re.compile(
    r"^(?:(?:and |or )?see\b|انظر\b|راجع\b|ومنه الحديث|قال الشاعر)", re.IGNORECASE
)


def split_gloss(text):
    starts = [0] + [m.end() for m in BOUNDARY.finditer(text)]
    for left, right in zip(starts, starts[1:] + [len(text)]):
        raw = text[left:right]
        if raw.strip():
            yield (
                left + len(raw) - len(raw.lstrip()),
                left + len(raw.rstrip()),
                " ".join(raw.split()),
            )


def ingest(db, row):
    mid, sid, eid, src, head, text = row
    head = unicodedata.normalize("NFC", head or "").strip()
    word = normalize(head)
    for part, (first, end, gloss) in enumerate(split_gloss(text or ""), 1):
        # Keep vowels and internal punctuation. Ignore cosmetic whitespace,
        # elongation and terminal punctuation only for literal duplicate keys.
        clean = unicodedata.normalize("NFC", gloss).replace("ـ", "").rstrip(" .؛،;")
        eligible = bool(
            word
            and sum(c.isalpha() for c in clean) >= 3
            and not REDIRECT.match(normalize(clean))
        )
        exact = (
            hashlib.sha256((head + "\0" + clean).encode()).hexdigest()
            if eligible
            else None
        )
        db.execute(
            "INSERT OR IGNORE INTO units(word,head,gloss,exact_key,eligible) VALUES(?,?,?,?,?)",
            (word, head, gloss, exact, eligible),
        )
        if db.execute("SELECT changes()").fetchone()[0]:
            uid = db.execute("SELECT last_insert_rowid()").fetchone()[0]
        else:
            uid = db.execute(
                "SELECT id FROM units WHERE exact_key=?", (exact,)
            ).fetchone()[0]
        db.execute(
            "INSERT INTO origins VALUES(?,?,?,?,?,?,?,?)",
            (mid, part, sid, eid, src, first, end, uid),
        )


def extract(db, src):
    total = src.execute("SELECT count(*) FROM meanings").fetchone()[0]
    done = int(get(db, "records", 0))
    cursor = src.execute(
        """
        SELECT m.id,s.id,e.id,l.slug,e.headword,m.meaning_text FROM meanings m
        JOIN senses s ON s.id=m.sense_id JOIN entries e ON e.id=s.entry_id
        JOIN lexicons l ON l.id=e.lexicon_id WHERE m.id>? ORDER BY m.id
    """,
        (int(get(db, "last_id", -1)),),
    )
    while batch := cursor.fetchmany(1000):
        with db:
            for row in batch:
                ingest(db, row)
            done += len(batch)
            put(db, "records", done)
            put(db, "last_id", batch[-1][0])
        if done % 10000 == 0 or done == total:
            print(f"Extracted {done:,}/{total:,} source records")
    if done != total:
        raise ValueError("Missing linked source records")
    with db:
        db.execute("""
            INSERT INTO queue SELECT id FROM units WHERE eligible AND word IN (
              SELECT u.word FROM units u JOIN origins o ON u.id=o.unit_id WHERE u.eligible
              GROUP BY u.word HAVING min(o.source)<>max(o.source) AND min(u.id)<>max(u.id))
        """)
        put(db, "stage", "embed")


def embed(db, encoder, size):
    import numpy as np

    total = db.execute("SELECT count(*) FROM queue").fetchone()[0]
    done = db.execute("SELECT count(*) FROM vectors").fetchone()[0]
    print(f"BGE-M3 vectors {done:,}/{total:,}")
    last = time.monotonic()
    while done < total:
        rows = db.execute(
            """SELECT q.id,u.gloss FROM queue q JOIN units u USING(id)
            WHERE q.id>? ORDER BY q.id LIMIT ?""",
            (int(get(db, "last_vector", 0)), size),
        ).fetchall()
        if not rows:
            raise RuntimeError("Missing vector checkpoint")
        vectors = np.asarray(encoder([g for _, g in rows]), dtype="<f4")
        if (
            vectors.ndim != 2
            or len(vectors) != len(rows)
            or not np.isfinite(vectors).all()
        ):
            raise ValueError("Bad embedding batch")
        with db:
            db.executemany(
                "INSERT INTO vectors VALUES(?,?)",
                [(r[0], v.tobytes()) for r, v in zip(rows, vectors)],
            )
            put(db, "last_vector", rows[-1][0])
        done += len(rows)
        if time.monotonic() - last > 15 or done == total:
            print(f"BGE-M3 vectors {done:,}/{total:,}")
            last = time.monotonic()
    with db:
        put(db, "stage", "shortlist")


def neighbors(db, word, top_k):
    import numpy as np

    rows = db.execute(
        """
        SELECT u.id,u.head,v.vector,(SELECT group_concat(DISTINCT source) FROM origins
          WHERE unit_id=u.id) FROM units u JOIN vectors v USING(id)
        WHERE u.word=? ORDER BY u.id""",
        (word,),
    ).fetchall()
    if not rows:
        return
    matrix = np.stack([np.frombuffer(r[2], dtype="<f4") for r in rows])
    # Block large homographs so peak memory is linear in bucket size.
    for offset in range(0, len(rows), 128):
        scores = matrix[offset : offset + 128] @ matrix.T
        for i, score in enumerate(scores, offset):
            a, head, _, source = rows[i]
            taken = 0
            for j in np.argsort(-score, kind="stable"):
                b, other, _, target = rows[j]
                if a == b or (source == target and "," not in source):
                    continue
                if head != other and vocalization_conflict(head, other):
                    continue
                yield min(a, b), max(a, b), float(score[j])
                taken += 1
                if taken == top_k:
                    break


def shortlist(db, top_k):
    words = db.execute(
        """SELECT DISTINCT word FROM units JOIN queue USING(id)
                         WHERE word>? ORDER BY word""",
        (get(db, "last_word"),),
    ).fetchall()
    print(f"Shortlisting {len(words):,} remaining headwords")
    for pos in range(0, len(words), 100):
        with db:
            for (word,) in words[pos : pos + 100]:
                db.executemany(
                    "INSERT OR IGNORE INTO pairs(a,b,cosine) VALUES(?,?,?)",
                    neighbors(db, word, top_k),
                )
            put(db, "last_word", word)
        if pos % 1000 == 0:
            print(f"Shortlisted {min(pos + 100, len(words)):,}/{len(words):,}")
    with db:
        put(db, "stage", "decide")


AUTO_WORKERS = (1, 2, 4)
TRIAL_PAIRS = 50


def pending_pairs(db, count, *, scoped=False):
    """Keyset pages keep the read cursor closed while the coordinator commits."""
    after = (-1, -1)
    source = ("requested r CROSS JOIN pairs p ON p.a=r.a AND p.b=r.b" if scoped
              else "pairs p INDEXED BY unfinished")
    key = "r" if scoped else "p"
    while count:
        rows = db.execute(
            f"""
            SELECT p.a,p.b,x.word,x.gloss,y.gloss FROM {source}
            JOIN units x ON x.id=p.a JOIN units y ON y.id=p.b
            WHERE p.verdict IS NULL AND ({key}.a,{key}.b) > (?,?)
            ORDER BY {key}.a,{key}.b LIMIT ?""",
            (*after, min(count, 150)),
        ).fetchall()
        if not rows:
            raise RuntimeError("Decision queue changed unexpectedly")
        yield from rows
        after = rows[-1][:2]
        count -= len(rows)


def classify(judge, word, left, right, threshold):
    try:
        choice, probs, compact, tokens = judge(word, left, right)
    except TooLong:
        return None, None, None, True, 0, "too_long"
    prob = probs["E"]
    verdict = (
        "candidate"
        if choice == "E" and prob >= threshold
        else "review"
        if prob >= 0.90
        else "separate"
    )
    return choice, json.dumps(probs), prob, compact, tokens, verdict


class RequestFailure(RuntimeError):
    """A local model request failed after retries."""


def decisions(judge, pairs, workers, threshold, delay):
    """Workers never access SQLite. Drain successful peers before reporting a failure."""
    live = {}
    error = None
    dispatched = False
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while True:
            while not error and len(live) < workers:
                pair = next(pairs, None)
                if pair is None:
                    break
                a, b, word, left, right = pair
                if delay and dispatched:
                    time.sleep(delay)
                future = pool.submit(classify, judge, word, left, right, threshold)
                dispatched = True
                live[future] = (a, b)
            if not live:
                break
            # Keep Ctrl+C responsive on Windows during a cold model load.
            completed, _ = wait(live, timeout=0.25, return_when=FIRST_COMPLETED)
            for future in completed:
                ids = live.pop(future)
                exc = future.exception()
                if exc is not None:
                    if error is None:
                        error = exc
                else:
                    yield ids, future.result()
    if isinstance(error, (RuntimeError, OSError)) and workers > 1:
        raise RequestFailure(str(error)) from error
    if error is not None:
        raise error


def fastest(rates):
    # Favor the smaller pool when the measured difference is within 5%.
    return min(n for n, rate in rates.items() if rate >= max(rates.values()) * 0.95)


def decide(
    db, judge, limit, threshold, delay, workers="auto", retune=False, port=11434, *, scoped=False
):
    source = ("requested r CROSS JOIN pairs p ON p.a=r.a AND p.b=r.b" if scoped else "pairs")
    total = db.execute(f"SELECT count(*) FROM {source}").fetchone()[0]
    pending = db.execute(f"SELECT count(*) FROM {source} WHERE verdict IS NULL").fetchone()[0]
    done = total - pending
    budget = min(limit, pending) if limit else pending
    print(f"Nemotron decisions {done:,}/{total:,}")
    if not pending:
        if scoped:
            return
        with db:
            put(db, "stage", "group")
        return

    def process(pairs, width):
        nonlocal done, budget
        started = time.monotonic()
        count = valid = 0
        with closing(decisions(judge, iter(pairs), width, threshold, delay)) as stream:
            for ids, result in stream:
                with db:
                    db.execute(
                        """UPDATE pairs SET choice=?,probabilities=?,p_equal=?,compact=?,
                        tokens=?,verdict=? WHERE a=? AND b=?""",
                        (*result, *ids),
                    )
                count += 1
                valid += result[-1] != "too_long"
                done += 1
                budget -= 1
                if count == 1 or count % 25 == 0 or done == total:
                    rate = count / max(0.001, time.monotonic() - started)
                    print(
                        f"Nemotron {done:,}/{total:,} | {width} worker(s) | {rate:.2f} pairs/s | ETA {(total - done) / rate / 3600:.2f} h"
                    )
        return valid / max(0.001, time.monotonic() - started)

    settings = [port, delay]
    saved = json.loads(get(db, "nemotron_auto", "{}"))
    rates = {}

    def remember(n):
        with db:
            put(
                db,
                "nemotron_auto",
                json.dumps({"workers": n, "settings": settings, "rates": rates}),
            )

    if workers != "auto":
        width = int(workers)
        print(f"Manual Nemotron concurrency: {width}")
    elif (
        not retune
        and saved.get("settings") == settings
        and saved.get("workers") in AUTO_WORKERS
    ):
        width = saved["workers"]
        rates = {int(k): v for k, v in saved["rates"].items()}
        print(f"Using saved Nemotron concurrency: {width}")
    elif budget < 1 + len(AUTO_WORKERS) * TRIAL_PAIRS:
        width = 1
        print("Too few pending pairs for a full tuning round. Using one worker.")
    else:
        print("Warming up Nemotron on one pending pair before timing")
        process(pending_pairs(db, 1, scoped=scoped), 1)
        # Interleave similar-length glosses across trials to balance token loads.
        trials = sorted(
            pending_pairs(db, TRIAL_PAIRS * len(AUTO_WORKERS), scoped=scoped),
            key=lambda r: len(r[3]) + len(r[4]),
        )
        for pos, n in enumerate(AUTO_WORKERS):
            print(f"Tuning Nemotron with {n} worker(s) on {TRIAL_PAIRS} pairs")
            try:
                rates[n] = process(trials[pos :: len(AUTO_WORKERS)], n)
            except RequestFailure as exc:
                print(f"Stopping concurrency sweep at {n} workers: {exc}")
                break
            print(f"{n} worker(s): {rates[n]:.3f} valid decisions/s")
        width = fastest(rates)
        remember(width)
        print(f"Selected Nemotron concurrency: {width}")

    while budget:
        try:
            process(pending_pairs(db, budget, scoped=scoped), width)
        except RequestFailure as exc:
            if workers != "auto":
                raise
            width //= 2
            remember(width)
            print(f"Retrying pending pairs at {width} worker(s): {exc}")
    if done == total:
        if scoped:
            return
        with db:
            put(db, "stage", "group")
    else:
        print("Run limit reached. Resume with the same index.")


def complete_links(edges):
    """Join clusters only when every cross-edge was explicitly accepted."""
    adjacency = {(a, b) for a, b in edges}
    groups = {}
    for a, b in edges:
        left, right = groups.get(a, {a}), groups.get(b, {b})
        if left is right:
            continue
        if all((min(i, j), max(i, j)) in adjacency for i in left for j in right):
            members = left | right
            for item in members:
                groups[item] = members
    return {i: min(items) for i, items in groups.items()}


def finish(db):
    with db:
        db.execute("INSERT INTO membership SELECT id,id FROM units")
        ordered = db.execute("""SELECT x.word,p.a,p.b FROM pairs p JOIN units x ON x.id=p.a
            WHERE verdict='candidate' ORDER BY x.word,p.p_equal DESC,p.a,p.b""")
        for _, group in itertools.groupby(ordered, lambda row: row[0]):
            edges = [(a, b) for _, a, b in group]
            groups = complete_links(edges)
            db.executemany(
                "UPDATE membership SET group_id=? WHERE unit_id=?",
                [(gid, uid) for uid, gid in groups.items()],
            )
        db.execute("""UPDATE pairs SET verdict=CASE WHEN
            (SELECT group_id FROM membership WHERE unit_id=a)=
            (SELECT group_id FROM membership WHERE unit_id=b)
            THEN 'grouped' ELSE 'incomplete_link' END WHERE verdict='candidate'""")
        put(db, "stage", "complete")


def status(db):
    print("Stage:", get(db, "stage"), "| Source records:", get(db, "records", 0))
    tuning = get(db, "nemotron_auto")
    if tuning:
        saved = json.loads(tuning)
        print("Saved automatic workers:", saved["workers"])
        for n, rate in saved["rates"].items():
            print(f"  {n} worker(s): {rate:.3f} valid decisions/s")
    for table in ("origins", "units", "queue", "vectors", "pairs"):
        print(table, db.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
    for key, n in db.execute("SELECT verdict,count(*) FROM pairs GROUP BY verdict"):
        print(key or "pending", n)
    if get(db, "stage") == "complete":
        print(
            "Groups including singletons:",
            db.execute("SELECT count(DISTINCT group_id) FROM membership").fetchone()[0],
        )


def parse(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--shortlist-only", action="store_true")
    p.add_argument("--mode", choices=["check", "index", "status"], default="check")
    p.add_argument("--lexicon", type=Path, default=HERE / "rsc/lexicon.sqlite")
    p.add_argument(
        "--index", type=Path, default=DEFAULT_INDEX
    )
    p.add_argument("--bge-dir", type=Path)
    p.add_argument("--device", choices=["cuda", "cpu"], default="cuda")
    p.add_argument("--batch-size", type=int, default=32)
    p.add_argument("--top-k", type=int, default=2)
    p.add_argument("--threshold", type=float, default=0.99)
    p.add_argument(
        "--limit", type=int, default=0, help="New decision pairs this run, 0 for all"
    )
    p.add_argument(
        "--nemotron-workers",
        choices=("auto", "1", "2", "3", "4"),
        default="auto",
        help="Auto tests 1, 2 and 4 local requests on pending work. A number fixes concurrency.",
    )
    p.add_argument(
        "--retune",
        action="store_true",
        help="Repeat automatic tuning even when a result is cached",
    )
    p.add_argument("--delay-ms", type=int, default=0)
    p.add_argument("--port", type=int, default=11434)
    p.add_argument("--timeout", type=int, default=600)
    a = p.parse_args(argv)
    if not (
        a.batch_size > 0
        and a.top_k > 0
        and 0.9 <= a.threshold <= 1
        and a.limit >= 0
        and a.delay_ms >= 0
        and 1 <= a.port <= 65535
        and a.timeout > 0
    ):
        p.error(
            "Invalid settings. Threshold must be 0.90 to 1 and sizes must be positive."
        )
    return a


def main(argv=None):
    a = parse(argv)
    path = a.index.resolve()
    print("Semantic index:", path)
    if a.mode == "status":
        if not path.exists():
            print("No checkpoint yet.")
            return
        with closing(readonly(path)) as db:
            status(db)
        return
    source = a.lexicon.resolve(strict=True)
    if source == path or (path.exists() and path.samefile(source)):
        raise ValueError("Choose a separate output index")
    bge = bge_location(a.bge_dir)
    judge = LocalJudge(a.port, a.timeout)
    print("Checking local models and source fingerprints...")
    identity = {
        "version": VERSION,
        "top_k": a.top_k,
        "threshold": a.threshold,
        "model": NEMOTRON,
        "digest": judge.identity(),
        "bge": bge_identity(bge),
    }
    with closing(readonly(source)) as src:
        src.execute("BEGIN")
        total = src.execute("SELECT count(*) FROM meanings").fetchone()[0]
        if Path(str(source) + "-wal").exists():
            raise RuntimeError("Use a checkpointed lexicon snapshot without a WAL file")
        identity["lexicon"] = sha(source)
        print(total, "meaning records |", bge, "|", NEMOTRON, identity["digest"][:12])
        if a.mode == "check":
            import numpy
            import torch
            import transformers

            print(
                "Python:",
                sys.executable,
                "| Torch:",
                torch.__version__,
                "| NumPy:",
                numpy.__version__,
            )
            print("Transformers:", transformers.__version__)
            if a.device == "cuda":
                print("CUDA:", torch.cuda.get_device_name())
            if path.exists():
                with closing(readonly(path)) as db:
                    if get(db, "identity") != json.dumps(identity, sort_keys=True):
                        raise ValueError(
                            "Incompatible checkpoint. Restore settings or choose a new path."
                        )
                    status(db)
            print("Check complete. No inference or indexing.")
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with writer_lock(path), closing(sqlite3.connect(path, timeout=30)) as db:
            start(db, identity)
            if get(db, "stage") == "extract":
                extract(db, src)
            src.rollback()
            if get(db, "stage") == "embed":
                print("Loading BGE-M3 locally on", a.device)
                encoder = Encoder(bge, a.device)
                try:
                    embed(db, encoder, a.batch_size)
                finally:
                    encoder.close()
            if get(db, "stage") == "shortlist":
                shortlist(db, a.top_k)
            if get(db, "stage") == "decide" and not a.shortlist_only:
                if judge.identity() != identity["digest"]:
                    raise RuntimeError("Model changed while building the shortlist")
                decide(
                    db,
                    judge,
                    a.limit,
                    a.threshold,
                    a.delay_ms / 1000,
                    a.nemotron_workers,
                    a.retune,
                    a.port,
                )
            if get(db, "stage") == "group":
                finish(db)
            status(db)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Interrupted. Resume by rerunning the same index command.")
    except (OSError, sqlite3.Error, ValueError, RuntimeError, ImportError) as error:
        sys.exit(f"Semantic index stopped: {error}")
