"""Read-only morphology of corpus forms. Never infer a sense from a root."""
import json
import os
import sqlite3
import unicodedata
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from .. import _cache_directory

from .analysis import MAX_HYPOTHESES, normalize_form, search_hypotheses, vowel_agreement

VERSION = 2
DEFAULT = _cache_directory() / "morphology.sqlite"


def identity(stats):
    return dict(version=VERSION, lexicon=stats["source_sha256"],
                search=stats["index_version"], normalization=stats["normalization_version"],
                extractor=stats["extractor_version"])


def metadata(db):
    return dict(db.execute("SELECT k,v FROM meta"))


def validate(db, lexicon, corpus=None):
    meta = metadata(db)
    rules = json.loads(meta["rules"])
    if (meta["ready"] != "1" or rules["version"] != VERSION or rules["lexicon"] != lexicon
            or (corpus is not None and json.loads(meta["corpus"]) != corpus)):
        raise ValueError("Incompatible or unfinished morphology index")
    if (db.execute("PRAGMA quick_check").fetchone()[0] != "ok"
            or db.execute("SELECT count(*) FROM forms").fetchone()[0] != int(meta["forms"])
            or db.execute("SELECT count(*) FROM analyses").fetchone()[0] != int(meta["analyses"])):
        raise ValueError("Damaged morphology index")
    return meta


def compounds(surface, known):
    """Possessive after a sound plural/dual, e.g. كاتباتهم or مسلموهم.

    Only add a reading if the longer possessive base lacks lexical support.
    """
    for ending in ("هما","كما","هم","هن","كم","كن","ها","نا","ه","ك"):
        if not surface.endswith(ending):
            continue
        body = surface[:-len(ending)]
        for prefix in ("","و","ف","ب","ل","وب","ول","فب","فل"):
            if not body.startswith(prefix):
                continue
            base = body[len(prefix):]
            if len(base) < 5 or base in known or base.startswith("ال"):
                continue
            if base.endswith("ات") and not (base.startswith("أ") and len(base)==5):
                stem, change, suffix = base[:-2]+"ة", "possessive_plural", "ات"
            elif base.endswith(("و","ي","ا")) and base[0]=="م":
                stem, suffix = base[:-1], base[-1]
                change = {"و":"possessive_masc_plural","ي":"possessive_oblique",
                          "ا":"possessive_dual"}[suffix]
            else:
                continue
            if stem in known:
                yield dict(form=stem, method="morphological_candidate", confidence="uncertain",
                           prefix=prefix, suffix=suffix+ending, transformations=[change],
                           vocalized_stem=stem)
                return


def hypotheses(word, known):
    rows = search_hypotheses(word, known)
    if len(rows) < MAX_HYPOTHESES and word not in known and len(word) >= 6:
        for extra in compounds(word, known):
            if all(a["form"] != extra["form"] for a in rows):
                rows.append(extra)
    return rows


def marked_compound(surface, row):
    parts = []
    for c in unicodedata.normalize("NFKC",surface).replace("ـ",""):
        if unicodedata.category(c).startswith("L"):
            parts.append(c)
        elif parts:
            parts[-1] += c
    prefix = row["prefix"]
    for i,letter in enumerate(prefix):
        if (set(parts[i]) & set("َُِْ")) - {"َ" if letter in "وف" else "ِ"}:
            return None
    marked = "".join(parts[len(prefix):-len(row["suffix"])])
    if row["suffix"].startswith("ات"):
        marked += "ة"
    if normalize_form(marked) == row["form"]:
        return dict(row, vocalized_stem=marked)


class Reader:
    def __init__(self, db):
        self.db = db
        self.lookup = lru_cache(maxsize=8192)(self._lookup)

    def _lookup(self, word):
        item = self.db.execute("SELECT proposals FROM forms WHERE surface=?", (word,)).fetchone()
        if not item:
            return None
        details = self.db.execute(
            "SELECT stem,lemma,root,pattern,pos,gender,number,confidence,evidence "
            "FROM analyses WHERE surface=? ORDER BY ordinal", (word,)).fetchall()
        return item[0], details

    def analyse(self, surface, known):
        word = normalize_form(surface)
        item = self.lookup(word)
        if item is None:
            return search_hypotheses(surface, known), None
        proposals, details = item
        stored = json.loads(proposals)
        if surface == word:
            rows = stored
        else:
            # The frequency corpus omits marks. Never reinstate a split rejected
            # by a vowel, shadda or tanwin on the actual token.
            rows = search_hypotheses(surface, known)
            for candidate in stored:
                if (candidate["transformations"] and
                        candidate["transformations"][0].startswith("possessive_")
                        and candidate["transformations"][0] != "possessive_ta"
                        and len(rows) < MAX_HYPOTHESES
                        and not any(a["form"] == candidate["form"] for a in rows)):
                    aligned = marked_compound(surface,candidate)
                    if aligned:
                        rows.append(aligned)
        by_form = {a["form"]:a for a in rows}
        compatible = []
        for detail in details:
            hypothesis = by_form.get(detail["stem"])
            if not hypothesis:
                continue
            marked = hypothesis.get("vocalized_stem",surface)
            if vowel_agreement(marked,detail["lemma"]) >= 0:
                compatible.append(dict(detail))
        return rows, compatible


@contextmanager
def open_reader(stats, warnings):
    path = Path(os.getenv("FASSAAR_MORPHOLOGY_INDEX") or DEFAULT)
    db = reader = None
    try:
        if path.is_file() and not stats.get("source_wal"):
            db = sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)
            db.row_factory = sqlite3.Row
            meta = metadata(db)
            if meta["ready"] == "1" and json.loads(meta["rules"]) == identity(stats):
                reader = Reader(db)
            else:
                warnings.append("Morphology index incompatible. Using live segmentation.")
    except (OSError, sqlite3.Error, ValueError, KeyError):
        warnings.append("Morphology index unavailable. Using live segmentation.")
    try:
        yield reader
    finally:
        if db is not None:
            db.close()
