"""Disposable, source-fingerprinted local lexical/phrase index.

The corpus remains read-only.  This cache contains search keys and original
meaning text, not source HTML, article notes, or a second provenance archive.
"""

from __future__ import annotations

from contextlib import contextmanager, closing
import hashlib
import json
import os
from pathlib import Path
from .. import _cache_directory
import re
import sqlite3
import tempfile
import unicodedata
from collections import Counter

from .analysis import normalize_form, token_spans
from .definition_text import complete_definition, starts_entry


INDEX_VERSION = "fassaar.search-index/5"
NORMALIZATION_VERSION = "nfkc-hamza-preserving/1"
EXTRACTOR_VERSION = "explicit-relations/8"
# Lisan prints these source attributions in the same style as noun glosses.
LISAN_ATTRIBUTIONS = frozenset({
    "جوهري", "تهذيب", "أزهري", "ليث", "أصمعي", "فراء", "كسائي", "لحياني", "صحاح", "محكم", "زجاج", "معنى", "حديث",
})
_ARABIC = r"[\u0621-\u063A\u0641-\u065F\u066E-\u06D3\u0670]"
_FORM = re.compile(_ARABIC + r"{2,60}")
_PLURAL = re.compile(r"\bplural\s+(?!of\b)(?P<form>" + _ARABIC + r"{2,60})", re.I)
_GLOSS_LABEL = re.compile(r"(?:\A|[،؛.\r\n]\s*)(?P<label>" + _ARABIC + r"{2,60})[ \t]*[:：][ \t]*")
_RELATION_FUNCTION_WORDS = frozenset({"من","في","عن","على","إلى","مع","بين","أن","بأن","لا","لم","ليس","هو","هي"})


def fold_form(text: str) -> str:
    return normalize_form(text).translate(str.maketrans("أإآٱ", "اااا"))


def inline_gloss_spans(definition: str, headword: str, *, lexicon_slug: str = "") -> list[dict]:
    """Recognize narrow authorial colon glosses; keep original offsets/roles."""
    # Taj's parenthesized labels, source attributions and page continuations
    # are resolved during import. A second split can expose partial glosses.
    if lexicon_slug == "taj-al-arus":
        return []
    result = []
    head = normalize_form(headword)
    # Find labels independently: a rejected reporting label such as ويقال:
    # must not greedily consume later, valid nominal definitions in the unit.
    labels = [match for match in _GLOSS_LABEL.finditer(definition)
              if match[0][0] not in "\r\n" or starts_entry(match.group("label") + ":")]
    for number,match in enumerate(labels):
        body_start = match.end()
        body_end = labels[number+1].start() if number+1 < len(labels) else len(definition)
        boundary = re.search(r"؛|\r?\n[ \t]*\r?\n", definition[body_start:body_end])
        if boundary:
            body_end = body_start+boundary.start()
        if len(definition[body_start:body_end].strip()) < 2:
            continue
        label = normalize_form(match.group("label"))
        if label.startswith("وال"):
            label = label[1:]
        bare = label[2:] if label.startswith("ال") else label
        if lexicon_slug == "lisan-al-arab" and bare in LISAN_ATTRIBUTIONS:
            continue
        if bare in {"قال", "قوله", "تعالى", "حديث", "الحديث", "فيه", "ومنه"}:
            continue
        # A definite nominal label or the actual entry heading must introduce
        # the gloss. An arbitrary colon in a quoted story is not a definition.
        if not (label.startswith("ال") or bare == head):
            continue
        prefix = normalize_form(definition[max(0,match.start()-120):match.start()])
        body = normalize_form(definition[body_start:body_end])
        if re.search(r"(?:^|\s)[وف]?(?:قال|قالت|قلت|حدثنا|روى|الراوي)(?:\s|$)",prefix):
            continue
        if re.match(r"(?:إني|إنني|إننا|أنا|نحن|قلت)(?:\s|$)",body):
            continue
        before = definition[:match.start()]
        if before.count("«") > before.count("»") or before.count("“") > before.count("”"):
            continue
        result.append({"start": match.start("label"), "end": body_end,
                       "label": match.group("label"), "normalized_label": bare,
                       "rule": "authorial_nominal_colon_gloss"})
    return result


def explicit_aliases(headword: str, definition: str, *, rejected: list[dict] | None = None) -> list[dict]:
    """Only explicit plural/unit-form relations; mentions are not aliases."""
    result = []
    # Relations after an illustrative expression refer to an example's words,
    # not necessarily to this entry. Prefer precision over extracting them all.
    illustration = re.search(
        r"\b(?:for example|e\.\s*g\.|in (?:a |the |an )?(?:phrase|saying|verse|expression)|"
        r"as in|he says|it is said)\b|(?:وفي الحديث|وفِي حَدِيث|ومنه الحديث|مثال ذلك)",
        definition,re.I)
    own_scope_end = min(700,illustration.start() if illustration else len(definition))
    def reject(proposed, reason, start, end):
        if rejected is not None:
            rejected.append({"proposed_form":normalize_form(proposed),"reason":reason,
                             "start":start,"end":end})

    def accept(surface, start, end, rule):
        form = normalize_form(surface)
        if form in _RELATION_FUNCTION_WORDS:
            reject(surface,"relation_function_word_is_not_a_plural_form",start,end)
            return
        result.append({"form":form,"surface":surface,"alias_type":"explicit_plural",
                       "confidence":"trusted","rule":rule,"start":start,"end":end})

    for match in _PLURAL.finditer(definition):
        if match.start() >= own_scope_end:
            reject(match.group("form"),"outside_own_definition_scope",match.start(),match.end())
            continue
        accept(match.group("form"),match.start(),match.end(),"own_definition_explicit_plural")

    # Parse assertions, not the next Arabic-looking token after الجمع. In
    # particular, وجمعه من لفظه رؤون and الأعراب جمعه في الأصل contain modifiers
    # between/after the actual plural; الواحد والجمع في عامة... is exposition.
    words = token_spans(definition[:own_scope_end])
    for number,(marker,start,end) in enumerate(words):
        key = normalize_form(marker)
        if key not in {"جمعه","جمعها","وجمعه","وجمعها","الجمع","والجمع"}:
            continue
        if number+1 >= len(words):
            continue
        following, following_start, following_end = words[number+1]
        following_key = normalize_form(following)
        separator = definition[end:following_start]
        if key in {"الجمع","والجمع"} and not any(char in separator for char in ":："):
            reject(following,"not_an_explicit_plural_assertion",start,following_end)
            continue
        target_index = number+1
        if (following_key == "من" and number+3 < len(words)
                and normalize_form(words[number+2][0]) in {"لفظه","لفظها"}):
            reject(following,"plural_relation_qualifier",start,words[number+2][2])
            target_index = number+3
        elif following_key in _RELATION_FUNCTION_WORDS:
            reject(following,"plural_relation_qualifier",start,following_end)
            # The order "الأعراب جمعه في الأصل" explicitly supplies the plural
            # on the left. Do not reinterpret "القلب، وجمعه..." in that way.
            if key in {"جمعه","جمعها"} and number:
                previous,previous_start,previous_end = words[number-1]
                if definition[previous_end:start].isspace():
                    previous_key = normalize_form(previous)
                    if previous_key.startswith("وال"):
                        previous = previous[1:]
                    if normalize_form(previous).startswith("ال"):
                        accept(previous,previous_start,following_end,"own_definition_preposed_plural")
            continue
        target,target_start,target_end = words[target_index]
        if not definition[words[target_index-1][2]:target_start].strip(" \t\r\n:："):
            accept(target,start,target_end,"own_definition_explicit_plural")
        else:
            reject(target,"plural_relation_crosses_clause_boundary",start,target_end)
    marker = re.search(r"noun of unity with\s+ة", definition, re.I)
    base = normalize_form(headword)
    if marker and marker.start() < own_scope_end and " " not in base and not base.endswith("ة"):
        result.append({"form": base + "ة", "surface": base + "ة",
                       "alias_type": "explicit_noun_of_unity", "confidence": "trusted",
                       "rule": "own_definition_noun_of_unity_ta_marbuta",
                       "start": marker.start(), "end": marker.end()})
    return result


def _identity(path: Path) -> dict:
    def signature(target, *, ignore_empty=False):
        if not target.exists():
            return None
        stat = target.stat()
        if ignore_empty and not stat.st_size:
            return None
        return stat.st_size,stat.st_mtime_ns

    def digest(target):
        value = hashlib.sha256()
        with target.open("rb") as handle:
            for chunk in iter(lambda:handle.read(1024*1024),b""):
                value.update(chunk)
        return value.hexdigest()

    wal = Path(str(path)+"-wal")
    # Opening a WAL-mode database can create/remove an empty WAL bookkeeping
    # file even through a readonly handle. Establish that state before hashing;
    # an empty WAL carries no source changes and is excluded from identity.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        schema = connection.execute("PRAGMA user_version").fetchone()[0]
    before,wal_before = signature(path),signature(wal,ignore_empty=True)
    try:
        source_hash = digest(path)
        wal_hash = digest(wal) if wal_before else None
    except FileNotFoundError as exc:
        raise ValueError("The lexical source changed while fingerprinting; retry after its update completes") from exc
    if before != signature(path) or wal_before != signature(wal,ignore_empty=True):
        raise ValueError("The lexical source changed while fingerprinting; retry after its update completes")
    return {"source_path": str(path), "source_size": before[0],
            "source_mtime_ns": before[1], "source_schema": schema,
            "source_sha256":source_hash,
            "source_wal":({"size":wal_before[0],"mtime_ns":wal_before[1],"sha256":wal_hash} if wal_before else None),
            "index_version": INDEX_VERSION, "normalization_version": NORMALIZATION_VERSION,
            "extractor_version": EXTRACTOR_VERSION}


def _metadata(connection) -> dict:
    return {row[0]: json.loads(row[1]) for row in connection.execute(
        "SELECT key,value FROM index_metadata")}


def _build(connection: sqlite3.Connection, source: Path, identity: dict) -> dict:
    connection.executescript("""
        CREATE TABLE index_metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE entry_keys(entry_id INTEGER PRIMARY KEY,lexicon_id INTEGER,
          lexicon_slug TEXT,lexicon_name TEXT,headword TEXT,normalized TEXT,folded TEXT,
          root_text TEXT,is_heading INTEGER);
        CREATE INDEX entry_normalized ON entry_keys(normalized);
        CREATE INDEX entry_folded ON entry_keys(folded);
        CREATE INDEX entry_root ON entry_keys(root_text,is_heading);
        CREATE TABLE meaning_records(meaning_id INTEGER PRIMARY KEY,entry_id INTEGER,
          sense_id INTEGER,sense_position INTEGER,meaning_position INTEGER,
          definition TEXT,definition_role TEXT,unit_kind TEXT,article_id INTEGER,
          evidence_kind TEXT,support_spans TEXT);
        CREATE INDEX meaning_entry ON meaning_records(entry_id);
        CREATE INDEX meaning_article ON meaning_records(article_id,meaning_id);
        CREATE TABLE form_aliases(form TEXT,target_entry_id INTEGER,meaning_id INTEGER,
          alias_type TEXT,confidence TEXT,rule TEXT,support_start INTEGER,support_end INTEGER);
        CREATE INDEX alias_form ON form_aliases(form);
        CREATE TABLE alias_rejections(meaning_id INTEGER,proposed_form TEXT,reason TEXT,
          support_start INTEGER,support_end INTEGER);
        CREATE INDEX alias_rejection_form ON alias_rejections(proposed_form);
        CREATE TABLE gloss_forms(form TEXT,meaning_id INTEGER,support_start INTEGER,support_end INTEGER);
        CREATE INDEX gloss_form ON gloss_forms(form);
        CREATE TABLE reference_edges(reference_id INTEGER,sense_id INTEGER,
          reference_text TEXT,position INTEGER,target_entry_id INTEGER);
        CREATE INDEX reference_sense ON reference_edges(sense_id);
    """)
    fts = True
    try:
        connection.execute("CREATE VIRTUAL TABLE meaning_fts USING fts5(search_text, tokenize='unicode61 remove_diacritics 0')")
    except sqlite3.OperationalError:
        fts = False
    source_connection = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
    source_connection.row_factory = sqlite3.Row
    try:
        source_connection.execute("BEGIN")
        objects = {row[0] for row in source_connection.execute("SELECT name FROM sqlite_master")}
        required = {"lexicons", "roots", "entries", "senses", "meanings", "sense_references"}
        if required - objects:
            raise ValueError("Unsupported lexicon database; missing tables: " + ", ".join(sorted(required - objects)))
        heading = ("EXISTS(SELECT 1 FROM article_terms a WHERE a.entry_id=e.id AND a.role='heading')"
                   if "article_terms" in objects else "0")
        entries = {}
        exact = {}
        for row in source_connection.execute(
                "SELECT e.id,e.lexicon_id,e.headword,l.slug,l.name,r.root_text," + heading + " is_heading "
                "FROM entries e JOIN lexicons l ON l.id=e.lexicon_id LEFT JOIN roots r ON r.id=e.root_id"):
            entry = dict(row)
            entries[entry["id"]] = entry
            exact.setdefault((entry["lexicon_id"], entry["headword"]), []).append(entry["id"])
            connection.execute("INSERT INTO entry_keys VALUES(?,?,?,?,?,?,?,?,?)", (
                entry["id"],entry["lexicon_id"],entry["slug"],entry["name"],entry["headword"],
                normalize_form(entry["headword"]),fold_form(entry["headword"]),
                normalize_form(entry["root_text"] or ""),entry["is_heading"]))
        units = {}
        if "source_sense_units" in objects:
            units = {row["sense_id"]: dict(row) for row in source_connection.execute("SELECT * FROM source_sense_units")}
        articles = (dict(source_connection.execute("SELECT id,article_text FROM book_articles"))
                    if units and "book_articles" in objects else {})
        meaning_count = alias_count = 0
        alias_rejection_counts = Counter()
        for row in source_connection.execute(
                "SELECT m.id,m.meaning_text,m.position meaning_position,s.id sense_id,"
                "s.position sense_position,s.entry_id FROM meanings m JOIN senses s ON s.id=m.sense_id ORDER BY m.id"):
            entry = entries[row["entry_id"]]
            unit = units.get(row["sense_id"])
            role = ("explicit_word_definition" if unit and unit["unit_kind"] == "explicit_word_definition"
                    else "source_context" if unit else "original_lexicon_definition")
            original = row["meaning_text"]
            definition = complete_definition(original, articles.get(unit["article_id"], "")) if unit else original
            spans = (inline_gloss_spans(definition, entry["headword"], lexicon_slug=entry["slug"])
                     if role == "source_context" else [])
            # A continuation can finish this gloss but cannot supply a new
            # lookup label or alias for the original row.
            spans = [span for span in spans if span["start"] < len(original)]
            kind = ("lexical_definition" if role != "source_context" else
                    "verified_inline_gloss" if spans else "family_context")
            connection.execute("INSERT INTO meaning_records VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
                row["id"],row["entry_id"],row["sense_id"],row["sense_position"],row["meaning_position"],
                definition,role,unit["unit_kind"] if unit else None,
                unit.get("article_id") if unit else None,kind,json.dumps(spans, ensure_ascii=False)))
            if fts:
                connection.execute("INSERT INTO meaning_fts(rowid,search_text) VALUES(?,?)", (
                    row["id"],normalize_form(definition)))
            # Relations inside broad quoted paragraphs do not become aliases.
            if role != "source_context":
                rejected_aliases = []
                for alias in explicit_aliases(entry["headword"], original,rejected=rejected_aliases):
                    connection.execute("INSERT INTO form_aliases VALUES(?,?,?,?,?,?,?,?)", (
                        alias["form"],row["entry_id"],row["id"],alias["alias_type"],
                        alias["confidence"],alias["rule"],alias["start"],alias["end"]))
                    alias_count += 1
                for rejection in rejected_aliases:
                    connection.execute("INSERT INTO alias_rejections VALUES(?,?,?,?,?)",(
                        row["id"],rejection["proposed_form"],rejection["reason"],
                        rejection["start"],rejection["end"]))
                    alias_rejection_counts[rejection["reason"]] += 1
            for span in spans:
                connection.execute("INSERT INTO gloss_forms VALUES(?,?,?,?)", (
                    span["normalized_label"],row["id"],span["start"],span["end"]))
            meaning_count += 1
        for row in source_connection.execute("SELECT * FROM sense_references ORDER BY id"):
            source_entry = source_connection.execute(
                "SELECT e.lexicon_id FROM senses s JOIN entries e ON e.id=s.entry_id WHERE s.id=?",
                (row["sense_id"],)).fetchone()
            targets = exact.get((source_entry[0],row["reference_text"]), []) if source_entry else []
            connection.execute("INSERT INTO reference_edges VALUES(?,?,?,?,?)", (
                row["id"],row["sense_id"],row["reference_text"],row["position"],
                targets[0] if len(targets) == 1 else None))
        if _identity(source) != identity:
            raise ValueError("The lexical source changed while building its search index; retry after its update completes")
        metadata = {**identity,"fts5": fts,
                    "entries": len(entries),"meanings": meaning_count,"aliases": alias_count,
                    "alias_rejection_counts":dict(alias_rejection_counts)}
        connection.executemany("INSERT INTO index_metadata VALUES(?,?)", (
            (key,json.dumps(value)) for key,value in metadata.items()))
        connection.commit()
        return metadata
    finally:
        source_connection.close()


@contextmanager
def open_search_index(source_path: Path, index_path: Path | None = None,
                      *, rebuild: bool = False):
    source = Path(source_path).resolve(strict=True)
    destination = (Path(index_path) if index_path else
                   _cache_directory() / "lexicon-search.sqlite").resolve()
    if destination == source:
        raise ValueError("The lexical index path must differ from the source database")
    identity = _identity(source)
    warnings, connection, cache_hit = [], None, False
    if destination.exists():
        # A custom cache path must not turn a text/config/report file, or an
        # unrelated SQLite database, into an overwrite destination.
        if not destination.is_file():
            raise ValueError("The lexical index destination is not a file")
        try:
            with closing(sqlite3.connect(destination.as_uri() + "?mode=ro",uri=True)) as existing:
                recognized = existing.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='index_metadata'").fetchone()
            if not recognized:
                raise ValueError("Existing lexical index destination is not a Fassaar search cache")
        except sqlite3.Error as exc:
            raise ValueError("Existing lexical index destination is not a readable Fassaar search cache") from exc
    if destination.is_file() and not rebuild:
        try:
            connection = sqlite3.connect(destination.as_uri() + "?mode=ro",uri=True)
            metadata = _metadata(connection)
            if (all(metadata.get(key) == value for key,value in identity.items())
                    and connection.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alias_rejections'"
                    ).fetchone()):
                cache_hit = True
            else:
                connection.close()
                connection = None
        except (sqlite3.Error, ValueError, TypeError):
            if connection is not None:
                connection.close()
                connection = None
    if not cache_hit:
        temporary = None
        try:
            destination.parent.mkdir(parents=True,exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(prefix=".lexicon-index-", suffix=".sqlite",dir=destination.parent)
            os.close(descriptor)
            builder = sqlite3.connect(temporary)
            try:
                metadata = _build(builder,source,identity)
            finally:
                builder.close()
            os.replace(temporary,destination)
            temporary = None
            connection = sqlite3.connect(destination.as_uri() + "?mode=ro",uri=True)
        except (OSError,sqlite3.Error) as exc:
            if connection is not None:
                connection.close()
            warnings.append(f"Lexical cache unavailable ({type(exc).__name__}); rebuilt a temporary in-memory search index.")
            connection = sqlite3.connect(":memory:")
            metadata = _build(connection,source,identity)
        finally:
            if temporary is not None:
                Path(temporary).unlink(missing_ok=True)
    connection.row_factory = sqlite3.Row
    if not metadata.get("fts5"):
        warnings.append("SQLite FTS5 is unavailable; phrase/definition-text fallback was skipped.")
    try:
        yield connection, {**metadata,"cache_hit":cache_hit,"index_path":str(destination)}, warnings
    finally:
        connection.close()
