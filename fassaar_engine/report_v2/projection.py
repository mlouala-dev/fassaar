"""Small, versioned model input, independent of archival report records."""

from __future__ import annotations

import json
from copy import deepcopy


INPUT_VERSION = "fassaar.translation-input/2"
SEMANTIC_KINDS = frozenset({"lexical_definition", "verified_inline_gloss"})


def encode_projection(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _inline(value):
    return " ".join(str(value).split())


def _data_block(text):
    """Fence each original text independently without changing its contents."""
    runs, longest = 0, 0
    for character in text:
        runs = runs + 1 if character == "~" else 0
        longest = max(longest, runs)
    fence = "~" * max(3, longest + 1)
    return fence + "text\n" + text + ("" if text.endswith("\n") else "\n") + fence + "\n\n"


def _render_quran(groups):
    parts = ["Quran references:\n\n"]
    for number, group in enumerate(groups, 1):
        parts.append(f"Quotation {number}:\n")
        for segment in group["segments"]:
            parts.append(f"Quoted Arabic [{segment['start']}:{segment['end']}]:\n"
                         + _data_block(segment["text"]))
        for verse in group["verses"]:
            kind = "complete verse" if verse["complete"] else "excerpt"
            if verse.get("surah_title"):
                parts.append(f"Surah title: {_inline(verse['surah_title'])}\n")
            parts.append(f"Quran {verse['surah']}:{verse['ayah']} ({kind}), original verse:\n"
                         + _data_block(verse["arabic"]))
            if verse.get("translation"):
                parts.append(f"Translation ({_inline(verse['translator'])}, {verse['edition']}):\n"
                             + _data_block(verse["translation"]))
    return "".join(parts)


def render_translation_header(projection, *, source_prompt=None):
    """Fixed source-first envelope; lexical entries have independent costs."""
    if source_prompt is None:
        source_prompt = ("Target language: " + _inline(projection.get("target_language", ""))
                         + "\n\nComplete Arabic passage:\n"
                         + _data_block(projection.get("source_text", "")))
    else:
        source_prompt = source_prompt.rstrip() + "\n\n"
    if projection.get("quran"):
        source_prompt += _render_quran(projection["quran"])
    return source_prompt + "Optional lexicon references (use only when relevant):\n\n"


_ROLE_LABELS = {"lexical_definition": "lexical definition",
                "verified_inline_gloss": "lexical gloss in original context",
                "phrase_attestation": "attested usage or context",
                "family_context": "related source context"}


def lexical_wording(reference, meaning, owners, *, include_term_ids=True):
    """A complete meaning with adjacent source wording, not a routing graph."""
    groups = {}
    for term in owners:
        quality = term.get("match_quality", {}).get(reference, {})
        role = quality.get("evidence_kind", meaning.get("role")) if isinstance(quality, dict) else meaning.get("role")
        conflict = bool(quality.get("vocalization_conflict")) if isinstance(quality, dict) else False
        key = (_inline(term.get("surface", "")), role, conflict)
        groups.setdefault(key, [])
        if term.get("id") not in groups[key]:
            groups[key].append(term.get("id"))
    wording = []
    for (surface, role, conflict), identifiers in groups.items():
        label = surface
        if include_term_ids:
            label += " [" + ", ".join(identifier for identifier in identifiers if identifier) + "]"
        qualifications = []
        if role != meaning.get("role"):
            qualifications.append(_ROLE_LABELS.get(role, _inline(role)))
        if conflict:
            qualifications.append("vocalization differs; check context")
        if qualifications:
            label += " (" + "; ".join(qualifications) + ")"
        wording.append(label)
    return "; ".join(wording)


def render_lexical_entry(reference, meaning, owners, *, include_term_ids=True):
    wording = lexical_wording(reference, meaning, owners, include_term_ids=include_term_ids)
    result = ("[" + reference + "] " + _inline(meaning.get("source", "")) + " | "
              + _inline(meaning.get("headword", "")) + " | "
              + _ROLE_LABELS.get(meaning.get("role"), _inline(meaning.get("role", "")))
              + (" | explained passage: use the gloss for context only, keep commentary out of the translation"
                 if meaning.get("explained_quote") else "") + "\n")
    if wording:
        result += "Source wording: " + wording + "\n"
    if meaning.get("qualifier_ids"):
        result += "Qualifiers: " + ", ".join(meaning["qualifier_ids"]) + "\n"
    return result + _data_block(meaning.get("excerpt", meaning.get("definition", "")))


def render_qualifier_entry(identifier, qualifier):
    return "Qualifier " + _inline(identifier) + ":\n" + _data_block(qualifier.get("text", ""))


def render_translation_input(projection, *, include_term_ids=True, source_prompt=None):
    owners = {}
    for term in projection.get("terms", []):
        for reference in term.get("meaning_ids", []):
            owners.setdefault(reference, []).append(term)
    pieces = [render_translation_header(projection, source_prompt=source_prompt)]
    pieces.extend(render_lexical_entry(reference, meaning, owners.get(reference, []),
                                      include_term_ids=include_term_ids)
                  for reference, meaning in projection.get("meanings", {}).items())
    pieces.extend(render_qualifier_entry(identifier, qualifier)
                  for identifier, qualifier in projection.get("qualifiers", {}).items())
    return "".join(pieces)


def evidence_kind(block):
    kind = block.get("evidence_kind")
    if kind:
        return kind
    return ("family_context" if block.get("definition_role") == "source_context"
            else "lexical_definition")


def supplied_references(catalogue):
    known = {block["reference"] for block in catalogue.get("blocks", [])}
    manifest = catalogue.get("supplied_references")
    return known if manifest is None else known.intersection(manifest)


def occurrence_evidence_kind(term, reference, block):
    """A global definition may be only a phrase attestation for this occurrence."""
    kinds = []
    for candidate in term.get("candidates", []):
        if reference in candidate.get("references", []):
            support = candidate.get("reference_support", {}).get(reference, {})
            kinds.append(support.get("evidence_kind", evidence_kind(block)))
    priority = {"lexical_definition": 0, "verified_inline_gloss": 0,
                "phrase_attestation": 1, "family_context": 2}
    return min(kinds, key=lambda kind: priority.get(kind, 3)) if kinds else evidence_kind(block)


def source_terms(source_text, catalogue):
    """Return occurrence records without changing original lookup records.

    Explicit offsets are authoritative. Unique literal lookup is only a bridge
    for old callers that have not supplied occurrence offsets yet.
    """
    result, seen = [], set()
    for index, original in enumerate(catalogue.get("matches", []), 1):
        term = dict(original)
        term_id = term.get("id", f"t{index}")
        if not isinstance(term_id, str) or not term_id or term_id in seen:
            raise ValueError("Source-term IDs must be unique nonempty strings")
        seen.add(term_id)
        term["id"] = term_id
        surface = term.get("term", term.get("surface", ""))
        term["term"] = surface
        if "start" not in term or "end" not in term:
            first = source_text.find(surface) if isinstance(surface, str) and surface else -1
            if first >= 0 and source_text.find(surface, first + len(surface)) < 0:
                term["start"], term["end"] = first, first + len(surface)
        result.append(term)
    return result


def _qualifier_record(qualifier, reference, index):
    if not isinstance(qualifier, dict):
        return None
    text = qualifier.get("text", qualifier.get("note_text"))
    if not isinstance(text, str) or not text:
        return None
    identifier = qualifier.get("id", qualifier.get("note_id"))
    identifier = str(identifier) if identifier is not None else f"{reference}:q{index}"
    return identifier, {"text": text}


def build_translation_input(text, language, catalogue, rules=""):
    """Project a strict field whitelist; qualifiers must be explicitly attached.

    The rules parameter is accepted for interface symmetry. User instructions
    belong in a separate instruction message, never inside lexical data.
    """
    allowed = supplied_references(catalogue)
    meanings, qualifiers = {}, {}
    for block in catalogue.get("blocks", []):
        reference = block["reference"]
        if reference not in allowed or reference in meanings:
            continue
        meaning = {
            "headword": block.get("headword", ""),
            "source": block.get("lexicon_slug", block.get("lexicon_name", "")),
            "role": evidence_kind(block),
            "definition": block.get("definition", ""),
        }
        if reference in catalogue.get("prompt_excerpts", {}):
            meaning["excerpt"] = catalogue["prompt_excerpts"][reference]
            if block.get("explained_quote") and meaning["excerpt"]:
                meaning["explained_quote"] = True
        if meaning["role"] == "verified_inline_gloss":
            glosses = []
            for span in block.get("support_spans", []):
                start, end = span.get("start"), span.get("end")
                if type(start) is int and type(end) is int and 0 <= start < end <= len(meaning["definition"]):
                    glosses.append({"start": start, "end": end,
                                    "text": meaning["definition"][start:end]})
            if glosses:
                meaning["glosses"] = glosses
        qualifier_ids = []
        for index, qualifier in enumerate(block.get("qualifiers", []), 1):
            record = _qualifier_record(qualifier, reference, index)
            if record is None:
                continue
            identifier, projected = record
            if identifier in qualifiers and qualifiers[identifier] != projected:
                raise ValueError(f"Conflicting explicit qualifier records: {identifier}")
            qualifiers[identifier] = projected
            if identifier not in qualifier_ids:
                qualifier_ids.append(identifier)
        if qualifier_ids:
            meaning["qualifier_ids"] = qualifier_ids
        meanings[reference] = meaning
    terms = []
    for match in source_terms(text, catalogue):
        if match.get("has_source_span") is False or match["id"].startswith("h"):
            continue
        references, quality = [], {}
        for candidate in match.get("candidates", []):
            for reference in candidate.get("references", []):
                if reference not in meanings:
                    continue
                if reference not in references:
                    references.append(reference)
                    support = candidate.get("reference_support", {}).get(reference, {})
                    method = support.get("match_type", candidate.get("match_type", "candidate"))
                    details = {"match_type": method}
                    if support.get("vocalization_conflict", candidate.get("vocalization_conflict", False)):
                        details["vocalization_conflict"] = True
                    kind = occurrence_evidence_kind(match, reference, {"evidence_kind": meanings[reference]["role"]})
                    if kind != meanings[reference]["role"]:
                        details["evidence_kind"] = kind
                    quality[reference] = details if len(details) > 1 else method
        if references:
            terms.append({"id": match["id"], "surface": match["term"],
                          "meaning_ids": references, "match_quality": quality})
    result = {"version": INPUT_VERSION, "target_language": language,
              "terms": terms, "meanings": meanings}
    if qualifiers:
        result["qualifiers"] = qualifiers
    result["source_text"] = text
    return result


def catalogue_for_prompt(catalogue):
    """Compatibility helper exposing only the compact lexical portion."""
    projected = build_translation_input("", "", catalogue)
    return deepcopy({key: projected[key] for key in ("terms", "meanings", "qualifiers")
                     if key in projected})
