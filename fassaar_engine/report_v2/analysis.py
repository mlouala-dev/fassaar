"""Bounded Arabic search hypotheses with original, occurrence-level offsets.

This is deliberately not a general Arabic lemmatizer.  Generated forms remain
hypotheses; only independently supported segmentation may supply frequency keys.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left

from .segmentation import segment


MAX_HYPOTHESES = 4
_BOUNDARIES = frozenset("\n\r.!?؛;،,:؟\"«»")
_LEXICAL_ARTICLE_FORMS = frozenset({"الله", "اللهم"})


def normalize_form(text: str) -> str:
    return " ".join("".join(
        char for char in unicodedata.normalize("NFKC", text)
        if unicodedata.category(char) not in ("Mn", "Me") and char != "ـ"
    ).split())


def token_spans(text: str) -> list[tuple[str, int, int]]:
    result, start = [], None
    for index, char in enumerate(text + " "):
        if unicodedata.category(char)[0] in ("L", "M") or char == "ـ":
            if start is None:
                start = index
        elif start is not None:
            result.append((text[start:index], start, index))
            start = None
    return result


def _context(text: str, start: int, end: int) -> tuple[int, str]:
    left = start
    while left and text[left - 1] not in _BOUNDARIES:
        left -= 1
    right = end
    while right < len(text) and text[right] not in _BOUNDARIES:
        right += 1
    clause_id = sum(char in _BOUNDARIES for char in text[:left]) + 1
    return clause_id, text[left:right].strip()


def search_hypotheses(surface: str, known_forms: set[str] | None = None) -> list[dict]:
    """Return at most four labeled candidates, never blindly stripping lam/alif."""
    base = normalize_form(surface)
    result = [{"form": base, "method": "normalized", "confidence": "trusted",
               "transformations": []}]

    def add(form, method, confidence="uncertain", *, require_known=False):
        if (not form or len(form) < 2 or any(row["form"] == form for row in result)
                or len(result) >= MAX_HYPOTHESES):
            return
        if require_known and known_forms is not None and form not in known_forms:
            return
        result.append({"form": form, "method": method, "confidence": confidence,
                       "transformations": [method]})

    if base in _LEXICAL_ARTICLE_FORMS:
        return result
    if base in {prefix + word for prefix in ("و","ف","ب","ك") for word in _LEXICAL_ARTICLE_FORMS} or base == "لله":
        add("الله" if base == "لله" else base[1:],"proper_name_clitic","trusted")
        return result

    # The article can be detached without pretending a broken plural is singular.
    if base.startswith("ال") and len(base) > 3 and base not in _LEXICAL_ARTICLE_FORMS:
        add(base[2:], "article_variant", "trusted")
    for prefix in ("وال", "فال", "بال", "كال", "لل"):
        if base.startswith(prefix) and len(base) - len(prefix) >= 2:
            add(base[len(prefix):], "clitic_article_candidate", "trusted",
                require_known=True)
    # Conjunctions are less destructive than prepositions.  Do not strip lexical
    # lam from لومة/لائم or from الله. Other single-letter prepositions require
    # an attached definite article above, or an external verified segmentation.
    if base[:1] in ("و", "ف") and len(base) >= 4:
        remainder = base[1:]
        if remainder in (known_forms or set()) or remainder[:1] in "ينأت":
            add(remainder, "conjunction_candidate", "trusted")
        if remainder.startswith("ال") and len(remainder) > 3:
            add(remainder[2:], "clitic_article_candidate", "trusted",
                require_known=True)

    # Weak-final doubled plural imperative, e.g. أَدُّوا -> أَدّى. This remains
    # a morphological hypothesis, even when the proposed headword exists.
    marked = unicodedata.normalize("NFKC", surface)
    for row in result[:]:
        form = row["form"]
        if form.endswith("وا") and len(form) >= 4:
            proposed = form[:-2] + "ى"
            if "ّ" in marked and proposed in (known_forms or set()):
                add(proposed, "weak_final_plural_verb_hypothesis")
            elif proposed in (known_forms or set()):
                add(proposed, "unvocalized_weak_final_verb_hypothesis")

    # Only positive tanwin evidence licenses removal of accusative alif.
    if base.endswith("ا") and ("ًا" in marked or "اً" in marked):
        add(base[:-1], "accusative_alif_candidate", require_known=True)
    if len(result) < MAX_HYPOTHESES:
        for candidate in segment(base, surface, known_forms):
            if not any(row["form"] == candidate["form"] for row in result):
                result.append(candidate)
                if len(result) == MAX_HYPOTHESES:
                    break
    return result


def vowel_agreement(surface: str, headword: str) -> int:
    """Compare explicit internal vowels after a credible attached prefix.

    Unmarked letters do not establish a conflict, and final case vowels/tanwin
    are ignored. Shadda remains lexical, including on the final consonant.
    """
    def clusters(value):
        result = []
        for char in unicodedata.normalize("NFKC",value):
            if unicodedata.category(char) in ("Mn","Me"):
                if result:
                    result[-1][1].add(char)
            elif unicodedata.category(char).startswith("L"):
                result.append([char,set()])
        return result
    source, target = clusters(surface),clusters(headword)
    source_key = "".join(row[0] for row in source)
    target_key = "".join(row[0] for row in target)
    if not target_key:
        return 0
    prefix = ""
    if source_key != target_key:
        if not source_key.endswith(target_key):
            return 0
        prefix = source_key[:-len(target_key)]
        if prefix not in {"ال","وال","فال","بال","كال","لل","و","ف"}:
            return 0
        source = source[-len(target):]
    matches = 0
    for pos, ((letter, left), (_, right)) in enumerate(zip(source, target)):
        if not left or not right:
            continue
        # Assimilation of the definite article does not change the lemma.
        assimilated = pos == 0 and prefix.endswith("ل") and letter in "تثدذرزسشصضطظلن"
        if not assimilated:
            if ("ّ" in left) != ("ّ" in right):
                return -1
            matches += int("ّ" in left)
        if pos == len(target) - 1:
            continue
        lv, rv = left.intersection("َُِْ"), right.intersection("َُِْ")
        if lv and rv:
            if lv != rv:
                return -1
            matches += 1
    return matches


def vocalization_conflict(surface: str, headword: str) -> bool:
    return vowel_agreement(surface, headword) < 0


def analyse_occurrences(text: str, known_forms: set[str] | None = None,
                        stem_hints: list[str] | None = None, *, morphology=None) -> tuple[list[dict], list[str]]:
    occurrences = []
    boundaries = [-1] + [index for index,char in enumerate(text) if char in _BOUNDARIES] + [len(text)]
    contexts = {}
    for index, (surface, start, end) in enumerate(token_spans(text), 1):
        boundary_index = bisect_left(boundaries,start)-1
        clause_id = boundary_index+1
        left,right = boundaries[boundary_index]+1,boundaries[boundary_index+1]
        # Cache normal clauses; bound context for an unusually long unpunctuated
        # paragraph so retaining every occurrence does not use quadratic space.
        if right-left <= 600:
            if clause_id not in contexts:
                contexts[clause_id] = text[left:right].strip()
            context = contexts[clause_id]
        else:
            context = text[max(left,start-280):min(right,end+280)].strip()
        if morphology is None:
            analyses, readings = search_hypotheses(surface, known_forms), None
        else:
            analyses, readings = morphology.analyse(surface, known_forms)
        trusted = next((row for row in analyses[1:]
                        if row["confidence"] == "trusted"), analyses[0])
        occurrences.append({
            "id": f"t{index}", "term": surface, "surface": surface,
            "normalized": normalize_form(surface), "start": start, "end": end,
            "clause_id": clause_id, "context": context, "origin": "surface",
            "has_source_span": True, "analyses": analyses,
            **({"morphology": readings} if readings is not None else {}),
            "frequency_form": trusted["form"],
            "frequency_confidence": trusted["confidence"],
        })
    # Stems have no source alignment guarantee. Accept only identity hints; a
    # same-sized split alone is not proof that Java preserved token boundaries.
    unassigned = []
    hints = stem_hints or []
    for hint in hints:
        normalized = normalize_form(hint)
        aligned = [row for row in occurrences if row["normalized"] == normalized]
        if not aligned:
            unassigned.append(hint)
        else:
            for row in aligned:
                row.setdefault("stem_hints", []).append({"form": hint,
                                                        "confidence": "uncertain"})
    return occurrences, unassigned


def phrase_occurrence(text: str, words: list[dict], identifier: str) -> dict:
    start, end = words[0]["start"], words[-1]["end"]
    clause_id, context = words[0]["clause_id"],words[0]["context"]
    surface = text[start:end]
    return {"id": identifier, "term": surface, "surface": surface,
            "normalized": normalize_form(surface), "start": start, "end": end,
            "clause_id": clause_id, "context": context, "origin": "phrase",
            "has_source_span": True, "analyses": [],
            "frequency_confidence": "uncertain"}
