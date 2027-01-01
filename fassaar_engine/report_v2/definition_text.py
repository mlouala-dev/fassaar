"""Recover a sentence split across archived rows without editing the lexicon."""

import re

from .analysis import normalize_form


_LINE_BREAK = re.compile(r"[ \t]*(?:\r\n?|\n)[ \t]*")
# In al-Mufradat a single sentence can enumerate many independent citations.
# Keep the verse reference and its explanation, without taking the next example.
_CONTINUATION_END = re.compile(
    r"""(?:[!?؟؛;۔]|(?<!\.)\.(?!\.))["'»”)\]}]*"""
    r"|\[[^\[\]/\r\n]+/[ \t]*\d+[^\]\r\n]*\](?=[ \t]*،(?![ \t]*أي\b))"
    r"|(?=،[ \t]*(?:و(?:قال|قوله|منه|في الحديث)\b|[وف]?ال[\u0621-\u065f]+[ \t]*[:：]))"
)
_NEW_PASSAGE = re.compile(
    r"^(?:\([سهـ]\)\s|[وف]?(?:في (?:بعض )?حديث|في الحديث|منه حديث|منه الحديث)\b)"
)
_LABEL = re.compile(r"^(\w+)\s*[:：]")


def starts_entry(line: str) -> bool:
    """Keep explanatory introductions such as أي: attached to their text."""
    opening = normalize_form(line)
    if _NEW_PASSAGE.match(opening):
        return True
    label = _LABEL.match(opening)
    return bool(label and label[1] not in {"أي", "أى", "يعني", "وهو", "وهي", "وذلك"})


def complete_definition(meaning: str, article: str) -> str:
    """Return a literal article slice, only extending an unambiguous row end."""
    if not article or not meaning.strip() or meaning.endswith(("\n", "\r")):
        return meaning
    if meaning.rstrip(" \t/\"'»”)]}").endswith((".", "!", "?", "؟", "؛", ";", "۔")):
        return meaning
    start = article.find(meaning)
    if start < 0 or article.find(meaning, start + 1) >= 0:
        return meaning
    end = start + len(meaning)
    while separator := _LINE_BREAK.match(article, end):
        next_break = _LINE_BREAK.search(article, separator.end())
        line_end = next_break.start() if next_break else len(article)
        line = article[separator.end():line_end]
        if not line or starts_entry(line):
            break
        stop = _CONTINUATION_END.search(line)
        if stop:
            if stop.end():
                end = separator.end() + stop.end()
            break
        end = line_end
    continuation = article[start + len(meaning):end]
    return article[start:end] if any(c.isalpha() for c in continuation) else meaning
