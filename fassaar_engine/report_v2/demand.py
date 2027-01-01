"""On-demand selection over the existing local Fassaar index. Only the parent writes."""

from __future__ import annotations

import json
import sqlite3
import sys
from collections import defaultdict
from concurrent.futures import CancelledError
from contextlib import closing, contextmanager
from itertools import islice
from pathlib import Path
from .. import _cache_directory
from urllib.parse import urlsplit

from .projection import SEMANTIC_KINDS

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INDEX = _cache_directory() / "semantic-meanings.sqlite"


def add_options(parser):
    parser.add_argument(
        "--semantic-mode",
        choices=("auto", "cache", "off"),
        default="auto",
        help="Use local Nemotron on demand, use only cached comparisons, or skip the semantic index.",
    )
    parser.add_argument("--semantic-index", type=Path, default=DEFAULT_INDEX)
    parser.add_argument("--semantic-batch-size", type=int, default=32)
    parser.add_argument("--nemotron-port", type=int, default=11434)
    parser.add_argument(
        "--nemotron-workers", choices=("auto", "1", "2", "3", "4"), default="auto"
    )


def coordinator(args, lexicon):
    if not 1 <= args.nemotron_port <= 65535 or args.semantic_batch_size < 1:
        raise ValueError("Invalid Nemotron port or semantic batch size.")
    return Demand(
        args.semantic_index,
        lexicon,
        args.semantic_mode,
        port=args.nemotron_port,
        workers=args.nemotron_workers,
    )


def is_remote(provider, model, url=""):
    host = (urlsplit(url or "").hostname or "").lower()
    return (
        provider != "ollama"
        or model.lower().endswith((":cloud", "-cloud"))
        or host == "ollama.com"
        or host.endswith(".ollama.com")
    )


def _links(db, refs, blocks):
    """Only edges within one occurrence. Missing, rejected and unscored edges never imply a match."""
    by_id = {
        blocks[r].get("meaning_id"): r
        for r in refs
        if blocks[r].get("meaning_id") is not None
    }
    units = defaultdict(set)
    if len(by_id) < 2:
        return units, {}
    marks = ",".join("?" for _ in by_id)
    for mid, uid in db.execute(
        f"SELECT meaning_id,unit_id FROM origins WHERE meaning_id IN ({marks})",
        tuple(by_id),
    ):
        units[by_id[mid]].add(uid)
    owners = defaultdict(set)
    for ref, ids in units.items():
        for uid in ids:
            owners[uid].add(ref)
    edges = {}
    ids = list(owners)
    for i in range(0, len(ids), 400):
        keys = ids[i : i + 400]
        marks = ",".join("?" for _ in keys)
        for a, b, v in db.execute(
            f"SELECT a,b,verdict FROM pairs WHERE a IN ({marks})", keys
        ):
            if b in owners and len(owners[a] | owners[b]) > 1:
                edges[a, b] = db.resolve(a,b,v) if hasattr(db,'resolve') else v
    return units, edges


def reduce_references(db, refs, blocks, kinds, requested=None):
    """Keep complete sets of meanings. A shared fragment or transitive path alone is insufficient."""
    compare = [r for r in refs if kinds[r] in SEMANTIC_KINDS]
    units, edges = _links(db, compare, blocks)
    if requested is not None:
        requested.update(edges)

    def equivalent(left, right):
        x, y = units.get(left), units.get(right)
        if not x or not y:
            return False

        def matches(a, b):
            return a == b or edges.get((min(a, b), max(a, b))) in (
                "candidate",
                "grouped",
            )

        return all(any(matches(a, b) for b in y) for a in x) and all(
            any(matches(a, b) for a in x) for b in y
        )

    groups = []
    for ref in refs:
        for group in groups:
            if all(equivalent(ref, other) for other in group):
                group.append(ref)
                break
        else:
            groups.append([ref])
    return [g[0] for g in groups], {g[0]: g[1:] for g in groups if len(g) > 1}


@contextmanager
def semantic_reader(path):
    if path is None:
        yield None
        return
    if hasattr(path, "open") and not isinstance(path, Path):
        with path.open() as db:
            yield db
        return
    with closing(
        sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        yield db


class Demand:
    def __init__(self, path, lexicon, mode="auto", *, port=11434, workers="auto"):
        self.path = Path(path or DEFAULT_INDEX).resolve()
        self.lexicon = Path(lexicon).resolve()
        self.mode = mode
        self.port = port
        self.workers = workers
        self.judge = None
        self.checked = set()
        self.reused = self.computed = 0

    def validate(self):
        if self.mode == "off":
            return None
        if (
            self.path == DEFAULT_INDEX
            and self.lexicon != ROOT / "rsc/lexicon.sqlite"
            and self.mode == "auto"
        ):
            print(
                "Fassaar: custom lexicon, specify its semantic index to enable on-demand comparisons.",
                file=sys.stderr,
            )
            return None
        if not self.path.is_file():
            if self.mode == "auto" and self.path == DEFAULT_INDEX:
                print(
                    "Fassaar: no semantic index yet, using lexical evidence only.",
                    file=sys.stderr,
                )
                return None
            raise ValueError(f"Missing semantic index: {self.path}")
        from .. import semantic_index as idx

        with semantic_reader(self.path) as db:
            if idx.get(db, "stage") not in ("decide", "group", "complete"):
                raise ValueError(
                    "Prepare the BGE-M3 shortlist before using this semantic index."
                )
            self.identity = idx.get(db, "identity")
            identity = json.loads(self.identity)
            if (
                identity["version"] != idx.VERSION
                or identity["model"] != idx.NEMOTRON
                or identity["lexicon"] != idx.sha(self.lexicon)
            ):
                raise ValueError(
                    "Semantic index does not match the lexicon or model version."
                )
        return self.path

    def prepare(self, records, frequency_index, limit=3, *, stop=None):
        """records yields (source text, retrieved catalogue). Commit once per successful decision."""
        from .. import semantic_index as idx

        from .selection import _priority_groups

        if self.mode != "auto":
            return

        def check_cancelled():
            if stop is not None and stop.is_set():
                raise CancelledError()

        def judge(*args):
            check_cancelled()
            return self.judge(*args)

        requested = set()
        with semantic_reader(self.path) as reader:
            for text, catalogue in records:
                check_cancelled()
                _priority_groups(
                    catalogue,
                    text,
                    *frequency_index,
                    limit,
                    semantic_db=reader,
                    requested=requested,
                )
        check_cancelled()
        requested.difference_update(self.checked)
        if not requested:
            return
        with (
            idx.writer_lock(self.path),
            closing(
                sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=30)
            ) as db,
        ):
            if idx.get(db, "identity") != self.identity:
                raise ValueError("Semantic index changed during preparation.")
            db.execute(
                "CREATE TEMP TABLE requested(a INTEGER,b INTEGER,PRIMARY KEY(a,b)) WITHOUT ROWID"
            )
            with db:
                db.executemany("INSERT INTO requested VALUES(?,?)", requested)
            missing = db.execute("""SELECT count(*) FROM requested r CROSS JOIN pairs p
                ON p.a=r.a AND p.b=r.b WHERE p.verdict IS NULL""").fetchone()[0]
            self.reused += len(requested) - missing
            print(
                f"Fassaar: {len(requested) - missing} cached pair(s), {missing} pending.",
                file=sys.stderr,
            )
            if missing:
                check_cancelled()
                if idx.get(db, "stage") != "decide":
                    raise ValueError("Inconsistent semantic index stage")
                if self.judge is None:
                    self.judge = idx.LocalJudge(self.port, 600)
                identity = json.loads(self.identity)
                if self.judge.identity() != identity["digest"]:
                    raise ValueError("Local Nemotron differs from the semantic index.")
                idx.decide(
                    db,
                    judge,
                    0,
                    identity["threshold"],
                    0,
                    self.workers,
                    port=self.port,
                    scoped=True,
                )
                self.computed += missing
            self.checked.update(requested)

    def batches(self, items, records, frequency_index, remote, chunk_size, limit=3):
        """Local translation loads after all the preparation. Remote translation can start early."""
        if chunk_size < 1:
            raise ValueError("Semantic batch size must be positive")
        iterator = iter(items)
        local = []
        while chunk := list(islice(iterator, chunk_size)):
            self.prepare(records(chunk), frequency_index, limit)
            if remote:
                yield from chunk
            else:
                local.extend(chunk)
        yield from local
