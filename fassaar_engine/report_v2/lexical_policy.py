"""Occurrence-level exclusions and bounded evidence review for Arabic passages."""
from .analysis import normalize_form

_BLESSINGS = tuple(tuple(s.split()) for s in (
    "صلى الله عليه وآله وسلم", "صلى الله عليه و آله و سلم",
    "صلى الله عليه و سلم", "صلى الله عليه وسلم", "رضي الله عنهما",
    "رضي الله عنهم", "رضي الله عنهن", "رضي الله عنه", "رضي الله عنها",
    "رحمه الله", "رحمها الله", "عليه السلام", "عز وجل", "سبحانه وتعالى",
    "تبارك وتعالى",
))
# NFKC expands the ligature within a single source token.
_COMPACT = normalize_form("ﷺ")
_BLESSINGS += ((_COMPACT,),)
_HEADINGS = {"باب": ("باب ما جاء في", "باب ذكر", "باب في", "باب"),
             "كتاب": ("كتاب",), "فصل": ("فصل",)}
_LABEL = {"bab": "باب", "kitab": "كتاب", "fasl": "فصل"}
_PARTICLES = frozenset("في عن و لم كل فإذا فلا إلى أن إن ثم".split())


def formula_positions(text, words, kind=None):
    """Return original token indices. Never change source text or its offsets."""
    masked = {}
    keys = tuple(w["normalized"] for w in words)
    if not keys:
        return masked

    def at(i, pattern):
        j = i + len(pattern)
        return keys[i:j] == pattern and all(
            text[words[k]["end"]:words[k+1]["start"]].isspace() for k in range(i, j-1))

    # A standalone expression may itself be the subject of a lexical query.
    for i, key in enumerate(keys):
        if i in masked:
            continue
        for pattern in _BLESSINGS:
            if key != pattern[0] or not at(i, pattern):
                continue
            start = i
            if key in ("صلى", _COMPACT):
                for title in (("رسول", "الله"), ("النبي",)):
                    if i >= len(title) and at(i-len(title), title + pattern):
                        start -= len(title)
                        break
            if start or i + len(pattern) < len(keys):
                reason = "honorific_only_fragment" if key == _COMPACT else "conventional_formula"
                masked.update(dict.fromkeys(range(start, i+len(pattern)), reason))
            break
    label = _LABEL.get(kind)
    for phrase in _HEADINGS.get(label, ()):
        tokens = tuple(phrase.split())
        if len(tokens) < len(keys) and at(0, tokens):
            masked.update(dict.fromkeys(range(len(tokens)), "heading_intro"))
            break
    return masked


def review_budget(match, text, ranks, rank, ceiling):
    """Corpus ranks are calibrated on 1..10000, unlike legacy list positions."""
    if not hasattr(ranks, "lookup") or match.get("origin") != "surface":
        return ceiling
    surface = normalize_form(match["term"])
    if surface == normalize_form(text) or match.get("heading_focus"):
        return ceiling
    if rank is None:
        return min(ceiling, 12)
    if rank <= 800 and surface in _PARTICLES:
        return 0
    if match.get("technical_context"):
        return ceiling
    # سلم in a greeting and السلم in commercial law share a corpus key.
    if surface.startswith(("ال", "وال", "فال")) and rank <= 800:
        return ceiling
    for upper, limit in ((300, 2), (800, 3), (1500, 5), (3000, 8), (5000, 12)):
        if rank <= upper:
            return min(ceiling, limit)
    return ceiling
