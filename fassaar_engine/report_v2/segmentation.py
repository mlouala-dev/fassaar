"""Bounded Arabic clitic and inflection proposals, independent of any database."""

import re
import unicodedata
from functools import lru_cache

_PRONOUNS = ("هما", "كما", "هم", "هن", "كم", "كن", "نا", "ها", "ه", "ك", "ي")
_PARTICLE_BASES = {"علي", "إلي", "الي", "لدي", "في", "عن", "من", "بين", "إيا"}
_PREPS = ("ب", "ك", "ل")
_ARTICLES = ("بال", "كال", "لل", "ال")
_VOWELS = frozenset("َُِْ")
_PREFIX_MARK = {"و": "َ", "ف": "َ", "ب": "ِ", "ك": "َ", "ل": "ِ"}


def _prefixes(base, marks):
    def compatible(i):
        vs = marks[i] & _VOWELS
        return not vs or _PREFIX_MARK[base[i]] in vs

    starts = [0]
    if base[0] in "وف" and compatible(0):
        starts.insert(0, 1)
    for i in starts:
        for article in _ARTICLES:
            if base.startswith(article, i) and (article == "ال" or compatible(i)):
                yield i + len(article), True, False
        if base[i] in _PREPS and compatible(i):
            yield i + 1, False, True
        yield i, False, False


@lru_cache(maxsize=16384)
def _splits(base, surface):
    # Keep marks aligned to the retained stem for e.g. خُلْع vs خَلْع.
    parts = re.findall(r"[ء-غف-يٱ][ً-ٰٟ]*", unicodedata.normalize("NFKC", surface).replace("ـ", ""))
    if "".join(x[0] for x in parts) != base:
        return ()
    marks = [set(x[1:]) for x in parts]
    result = []

    def offer(end, change, replacement=""):
        stem = base[start:end] + replacement
        if len(stem) < 3 or stem in ("الله", "اللهم"):
            return
        vocalized = "".join(parts[start:end]) + replacement
        result.append((stem, vocalized, base[:start], base[end:], change))

    for start, article, prep in _prefixes(base, marks):
        body = base[start:]
        if len(body) < 3:
            continue
        if article:
            if start > 2:
                offer(len(base), "article")
        elif not prep and body.endswith("وا") and len(body) >= 5:
            offer(len(base)-2, "plural_verb")
        if not article:
            for suffix in _PRONOUNS:
                if not body.endswith(suffix):
                    continue
                end = len(base)-len(suffix)
                if end-start < 3 or base[start:end] in _PARTICLE_BASES:
                    continue
                # Final ya is also lexical in many imperfect verbs and adjectives.
                if suffix == "ي" and (body[0] in "يتأن" or "ّ" in marks[-1] or "ِ" not in marks[end-1]):
                    continue
                # Final ta marbuta opens before a possessive pronoun.
                if base[end-1] == "ت" and end-start >= 4:
                    offer(end-1, "possessive_ta", "ة")
                offer(end, "pronoun")
        if (body.endswith(("ون", "ين", "ان")) and len(body) >= 5
                and (article or "َ" in marks[-1] and body.endswith(("ون", "ين"))
                     or "ِ" in marks[-1] and body.endswith(("ان", "ين")))):
            offer(len(base)-2, "number")
        if body.endswith("ات") and len(body) >= 5:
            offer(len(base)-2, "feminine_plural", "ة")
        if prep and len(body) >= 4 and (start == 2 or marks[0] & _VOWELS):
            offer(len(base), "preposition")
    return tuple(sorted(result, key=lambda x: len(x[2])))


def segment(base, surface, known):
    """Only indexed stems are searchable, except a regular Form X with a known root."""
    if not known or not 4 <= len(base) <= 48 or len(surface) > 160:
        return
    for stem, marked, prefix, suffix, change in _splits(base, surface):
        if prefix and suffix and base[:-len(suffix)] in known:
            continue
        if stem not in known:
            if not (change == "plural_verb" and len(stem) == 6 and
                    stem.startswith("است") and stem[3:] in known):
                continue
        if change != "article" and (base in known or (prefix and base[len(prefix):] in known)):
            continue
        yield dict(form=stem, method="morphological_candidate", confidence="uncertain",
                   transformations=[change], prefix=prefix, suffix=suffix,
                   vocalized_stem=marked)
