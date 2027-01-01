"""Build the portable Fassaar corpus statistics, one committed source at a time."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from .report_v2.analysis import normalize_form, search_hypotheses
from .report_v2.search_index import open_search_index
from .report_v2.semantic_models import sha

ROOT = Path(__file__).resolve().parent
from .report_v2.frequency import DEFAULT
VERSION = 1
ARABIC = re.compile(r"[ء-غف-يٮ-ٯٱ-ۓەۥۦۮۯۺ-ۼۿ]+")
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS sources(source TEXT PRIMARY KEY, digest TEXT);
CREATE TABLE IF NOT EXISTS seen(section TEXT,digest BLOB,PRIMARY KEY(section,digest)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS counts(source TEXT,section TEXT,term TEXT,
 raw INTEGER,n INTEGER,PRIMARY KEY(source,section,term)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS forms(surface TEXT PRIMARY KEY, canonical TEXT);
"""


def counter_for(known):
    @lru_cache(maxsize=400000)
    def canonical(word):
        rows = search_hypotheses(word, known)
        return next((r["form"] for r in rows[1:] if r["confidence"] == "trusted"), word)

    return canonical


def sections(row):
    kind, text, types, starts, ends = row
    if not text:
        return
    if kind in {"bab", "kitab", "fasl"}:
        yield "heading", text
        return
    if kind == "hadith" and types and 3 in types:
        spans = list(zip(types, starts, ends, strict=True))
        if not all(0 <= a <= b <= len(text) for _, a, b in spans):
            raise ValueError("Invalid matn offsets")
        yield "body", " ".join(text[a:b] for t, a, b in spans if t == 3)
        yield "chain", " ".join(text[a:b] for t, a, b in spans if t != 3)
    else:
        yield "body", text


def count_source(db, source, digest, records, canonical):
    old = db.execute("SELECT digest FROM sources WHERE source=?", (source,)).fetchone()
    if old:
        if old[0] != digest:
            raise ValueError("Source changed during resume. Use --rebuild.")
        return
    raw, unique = defaultdict(Counter), defaultdict(Counter)
    forms = {}
    with db:
        for section, text in records:
            words = ARABIC.findall(normalize_form(text or ""))
            if not words:
                continue
            terms = []
            for w in words:
                if w not in forms:
                    forms[w] = canonical(w)
                terms.append(forms[w])
            raw[section].update(terms)
            # Duplicate editions should not multiply the frequency or book coverage.
            key = hashlib.sha256(" ".join(words).encode()).digest()
            if db.execute(
                "INSERT OR IGNORE INTO seen VALUES(?,?)", (section, key)
            ).rowcount:
                unique[section].update(terms)
        db.executemany("INSERT OR IGNORE INTO forms VALUES(?,?)", forms.items())
        db.executemany(
            "INSERT INTO counts VALUES(?,?,?,?,?)",
            (
                (source, k, w, n, unique[k][w])
                for k, c in raw.items()
                for w, n in c.items()
            ),
        )
        db.execute("INSERT INTO sources VALUES(?,?)", (source, digest))


def lexical_records(db, lex):
    if db.execute(
        "SELECT 1 FROM book_articles WHERE lexicon_id=? LIMIT 1", (lex,)
    ).fetchone():
        rows = db.execute(
            "SELECT article_text FROM book_articles WHERE lexicon_id=? ORDER BY id",
            (lex,),
        )
    else:
        rows = db.execute(
            """SELECT m.meaning_text FROM entries e JOIN senses s ON s.entry_id=e.id
            JOIN meanings m ON m.sense_id=s.id WHERE e.lexicon_id=? ORDER BY m.id""",
            (lex,),
        )
    for (text,) in rows:
        yield "lex", text
    for (head,) in db.execute(
        "SELECT headword FROM entries WHERE lexicon_id=?", (lex,)
    ):
        yield "headword", head


def finish(db, identity):
    with db:
        db.execute("DROP TABLE IF EXISTS words")
        db.execute(
            "CREATE TABLE words(term TEXT PRIMARY KEY, n INTEGER, books INTEGER, lex INTEGER, dicts INTEGER, ppm REAL, balanced REAL, lex_ppm REAL) WITHOUT ROWID"
        )
        db.execute("""CREATE TEMP TABLE totals AS SELECT source,section,sum(n) total
          FROM counts WHERE section IN ('body','lex') GROUP BY source,section HAVING sum(n)>0""")
        db.execute("CREATE UNIQUE INDEX src ON totals(source,section)")
        nb, nl, nt = db.execute("""SELECT sum(section='body'),sum(section='lex'),
              sum(iif(section='body',total,0)) FROM totals""").fetchone()
        if not nb or not nl:
            raise ValueError("Missing Arabic corpus or dictionaries")
        db.execute(
            """INSERT INTO words SELECT term,
          sum(iif(section='body',n,0)),sum(section='body' AND n>0),
          sum(iif(section='lex',n,0)),sum(section='lex' AND n>0),
          sum(iif(section='body',n,0))*1e6/?,
          sum(iif(section='body',n*1e6/total,0))/?,
          sum(iif(section='lex',n*1e6/total,0))/?
          FROM counts JOIN totals USING(source,section) GROUP BY term""",
            (nt, nb, nl),
        )
        db.executemany(
            "INSERT OR REPLACE INTO meta VALUES(?,?)",
            [
                ("identity", identity),
                ("books", nb),
                ("lexicons", nl),
                ("tokens", nt),
                ("ready", VERSION),
            ],
        )
    return nb, nl, nt
