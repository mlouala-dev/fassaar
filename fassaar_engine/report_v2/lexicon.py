"""Read-only, source-aware catalogue for the experimental translator.

Matching produces candidates, never a claim that an Arabic homograph has only
one meaning. Source passages and extracted definitions remain distinguishable.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path
import re
import sqlite3
import unicodedata
import copy
import json

from .analysis import (analyse_occurrences, normalize_form, phrase_occurrence,
                       search_hypotheses, token_spans, vowel_agreement)
from .definition_text import complete_definition
from .search_index import open_search_index, fold_form
from .morphology import open_reader


def normalize(text: str) -> str:
    """Remove vowels/presentation differences, preserving precomposed hamza."""
    text = unicodedata.normalize("NFKC", text)
    return " ".join("".join(
        char for char in text
        if unicodedata.category(char) not in ("Mn", "Me") and char != "ـ"
    ).split())


def _fold(text: str) -> str:
    return normalize(text).translate(str.maketrans("أإآٱ", "اااا"))


def _tokens(text: str) -> list[tuple[str, int, int]]:
    tokens = []
    start = None
    for index, char in enumerate(text + " "):
        if unicodedata.category(char)[0] in ("L", "M") or char == "ـ":
            if start is None:
                start = index
        elif start is not None:
            tokens.append((text[start:index], start, index))
            start = None
    return tokens


def _forms(term: str) -> list[tuple[str, str]]:
    """Conservative clitic candidates, each explicitly labeled for the model."""
    base = normalize(term)
    forms = [(base, "normalized")]
    if " " in base:
        return forms
    if base.startswith("ال") and len(base) > 3:
        forms.append((base[2:], "article_variant"))
    elif len(base) > 1:
        forms.append(("ال" + base, "article_variant"))
    for prefix in ("وال", "فال", "بال", "كال", "لل", "و", "ف", "ب", "ك", "ل"):
        if base.startswith(prefix) and len(base) - len(prefix) >= 3:
            remainder = base[len(prefix):]
            forms.append((remainder, "clitic_candidate"))
            if not remainder.startswith("ال"):
                forms.append(("ال" + remainder, "clitic_article_candidate"))
    # Masculine accusative tanwin often adds an orthographic final alif. Keep
    # the unstripped form too: an unvocalized alif can also be part of a word.
    # Remove other marks before detecting either historical tanwin ordering.
    marked = "".join(char for char in unicodedata.normalize("NFKC", term)
                     if unicodedata.category(char) not in ("Mn", "Me") or char == "ً")
    explicit_tanwin = marked.endswith(("ًا", "اً"))
    inflection_method = ("accusative_alif_candidate" if explicit_tanwin
                         else "possible_accusative_alif_candidate")
    for form, _ in forms[:]:
        if form.endswith("ا") and len(form) >= 3:
            remainder = form[:-1]
            # A definite-article prefix is not part of the lexical minimum.
            lexical = remainder[2:] if remainder.startswith("ال") else remainder
            if len(lexical) < 2:
                continue
            forms.append((remainder, inflection_method))
            if not remainder.startswith("ال"):
                forms.append(("ال" + remainder, inflection_method))
    return list(dict.fromkeys(forms))


def build_catalogue(
    db_path: Path, text: str, *, lexicons: list[str] | None = None,
    lemmas: list[str] | None = None, max_meanings: int = 0,
    reference_depth: int = 1,
) -> dict:
    """Return original blocks and their provenance without modifying SQLite.

    ``max_meanings=0`` is unlimited. A positive cap is explicit and omissions
    are counted. References only resolve exact unique same-lexicon headwords;
    opaque legacy reference labels are preserved without guessed targets.
    """
    if max_meanings < 0 or reference_depth < 0:
        raise ValueError("max_meanings and reference_depth must be non-negative")
    path = Path(db_path).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"Lexicon database is not a file: {path}")
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        return _build(connection, path, text, lexicons, lemmas or [],
                      max_meanings, reference_depth)
    finally:
        connection.close()


def _source_definition(connection, objects, block, meaning):
    """Reconstruct the indexed slice and keep evidence for every covered row."""
    article = block.get("article") or {}
    text = article.get("article_text", "")
    definition = complete_definition(meaning, text)
    if definition != meaning:
        start = text.index(meaning)
        first = text.count("\n", 0, start) + 1
        last = first + definition.count("\n")
        block["article_span"] = {"start": start, "end": start + len(definition),
                                 "meaning_end": start + len(meaning)}
        if "article_source_rows" in objects:
            rows = connection.execute(
                "SELECT br.*,ar.position evidence_position FROM article_source_rows ar "
                "JOIN book_rows br ON br.id=ar.source_row_id WHERE ar.article_id=? "
                "AND ar.role='body' AND ar.position BETWEEN ? AND ? ORDER BY ar.position",
                (article["article_id"], first, last))
            block["source_rows"] = _evidence_rows(rows)
            return definition
    if "sense_source_rows" in objects:
        rows = connection.execute(
            "SELECT br.*,ssr.position evidence_position FROM sense_source_rows ssr "
            "JOIN book_rows br ON br.id=ssr.source_row_id WHERE ssr.sense_id=? ORDER BY ssr.position",
            (block["sense_id"],))
        block["source_rows"] = _evidence_rows(rows)
    return definition


def _evidence_rows(rows):
    result = []
    for row in rows:
        evidence = dict(row)
        evidence["source_row_id"] = evidence.pop("id")
        raw = evidence.pop("content")
        evidence["raw_html"] = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw or "")
        result.append(evidence)
    return result


def _build(c, path, text, selected, lemmas, cap, depth):
    objects = {row[0] for row in c.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    required = {"lexicons", "roots", "entries", "senses", "meanings", "sense_references"}
    if required - objects:
        raise ValueError("Unsupported lexicon database; missing tables: " +
                         ", ".join(sorted(required - objects)))
    source_list = [dict(row) for row in c.execute("SELECT * FROM lexicons ORDER BY id")]
    available = {row["slug"] for row in source_list}
    if selected and set(selected) - available:
        raise ValueError("Unknown lexicon(s): " + ", ".join(sorted(set(selected) - available)))
    source_list = [row for row in source_list if not selected or row["slug"] in selected]
    source_by_id = {row["id"]: row for row in source_list}
    for source in source_list:
        source["lexicon_id"] = source.pop("id")
        source["books"] = []
    if "source_books" in objects:
        for row in c.execute("SELECT * FROM source_books ORDER BY id"):
            book = dict(row)
            source = source_by_id.get(book["lexicon_id"])
            if source is None:
                continue
            book["source_book_id"] = book.pop("id")
            book["metadata"] = []
            if "book_metadata" in objects:
                book["metadata"] = [dict(item) for item in c.execute(
                    "SELECT field,value FROM book_metadata WHERE source_book_id=? "
                    "ORDER BY source_position", (book["source_book_id"],))]
            source["books"].append(book)
    heading_sql = (
        "EXISTS(SELECT 1 FROM article_terms at WHERE at.entry_id=e.id AND at.role='heading')"
        if "article_terms" in objects else "0"
    )
    entries = {}
    normalized, folded, exact = defaultdict(list), defaultdict(list), defaultdict(list)
    rooted_headings = defaultdict(list)
    max_phrase = 1
    for row in c.execute(
        "SELECT e.*,r.root_text," + heading_sql + " AS is_heading FROM entries e "
        "LEFT JOIN roots r ON r.id=e.root_id ORDER BY e.lexicon_id,e.position,e.id"):
        entry = dict(row)
        if entry["lexicon_id"] not in source_by_id:
            continue
        source = source_by_id[entry["lexicon_id"]]
        entry["lexicon_slug"] = source["slug"]
        entry["lexicon_name"] = source["name"]
        entries[entry["id"]] = entry
        key = normalize(entry["headword"])
        normalized[key].append(entry["id"])
        folded[_fold(key)].append(entry["id"])
        exact[(entry["lexicon_id"], entry["headword"])].append(entry["id"])
        max_phrase = max(max_phrase, len(key.split()))
        if entry["is_heading"] and entry["root_text"]:
            rooted_headings[normalize(entry["root_text"])].append(entry["id"])

    matches, unmatched, selected_ids = [], [], set()
    words = _tokens(text)
    terms = [(word, "surface") for word, _, _ in words]
    # Only add phrases that actually match; punctuation/newlines are boundaries.
    for size in range(2, min(max_phrase, len(words)) + 1):
        for index in range(len(words) - size + 1):
            group = words[index:index + size]
            if any(not text[left[2]:right[1]].isspace()
                   for left, right in zip(group, group[1:])):
                continue
            phrase = text[group[0][1]:group[-1][2]]
            if normalize(phrase) in normalized:
                terms.append((phrase, "phrase"))
    terms.extend((lemma, "lemma") for lemma in lemmas if lemma.strip())
    seen_terms = set()
    for term, origin in terms:
        if (term, origin) in seen_terms:
            continue
        seen_terms.add((term, origin))
        candidates = {}
        for form, method in _forms(term):
            for entry_id in normalized.get(form, []):
                entry = entries[entry_id]
                match_type = ("exact" if entry["headword"] == term else method)
                candidates.setdefault(entry_id, {
                    "entry_id": entry_id, "headword": entry["headword"],
                    "lexicon_slug": entry["lexicon_slug"], "match_type": match_type,
                    "matched_form": form, "references": [],
                })
        # Alif spelling is a weaker per-source fallback, never merged invisibly
        # with that source's exact candidates.
        directly_matched_sources = {entries[key]["lexicon_id"] for key in candidates}
        for form, _ in _forms(term):
            for entry_id in folded.get(_fold(form), []):
                entry = entries[entry_id]
                if entry["lexicon_id"] in directly_matched_sources:
                    continue
                candidates.setdefault(entry_id, {
                    "entry_id": entry_id, "headword": entry["headword"],
                    "lexicon_slug": entry["lexicon_slug"],
                    "match_type": "alif_spelling_candidate", "matched_form": form,
                    "references": [],
                })
        # Known lexical roots can recover other books' heading context, without
        # pretending that a family article is a definition of the surface word.
        known_roots = {normalize(entries[key]["root_text"]) for key in candidates
                       if entries[key]["root_text"]}
        for root in sorted(known_roots):
            for entry_id in rooted_headings.get(root, []):
                entry = entries[entry_id]
                candidates.setdefault(entry_id, {
                    "entry_id": entry_id, "headword": entry["headword"],
                    "lexicon_slug": entry["lexicon_slug"],
                    "match_type": "root_family_context", "matched_form": root,
                    "references": [],
                })
        if candidates:
            matches.append({"term": term, "normalized": normalize(term),
                            "origin": origin, "candidates": list(candidates.values())})
            selected_ids.update(candidates)
        elif origin == "surface" and term not in unmatched:
            unmatched.append(term)

    phrase_words = {normalize(word) for match in matches if match["origin"] == "phrase"
                    for word, _, _ in _tokens(match["term"])}
    unmatched = [term for term in unmatched if normalize(term) not in phrase_words]

    blocks, by_entry, by_id, warnings = [], defaultdict(list), {}, []
    omitted_ids, expanded = set(), set()
    omitted_by_source = defaultdict(set)
    article_cache, notes_cache = {}, {}

    def add_entry(entry_id):
        if entry_id in expanded:
            return
        expanded.add(entry_id)
        entry = entries[entry_id]
        sql = ("SELECT m.id meaning_id,m.meaning_text,m.position meaning_position,"
               "s.id sense_id,s.position sense_position FROM senses s JOIN meanings m "
               "ON m.sense_id=s.id WHERE s.entry_id=? ORDER BY s.position,m.position,m.id")
        for row in c.execute(sql, (entry_id,)).fetchall():
            meaning = dict(row)
            meaning_id = meaning["meaning_id"]
            if cap and len(blocks) >= cap:
                omitted_ids.add(meaning_id)
                omitted_by_source[entry["lexicon_slug"]].add(meaning_id)
                continue
            sense_id = meaning["sense_id"]
            block = {
                "reference": f"m-{meaning_id}", "meaning_id": meaning_id,
                "sense_id": sense_id, "entry_id": entry_id,
                "lexicon_slug": entry["lexicon_slug"], "lexicon_name": entry["lexicon_name"],
                "headword": entry["headword"], "root_text": entry["root_text"],
                "entry_type": entry.get("entry_type", ""),
                "sense_position": meaning["sense_position"],
                "meaning_position": meaning["meaning_position"],
                "definition_role": "original_lexicon_definition",
                "definition": meaning["meaning_text"], "source_rows": [],
                "references": [], "notes": [],
            }
            if "source_sense_units" in objects:
                unit = c.execute("SELECT * FROM source_sense_units WHERE sense_id=?",
                                 (sense_id,)).fetchone()
                if unit:
                    unit = dict(unit)
                    block["unit_kind"] = unit["unit_kind"]
                    block["extraction_method"] = unit["extraction_method"]
                    block["extraction_metadata_json"] = unit["extraction_metadata_json"]
                    block["source_book_id"] = unit["source_book_id"]
                    block["definition_role"] = (
                        "explicit_word_definition" if unit["unit_kind"] == "explicit_word_definition"
                        else "source_context")
                    article_id = unit["article_id"]
                    if article_id not in article_cache:
                        article_row = c.execute("SELECT * FROM book_articles WHERE id=?",
                                                (article_id,)).fetchone()
                        article_cache[article_id] = dict(article_row) if article_row else None
                        if article_cache[article_id] is not None:
                            article_cache[article_id]["article_id"] = article_id
                    block["article"] = article_cache[article_id]
                    block["definition"] = _source_definition(c, objects, block, meaning["meaning_text"])
                    if article_id not in notes_cache:
                        notes_cache[article_id] = []
                        if "article_notes" in objects:
                            for note in c.execute(
                                "SELECT n.*,an.association_method,an.evidence_source_row_id "
                                "FROM article_notes an JOIN source_notes n ON n.id=an.note_id "
                                "WHERE an.article_id=? ORDER BY n.id", (article_id,)):
                                note = dict(note)
                                note["note_id"] = note.pop("id")
                                notes_cache[article_id].append(note)
                    block["notes"] = notes_cache[article_id]
            for ref in c.execute("SELECT id,reference_text,position FROM sense_references "
                                 "WHERE sense_id=? ORDER BY position,id", (sense_id,)):
                targets = exact.get((entry["lexicon_id"], ref["reference_text"]), [])
                resolved = targets if len(targets) == 1 else []
                block["references"].append({
                    "reference_id": ref["id"], "text": ref["reference_text"],
                    "position": ref["position"], "resolved_entry_ids": resolved,
                    "resolution": "unique_exact_same_lexicon_headword" if resolved else "unresolved_label",
                    "target_references": [],
                })
            blocks.append(block)
            by_id[meaning_id] = block
            by_entry[entry_id].append(block["reference"])

    for entry_id in sorted(selected_ids, key=lambda key: (entries[key]["lexicon_id"], entries[key]["position"], key)):
        add_entry(entry_id)
    frontier = blocks[:]
    for _ in range(depth):
        old_length = len(blocks)
        for block in frontier:
            for ref in block["references"]:
                for entry_id in ref["resolved_entry_ids"]:
                    add_entry(entry_id)
        frontier = blocks[old_length:]
        if not frontier:
            break
    for block in blocks:
        for ref in block["references"]:
            ref["target_references"] = [target for key in ref["resolved_entry_ids"]
                                        for target in by_entry[key]]
    for match in matches:
        for candidate in match["candidates"]:
            candidate["references"] = by_entry[candidate["entry_id"]][:]
    if omitted_ids:
        warnings.append(f"Explicit --max-meanings limit omitted {len(omitted_ids)} meaning blocks; "
                        "the catalogue and model evidence are incomplete. Use 0 for all matches.")
        warnings.append("Omitted blocks by lexicon: " + ", ".join(
            f"{slug}: {len(ids)}" for slug, ids in sorted(omitted_by_source.items())) +
            ". The explicit cap can omit entire sources; retrieval order is source then entry order.")
    if any(ref["resolution"] == "unresolved_label" for block in blocks for ref in block["references"]):
        warnings.append("Some source reference labels have no unique exact headword target; "
                        "they are retained verbatim without inferred links.")
    return {
        "sources": source_list, "blocks": blocks, "matches": matches,
        "unmatched": unmatched, "warnings": warnings,
        "database": {"path": str(path), "schema_version": c.execute("PRAGMA user_version").fetchone()[0]},
    }


_MAX_OCCURRENCE_MEANINGS = 24
_MAX_FTS_HITS = 8
_STOP_WORDS = frozenset({"في", "من", "على", "إلى", "عن", "ما", "لا", "أن", "إن", "ثم", "هو", "هي", "كان", "الله"})
_REPORTING_WORDS = frozenset({"قال","فقال","وقال","قالت","قلت","يقول","حدثنا","حدثني","حدثه",
                            "أخبرنا","أخبرني","أنبأنا","سمعت","روى","يروي","الراوي"})
_PATRONYMIC_WORDS = frozenset({"ابن","بن","أبي","أبو","أبى","أبا","بنت","ابنة"})
_HONORIFIC_WORDS = frozenset({"صلى","الله","عليه","وسلم","رضي","عنه","عنها","عنهم",
                            "عز","وجل","سبحانه","تعالى","رحمه","رحمة","الرحمن"})
_RELIGIOUS_TITLES = frozenset({"رسول","رسولالله","الرسول","نبي","النبي"})
# These disambiguate name-shaped *fallback phrases*, not dictionary entries.
# Actual meanings of e.g. سعد remain available through direct/alias lookup.
_PERSONAL_NAME_CUES = frozenset({"محمد","أحمد","محمود","عبد","عبدالله","عبدالرحمن","عمر","عمرو",
                               "عثمان","علي","سعد","سعيد","زيد","خالد","خلف","خولة","وقاص",
                               "بكر","عباس","مسعود","أنس","مالك","معاذ","طلحة","الزبير","عائشة",
                               "أسماء","فاطمة","الحسن","الحسين"})


def _fallback_query_reason(surface: str, *, explicit_expression: bool = False) -> str | None:
    """Gate nonspecific text search, never direct lexical senses or aliases."""
    if explicit_expression:
        return None
    keys = normalize_form(surface).split()
    if not keys:
        return "empty_search_form"
    if all(key in _HONORIFIC_WORDS | _RELIGIOUS_TITLES for key in keys):
        return "honorific_only_fragment"
    neutral = _STOP_WORDS | _REPORTING_WORDS | _PATRONYMIC_WORDS | _HONORIFIC_WORDS | _RELIGIOUS_TITLES | {"يا","أيها"}
    lexical = [key for key in keys if key not in neutral]
    if not lexical:
        return ("patronymic_reporting_fragment" if any(key in _PATRONYMIC_WORDS for key in keys)
                else "reporting_or_function_fragment")
    # A window can lose the patronymics around an honorific, leaving
    # e.g. خلف ﷺ سعد as a spurious phrase in a quoted report.
    if "صلى الله عليه وسلم" in " ".join(keys) and all(key in _PERSONAL_NAME_CUES for key in lexical):
        return "personal_name_only_fragment"
    if len(keys) > 1 and any(key in _PATRONYMIC_WORDS for key in keys):
        # A patronymic plus known personal-name cues and otherwise only names/
        # reporting glue cannot select a lexical sense from arbitrary examples.
        if all(key in _PERSONAL_NAME_CUES for key in lexical):
            return "personal_name_only_fragment"
        patronymic_positions = [index for index,key in enumerate(keys) if key in _PATRONYMIC_WORDS]
        unknown_verbal_form = any(key not in _PERSONAL_NAME_CUES and len(key) >= 4 and
                                  (key.startswith(("أ","ت","ي","ن")) or key.endswith(("ون","ين","وا")))
                                  for key in lexical)
        if (not unknown_verbal_form and any(key in _PERSONAL_NAME_CUES for key in lexical)
                and len(lexical) <= 2 and all(index not in (0,len(keys)-1) for index in patronymic_positions)):
            return "patronymic_name_like_fragment"
    return None


def _family_explanation(text, form):
    """Find a named definition or an explained quotation, not an arbitrary root mention."""
    if len(form) < 3 or " " in form:
        return None
    labels = {form, "ال"+form, "و"+form, "وال"+form}
    for word, start, end in token_spans(text):
        if normalize_form(word) not in labels:
            continue
        tail = normalize_form(text[end:end+170]).strip(' »”")،.؛')
        # A quoted occurrence followed by an explanation, or a headword
        # followed directly by a definitional construction.
        if re.match(r"^:?\s*(?:هو أن|هي أن|أن |أي |يعني |وهو |وهي |هو |هي )", tail):
            return {"normalized_label": form, "start": start, "end": min(len(text), end+340),
                    "explains_occurrence": True}
    return None


def _search_block(row: dict) -> dict:
    return {
        "reference": f"m-{row['meaning_id']}", "meaning_id": row["meaning_id"],
        "sense_id": row["sense_id"], "entry_id": row["entry_id"],
        "headword": row["headword"], "root_text": row["root_text"],
        "lexicon_slug": row["lexicon_slug"], "lexicon_name": row["lexicon_name"],
        "definition_role": row["definition_role"], "definition": row["definition"],
        "evidence_kind": row["evidence_kind"],
        "support_spans": json.loads(row["support_spans"]),
        "sense_position": row["sense_position"], "meaning_position": row["meaning_position"],
        "references": [], "unit_kind": row["unit_kind"],
        "article_id": row["article_id"],
    }


def retrieve_catalogue(db_path: Path, text: str, *, lexicons: list[str] | None = None,
                       lemmas: list[str] | None = None, reference_depth: int = 1,
                       index_path: Path | None = None, rebuild_index: bool = False,
                       stem_hints: list[str] | None = None, source_kind=None) -> dict:
    """Retrieve bounded original meanings, leaving archive hydration until selection.

    Unlike the legacy comparison path, this does not expand every matched root
    article, or interpret arbitrary stems/mentioned words as certain lemmas.
    """
    if reference_depth < 0:
        raise ValueError("reference_depth must be non-negative")
    with open_catalogue_lookup(db_path, lexicons=lexicons, index_path=index_path,
                               rebuild_index=rebuild_index) as lookup:
        return lookup.retrieve(text, lemmas=lemmas, reference_depth=reference_depth,
                               stem_hints=stem_hints, source_kind=source_kind)


@contextmanager
def open_catalogue_lookup(db_path: Path, *, lexicons: list[str] | None = None,
                          index_path: Path | None = None, rebuild_index: bool = False):
    """Reuse a search index and its form inventory across source texts."""
    path = Path(db_path).resolve(strict=True)
    with open_search_index(path, index_path, rebuild=rebuild_index) as (index, stats, warnings):
        with open_reader(stats, warnings) as morphology:
            yield _CatalogueLookup(path, index, stats, warnings, lexicons, morphology)


class _CatalogueLookup:
    def __init__(self, path, index, stats, warnings, lexicons, morphology=None):
        self.morphology = morphology
        self.path = path
        self.index = index
        self.stats = stats
        self.warnings = warnings
        available = {row[0]: row[1] for row in index.execute(
            "SELECT DISTINCT lexicon_slug,lexicon_name FROM entry_keys")}
        if lexicons and set(lexicons) - set(available):
            raise ValueError("Unknown lexicon(s): " + ", ".join(sorted(set(lexicons) - set(available))))
        self.available = available
        self.allowed = set(lexicons or available)
        # Only small search keys are loaded, not original corpus entry/row data.
        self.known_forms = {row[0] for row in index.execute("SELECT normalized FROM entry_keys")}
        self.known_forms.update(row[0] for row in index.execute("SELECT form FROM form_aliases"))
        self.known_forms.update(row[0] for row in index.execute("SELECT form FROM gloss_forms"))

    def retrieve(self, text, *, lemmas=None, reference_depth=1, stem_hints=None, source_kind=None):
        if reference_depth < 0:
            raise ValueError("reference_depth must be non-negative")
        index, stats, path = self.index, self.stats, self.path
        available, allowed, known_forms = self.available, self.allowed, self.known_forms
        warnings = list(self.warnings)
        occurrences,unassigned_hints = analyse_occurrences(text,known_forms,stem_hints,morphology=self.morphology)
        indexed_tokens = sum("morphology" in row for row in occurrences)
        name_components = set()
        for width in range(3,6):
            for offset in range(len(occurrences)-width+1):
                group = occurrences[offset:offset+width]
                if len({word["clause_id"] for word in group}) != 1:
                    continue
                surface = text[group[0]["start"]:group[-1]["end"]]
                if _fallback_query_reason(surface) in {"personal_name_only_fragment","patronymic_name_like_fragment"}:
                    name_components.update(word["id"] for word in group
                                           if word["normalized"] not in _REPORTING_WORDS | _STOP_WORDS)
        blocks_by_id, matches, unmatched = {},[],[]
        query_cache, entry_cache, fts_cache = {},{},{}
        rejected_retrieval, rejection_counts, rejected_keys = [],Counter(),set()
        fts_queries = 0
        trigram_rows = {}
        select = ("SELECT m.*,e.lexicon_slug,e.lexicon_name,e.headword,e.root_text "
                  "FROM meaning_records m JOIN entry_keys e ON e.entry_id=m.entry_id ")

        def reject(reason,term,*,references=(),start=None,end=None,source=None):
            key = (reason,term,start,end,tuple(references))
            if key in rejected_keys:
                return
            rejected_keys.add(key)
            rejection_counts[reason] += 1
            if len(rejected_retrieval) < 300:
                row = {"reason":reason,"term":term,"references":list(references)}
                if start is not None:
                    row.update({"start":start,"end":end})
                if source is not None:
                    row["lexicon_slug"] = source
                rejected_retrieval.append(row)

        def entry_meanings(entry_id):
            if entry_id not in entry_cache:
                entry_cache[entry_id] = [dict(row) for row in index.execute(
                    select + "WHERE m.entry_id=? ORDER BY m.sense_position,m.meaning_position,m.meaning_id",
                    (entry_id,))]
            return entry_cache[entry_id]

        def lookup(form):
            if form not in query_cache:
                found = []
                for row in index.execute("SELECT entry_id FROM entry_keys WHERE normalized=?",(form,)):
                    found.append((row[0],None))
                for row in index.execute("SELECT * FROM form_aliases WHERE form=?",(form,)):
                    found.append((row["target_entry_id"],dict(row)))
                query_cache[form] = found
            return query_cache[form]

        def fts(query):
            nonlocal fts_queries
            if not stats["fts5"]:
                return []
            if query in fts_cache:
                return fts_cache[query]
            fts_queries += 1
            expression = '"' + query.replace('"','""') + '"'
            allowed_values = sorted(allowed)
            rows = [dict(row) for row in index.execute(
                select + "JOIN meaning_fts ON meaning_fts.rowid=m.meaning_id "
                "WHERE meaning_fts MATCH ? AND e.lexicon_slug IN (" + ",".join("?" for _ in allowed_values) + ") "
                "ORDER BY bm25(meaning_fts),m.meaning_id LIMIT ?",
                (expression,*allowed_values,_MAX_FTS_HITS))]
            if query.count(" ") == 2:
                trigram_rows[query] = rows
            # FTS token adjacency ignores punctuation. Verify the actual source
            # wording before claiming an expression is attested verbatim.
            wanted = normalize_form(query).split()
            verified = []
            for row in rows:
                words = token_spans(row["definition"])
                for offset in range(len(words)-len(wanted)+1):
                    group = words[offset:offset+len(wanted)]
                    if [normalize_form(word) for word,_,_ in group] != wanted:
                        continue
                    if any(not row["definition"][left[2]:right[1]].isspace()
                           for left,right in zip(group,group[1:])):
                        continue
                    verified.append(row)
                    break
                else:
                    reject("phrase_not_contiguous_in_original_definition",query,
                           references=(f"m-{row['meaning_id']}",),source=row["lexicon_slug"])
            fts_cache[query] = verified
            return verified

        def candidates_for(occurrence, phrase_rows=None):
            pool = {}
            stems = {a["form"]: a["vocalized_stem"] for a in occurrence["analyses"]
                     if "vocalized_stem" in a}
            clause_words = {normalize_form(word) for word,_,_ in token_spans(occurrence["context"])
                            if normalize_form(word) not in _STOP_WORDS}

            def add(row, method, tier, *, alias=None, phrase=False, matched_form=None):
                if row["lexicon_slug"] not in allowed:
                    return
                if not row["definition"].strip():
                    reject("empty_meaning_definition",occurrence["term"],
                           references=(f"m-{row['meaning_id']}",),source=row["lexicon_slug"],
                           start=occurrence.get("start"),end=occurrence.get("end"))
                    return
                kind = row["evidence_kind"]
                if method in ("attested_phrase","definition_text_candidate"):
                    exact_label = any(span["normalized_label"] == occurrence["normalized"]
                                      for span in json.loads(row["support_spans"]))
                    if not exact_label and normalize_form(row["headword"]) != occurrence["normalized"]:
                        kind = "phrase_attestation"
                semantic = kind in ("lexical_definition","verified_inline_gloss")
                # Positive alias evidence belongs to its supporting sense, rather
                # than indiscriminately privileging every sense of the entry.
                support = bool(alias and alias["meaning_id"] == row["meaning_id"])
                agreement = vowel_agreement(stems.get(matched_form, occurrence["term"]), row["headword"])
                conflict = agreement < 0
                if matched_form in stems and conflict:
                    reject("segmented_vowel_conflict", occurrence["term"],
                           references=(f"m-{row['meaning_id']}",))
                    return
                direct = normalize_form(row["headword"]) == matched_form
                if kind == "family_context" and direct and not alias and not phrase:
                    span = _family_explanation(row["definition"], matched_form)
                    if span:
                        row = dict(row, support_spans=json.dumps([span]))
                        kind = "verified_inline_gloss"
                        semantic = True
                overlap = len(clause_words.intersection(normalize_form(row["definition"]).split()))
                priority = (not semantic, conflict, -agreement, not direct, not support, tier, -min(overlap,4),
                            row["sense_position"],row["meaning_position"],row["meaning_id"])
                previous = pool.get(row["meaning_id"])
                if previous is not None and previous["priority"] <= priority:
                    return
                pool[row["meaning_id"]] = {"row":row,"method":method,"priority":priority,
                                          "alias":alias,"phrase":phrase,
                                          "evidence_kind":kind,
                                          "segmented":matched_form in stems,
                                          "agreement": agreement, "direct": direct,
                                          "vocalization_conflict":conflict,
                                          "matched_form":matched_form or occurrence["normalized"]}

            if phrase_rows is None:
                for analysis in occurrence["analyses"]:
                    form,method = analysis["form"],analysis["method"]
                    tier = (0 if method == "normalized" else 1 if analysis["confidence"] == "trusted" else 3)
                    for entry_id,alias in lookup(form):
                        for row in entry_meanings(entry_id):
                            alias_defines_word = bool(alias and alias["meaning_id"] == row["meaning_id"])
                            candidate_method = (alias["alias_type"] if alias_defines_word else
                                                "alias_related_entry" if alias else method)
                            add(row,candidate_method,tier if not alias or alias_defines_word else 3,
                                alias=alias,matched_form=form)
                    # A glossary may define an inflected/derived word inline under
                    # a family heading. This relation is distinct from an alias.
                    for row in index.execute("SELECT meaning_id FROM gloss_forms WHERE form=?",(form,)):
                        record = index.execute(select + "WHERE m.meaning_id=?",(row[0],)).fetchone()
                        if record:
                            add(dict(record),"inline_gloss_label",1,matched_form=form)
                # An unattested surface may be bi- + an attested feminine noun.
                # Keep the original span and do not infer a trusted frequency lemma.
                surface = occurrence["normalized"]
                if (not pool and len(surface) >= 5 and surface.startswith("ب")
                        and surface.endswith("ة") and occurrence["id"] not in name_components):
                    for entry_id, alias in lookup(surface[1:]):
                        if alias is None:
                            for row in entry_meanings(entry_id):
                                add(row, "preposition_hypothesis", 3, matched_form=surface[1:])
                # Weaker spelling search is global fallback, not a quota for each
                # source that happened not to contain an exact headword.
                if not any(item["row"]["evidence_kind"] in ("lexical_definition","verified_inline_gloss")
                           for item in pool.values()):
                    for analysis in occurrence["analyses"]:
                        form = analysis["form"]
                        for entry in index.execute("SELECT entry_id FROM entry_keys WHERE folded=?",(fold_form(form),)):
                            for row in entry_meanings(entry[0]):
                                add(row,"alif_spelling_candidate",4,matched_form=form if form in stems else None)
                if not pool and len(occurrence["normalized"]) >= 3:
                    reason = _fallback_query_reason(occurrence["term"])
                    if not reason and occurrence["id"] in name_components:
                        reason = "personal_name_component"
                    if reason:
                        reject(reason,occurrence["term"],start=occurrence.get("start"),end=occurrence.get("end"))
                    else:
                        for row in fts(occurrence["normalized"]):
                            add(row,"definition_text_candidate",5)
                        if not pool and stems:
                            # A derived verb may exist only as part of a dictionary expression.
                            stem = next(iter(stems))
                            if len(stem) >= 4 and not _fallback_query_reason(stem):
                                for entry in index.execute(
                                    "SELECT entry_id FROM entry_keys WHERE normalized>=? AND normalized<? "
                                    "ORDER BY normalized,entry_id LIMIT 2", (stem+" ",stem+"!")):
                                    for row in entry_meanings(entry[0])[:2]:
                                        add(row,"definition_text_candidate",5,matched_form=stem)
                            if not pool and len(stem) >= 4 and not _fallback_query_reason(stem):
                                for row in fts(stem):
                                    # Require a vocalized match in a cognate article, not a quotation
                                    # under an unrelated headword. Never search a bare root.
                                    root = normalize_form(row["root_text"] or "")
                                    if len(root) >= 3 and root in stem and any(
                                            normalize_form(word) == stem and vowel_agreement(stems[stem],word) >= 2
                                            for word,_,_ in token_spans(row["definition"])):
                                        add(row,"definition_text_candidate",5,matched_form=stem)
            else:
                for row in phrase_rows:
                    add(row,"attested_phrase",1,phrase=True)
                # Small, targeted semantic neighbors of an attestation, not a
                # complete family/article expansion.
                contexts = []
                phrase_forms = {normalize_form(word) for word,_,_ in token_spans(occurrence["term"])}
                phrase_forms.update(form["form"] for word in token_spans(occurrence["term"])
                                    for form in search_hypotheses(word[0],known_forms))
                phrase_forms.difference_update(_STOP_WORDS)
                for row in phrase_rows:
                    if row["article_id"] is None:
                        continue
                    neighbors = index.execute(
                        select + "WHERE m.article_id=? AND m.evidence_kind='verified_inline_gloss' "
                        "AND EXISTS(SELECT 1 FROM gloss_forms g WHERE g.meaning_id=m.meaning_id AND g.form IN (" +
                        ",".join("?" for _ in phrase_forms) + ")) "
                        "ORDER BY abs(m.meaning_id-?),m.meaning_id LIMIT 2",
                        (row["article_id"],*sorted(phrase_forms),row["meaning_id"])).fetchall() if phrase_forms else []
                    contexts.extend(dict(neighbor) for neighbor in neighbors)
                for row in sorted(contexts,key=lambda item:item["meaning_id"])[:2]:
                    add(row,"phrase_neighbor_gloss",2)

            # Round-robin relevant sources within each priority tier. This gives
            # useful diversity without forcing context from every dictionary.
            ordered = sorted(pool.values(),key=lambda item:item["priority"])
            semantic = [item for item in ordered if item["evidence_kind"] in ("lexical_definition","verified_inline_gloss")]
            context = [item for item in ordered if item not in semantic]
            grouped = defaultdict(list)
            for item in semantic:
                grouped[item["row"]["lexicon_slug"]].append(item)
            selected = []
            sources = sorted(grouped,key=lambda source:grouped[source][0]["priority"])
            while sources and len(selected) < _MAX_OCCURRENCE_MEANINGS:
                for source in sources[:]:
                    selected.append(grouped[source].pop(0))
                    if not grouped[source]:
                        sources.remove(source)
                    if len(selected) >= _MAX_OCCURRENCE_MEANINGS:
                        break
            selected.extend(context[:min(2,_MAX_OCCURRENCE_MEANINGS-len(selected))])
            by_entry = {}
            for item in selected:
                row = item["row"]
                block = _search_block(row)
                block["evidence_kind"] = item["evidence_kind"]
                prior = blocks_by_id.get(block["reference"])
                evidence_order = {"lexical_definition":0,"verified_inline_gloss":1,"phrase_attestation":2,"family_context":3}
                if prior is None or evidence_order.get(prior["evidence_kind"],3) > evidence_order.get(block["evidence_kind"],3):
                    blocks_by_id[block["reference"]] = block
                candidate = by_entry.setdefault(row["entry_id"],{
                    "entry_id":row["entry_id"],"headword":row["headword"],
                    "lexicon_slug":row["lexicon_slug"],"match_type":item["method"],
                    "matched_form":item["matched_form"],"references":[],"reference_support":{},
                    "match_confidence":"uncertain" if (item["segmented"] or "hypothesis" in item["method"] or item["method"] in
                        ("definition_text_candidate","alias_related_entry","alif_spelling_candidate") or item["vocalization_conflict"]) else "trusted"})
                candidate["references"].append(block["reference"])
                reference_support = {"match_type":item["method"],"matched_form":item["matched_form"],
                    "evidence_kind":item["evidence_kind"],
                    "vowel_agreement": item["agreement"], "direct_headword": item["direct"],
                    "vocalization_conflict":item["vocalization_conflict"],
                    "match_confidence":"uncertain" if (item["segmented"] or "hypothesis" in item["method"] or item["method"] in
                        ("definition_text_candidate","alias_related_entry","alif_spelling_candidate") or item["vocalization_conflict"]) else "trusted"}
                if item["alias"] and item["alias"]["meaning_id"] == row["meaning_id"]:
                    alias = item["alias"]
                    reference_support["alias_support"] = {"meaning_id":alias["meaning_id"],
                        "start":alias["support_start"],"end":alias["support_end"],"rule":alias["rule"]}
                    candidate["alias_support"] = reference_support["alias_support"]
                candidate["reference_support"][block["reference"]] = reference_support
                candidate["vocalization_conflict"] = all(
                    detail["vocalization_conflict"] for detail in candidate["reference_support"].values())
            return list(by_entry.values())

        from .lexical_policy import formula_positions
        masked = formula_positions(text, occurrences, source_kind)
        focus = source_kind in ("bab", "kitab", "fasl")
        for pos, occurrence in enumerate(occurrences):
            if pos in masked:
                reject(masked[pos], occurrence["term"], start=occurrence["start"], end=occurrence["end"])
                continue
            if focus and occurrence["normalized"] not in _STOP_WORDS:
                occurrence["heading_focus"] = True
                focus = False
            if (pos and occurrences[pos-1]["normalized"] in {"بيع", "البيع", "عقد", "عقود"}
                    and occurrences[pos-1]["clause_id"] == occurrence["clause_id"]):
                occurrence["technical_context"] = True
            candidates = candidates_for(occurrence)
            if candidates:
                matches.append({**copy.deepcopy(occurrence),"candidates":candidates})
            else:
                unmatched.append(occurrence["term"])

        # Search phrases only where words remain within the same original clause
        # and have two lexical components. This is entirely local FTS, never an
        # additional generation request.
        phrase_hits = []
        for size in range(5,1,-1):
            for offset in range(len(occurrences)-size+1):
                group = occurrences[offset:offset+size]
                if len({word["clause_id"] for word in group}) != 1:
                    continue
                if any(not text[left["end"]:right["start"]].isspace()
                       for left,right in zip(group,group[1:])):
                    continue
                content = [word for word in group if word["normalized"] not in _STOP_WORDS]
                if len(content) < 2:
                    continue
                start,end = group[0]["start"],group[-1]["end"]
                query = normalize_form(text[start:end])
                reason = _fallback_query_reason(query,explicit_expression=query in known_forms)
                if reason:
                    reject(reason,text[start:end],start=start,end=end)
                    continue
                # Keep mixed expressions (including legal phrases with particles).
                if all(k in masked for k in range(offset, offset+size)):
                    continue
                rows = fts(query)
                old_ids = {row["meaning_id"] for left,right,_,old_rows in phrase_hits
                           if left <= start and end <= right for row in old_rows}
                if rows and not {row["meaning_id"] for row in rows}.issubset(old_ids):
                    phrase_hits.append((start,end,group,rows))
        for _,_,group,rows in sorted(phrase_hits,key=lambda item:(item[0],item[1])):
            occurrence = phrase_occurrence(text,group,f"t{len(occurrences)+1}")
            occurrences.append(occurrence)
            candidates = candidates_for(occurrence,rows)
            if candidates:
                matches.append({**copy.deepcopy(occurrence),"candidates":candidates})

        # Share the same FTS5 index, allowed dictionaries and query cache.
        # Alignment verifies punctuation and variants against the original text.
        from .quotations import align
        def anchors(query):
            if query not in trigram_rows:
                fts(query)
            return trigram_rows.get(query, ())

        explained = []
        surface = [word for word in occurrences if word["origin"] == "surface"]
        masked_ids = {surface[pos]["id"] for pos in masked}
        for hit, row in align(text, anchors) if stats["fts5"] else ():
            group = [word for word in surface
                     if hit["start"] <= word["start"] and word["end"] <= hit["end"]]
            if not group or all(word["id"] in masked_ids for word in group):
                continue
            ref = hit["reference"]
            explained.append(hit)
            block = blocks_by_id.setdefault(ref, dict(_search_block(row), evidence_kind="phrase_attestation"))
            block["explained_quote"] = hit
            match = next((m for m in matches if m["origin"] == "phrase" and
                          (m["start"],m["end"]) == (hit["start"],hit["end"])), None)
            if match is None:
                occurrence = phrase_occurrence(text, group, f"t{len(occurrences)+1}")
                occurrences.append(occurrence)
                match = dict(occurrence, candidates=[])
                matches.append(match)
            match["explained_quote"] = hit
            detail = dict(match_type="explained_quote", matched_form=match["normalized"],
                          evidence_kind="phrase_attestation", match_confidence="uncertain")
            match["candidates"].insert(0, dict(detail, entry_id=row["entry_id"], headword=row["headword"],
                lexicon_slug=row["lexicon_slug"], references=[ref], reference_support={ref:detail}))

        for number,lemma in enumerate(lemmas or [],1):
            key = normalize_form(lemma)
            hint = {"id":f"h{number}","term":lemma,"surface":lemma,"normalized":key,
                    "start":None,"end":None,"clause_id":None,"context":"",
                    "origin":"lemma","has_source_span":False,
                    "analyses":[{"form":key,"method":"manual_lemma_hint","confidence":"uncertain"}],
                    "frequency_confidence":"uncertain"}
            candidates = candidates_for(hint)
            if candidates:
                matches.append({**hint,"candidates":candidates})

        # Preserve existing exact cross-references without automatic whole-entry
        # expansion. Only a pure pointer needs a bounded semantic dependency.
        frontier = list(blocks_by_id)
        for level in range(reference_depth + 1):
            next_frontier = []
            for reference in frontier:
                block = blocks_by_id[reference]
                if block["references"]:
                    continue
                pure_pointer = bool(re.match(r"^\s*(?:see(?:\s+also)?\b|انظر\b|راجع\b)",block["definition"],re.I))
                for edge in index.execute("SELECT * FROM reference_edges WHERE sense_id=? ORDER BY position,reference_id",(block["sense_id"],)):
                    target_id = edge["target_entry_id"]
                    targets = [row for row in entry_meanings(target_id)
                               if row["lexicon_slug"] in allowed and row["evidence_kind"] in ("lexical_definition","verified_inline_gloss")] if target_id else []
                    target_refs = [f"m-{row['meaning_id']}" for row in targets if f"m-{row['meaning_id']}" in blocks_by_id]
                    if pure_pointer:
                        available_dependencies = (targets if level < reference_depth else
                                                  [row for row in targets if f"m-{row['meaning_id']}" in blocks_by_id])
                        dependencies = block.setdefault("dependency_references",[])
                        for row in available_dependencies[:max(0,2-len(dependencies))]:
                            target_ref = f"m-{row['meaning_id']}"
                            if target_ref not in blocks_by_id:
                                blocks_by_id[target_ref] = _search_block(row)
                                next_frontier.append(target_ref)
                            if target_ref not in target_refs:
                                target_refs.append(target_ref)
                            if target_ref not in dependencies:
                                dependencies.append(target_ref)
                    block["references"].append({"reference_id":edge["reference_id"],"text":edge["reference_text"],
                        "position":edge["position"],"resolved_entry_ids":[target_id] if target_id else [],
                        "resolution":"unique_exact_same_lexicon_headword" if target_id else "unresolved_label",
                        "target_references":target_refs})
                if pure_pointer and not block.get("dependency_references"):
                    block["evidence_kind"] = "family_context"
                    block["unresolved_pointer"] = True
                    for match in matches:
                        for candidate in match["candidates"]:
                            detail = candidate.get("reference_support",{}).get(reference)
                            if detail is not None:
                                detail["evidence_kind"] = "family_context"
            frontier = next_frontier
            if not frontier:
                break
        sources = [{"slug":slug,"name":available[slug]} for slug in sorted(allowed)]
        if unassigned_hints:
            warnings.append("Some stem hints could not be aligned to original source tokens and were not treated as lemmas.")
        relevant_alias_rejections = []
        source_forms = sorted({word["normalized"] for word in occurrences if word["origin"] == "surface"})
        for offset in range(0,len(source_forms),400):
            forms = source_forms[offset:offset+400]
            if forms:
                relevant_alias_rejections.extend(dict(row) for row in index.execute(
                    "SELECT a.*,e.headword,e.lexicon_slug FROM alias_rejections a "
                    "JOIN meaning_records m ON m.meaning_id=a.meaning_id JOIN entry_keys e ON e.entry_id=m.entry_id "
                    "WHERE a.proposed_form IN (" + ",".join("?" for _ in forms) + ") "
                    "ORDER BY a.meaning_id,a.support_start LIMIT 100",forms)
                    if row["lexicon_slug"] in allowed)
        return {"sources":sources,"blocks":list(blocks_by_id.values()),"matches":matches,
                "occurrences":occurrences,"unmatched":list(dict.fromkeys(unmatched)),"warnings":warnings,
                "database":{"path":str(path),"schema_version":stats["source_schema"]},
                "retrieval_manifest":{"strategy":"bounded-local/1","retrieved_references":list(blocks_by_id),
                    "morphology_enabled":self.morphology is not None,"morphology_hits":indexed_tokens,
                    "explained_quotes":explained,
                    "index":stats,"fts_queries":fts_queries,"unassigned_stem_hints":unassigned_hints,
                    "candidate_limit_per_occurrence":_MAX_OCCURRENCE_MEANINGS,
                    "rejection_counts":dict(rejection_counts),"rejected_candidates":rejected_retrieval,
                    "rejection_details_omitted":max(0,len(rejected_keys)-len(rejected_retrieval)),
                    "rejected_alias_relations":relevant_alias_rejections,
                    "retrieved_meanings_by_source":dict(Counter(block["lexicon_slug"] for block in blocks_by_id.values())),
                    "qualifier_association":"Article-wide notes remain report-only; no sense-level qualifier association was inferred."},
                }


def hydrate_catalogue(db_path: Path, selected_catalogue: dict) -> dict:
    """Restore source provenance for selected IDs only, preserving manifests."""
    path = Path(db_path).resolve(strict=True)
    result = copy.deepcopy(selected_catalogue)
    connection = sqlite3.connect(path.as_uri() + "?mode=ro",uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        objects = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
        needed = {block["lexicon_slug"] for block in result["blocks"]}
        sources = []
        for row in connection.execute("SELECT * FROM lexicons ORDER BY id"):
            source = dict(row)
            if source["slug"] not in needed:
                continue
            source["lexicon_id"] = source.pop("id")
            source["books"] = []
            if "source_books" in objects:
                for book_row in connection.execute("SELECT * FROM source_books WHERE lexicon_id=? ORDER BY id",(source["lexicon_id"],)):
                    book = dict(book_row)
                    book["source_book_id"] = book.pop("id")
                    book["metadata"] = ([dict(item) for item in connection.execute(
                        "SELECT field,value FROM book_metadata WHERE source_book_id=? ORDER BY source_position",(book["source_book_id"],))]
                        if "book_metadata" in objects else [])
                    source["books"].append(book)
            sources.append(source)
        result["sources"] = sources
        articles,notes = {},{}
        for block in result["blocks"]:
            row = connection.execute(
                "SELECT m.meaning_text,e.entry_type FROM meanings m JOIN senses s ON s.id=m.sense_id "
                "JOIN entries e ON e.id=s.entry_id WHERE m.id=?",(block["meaning_id"],)).fetchone()
            if row is None:
                raise ValueError("The lexical source changed after retrieval; rebuild its search index")
            original = row["meaning_text"]
            block["entry_type"] = row["entry_type"]
            block["source_rows"],block["notes"] = [],[]
            unit = (connection.execute("SELECT * FROM source_sense_units WHERE sense_id=?",
                                       (block["sense_id"],)).fetchone()
                    if "source_sense_units" in objects else None)
            if unit is None:
                if original != block["definition"]:
                    raise ValueError("The lexical source changed after retrieval; rebuild its search index")
                continue
            unit = dict(unit)
            for field in ("unit_kind","extraction_method","extraction_metadata_json","source_book_id"):
                if field in unit:
                    block[field] = unit[field]
            article_id = unit.get("article_id")
            if article_id is not None and "book_articles" in objects:
                if article_id not in articles:
                    article_row = connection.execute("SELECT * FROM book_articles WHERE id=?",(article_id,)).fetchone()
                    articles[article_id] = dict(article_row) if article_row else None
                    if articles[article_id] is not None:
                        articles[article_id]["article_id"] = article_id
                block["article"] = articles[article_id]
                if article_id not in notes:
                    notes[article_id] = []
                    if "article_notes" in objects and "source_notes" in objects:
                        for note_row in connection.execute(
                            "SELECT n.*,an.association_method,an.evidence_source_row_id FROM article_notes an "
                            "JOIN source_notes n ON n.id=an.note_id WHERE an.article_id=? ORDER BY n.id",(article_id,)):
                            note = dict(note_row)
                            note["note_id"] = note.pop("id")
                            notes[article_id].append(note)
                block["notes"] = notes[article_id]
            if _source_definition(connection, objects, block, original) != block["definition"]:
                raise ValueError("The lexical source changed after retrieval; rebuild its search index")
        return result
    finally:
        connection.close()
