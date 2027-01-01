"""Build or resume Fassaar's deterministic Arabic morphology index."""
import argparse
import json
import os
import sqlite3
import time
import unicodedata
from collections import defaultdict
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from .report_v2.analysis import normalize_form
from .report_v2.morphology import DEFAULT, hypotheses, identity, metadata, validate
from .report_v2.search_index import open_search_index
from .semantic_index import readonly, writer_lock

ROOT = Path(__file__).resolve().parent
SCHEMA = """
CREATE TABLE meta(k TEXT PRIMARY KEY,v TEXT NOT NULL);
CREATE TABLE forms(surface TEXT PRIMARY KEY, proposals TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE analyses(surface TEXT, ordinal INTEGER, stem TEXT NOT NULL,
    lemma TEXT NOT NULL, root TEXT, pattern TEXT, pos TEXT, gender TEXT, number TEXT,
    confidence TEXT, evidence TEXT, PRIMARY KEY(surface,ordinal)) WITHOUT ROWID;
"""


def dump(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(",",":"))


# Match full templates instead of greedily consuming e.g. the prefix م in مستمطر.
TEMPLATES = """فعل فعلة فاعل فاعلة فعال فعالة فعول فعولة فعيل فعيلة فعلان
فعلاء فواعل فعائل أفعال أفعلة أفعل أفعلاء تفعيل تفعلة تفاعل تفعل افتعل
انفعل انفعال افتعال استفعل استفعال إفعال مفعال مفعل مفعلة مفاعل مفاعلة
مفعول مفعولة مفتعل مفتعلة منفعل منفعلة متفعل متفعلة متفاعل متفاعلة
مستفعل مستفعلة مفاعيل مفعولية فعلي فعلية فاعلية""".split()


@lru_cache(maxsize=131072)
def pattern(head, root):
    """Keep written marks and decline ambiguous or unsupported alignments."""
    if not root or len(root) != 3 or " " in root:
        return None
    head = unicodedata.normalize("NFKC",head).replace("ـ","")
    key = normalize_form(head)
    if " " in key or head.strip() != head:
        return None
    table = str.maketrans("فعل",root)
    patterns = {tpl for tpl in TEMPLATES if len(tpl)==len(key) and tpl.translate(table)==key}
    if len(patterns) != 1:
        return None
    letters = iter(patterns.pop())
    result = [c if unicodedata.category(c) in ("Mn","Me") else next(letters) for c in head]
    return "".join(result).rstrip("ًٌٍَُِْ")


def grammar(head, row, evidence):
    # Features describe the encountered form. Unresolved slots stay NULL.
    change = next(iter(row["transformations"]), "")
    ending = row.get("suffix","")
    key = normalize_form(head)
    gender = number = pos = None
    if change == "plural_verb":
        return "verb","masculine","plural"
    if change in ("possessive_plural","feminine_plural"):
        return "nominal","feminine","plural"
    if change == "possessive_masc_plural":
        return "nominal","masculine","plural"
    if change == "possessive_dual":
        return "nominal",None,"dual"
    if change in ("number","possessive_oblique"):
        if ending == "ون":
            return "nominal","masculine","plural"
        return "nominal",None,"dual" if ending == "ان" else None
    if evidence == "explicit_plural":
        return "nominal",None,"plural"
    if evidence == "explicit_noun_of_unity":
        return "nominal",None,"singular"
    if key.endswith("ة"):
        pos,gender = "nominal","feminine"
    elif change in ("article","article_variant","clitic_article_candidate","preposition") and not head.endswith("َ"):
        pos = "nominal"
    elif head.endswith(("ٌ","ٍ","ً","ُ")):
        pos = "nominal"
    elif (head.endswith("َ") and len(key) >= 3 and not key.startswith("ال")
          and not row.get("prefix") and change in ("normalized","conjunction_candidate")):
        pos = "verb"
    return pos,gender,number


class Inventory:
    def __init__(self,index):
        self.heads = defaultdict(list)
        for stem,head,root in index.execute(
                "SELECT normalized,headword,root_text FROM entry_keys ORDER BY entry_id"):
            self.add(stem,head,root,"entry")
        for stem,head,root,kind in index.execute(
                "SELECT a.form,e.headword,e.root_text,a.alias_type FROM form_aliases a "
                "JOIN entry_keys e ON e.entry_id=a.target_entry_id ORDER BY a.meaning_id"):
            self.add(stem,head,root,kind)
        self.known = set(self.heads)
        self.known.update(r[0] for r in index.execute("SELECT form FROM gloss_forms"))

    def add(self, stem, head, root, kind):
        value = (unicodedata.normalize("NFKC",head),normalize_form(root or "") or None,kind)
        if value not in self.heads[stem]:
            self.heads[stem].append(value)

    def analyse(self, word):
        rows = hypotheses(word,self.known)
        results = []
        for row in rows:
            stem = row["form"]
            options = self.heads.get(stem,())
            if not options and stem in self.known:
                options = [(stem,None,"gloss")]
            if not options and row["transformations"] == ["plural_verb"] and stem.startswith("است"):
                options = [(stem,stem[3:],"form_x")]
            for head,root,evidence in options:
                pos,gender,number = grammar(head,row,evidence)
                confidence = "attested" if (row["confidence"]=="trusted" and
                                             evidence not in ("form_x","gloss")) else "hypothesis"
                results.append((word,len(results),stem,head,root,pattern(head,root),
                                pos,gender,number,confidence,evidence))
        return (word,dump(rows)),results


def put(db,**values):
    db.executemany("INSERT OR REPLACE INTO meta VALUES(?,?)",[(k,str(v)) for k,v in values.items()])


def check_file(path):
    if not path.exists():
        return {}
    with closing(readonly(path)) as db:
        meta = metadata(db)
        if meta.get("type") != "fassaar-morphology":
            raise ValueError(f"Unrelated file at {path}")
        return meta


def generate(freq,index,stats,out,*,rebuild=False,batch=5000):
    source = metadata(freq)
    corpus = json.loads(source["identity"])
    rules = identity(stats)
    if source.get("ready") != "1" or corpus["lexicon"] != rules["lexicon"] or stats.get("source_wal"):
        raise ValueError("Build frequencies against the current stable lexicon first")
    size = freq.execute("SELECT count(*) FROM forms").fetchone()[0]
    if not size:
        raise ValueError("Empty frequency inventory")
    work = out.with_name(out.name+".building")
    target = dict(type="fassaar-morphology",rules=dump(rules),corpus=dump(corpus),forms=str(size))
    current, checkpoint = check_file(out),check_file(work)
    if not rebuild and current.get("ready")=="1" and target.items() <= current.items():
        with closing(readonly(out)) as db:
            return validate(db, rules["lexicon"],corpus)
    if rebuild and checkpoint:
        work.unlink()
        checkpoint = {}
    if checkpoint and not target.items() <= checkpoint.items():
        raise ValueError("Checkpoint does not match the inputs. Use --rebuild")
    reuse = not rebuild and current.get("ready")=="1" and current.get("rules")==target["rules"]
    with closing(sqlite3.connect(work.as_uri(),uri=True)) as db:
        if not checkpoint:
            with db:
                db.executescript("BEGIN;"+SCHEMA)
                put(db,**target,ready=0,done=0,last="",reused=0)
        start = time.monotonic()
        inventory = Inventory(index)
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA cache_size=-64000")
        if reuse:
            db.execute("ATTACH DATABASE ? AS prev",(out.as_uri()+"?mode=ro",))
            db.execute("CREATE TEMP TABLE chunk(surface TEXT PRIMARY KEY)")
        info = metadata(db)
        done,last,reused = int(info["done"]),info["last"],int(info["reused"])
        while done < size:
            words = freq.execute("SELECT surface FROM forms WHERE surface>? ORDER BY surface LIMIT ?",
                                 (last,batch)).fetchall()
            if not words:
                raise ValueError("Inconsistent form count")
            with db:
                pending = words
                if reuse:
                    db.execute("DELETE FROM chunk")
                    db.executemany("INSERT INTO chunk VALUES(?)",words)
                    for table in ("forms","analyses"):
                        db.execute(f"INSERT INTO main.{table} SELECT p.* FROM chunk c CROSS JOIN "
                                   f"prev.{table} p WHERE p.surface=c.surface")
                    pending = db.execute("SELECT surface FROM chunk WHERE surface NOT IN "
                                         "(SELECT surface FROM main.forms) ORDER BY surface").fetchall()
                    reused += len(words)-len(pending)
                entries, analyses = [],[]
                for (word,) in pending:
                    entry,options = inventory.analyse(word)
                    entries.append(entry)
                    analyses.extend(options)
                db.executemany("INSERT INTO main.forms VALUES(?,?)",entries)
                db.executemany("INSERT INTO main.analyses VALUES(?,?,?,?,?,?,?,?,?,?,?)",analyses)
                done += len(words)
                last = words[-1][0]
                put(db,last=last,done=done,reused=reused)
            print(f"{done:,}/{size:,} forms | {reused:,} reused | {time.monotonic()-start:.1f}s",flush=True)
        with db:
            for field in ("lemma","root","pattern","stem"):
                db.execute(f"CREATE INDEX IF NOT EXISTS by_{field} ON analyses({field}) WHERE {field} IS NOT NULL")
            total,covered = db.execute("SELECT count(*),count(DISTINCT surface) FROM main.analyses").fetchone()
            put(db,analyses=total,covered=covered,ready=1)
        summary = validate(db,rules["lexicon"],corpus)
    os.replace(work,out)
    return summary
