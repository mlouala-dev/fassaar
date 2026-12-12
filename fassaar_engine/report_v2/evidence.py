"""Deterministically restore public evidence to exact original text spans.

Normalization is used only to locate a source span. Returned words and quotations
always come from the original input, never from normalized or generated text.
"""

from __future__ import annotations

import unicodedata

from .lexicon import _forms, normalize


_TYPOGRAPHY = str.maketrans({
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "ʼ": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "−": "-",
})
_WRAPPERS = {'"': '"', "'": "'", "“": "”", "‘": "’", "«": "»", "‹": "›"}
_ORTHOGRAPHIC_MARKS = frozenset("\u0653\u0654\u0655")  # maddah and combining hamza


def _mapped(text: str, mode: str) -> tuple[str, list[tuple[int, int]]]:
    """Normalize combining clusters while retaining their original offsets."""
    result: list[str] = []
    offsets: list[tuple[int, int]] = []
    index = 0
    while index < len(text):
        start = index
        index += 1
        while index < len(text) and unicodedata.category(text[index]).startswith("M"):
            index += 1
        cluster = unicodedata.normalize("NFC" if mode == "nfc" else "NFKC", text[start:index])
        if mode != "nfc":
            # NFC composition above preserves hamza (ا + ◌ٔ -> أ) before
            # removing vocalization. Do not use NFKD, which would erase it.
            cluster = "".join(char for char in cluster if char != "ـ" and (
                unicodedata.category(char) not in ("Mn", "Me") or char in _ORTHOGRAPHIC_MARKS))
        if mode == "quote":
            cluster = cluster.translate(_TYPOGRAPHY).casefold()
        for char in cluster:
            if char.isspace():
                if result and result[-1] == " ":
                    offsets[-1] = (offsets[-1][0], index)
                    continue
                char = " "
            result.append(char)
            offsets.append((start, index))
    while result and result[0] == " ":
        result.pop(0)
        offsets.pop(0)
    while result and result[-1] == " ":
        result.pop()
        offsets.pop()
    return "".join(result), offsets


def _word_character(char: str) -> bool:
    return char == "_" or char.isalnum() or unicodedata.category(char).startswith("M")


def _original_matches(claim: str, original: str, mode: str, *, boundary: bool) -> set[str]:
    needle, _ = _mapped(claim, mode)
    haystack, offsets = _mapped(original, mode)
    if not needle:
        return set()
    excerpts = set()
    start = haystack.find(needle)
    while start >= 0:
        end = start + len(needle)
        boundary_ok = not boundary or (
            (start == 0 or not _word_character(haystack[start - 1])) and
            (end == len(haystack) or not _word_character(haystack[end]))
        )
        if boundary_ok:
            excerpt = original[offsets[start][0]:offsets[end - 1][1]]
            # Never return a whole ligature/ß when only one character of its
            # normalized expansion matched the claim.
            if _mapped(excerpt, mode)[0] == needle:
                excerpts.add(excerpt)
        start = haystack.find(needle, start + 1)
    return excerpts


def _claim_variants(claim: str) -> list[str]:
    claim = claim.strip()
    result = [claim]
    if len(claim) >= 2 and _WRAPPERS.get(claim[0]) == claim[-1]:
        result.append(claim[1:-1].strip())
    return list(dict.fromkeys(result))


def canonical_quote(claim: str, definition: str) -> str | None:
    """Restore an exact contiguous excerpt, or None when evidence is ambiguous.

    Fallback folds typography, case, harakat and compatibility forms. It never
    joins excerpts around ellipses, alters words, or performs fuzzy matching.
    """
    if not claim.strip():
        return ""
    variants = _claim_variants(claim)
    for variant in variants:
        # Even an exact Python substring may cut an original combining cluster
        # (e.g. bare ا inside decomposed أ). Verify the mapped span too.
        if variant and variant in _original_matches(variant, definition, "nfc", boundary=False):
            return variant
    for mode in ("nfc", "quote"):
        excerpts = set()
        for variant in variants:
            excerpts.update(_original_matches(variant, definition, mode, boundary=False))
        if len(excerpts) == 1:
            return excerpts.pop()
        if excerpts:
            return None
    return None


def resolve_source_word(claim: str, source_text: str, catalogue: dict,
                        references: list[str]) -> str | None:
    """Restore source spelling or a uniquely catalogue-supported surface form."""
    if not claim.strip():
        return None
    for mode in ("nfc", "source"):
        excerpts = _original_matches(claim, source_text, mode, boundary=True)
        if len(excerpts) == 1:
            return excerpts.pop()
        if excerpts:
            return None

    cited = set(references)
    if not cited:
        return None
    claimed_forms = {form for form, _ in _forms(claim)}
    claimed_forms.add(normalize(claim))
    surfaces = set()
    for match in catalogue.get("matches", []):
        if match.get("origin") not in ("surface", "phrase"):
            continue
        compatible = False
        for candidate in match.get("candidates", []):
            if not cited.intersection(candidate.get("references", [])):
                continue
            keys = {normalize(candidate.get(field, ""))
                    for field in ("headword", "matched_form")}
            keys.discard("")
            if claimed_forms.intersection(keys):
                compatible = True
                break
        if not compatible:
            continue
        term = match.get("term", "")
        # Match records for surface/phrase terms retain exact original spelling.
        # Verify it again instead of trusting synthetic/injected catalogue data.
        surfaces.update(_original_matches(term, source_text, "nfc", boundary=True))
    return surfaces.pop() if len(surfaces) == 1 else None
