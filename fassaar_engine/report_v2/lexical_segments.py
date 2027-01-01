"""Segment bounded evidence windows. All offsets refer to the unmodified meaning."""
import re

from .analysis import normalize_form, token_spans


_FOLD = str.maketrans("أإآٱ", "اااا")
_INTERPRET = re.compile(
    r"^(?:و|ف)?(?:(?:هو|هي|هذا|ذلك) )?(?:كناية عن|على سبيل المجاز|تاويله|"
    r"مجاز\b|انما اراد|الحكمة (?:في|من)|فيه (?:دليل|اشارة|دلالة)|استدل به|اختلف العلماء|"
    r"معنى (?:الرواية|الحديث|قوله)|حقيقته\s*:\s*ف?ان |ردا لاعتقاد|"
    r"(?:قد )?قيل انما|قيل ان المراد|المراد (?:به )?ان |يترتب عليه|من احكامه)")
_REPORT = re.compile(r"^(?:و|ف)?(?:في (?:حديث|الحديث|قوله تعالى)|منه الحديث|قال الشاعر)\b")
_LABEL = re.compile(r"^(?:و|ف)?(?:اي|يعني|معناه|هو|هي|بمعنى|اصله)\b")
_EXAMPLE = re.compile(r"^(?:و|ف)?(?:يقال|العرب تقول|مثاله|نظيرها|نظيره|الواحدة|جمعه)\b")
_USAGE = re.compile(r"^(?:الذي|التي) (?:يعلق|تعلق|يوضع|توضع|يستعمل|تستعمل)\b")
_PUNCT = re.compile(r"[،؛.؟!\n]+")
_BLOCKED = {"QUOTATION", "INTERPRETATION"}


def _norm(s):
    return normalize_form(s).translate(_FOLD)


def _classify(raw, entry, aligned, continuation):
    value = _norm(raw)
    if _REPORT.match(value) and not re.search(r" (?:اي|يعني|معناه) ", value):
        return "QUOTATION"
    if _EXAMPLE.match(value) or _USAGE.match(value):
        return "USAGE_CONTEXT"
    named = re.match(r"^([^ :]{2,20})\s*:", value)
    lexical = 3 * bool(_LABEL.match(value)) + 3 * bool(named)
    lexical += 2 * bool(entry and entry in value.split()[:2])
    lexical += int(len(value.split()) <= 7)
    # A formula such as معناه can also introduce a paraphrase of a proposition.
    interpretation = 8 * bool(_INTERPRET.match(value))
    interpretation += 3 * bool(re.match(r"^(?:و|ف)?(?:المراد|اراد|(?:قد )?قيل معناه)\b", value))
    interpretation += 3 * bool(re.match(r"^(?:معناه|اي)\s*:?\s*ان ", value))
    interpretation += 2 * bool(aligned and len(value.split()) > 7)
    interpretation += 4 * bool(continuation and not named and not _LABEL.match(value))
    if interpretation >= 4 and interpretation > lexical:
        return "INTERPRETATION"
    if lexical >= 3 and not interpretation:
        return "LEXICAL_GLOSS"
    return "UNCERTAIN"


def segment(block, window):
    """Split only within the projection window, without rewriting dictionary prose."""
    definition = block["definition"]
    if not window:
        return []
    hit = block.get("explained_quote")
    core = window if window == definition else window.removeprefix("… ").removesuffix(" …")
    start = hit["quote_start"] if hit else definition.find(core)
    if not core or start < 0 or not definition.startswith(core, start):
        return []
    end = start + len(core)
    entry = _norm(block.get("headword", ""))
    spans = []

    def add(a, b, kind=None):
        while a < b and definition[a] in " \t\r\n،؛«»":
            a += 1
        while a < b and definition[b-1] in " \t\r\n،؛«»":
            b -= 1
        if a >= b or not any(c.isalpha() for c in definition[a:b]):
            return
        if kind is None:
            follows = bool(spans and spans[-1]["kind"] == "INTERPRETATION"
                           and not re.search(r"[.؛!؟\n]", definition[spans[-1]["end"]-1:a]))
            kind = _classify(definition[a:b], entry, bool(hit), follows)
        spans.append(dict(id=str(len(spans)+1), start=a, end=b, kind=kind))

    def prose(a, b):
        # Do not split technical definitions at arbitrary relative clauses.
        # Isolate a conventional use only after a self-contained equivalence.
        if not re.search("[ء-ي]", definition[a:b]):
            add(a, b)
            return
        cuts = {a, b}
        for mark in _PUNCT.finditer(definition, a, b):
            if mark.group()=="." and re.search(r"\b(?:i|e|fig|pl|sing|lit|etc|&c)$",definition[a:mark.start()],re.I):
                continue
            cuts.add(mark.end())
        for word, pos, _ in token_spans(definition[a:b]):
            if not pos or _norm(word) not in {"وهو", "وهي", "والمراد", "وفيه", "والحكمة",
                                               "الذي", "التي", "وقيل", "وتاويله", "وفي"}:
                continue
            i = a + pos
            tail = _norm(definition[i:min(b,i+90)])
            if _INTERPRET.match(tail) or _REPORT.match(tail) or (
                    _USAGE.match(tail) and re.search(r"(?:^|[،؛])\s*(?:هو|هي|اي) \S+ $",
                                                     _norm(definition[a:i])+" ")):
                cuts.add(i)
        boundaries = sorted(cuts)
        for left, right in zip(boundaries, boundaries[1:]):
            add(left, right)

    if hit:
        add(start, hit["quote_end"], "QUOTATION")
        # Preserve attribution such as «قد قيل معناه» when scoring the explanation.
        start = hit["quote_end"]
        while start < hit["cue_start"] and not definition[start].isalpha():
            start += 1
    for quoted in re.compile(r"«[^»]+»|“[^”]+”").finditer(definition, start, end):
        prose(start, quoted.start())
        add(quoted.start(), quoted.end(), "QUOTATION")
        start = quoted.end()
    prose(start, end)
    return spans


def choices(spans):
    has_gloss = any(s["kind"] == "LEXICAL_GLOSS" for s in spans)
    return [s for s in spans if not s.get("excluded") and s["kind"] not in _BLOCKED
            and not (has_gloss and s["kind"] == "USAGE_CONTEXT")]


def render(block, spans, selected):
    """Use only original slices in source order. Mark gaps between separate excerpts."""
    definition = block["definition"]
    kept = [s for s in choices(spans) if s["id"] in selected]
    return " … ".join(definition[s["start"]:s["end"]] for s in kept)


_FUNCTIONS = set("في وفي من ومن عن على الى او اذا واذا كل وقد قد كان كانت ان وان ثم ما لا لم هو هي الله".split())
_FILLER = re.compile(r"^(?:و|ف)?(?:انتهى|قيل|قال|انظر|راجع|وقيل|الجمع|الواحد|اي|يقال|كما تقدم|كما سبق)\W*$")


def _words(raw):
    return tuple(_norm(w) for w,_,_ in token_spans(raw))


def _grams(words, n):
    return {words[i:i+n] for i in range(len(words)-n+1)}


def refine(projection, segments, blocks, *, screening=True):
    """Local pruning and cross-dictionary evidence, scoped to a single passage.

    Never transfer a rejection from a mere shared headword or a common formula.
    Preserve IDs, offsets and full archival meanings, including excluded spans.
    """
    owners = {}
    for term in projection["terms"]:
        for ref in term["meaning_ids"]:
            owners.setdefault(ref, []).append(term)
    evidence = []
    quoted = []
    for ref, spans in segments.items():
        b = blocks[ref]
        hit = b.get("explained_quote")
        for s in spans:
            if s["kind"] != "INTERPRETATION":
                continue
            words = _words(b["definition"][s["start"]:s["end"]])
            if len(words)>=5:
                evidence.append((ref,b.get("lexicon_slug"),_grams(words,4)))
        if hit and any(s["kind"]=="INTERPRETATION" for s in spans):
            phrase = _words(b["definition"][hit["quote_start"]:hit["quote_end"]])
            quoted.append((ref,b.get("lexicon_slug"),{tuple(sorted(g)) for g in _grams(phrase,4)}))
    for ref, spans in segments.items():
        if not spans:
            continue
        b = blocks[ref]
        source = b.get("lexicon_slug")
        terms = owners.get(ref,[])
        forms = {_norm(t["surface"]) for t in terms}
        aligned = b.get("explained_quote")
        conflict = all(isinstance(q,dict) and q.get("vocalization_conflict")
                       for q in (t.get("match_quality",{}).get(ref) for t in terms))
        # A function word may itself be the translation subject.
        ordinary = forms and forms <= _FUNCTIONS and _norm(projection["source_text"]) not in forms
        raw = b["definition"]
        window = raw[spans[0]["start"]:spans[-1]["end"]]
        words = _words(window)
        grams = {tuple(sorted(g)) for g in _grams(words,4)}
        parallel = next((r for r,slug,g in quoted if slug!=source and g & grams),None)
        # Report-level commentary sometimes re-quotes a clause then changes
        # the wording of the interpretation. Demand independent structural cues.
        commentary = parallel and re.search(
            r"(?:معنى الرواية|يفصل بين الروايتين|تاويل الحديث|حقيقته\s*:\s*ف?ان |ردا لاعتقاد)",
            _norm(window))
        eligible = []
        seen = set()
        for s in choices(spans):
            value = raw[s["start"]:s["end"]]
            key = _words(value)
            if screening and (not key or _FILLER.fullmatch(_norm(value)) or key in seen):
                s["excluded"] = "duplicate_or_fragment"
            elif screening and not aligned and (ordinary or (terms and conflict)):
                s["excluded"] = "function_word" if ordinary else "incompatible_reading"
            elif commentary and not aligned and not re.match(r"^\S{2,18}:\s+",_norm(value)):
                s.update(excluded="parallel_commentary", parallel=parallel)
            elif len(key)>=5 and not aligned and (other:=next(
                    (r for r,slug,g in evidence if slug!=source and len(g & _grams(key,4))>=2),None)):
                s.update(excluded="shared_interpretation", parallel=other)
            else:
                eligible.append(s)
            seen.add(key)
        # Bound unrelated fragments without cutting a multi-segment definition.
        if screening and len(eligible)>5:
            tokens = {w.removeprefix("ال") for f in forms for w in f.split() if len(w)>=3}
            def priority(s):
                part = raw[s["start"]:s["end"]]
                overlap = any(w.removeprefix("ال") in tokens for w in _words(part))
                direct = aligned and s["start"]<=aligned["gloss_start"]<s["end"]
                return (not direct, not overlap, s["kind"]!="LEXICAL_GLOSS", s["start"])
            for s in sorted(eligible,key=priority)[5:]:
                s["excluded"] = "segment_limit"
