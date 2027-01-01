"""Offline, word-level Quran quotation detection. Offsets are Unicode code points."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from itertools import chain, product
from typing import NamedTuple

WORD = re.compile(
    r"[\u0621-\u063a\u0640-\u065f\u066e-\u06d3\u06d5-\u06dc\u06df-\u06e8\u06ea-\u06ed\u08d3-\u08ff]+"
)
MARKS = re.compile(r"[\u0640\u064b-\u065f\u0670\u06d6-\u06ed\u08d3-\u08ff]")
ALEF = str.maketrans("أإآٱ", "اااا")
PREFIXES = frozenset("وفبلك")
BRACE = re.compile(r"[{}﴿﴾﹛﹜｛｝]")
OPEN = "{﴿﹛｛"
CLOSE = "}﴾﹜｝"
BOUNDARY_SPACE = re.compile(r"[\s\u061c\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
CUE = re.compile(
    r"(?:قال الله(?: عز وجل| تعالي| تعالى)?|قوله تعالى|يقول الله|تلا|وقرا|فقرا|انزل الله)$"
)


class Token(NamedTuple):
    word: str
    start: int
    end: int


def beside_marker(text, offset, direction, allowed):
    pos = offset - 1 if direction < 0 else offset
    while 0 <= pos < len(text) and BOUNDARY_SPACE.fullmatch(text[pos]):
        pos += direction
    return 0 <= pos < len(text) and text[pos] in allowed


@lru_cache(maxsize=65536)
def normalize(word):
    # Uthmani ءَامَنُوا and modern آمَنُوا also occur with decomposed maddah.
    # Do not delete ordinary internal alifs (قال and قل are distinct).
    return MARKS.sub("", word).replace("ءا", "ا").replace("أا", "ا").translate(ALEF)


def dagger_spellings(raw):
    # Expand only attested superscript alifs. A mark over alif maqsura
    # (علىٰ) does not introduce another letter.
    parts = raw.replace("ىٰ", "ى").split("ٰ")
    if 1 < len(parts) <= 4:
        for choices in product(("", "ا"), repeat=len(parts) - 1):
            yield normalize(
                parts[0] + "".join(a + b for a, b in zip(choices, parts[1:], strict=True))
            )


def tokenize(text, offset=0):
    prefix = ""
    start = end = 0
    for m in WORD.finditer(text):
        word = normalize(m[0])
        if not word:
            continue
        if prefix and not text[end : m.start()].isspace():
            yield Token(prefix, offset + start, offset + end)
            prefix = ""
        if not prefix:
            start = m.start()
        # Detached clitics can stack, e.g. وَ بِ الْآخِرَةِ. Preserve the
        # original word span, including any intervening spaces.
        if word in PREFIXES and (not prefix or prefix in ("و", "ف") and word in ("ب", "ل", "ك")):
            prefix += word
            end = m.end()
            continue
        if prefix.endswith("ل") and m[0].startswith(("ال", "ٱل")):
            word = word[1:]
        yield Token(prefix + word, offset + start, offset + m.end())
        prefix = ""
    if prefix:
        yield Token(prefix, offset + start, offset + end)


def regions(text, kind, labels, starts, ends, scope):
    if kind == "hadith" and scope == "whole":
        return [(0, len(text))]
    if not any(t > 0 for t in labels):
        return [(0, len(text))] if kind != "hadith" else []
    return [
        (s, e)
        for t, s, e in zip(labels, starts, ends, strict=True)
        if t == 3 and 0 <= s < e <= len(text)
    ]


@dataclass(frozen=True)
class Alignment:
    score: int
    pairs: tuple[tuple[int | None, int | None], ...]


def smith_waterman(a, b, gap_open=6, gap_extend=1, *, anchored=False):
    """Local Gotoh alignment. A gap of k words costs open + (k-1)*extend.

    With anchored=True, extend an existing exact run from (0, 0). The end
    remains free but the path cannot restart at a different nearby quotation.
    """
    n = len(b) + 1
    prev = [0] * n
    floor = float("-inf") if anchored else 0
    if anchored:
        prev[1:] = [-gap_open - j * gap_extend for j in range(len(b))]
    initial = floor if anchored else -gap_open
    vertical = [initial] * n
    trace = [bytearray(n) for _ in range(len(a) + 1)]
    best = row = col = 0
    for i, x in enumerate(a, 1):
        curr = [0] * n
        if anchored:
            curr[0] = -gap_open - (i - 1) * gap_extend
        horizontal = initial
        for j, y in enumerate(b, 1):
            up = vertical[j] - gap_extend
            left = horizontal - gap_extend
            vertical[j] = max(prev[j] - gap_open, up)
            horizontal = max(curr[j - 1] - gap_open, left)
            diag = prev[j - 1] + (5 if x == y else -5)
            h = curr[j] = max(floor, diag, vertical[j], horizontal)
            direction = 1 if h == diag else 2 if h == vertical[j] else 3
            if not h and not anchored:
                direction = 0
            # Retain gap predecessors even when the best local path is diagonal.
            trace[i][j] = (
                direction | (4 if vertical[j] == up else 0) | (8 if horizontal == left else 0)
            )
            if h > best:
                best, row, col = h, i, j
        prev = curr
    path = []
    state = 0
    while row and col:
        flags = trace[row][col]
        step = state or (flags & 3)
        if not step:
            break
        if step == 1:
            row -= 1
            col -= 1
            path.append((row, col))
        elif step == 2:
            row -= 1
            path.append((row, None))
            state = 2 if flags & 4 else 0
        else:
            col -= 1
            path.append((None, col))
            state = 3 if flags & 8 else 0
    if anchored:
        path.extend((x, None) for x in reversed(range(row)))
        path.extend((None, y) for y in reversed(range(col)))
    return Alignment(best, tuple(reversed(path)))


def evidence_confidence(count, columns, complete, bonus):
    """Ordinal evidence for a quotation. Zero means it failed the scanner thresholds."""
    confidence = min(count, 8) * 10 + 10 * complete + bonus
    if count != columns:
        confidence = min(69, confidence - 5 * (columns - count))
    if (count < 3 and not bonus) or confidence < 40 or count / columns < 0.65:
        return 0
    return min(100, confidence)


def explain_evidence(count, columns, complete, cue, marked, adjacent=False, standalone=False):
    """Itemize the original evidence for display without changing selection."""
    items = [dict(id="words", label="Matching words", points=10 * min(count, 8))]
    for key, label, points, enabled in (
        ("complete", "Complete reference", 10, complete),
        ("cue", "Introductory cue", 25, cue),
        ("quotes", "Quotation boundary", 40, marked),
        ("standalone", "Entire input", 40, standalone and not marked),
        ("adjacent", "Adjacent verse", 25, adjacent),
        ("edits", "Unmatched columns", -5 * (columns - count), columns != count),
    ):
        if enabled:
            items.append(dict(id=key, label=label, points=points))
    limit = 69 if columns != count else 100
    excess = sum(row["points"] for row in items) - limit
    if excess > 0:
        items.append(dict(id="limit", label=f"Confidence cap at {limit}", points=-excess))
    return items


def select_hits(candidates, all_overlaps=False, *, reserved=()):
    """Keep the strongest non-overlapping spans, respecting any already assigned ranges."""
    if all_overlaps:
        return sorted(chain(reserved, candidates), key=lambda h: (h["start"], -h["score"]))
    starts = []
    chosen = []
    ranked = sorted(candidates, key=lambda h: (-h["score"], -h["confidence"], h["start"]))
    for hit in chain(reserved, ranked):
        n = bisect_left(starts, hit["start"])
        if (n and chosen[n - 1]["end"] > hit["start"]) or (
            n < len(starts) and starts[n] < hit["end"]
        ):
            continue
        starts.insert(n, hit["start"])
        chosen.insert(n, hit)
    return chosen


def verse_tokens(surah, ayah, text):
    """Keep offsets in the original Tanzil line, skipping an unnumbered basmala."""
    tokens = list(tokenize(text))
    if ayah == 1 and surah not in (1, 9) and [t.word for t in tokens[:2]] == ["بسم", "الله"]:
        return tokens[4:]
    return tokens


class QuranIndex:
    def __init__(self, verses):
        self.verses = {}
        self.index = defaultdict(list)
        self.short = defaultdict(list)
        spellings = defaultdict(set)
        dagger_forms = defaultdict(set)
        vocabulary = set()
        for edition, surah, ayah, text in verses:
            tokens = verse_tokens(surah, ayah, text)
            key = edition, surah, ayah
            simple = self.verses.get(("simple-clean", surah, ayah))
            for i, token in enumerate(tokens):
                raw = text[token.start : token.end]
                if "ٰ" in raw:
                    variants = tuple(dagger_spellings(raw))
                    if not variants:
                        continue
                    # The parallel edition tells us which alifs are written.
                    # Never infer this by removing an arbitrary plain alif.
                    canonical = token.word
                    if simple and len(simple[2]) == len(tokens) and simple[2][i] in variants:
                        canonical = simple[2][i]
                        tokens[i] = Token(canonical, token.start, token.end)
                    dagger_forms[variants].add(canonical)
                    for spelling in variants:
                        spellings[spelling].add(canonical)
            words = tuple(t.word for t in tokens)
            vocabulary.update(words)
            if not words:
                raise ValueError(f"Empty verse {key}")
            self.verses[key] = (text, tokens, words)
            if edition == "uthmani" and simple and simple[2] == words:
                continue
            if len(words) < 3:
                self.short[words].append(key)
            for i in range(len(words) - 2):
                self.index[words[i : i + 3]].append((key, i))
        # Prefer actual words in either edition over generated spellings.
        self.aliases = {
            word: next(iter(values))
            for word, values in spellings.items()
            if word not in vocabulary and len(values) == 1
        }
        self.vocabulary = vocabulary
        self.dagger_forms = {
            forms: next(iter(values)) for forms, values in dagger_forms.items() if len(values) == 1
        }

    def source_tokens(self, text, offset=0):
        has_dagger = "ٰ" in text
        for t in tokenize(text, offset):
            alias = self.aliases.get(t.word)
            if has_dagger:
                raw = text[t.start - offset : t.end - offset]
                if "ٰ" in raw:
                    variants = tuple(dagger_spellings("".join(raw.split())))
                    if variants in self.dagger_forms:
                        alias = self.dagger_forms[variants]
                    elif t.word not in self.vocabulary:
                        known = set(variants).intersection(self.vocabulary)
                        if len(known) == 1:
                            alias = known.pop()
            yield Token(alias, t.start, t.end) if alias else t

    def seeds(self, words):
        for i in range(len(words)):
            for size in (1, 2):
                if i + size <= len(words):
                    for key in self.short.get(words[i : i + size], ()):
                        yield key, i, 0, size
            for key, j in self.index.get(words[i : i + 3], ()):
                ref = self.verses[key][2]
                # Only the first trigram of each maximal exact run.
                if i and j and words[i - 1] == ref[j - 1]:
                    continue
                size = 3
                while (
                    i + size < len(words)
                    and j + size < len(ref)
                    and words[i + size] == ref[j + size]
                ):
                    size += 1
                yield key, i, j, size

    def detect(self, text, start=0, end=None, *, all_overlaps=False, explain=False):
        end = len(text) if end is None else end
        marks = list(BRACE.finditer(text, start, end))
        # Several books store the visual RTL order } ... { in the source.
        # Use the first pair to determine orientation, keeping narration
        # outside the pair separate even during local alignment.
        opening, closing = OPEN, CLOSE
        if len(marks) >= 2 and marks[0][0] in CLOSE and marks[1][0] in OPEN:
            opening, closing = CLOSE, OPEN
        hits = []
        left = start
        for mark in marks:
            hits.extend(
                self._detect_region(
                    text, left, mark.start(), opening, closing, start, all_overlaps, explain
                )
            )
            left = mark.end()
        hits.extend(
            self._detect_region(text, left, end, opening, closing, start, all_overlaps, explain)
        )
        return hits

    def _detect_region(
        self, text, start, end, opening, closing, scope_start, all_overlaps, explain
    ):
        tokens = list(self.source_tokens(text[start:end], start))
        words = tuple(t.word for t in tokens)
        groups = {}
        for key, i, j, size in self.seeds(words):
            edition, surah, ayah = key
            ref = self.verses[key][2]
            pairs = tuple((i + k, j + k) for k in range(size))
            score = 5 * size
            if size < 7 and size < len(ref):
                # Limit quadratic work to the vicinity of this seed.
                lo, left = max(0, i - 15), max(0, j - 15)
                aligned = smith_waterman(words[lo : i + size + 15], ref[left : j + size + 15])
                path = tuple(
                    (None if x is None else x + lo, None if y is None else y + left)
                    for x, y in aligned.pairs
                )
                if aligned.score > score and (i, j) in path:
                    pairs, score = path, aligned.score
            same = [
                (x, y) for x, y in pairs if x is not None and y is not None and words[x] == ref[y]
            ]
            count = len(same)
            exact = count == len(pairs)
            first, last = same[0][0], same[-1][0]
            marked = (first == 0 and beside_marker(text, tokens[first].start, -1, opening)) or (
                last == len(tokens) - 1 and beside_marker(text, tokens[last].end, 1, closing)
            )
            cue = bool(CUE.search(" ".join(words[max(0, first - 5) : first])))
            if not first and start > scope_start and marked:
                context = tokenize(text[max(scope_start, start - 90) : start - 1])
                cue = bool(CUE.search(" ".join(t.word for t in context)))
            complete = exact and count == len(ref)
            # A second short verse need not repeat the introductory cue.
            adjacent = False
            if complete and count < 4:
                previous = self.verses.get((edition, surah, ayah - 1))
                if previous:
                    prior = previous[2]
                    adjacent = first >= len(prior) and words[first - len(prior) : first] == prior
            confidence = evidence_confidence(
                count, len(pairs), complete, 25 * cue + 40 * marked + 25 * adjacent
            )
            if not confidence:
                continue
            segments = []
            prev = -2
            for x, _ in same:
                if x != prev + 1:
                    segments.append([tokens[x].start, tokens[x].end])
                else:
                    segments[-1][1] = tokens[x].end
                prev = x
            ref_start, ref_end = same[0][1] + 1, same[-1][1] + 1
            identity = (
                tokens[first].start,
                tokens[last].end,
                score,
                exact,
                tuple(map(tuple, segments)),
            )
            item = groups.setdefault(
                identity,
                dict(
                    start=identity[0],
                    end=identity[1],
                    score=score,
                    segments=segments,
                    exact=exact,
                    confidence=0,
                    refs={},
                    cue=cue,
                    marked=marked,
                ),
            )
            if explain and confidence > item["confidence"]:
                item["breakdown"] = explain_evidence(
                    count, len(pairs), complete, cue, marked, adjacent
                )
            item["confidence"] = max(item["confidence"], confidence)
            item["refs"].setdefault(
                (surah, ayah),
                dict(
                    edition=edition,
                    surah=surah,
                    ayah=ayah,
                    first=ref_start,
                    last=ref_end,
                    complete=complete,
                    matched=[y + 1 for _, y in same],
                ),
            )
        chosen = select_hits(groups.values(), all_overlaps)
        for hit in chosen:
            hit["refs"] = list(hit["refs"].values())
            hit["status"] = (
                "auto" if hit["confidence"] >= 70 and len(hit["refs"]) == 1 else "pending"
            )
        return chosen
