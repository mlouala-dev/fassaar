"""Read-only, per-thread corpus ranks. Keep unknown forms separate from rare ones."""

import math
import os
import sqlite3
import threading
from functools import lru_cache
from pathlib import Path
from .. import _cache_directory

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = _cache_directory() / "frequency.sqlite"
LEGACY = ROOT / "rsc/freqlist.txt"
_local = threading.local()


def default_path():
    explicit = os.getenv("FASSAAR_FREQUENCY_INDEX")
    return Path(explicit) if explicit else DEFAULT if DEFAULT.is_file() else LEGACY


def rarity(ppm, balanced, coverage):
    # A frequent term confined to one book should not dominate the whole corpus.
    intensity = math.sqrt(ppm * balanced)
    return max(
        1, round(10000 / (1 + math.sqrt(intensity * (0.2 + 0.8 * coverage) / 4)))
    )


class Corpus:
    def __init__(self, path):
        self.db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        meta = dict(self.db.execute("SELECT k,v FROM meta"))
        if meta.get("ready") != "1":
            raise ValueError("Invalid or incomplete frequency index")
        self.books = int(meta["books"])
        self.lexicons = int(meta["lexicons"])
        self.lookup = lru_cache(maxsize=32768)(self._lookup)

    def _lookup(self, word):
        row = self.db.execute(
            "SELECT n,books,lex,dicts,ppm,balanced,lex_ppm FROM words WHERE term=?",
            (word,),
        ).fetchone()
        if not row:
            return dict(rank=4500, basis="unknown", occurrences=0, books=0)
        n, b, lex, d, ppm, balanced, lppm = row
        rank = (
            rarity(ppm, balanced, b / self.books)
            if n
            else 5000 + round(2000 * (1 - d / self.lexicons))
        )
        return dict(
            rank=rank,
            basis="books" if n else "lexicons_only",
            occurrences=n,
            books=b,
            ppm=round(ppm, 4),
            balanced_ppm=round(balanced, 4),
            lexicon_count=lex,
            dictionaries=d,
            lexicon_ppm=round(lppm, 4),
        )

    def get(self, word, default=None):
        value = self.lookup(word)
        return value["rank"] if value["basis"] != "unknown" else default

    def __contains__(self, word):
        return self.get(word) is not None

    def __getitem__(self, word):
        return self.lookup(word)["rank"]


def corpus(path):
    stat = path.stat()
    key = (path.resolve(), stat.st_mtime_ns, stat.st_size)
    if not hasattr(_local, "readers"):
        _local.readers = {}
    readers = _local.readers
    if key not in readers:
        if len(readers) >= 4:
            readers.pop(next(iter(readers)))
        readers[key] = Corpus(path)
    return readers[key], 10001
