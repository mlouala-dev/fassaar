"""Align lexical quotations without treating a shared formula as an explanation."""
import re
from difflib import SequenceMatcher

from .analysis import normalize_form, token_spans, vowel_agreement

MAX_QUERIES = 24
MAX_RECORDS = 72
MAX_QUOTES = 2
_FOLD = str.maketrans("أإآٱ", "اااا")
_COMMON = frozenset("""
قال يقول النبي رسول الله صلى عليه وسلم رضي عنه عنها عنهم حدثنا اخبرنا ابن بن ابو ابي
ما لا من لم في له ان هو هي على الى كان كانت اذا كل الا به يا و ف هذا الذي له عند
بها حتى الي فيه قالوا الناس ذلك ثم فقال قد بين اللهم اني اعوذ بك اله عليكم الحمد لله
""".split())
_BREAK = re.compile(r'[.!?؟؛«»"\n]')
_CUES = {"اي", "يعني", "معناه", "تفسيره", "المراد", "اراد", "والمراد"}


def _key(word):
    return word.translate(_FOLD)


def _meaningful(word):
    return len(word) >= 3 and word not in _COMMON and word.lstrip("وف") not in _COMMON


def _tokens(text):
    result = []
    for raw, start, end in token_spans(text):
        word = normalize_form(raw)
        if not word:
            continue
        if result and result[-1][0] == "و" and text[result[-1][2]:start].isspace():
            _, start, _ = result.pop()
            word = "و"+word
        result.append((word,start,end))
    return result


def _cue(text, tokens, stop, matched):
    """Only accept a contiguous gloss, or a repeated label after a closing quote."""
    if stop >= len(tokens):
        return None
    gap = text[tokens[stop-1][2]:tokens[stop][1]]
    if len(gap)>25 or re.search(r'[.!؟?؛]',gap):
        return None
    closed = '»' in gap or '"' in gap
    i = stop
    if closed:
        for filler in ("قد","قيل"):
            if i<len(tokens) and tokens[i][0]==filler:
                i += 1
    if i+1>=len(tokens):
        return None
    word = _key(tokens[i][0])
    following = text[tokens[i][2]:tokens[i+1][1]]
    if re.search(r'[؟?!.؛«]',following):
        return None
    if word in _CUES and not (word=="اي" and "ّ" in text[tokens[i][1]:tokens[i][2]]):
        return i
    if closed and word in ("هو","وهو","هي","وهي"):
        return i
    label = word.lstrip("وف").removeprefix("ال")
    if closed and len(label)>=3 and label in matched and (
            ":" in following or tokens[i+1][0] in ("ذو","الذي","التي")):
        return i
    return None


def _stem(word):
    # Only use a stripped form for the extended alignment, never as evidence
    # for a three-word match on its own.
    if word.startswith(("وال","فال")) and len(word) >= 6:
        return word[3:]
    if word.startswith("ال") and len(word) >= 5:
        return word[2:]
    if word in {"ومن","فمن","واذا","فاذا","وكان","فكان"}:
        return word[1:]
    return word


def _find(text, source, tokens, row, variant=False):
    definition = row["definition"]
    if len(definition)>24000:
        return
    target = _tokens(definition)
    keys = [_key(t[0]) for t in target]
    original, literal = source, keys
    if variant:
        source, keys = list(map(_stem,source)), list(map(_stem,keys))
    matcher = SequenceMatcher(None,source,keys,autojunk=False)
    blocks = matcher.get_matching_blocks()[:-1]
    for j,(a,b,n) in enumerate(blocks):
        if n<3:
            continue
        # A shared suffix after a differing negation cannot attest the claim.
        negation = {"لا", "لم", "لن", "ليس", "غير", "ولا", "فلا"}
        if bool(a and original[a-1] in negation) != bool(b and literal[b-1] in negation):
            continue
        end, stop = a+n,b+n
        pairs = [(a+k,b+k) for k in range(n)]
        for x,y,z in blocks[j+1:j+2]:
            # Only bridge a single function word, never a substitution.
            if x-end>1 or y-stop>1 or z<2:
                break
            gap = original[end:x]+literal[stop:y]
            # A coordinated pair may be abbreviated to its second member.
            # Never bridge a replacement, a number, a negation or an arbitrary noun.
            longer, offset = (original,x) if x>end else (literal,y)
            coordinated = (variant and len(gap)==1 and n>=3 and z>=3
                           and gap[0].startswith("ال") and len(gap[0])>=5
                           and longer[offset].startswith("وال")
                           and not re.search(r"^(?:ال)?(?:اول|ثاني|ثالث|رابع|خامس|سادس|سابع|ثامن|تاسع|عاشر|.*(?:ون|ين))$",gap[0]))
            if not coordinated and any(w not in {"و","في","من","له","به","قد","ثم","على","الى"} for w in gap):
                break
            if x!=end and y!=stop:
                break
            pairs.extend((x+k,y+k) for k in range(z))
            end,stop=x+z,y+z
        if len(pairs)!=n and len(pairs)<5:
            continue
        matched = {source[i].lstrip("وف").removeprefix("ال") for i,_ in pairs
                   if _meaningful(source[i])}
        if len(matched)<2 or (len(pairs)==3 and len(matched)<3):
            continue
        if any(_BREAK.search(text[tokens[i][2]:tokens[i+1][1]]) for i in range(a,end-1)):
            continue
        if any(_BREAK.search(definition[target[i][2]:target[i+1][1]]) for i in range(b,stop-1)):
            continue
        cue = _cue(definition,target,stop,matched)
        if cue is None:
            continue
        if variant and (len(pairs)<5 or len(matched)<3 or
                        sum(original[i]!=literal[k] for i,k in pairs)>2):
            continue
        conflicts = [(i,k) for i,k in pairs if vowel_agreement(
            text[tokens[i][1]:tokens[i][2]], definition[target[k][1]:target[k][2]]) < 0]
        if conflicts:
            if not variant or len(conflicts)!=1 or len(pairs)<7:
                continue
            i,k = conflicts[0]
            # A vocalized alternate reading needs explicit evidence in this gloss.
            if (original[i]!=literal[k] or "أُ" not in text[tokens[i][1]:tokens[i][2]]
                or "بضم الهمزة" not in _key(normalize_form(
                        definition[target[cue][1]:target[cue][1]+420]))):
                continue
        yield dict(reference=f"m-{row['meaning_id']}",start=tokens[a][1],end=tokens[end-1][2],
                   quote_start=target[b][1],quote_end=target[stop-1][2],
                   cue_start=target[cue][1],cue=target[cue][0],
                   gloss_start=target[cue+1][1],gloss_min_end=target[cue+1][2],
                   aligned=len(pairs),exact=original[a:end]==literal[b:stop],
                   variant=variant, alternate_reading=bool(conflicts),
                   informative=len(matched))


def align(text, lookup):
    """lookup returns filtered dictionary rows for a double-quoted FTS5 query."""
    tokens = _tokens(text)
    if not 3 <= len(tokens) <= 1024:
        return []
    source = [_key(t[0]) for t in tokens]
    queries = {}
    for i in range(len(tokens)-2):
        span = tokens[i:i+3]
        if any(_BREAK.search(text[l[2]:r[1]]) for l,r in zip(span,span[1:])):
            continue
        words = [t[0] for t in span]
        quality = sum(_meaningful(w) for w in source[i:i+3])
        # Also try a few distinctive single-content anchors in longer passages.
        # They are subject to the same full alignment and gloss tests below.
        if quality < 2 and not (quality == 1 and len(tokens)>=7 and
                len(words[0])>=4 and _meaningful(_key(words[0]))):
            continue
        queries[" ".join(words)] = (quality,sum(map(len,words)))
    rows = {}
    for query in sorted(queries,key=queries.get,reverse=True)[:MAX_QUERIES]:
        for row in lookup(query):
            rows[row["meaning_id"]] = row
            if len(rows)>=MAX_RECORDS:
                break
        if len(rows)>=MAX_RECORDS:
            break
    hits = []
    for row in rows.values():
        found = list(_find(text,source,tokens,row))
        if not found and len(tokens)>=5:
            found = list(_find(text,source,tokens,row,True))
        hits.extend((hit,row) for hit in found)
    chosen = []
    for hit,row in sorted(hits,key=lambda p:(-p[0]["informative"],-p[0]["aligned"],
                                             not p[0]["exact"],p[1]["meaning_id"])):
        if any(hit["reference"]==h["reference"] or
               (hit["start"]<h["end"] and h["start"]<hit["end"]) for h,_ in chosen):
            continue
        chosen.append((hit,row))
        if len(chosen)==MAX_QUOTES:
            break
    return chosen


def excerpt(definition, hit, limit):
    """Verbatim, contiguous source only. Never supply a clipped quote alone."""
    start = hit["quote_start"]
    stop = min(len(definition),start+limit-4)
    if hit["gloss_min_end"]>stop:
        return ""
    boundary = re.search(r"[.؛!؟\n]",definition[hit["gloss_min_end"]:stop])
    if boundary:
        stop = hit["gloss_min_end"]+boundary.end()
    elif stop<len(definition):
        stop = definition.rfind(" ",hit["gloss_min_end"],stop)
        if stop<hit["gloss_min_end"]:
            return ""
    return ("… " if start else "")+definition[start:stop].strip()+(" …" if stop<len(definition) else "")
