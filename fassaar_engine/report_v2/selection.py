"""Select relevant lexical evidence, then fit rare terms to a hard prompt cap.

A large context window never authorizes supplying an entire lexical family:
each occurrence gets a bounded shortlist before prompt fitting begins.
"""

from __future__ import annotations

import re
from collections import defaultdict, deque
from pathlib import Path

from .lexicon import _tokens, normalize
from .lexical_policy import review_budget
from .demand import reduce_references, semantic_reader
from .pipeline import build_messages, prompt_char_count
from .projection import (SEMANTIC_KINDS, build_translation_input,
                         evidence_kind, render_lexical_entry,
                         render_qualifier_entry, source_terms)


_MATCH_STRENGTH = {
    "explained_quote": 0,
    "exact_phrase": 0, "phrase_exact": 0, "exact": 0, "attested_phrase": 0,
    "normalized": 1, "normalized_phrase": 1, "phrase_normalized": 1,
    "attested_alias": 2, "explicit_alias": 2, "article_variant": 2,
    "explicit_plural": 2, "explicit_noun_of_unity": 2, "inline_gloss_label": 2,
    "clitic_candidate": 3, "clitic_article_candidate": 3, "preposition_hypothesis": 5,
    "clitic": 3, "conservative_clitic": 3, "conjunction_candidate": 3,
    "proper_name_clitic": 3,
    "lemma": 4, "provided_lemma": 4, "manual_lemma_hint": 4, "stem_candidate": 5,
    "morphological_candidate": 5, "alif_spelling_candidate": 6, "alias_related_entry": 6,
    "weak_final_plural_verb_hypothesis": 5, "unvocalized_weak_final_verb_hypothesis": 5,
    "accusative_alif_candidate": 6,
    "definition_phrase": 7, "phrase_attestation": 7,
    "fts_phrase": 7, "phrase_neighbor_gloss": 7,
    "definition_search": 8, "definition_text_candidate": 8, "fts": 8,
    "cross_reference_dependency": 9,
}
_INELIGIBLE_MATCHES = frozenset({
    "possible_accusative_alif_candidate", "root_family_context", "family_context",
})
_CONTEXT_STOP_WORDS = frozenset("في من على الى إلى عن ان أن إن ما لا هو هي الله و ف".split())


def load_frequency_index(path):
    if Path(path).suffix.lower() in {".sqlite", ".sqlite3", ".db"}:
        from .frequency import corpus
        return corpus(Path(path))
    ranks = {}
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    for rank, line in enumerate(lines, 1):
        key = normalize(line.strip())
        if key:
            ranks.setdefault(key, rank)
    if not ranks:
        raise ValueError("Frequency list contains no words")
    return ranks, len(lines) + 1


def _word_rank(term, ranks, supported=()):
    """Only supported conjunction/article analyses may canonicalize legacy input."""
    key = normalize(term)
    supported = set(supported)
    alternatives = []
    if key.startswith(("و", "ف")) and len(key) >= 4:
        alternatives.append(key[1:])
    if key.startswith("ال") and len(key) >= 5:
        alternatives.append(key[2:])
    if key.startswith(("وال", "فال")) and len(key) >= 6:
        alternatives.append(key[3:])
    confirmed = [(ranks[form], form) for form in alternatives
                 if form in supported and form in ranks]
    if confirmed:
        return min(confirmed)
    return (ranks[key], key) if key in ranks else (None, None)


def _term_rank(match, ranks):
    canonical = match.get("frequency_form")
    if match.get("frequency_confidence") == "trusted" and isinstance(canonical, str) and canonical:
        key = normalize(canonical)
        return ranks.get(key), key
    supported = set()
    for candidate in match.get("candidates", []):
        if candidate.get("match_type") in {"exact", "normalized", "article_variant",
                                           "clitic_candidate", "clitic_article_candidate",
                                           "attested_alias", "explicit_alias"}:
            for field in ("headword", "matched_form"):
                if candidate.get(field):
                    supported.add(normalize(candidate[field]))
    words = [word for word, _, _ in _tokens(normalize(match["term"]))]
    if len(words) <= 1:
        return _word_rank(match["term"], ranks, supported)
    key = normalize(match["term"])
    if key in ranks:
        return ranks[key], key
    parts = [_word_rank(word, ranks, supported) for word in words]
    return (None, None) if any(rank is None for rank, _ in parts) else max(parts)


def _content_words(text):
    return {normalize(word) for word, _, _ in _tokens(text)
            if len(normalize(word)) > 2 and normalize(word) not in _CONTEXT_STOP_WORDS}


def _context_forms(word):
    """Weak number and article variants for ranking only, never for equivalence."""
    for prefix in ("وال", "فال", "بال", "ال"):
        if word.startswith(prefix) and len(word)-len(prefix) >= 3:
            word = word[len(prefix):]
            break
    forms = {word}
    if word.startswith("ب") and word.endswith("ة") and len(word) >= 5:
        forms.add(word[1:])
    for form in list(forms):
        if form.endswith("ة") and len(form)>3:
            forms.add(form[:-1])
        elif form.endswith(("ين","ون")) and len(form)>5:
            forms.add(form[:-2])
    return forms


def _context_keys(text):
    return {f for word in _content_words(text) for f in _context_forms(word)}


def _reference_support(candidate, reference):
    """A matched alias/gloss may support one sense, not all senses of its entry."""
    detail = candidate.get("reference_support", {}).get(reference, {})
    result = dict(candidate)
    if "reference_support" in candidate:
        result.pop("alias_support", None)
        result.pop("vocalization_conflict", None)
    result.update(detail)
    return result


def _definition_context(block):
    if evidence_kind(block) != "verified_inline_gloss":
        return block.get("definition", "")
    definition = block.get("definition", "")
    spans = []
    for span in block.get("support_spans", []):
        if not isinstance(span, dict):
            continue
        start, end = span.get("start"), span.get("end")
        if type(start) is int and type(end) is int and 0 <= start < end <= len(definition):
            spans.append(definition[start:end])
    return " ".join(spans) if spans else definition


def _source_balanced(references, keys, by_reference):
    """Balance sources only when lexical relevance ties."""
    phases = defaultdict(lambda: defaultdict(deque))
    for reference in references:
        phases[keys[reference]][by_reference[reference].get("lexicon_slug", "")].append(reference)
    result = []
    for phase in sorted(phases):
        queues = phases[phase]
        while any(queues.values()):
            for source in queues:
                if queues[source]:
                    result.append(queues[source].popleft())
    return result


def _required_bundle(reference, by_reference, limit, reference_kinds=None):
    """Resolve explicitly indispensable targets, with cycles and size bounded."""
    result, pending, seen = [], deque([reference]), set()
    while pending:
        current = pending.popleft()
        if current in seen:
            continue
        seen.add(current)
        block = by_reference.get(current)
        kind = (reference_kinds or {}).get(current, evidence_kind(block)) if block else None
        if block is None or kind not in SEMANTIC_KINDS | {"phrase_attestation"}:
            return None
        result.append(current)
        if len(result) > limit:
            return None
        pending.extend(block.get("dependency_references", []))
        for link in block.get("references", []):
            if link.get("requires_target"):
                targets = link.get("target_references", [])
                if not targets:
                    return None
                pending.extend(targets)
    return result


def _repeated_gloss(ref, ordered, blocks, kinds, form):
    """Suppress a repeated verbatim gloss in this prompt only. Do not equate articles."""
    if kinds[ref] != "verified_inline_gloss":
        return False
    block = blocks[ref]
    for span in block.get("support_spans", []):
        if span.get("normalized_label") != form:
            continue
        text = block["definition"][span["start"]:span["end"]]
        _, colon, gloss = text.partition(":")
        if not colon:
            continue
        sentence = gloss.strip().partition(".")[0].strip()
        if sentence and any(kinds[r] == "lexical_definition" and
                            blocks[r]["definition"].strip().rstrip(".") == sentence
                            for r in ordered):
            return True
    return False


def _priority_groups(catalogue, text, ranks, unknown_rank, meanings_per_term,
                     *, semantic_db=None, requested=None, screening=False):
    by_reference = {block["reference"]: block for block in catalogue.get("blocks", [])}
    definition_words = {}
    matches = source_terms(text, catalogue)
    # Standalone older callers may lack matches. Do not create orphan groups
    # when actual matches exist: rejected root context could otherwise reenter.
    if not matches:
        by_word = {}
        for block in by_reference.values():
            term = block.get("headword", block["reference"])
            match = by_word.setdefault(term, {"id": f"t{len(by_word) + 1}", "term": term,
                                              "origin": "reference", "candidates": []})
            match["candidates"].append({"entry_id": block.get("entry_id"),
                                        "headword": term, "match_type": "normalized",
                                        "matched_form": term, "references": [block["reference"]]})
        matches = list(by_word.values())
    groups = []
    for position, match in enumerate(matches):
        rank, frequency_match = _term_rank(match, ranks)
        context = _context_keys(match.get("context", "")) - _context_keys(match["term"])
        keys, direct, diagnostic_refs, reference_kinds, chosen_candidates = {}, [], set(), {}, {}
        evidence = {}
        candidates = sorted(enumerate(match.get("candidates", [])), key=lambda item: (
            not any(_reference_support(item[1], ref).get("evidence_kind", evidence_kind(by_reference[ref])) in SEMANTIC_KINDS
                    for ref in item[1].get("references", []) if ref in by_reference),
            bool(item[1].get("vocalization_conflict")),
            _MATCH_STRENGTH.get(item[1].get("match_type"), 10), item[0]))[:24]
        for candidate_index, candidate in candidates:
            for reference in candidate.get("references", []):
                block = by_reference.get(reference)
                if block is None:
                    continue
                detail = _reference_support(candidate, reference)
                match_type = detail.get("match_type", "candidate")
                kind = detail.get("evidence_kind", evidence_kind(block))
                diagnostic_refs.add(reference)
                for link in block.get("references", []):
                    diagnostic_refs.update(target for target in link.get("target_references", [])
                                           if target in by_reference)
                if match_type in _INELIGIBLE_MATCHES:
                    continue
                if kind not in SEMANTIC_KINDS | {"phrase_attestation"}:
                    continue
                if reference not in definition_words:
                    definition_words[reference] = _context_keys(_definition_context(block))
                overlap = len(context.intersection(definition_words[reference]))
                form = normalize(detail.get("matched_form") or match["term"])
                unrelated_label = (kind == "verified_inline_gloss" and block.get("support_spans")
                                   and not any(s.get("normalized_label") == form
                                               for s in block["support_spans"]))
                # Explanatory sentences can precede a different inline gloss in
                # the same dictionary record. Prefer explicit naming evidence.
                opening = normalize(block.get("definition","")[:180])
                naming = ("سمي " in opening and form in opening and "لأنه" in opening)
                alias = detail.get("alias_support") or {}
                alias_support = bool(alias and alias.get("meaning_id") == block.get("meaning_id"))
                relevance = (kind not in SEMANTIC_KINDS,
                             bool(detail.get("vocalization_conflict")),
                             -detail.get("vowel_agreement", 0), not detail.get("direct_headword", False),
                             not alias_support, bool(unrelated_label), match_type != "normalized",
                             -min(2,overlap),
                             not naming, _MATCH_STRENGTH.get(match_type, 10))
                if reference not in keys or relevance < keys[reference]:
                    if reference not in keys:
                        direct.append(reference)
                    keys[reference] = relevance
                    evidence[reference] = (overlap, naming, match_type)
                    reference_kinds[reference] = kind
                    chosen_candidates[reference] = candidate_index
        # Bound local inference to plausible alternatives for this occurrence.
        # Keep spare candidates so a duplicate can be replaced before capping.
        ordered = _source_balanced(direct, keys, by_reference)
        quote = match.get("explained_quote", {}).get("reference")
        if quote in ordered:
            ordered.remove(quote)
            ordered.insert(0, quote)
        cap = min(3, meanings_per_term)
        # A bounded review pool is independent of the final translation quota.
        ceiling = 15 if screening or requested is not None else 2 * cap
        review_limit = review_budget(match, text, ranks, rank, ceiling)
        # A rare explanatory quotation can still support a common word.
        if 0 < review_limit < ceiling:
            explicit = [ref for ref in ordered if any(
                span.get("explains_occurrence") for span in by_reference[ref].get("support_spans", []))]
            if explicit:
                ordered = explicit + [ref for ref in ordered if ref not in explicit]
                review_limit = min(ceiling, max(review_limit, len(explicit)+2))
        ordered = [ref for ref in ordered
                   if _required_bundle(ref, by_reference, cap, reference_kinds)][:review_limit]
        ordered = [r for r in ordered if not _repeated_gloss(
            r, ordered, by_reference, reference_kinds, normalize(match.get("frequency_form") or match["term"]))]
        duplicates = {}
        if semantic_db is not None:
            ordered, duplicates = reduce_references(
                semantic_db, ordered, by_reference, reference_kinds, requested)
        ambiguity = sum(reference_kinds[ref] in SEMANTIC_KINDS and not keys[ref][1]
                        for ref in ordered)
        # A third sense needs rarity or at least three contextual matches.
        # Required targets are part of the same decision and stay together.
        grounded = sum(evidence[ref][0] > 0 for ref in ordered)
        if ordered and rank is not None and rank < unknown_rank / 4 and grounded < 3:
            required = _required_bundle(ordered[0], by_reference, cap, reference_kinds)
            cap = min(cap, max(2, len(required)))
        # Keep the ordinary shortlist for offline mode and cloud failure.
        review = ordered
        ordered = ordered[:2*cap]
        targeted, bundles, eligible = set(), [], set()
        for reference in ordered:
            if bundles:
                overlap, naming, _ = evidence[reference]
                best_overlap, best_naming, _ = evidence[ordered[0]]
                if best_naming and not naming:
                    continue
                if best_overlap and not overlap and (len(bundles) > 1 or
                                                      len(by_reference[reference]["definition"]) > 100):
                    continue
            bundle = _required_bundle(reference, by_reference, meanings_per_term + 1, reference_kinds)
            if bundle is None:
                continue
            if eligible and set(bundle[1:]) <= eligible and re.match(
                    r"^\s*(?:see\b|انظر\b|راجع\b)", normalize(by_reference[reference]["definition"]), re.I):
                continue
            new = set(bundle) - eligible
            sem = {ref for ref in new if reference_kinds.get(ref, evidence_kind(by_reference[ref])) in SEMANTIC_KINDS}
            ctx = new - sem
            if len(eligible | new) > cap or len(targeted | ctx) > 1:
                continue
            targeted.update(ctx)
            eligible.update(new)
            if new:
                bundles.append(bundle)
        bundles.sort(key=lambda bundle: any(reference_kinds.get(ref, evidence_kind(by_reference[ref])) == "phrase_attestation"
                                             for ref in bundle))
        if screening:
            bundles = [b for r in review if (b := _required_bundle(r, by_reference, cap, reference_kinds))]
            eligible = {r for b in bundles for r in b}
        diagnostic_refs.update(eligible)
        surface_form = normalize(match["term"])
        canonical_form = normalize(match.get("frequency_form") or frequency_match or surface_form)
        groups.append({"id": match["id"], "term": match["term"], "match": match,
                       "origin": match.get("origin", "surface"), "position": position,
                       "frequency_rank": rank, "frequency_match": frequency_match,
                       "surface_frequency_form": surface_form,
                       "surface_frequency_rank": ranks.get(surface_form),
                       "canonical_frequency_form": canonical_form,
                       "canonical_frequency_rank": ranks.get(canonical_form),
                       "canonical_frequency_confidence": match.get("frequency_confidence", "supported_surface"),
                       "corpus": ranks.lookup(frequency_match or canonical_form) if hasattr(ranks,"lookup") else None,
                       "score": ((4500 if hasattr(ranks,"lookup") else unknown_rank) if rank is None else rank) *
                                (1 + 0.25 * min(2, max(0, ambiguity-1))),
                       "ambiguity": ambiguity, "duplicates": duplicates, "cap": cap, "review_limit": review_limit,
                       "grounded": grounded, "exact": any(evidence[r][2] == "normalized" for r in ordered),
                       "references": diagnostic_refs, "eligible": eligible, "bundles": bundles,
                       "reference_kinds": reference_kinds, "chosen_candidates": chosen_candidates})
    return sorted(groups, key=lambda group: (not group["match"].get("explained_quote"),
                                              -group["score"], group["position"]))


def _selected_matches(groups, selected_refs, by_reference):
    matches = []
    for group in sorted(groups, key=lambda item: item["position"]):
        refs = group["eligible"].intersection(selected_refs)
        if not refs:
            continue
        match = dict(group["match"])
        candidates, included = [], set()
        for candidate_index, original in enumerate(match.get("candidates", [])):
            kept = [reference for reference in original.get("references", [])
                    if reference in refs and _reference_support(original, reference).get("match_type")
                    not in _INELIGIBLE_MATCHES
                    and group["chosen_candidates"].get(reference) == candidate_index]
            if kept:
                candidate = dict(original, references=kept)
                candidate["reference_support"] = {
                    ref: dict(original.get("reference_support", {}).get(ref, {}),
                              evidence_kind=group["reference_kinds"].get(ref, evidence_kind(by_reference[ref])))
                    for ref in kept}
                candidates.append(candidate)
                included.update(kept)
        for reference in sorted(refs - included):
            block = by_reference[reference]
            candidates.append({"entry_id": block.get("entry_id"), "headword": block.get("headword", ""),
                               "match_type": "cross_reference_dependency", "references": [reference],
                               "reference_support": {reference: {"match_type": "cross_reference_dependency",
                                   "evidence_kind": group["reference_kinds"].get(reference, evidence_kind(block))}}})
        match["candidates"] = candidates
        matches.append(match)
    return matches


def _title_attestations(groups, blocks, limit):
    """Prefer a literal contextual example over an unsupported variant in a short title.

    Only reuse an already shortlisted definition containing this exact surface
    and at least two other source forms together. Preserve its distinct role.
    """
    if not 3 <= len(groups) <= 24:
        return {}
    examples = {}
    for owner in groups:
        if not owner["bundles"] or not owner["grounded"]:
            continue
        ref = owner["bundles"][0][0]
        block = blocks[ref]
        if len(owner["bundles"][0]) != 1 or evidence_kind(block) != "lexical_definition":
            continue
        definition = block["definition"]
        tokens = [(normalize(t), pos, end) for t,pos,end in _tokens(definition)]
        for group in groups:
            if (group is owner or group["exact"] or group["grounded"] or not group["ambiguity"]
                    or ref in group["references"] or group["match"].get("clause_id") != owner["match"].get("clause_id")):
                continue
            surface = normalize(group["term"])
            if len(surface) < 4:
                continue
            for i,(word,pos,end) in enumerate(tokens):
                if word != surface:
                    continue
                first = tokens[max(0,i-1)][1]
                last = min(len(definition),first + limit - 4)
                if last < len(definition):
                    last = definition.rfind(" ",first,last)
                if last < end:
                    continue
                window = definition[first:last]
                # End an example at the closing delimiter when possible.
                for delimiter in ("»", " : ", "؛ ", ". "):
                    cut = window.find(delimiter, end-first)
                    if cut >= 0:
                        window = window[:cut + int(delimiter == "»")]
                        break
                forms = _context_keys(window)
                found = [g for g in groups if g is not group and _context_keys(g["term"]) & forms]
                if not any(g is owner for g in found) or len({g["term"] for g in found}) < 2:
                    continue
                if ref in examples and examples[ref] != window:
                    continue
                examples[ref] = window
                match = group["match"]
                candidate = {"headword":block["headword"],"entry_id":block.get("entry_id"),
                             "match_type":"phrase_attestation","references":[ref]}
                group["chosen_candidates"][ref] = len(match["candidates"])
                group["match"] = dict(match,candidates=[*match["candidates"],candidate])
                group["reference_kinds"][ref] = "phrase_attestation"
                group["references"].add(ref)
                group["eligible"] = {ref}
                group["bundles"] = [[ref]]
                group["grounded"] = 1
                break
    return {ref:"… " + window.strip() + " …" for ref,window in examples.items()}


def _prompt_excerpts(groups, blocks, limit):
    """Render a verbatim window, retaining the relevant label and marking omissions."""
    from .quotations import excerpt
    excerpts = {}
    for group in groups:
        for ref in group["eligible"]:
            block = blocks[ref]
            definition = block["definition"]
            if block.get("explained_quote"):
                excerpts[ref] = excerpt(definition, block["explained_quote"], max(280, limit))
                continue
            if ref in excerpts or len(definition) <= limit:
                continue
            match = group["match"]
            index = group["chosen_candidates"].get(ref)
            detail = (_reference_support(match["candidates"][index], ref)
                      if index is not None else {})
            form = normalize(detail.get("matched_form") or group["term"])
            spans = [s for s in block.get("support_spans", [])
                     if s.get("normalized_label") == form]
            alias = detail.get("alias_support") or {}
            start = alias.get("start") if alias else None
            if start is None and spans:
                start = spans[0].get("start")
            opening = normalize(definition[:180])
            if "سمي " in opening and form in opening and "لأنه" in opening:
                start = 0
            if start is None and evidence_kind(block) == "lexical_definition":
                # Strong contiguous usage outranks dictionary preambles.
                tokens = [(normalize(t), pos) for t,pos,_ in _tokens(definition)]
                context = _context_keys(match.get("context","")) - _context_keys(group["term"])
                for (word,pos),(next_word,_) in zip(tokens, tokens[1:]):
                    if word == form and _context_forms(next_word) & context:
                        start = pos
                        break
                if start is None and ref not in group["chosen_candidates"]:
                    # Long cross-reference targets may start with inflectional notes.
                    cue = re.search(r"\b(?:the kind of|a kind of|signifies?|meaning)\b", definition, re.I)
                    if cue:
                        start = cue.start()
            if group["reference_kinds"].get(ref) == "phrase_attestation" and start is None:
                start = definition.find(group["term"])
                if start < 0:
                    excerpts[ref] = ""
                    continue
            if start is None or not 0 <= start < len(definition):
                start = 0
            room = limit - 4
            stop = min(start + room, len(definition))
            if stop < len(definition):
                ends = [i+1 for i in range(start+room//2,stop)
                        if definition[i] in ".؛;!؟\n"]
                stop = ends[-1] if ends else definition.rfind(" ",start,stop)
                if stop <= start:
                    excerpts[ref] = ""
                    continue
            excerpts[ref] = (("… " if start else "") + definition[start:stop].strip()
                             + (" …" if stop < len(definition) else ""))
    return excerpts


class _ProjectionSizer:
    """Exact additive readable-input costs; render each full definition once.

    A source phrase's relationship to a meaning is independent of other
    selected meanings. Owner labels therefore belong to that meaning's cached
    fragment rather than a growing global word-to-reference map.
    """

    def __init__(self, projection, baseline_size, *, include_term_ids):
        self.full, self.size = projection, baseline_size
        self.selected, self.qualifiers = set(), set()
        owners = defaultdict(list)
        for term in projection["terms"]:
            for reference in term["meaning_ids"]:
                owners[reference].append(term)
        self.meaning_cost = {reference: len(render_lexical_entry(
                                reference, meaning, owners[reference], include_term_ids=include_term_ids))
                             for reference, meaning in projection["meanings"].items()}
        self.qualifier_cost = {key: len(render_qualifier_entry(key, value))
                               for key, value in projection.get("qualifiers", {}).items()}

    def trial(self, references):
        additions = set(references) - self.selected
        if not additions:
            return self.size, set()
        delta = sum(self.meaning_cost[ref] for ref in additions)
        qualifiers = {key for ref in additions for key in self.full["meanings"][ref].get("qualifier_ids", [])}
        new_qualifiers = qualifiers - self.qualifiers
        delta += sum(self.qualifier_cost[key] for key in new_qualifiers)
        return self.size + delta, new_qualifiers

    def accept(self, references, trial):
        self.size, qualifiers = trial
        self.selected.update(references)
        self.qualifiers.update(qualifiers)


def fit_catalogue(catalogue, text, language, rules, frequency_path,
                  max_prompt_chars, max_meanings=0, *, meanings_per_term=3, semantic_index=None,
                  json_mode="schema", output_format="json", include_notes=True,
                  title_prompt=None, frequency_index=None, book_title=False, quran=None,
                  plain_passage=False, preselection=None, h_context=None, screen_settings=None):
    """Return selected catalogue, exact messages and exact character count.

    Per-occurrence relevance limits apply even when everything would fit. Then
    each round prioritizes rarity and plausible distinct senses. Archival
    definitions stay intact and explicitly required dependencies stay together.
    """
    if type(max_prompt_chars) is not int or max_prompt_chars <= 0:
        raise ValueError("Maximum prompt characters must be a positive integer")
    if type(max_meanings) is not int or max_meanings < 0:
        raise ValueError("Maximum meanings must be zero or a positive integer")
    if type(meanings_per_term) is not int or meanings_per_term <= 0:
        raise ValueError("Meanings per term must be a positive integer")
    if output_format not in ("text", "json"):
        raise ValueError("Output format must be text or json")
    frequency_path = Path(frequency_path).resolve(strict=True)
    ranks, unknown_rank = (load_frequency_index(frequency_path) if frequency_index is None
                           else frequency_index)
    with semantic_reader(semantic_index) as db:
        groups = _priority_groups(catalogue, text, ranks, unknown_rank, meanings_per_term,
                                  semantic_db=db, screening=preselection is not None)
    by_reference = {block["reference"]: block for block in catalogue.get("blocks", [])}
    empty = dict(catalogue, blocks=[], matches=[], supplied_references=[])
    baseline_messages = build_messages(text, language, empty, rules, json_mode=json_mode,
                                       output_format=output_format, include_notes=include_notes,
                                       title_prompt=title_prompt, book_title=book_title, quran=quran,
                                       plain_passage=plain_passage, h_context=h_context)
    baseline_size = prompt_char_count(baseline_messages, output_format=output_format)
    if baseline_size > max_prompt_chars:
        if quran:
            raise ValueError(
                f"Cannot fit the source and Quran references in --max-prompt-chars "
                f"{max_prompt_chars:,} even without definitions (minimum {baseline_size:,}). "
                "Raise the limit to keep all quotations.")
        raise ValueError(
            f"Cannot fit the source text and required prompt instructions in --max-prompt-chars "
            f"{max_prompt_chars:,}, even with no lexicon definitions (minimum {baseline_size:,} characters). "
            "Use a shorter source or raise the limit.")
    remaining = max_prompt_chars - baseline_size
    owners = {g["term"] for g in groups if g["bundles"]}
    excerpt_limit = max(120, min(480, remaining // max(1,len(owners)) - 105))
    examples = _title_attestations(groups, by_reference, excerpt_limit) if title_prompt else {}
    eligible_refs = set().union(*(group["eligible"] for group in groups)) if groups else set()
    eligible = dict(catalogue, blocks=[block for block in catalogue.get("blocks", [])
                                     if block["reference"] in eligible_refs],
                    matches=_selected_matches(groups, eligible_refs, by_reference),
                    supplied_references=sorted(eligible_refs))
    def make_sizer(payload):
        if h_context is not None:
            from .profiles import XmlSizer
            return XmlSizer(payload, h_context, baseline_size)
        return _ProjectionSizer(payload, baseline_size, include_term_ids=output_format == "json")

    # Leave short entries whole when their exact aggregate cost fits.
    if excerpt_limit < 480 and all(len(by_reference[r]["definition"]) <= 480 for r in eligible_refs):
        complete = make_sizer(build_translation_input(text, language, eligible, rules))
        if complete.trial(eligible_refs)[0] <= max_prompt_chars:
            excerpt_limit = 480
    excerpts = _prompt_excerpts(groups, by_reference, excerpt_limit)
    excerpts.update({r: value for r, value in examples.items() if not by_reference[r].get("explained_quote")})
    eligible["prompt_excerpts"] = excerpts
    projection = build_translation_input(text, language, eligible, rules)
    from .lexical_segments import segment, choices, render, refine
    segments = {ref: segment(by_reference[ref], meaning.get("excerpt", meaning["definition"]))
                for ref, meaning in projection["meanings"].items()}
    refine(projection, segments, by_reference, screening=preselection is not None)
    ordered, rejected = [], {}
    screening = {"status": "off"}
    dropped = set()
    if preselection is not None:
        from .preselection import screen
        dropped, screening = screen(projection, text, preselection, segments, screen_settings)
        rejected.update((r, "context_mismatch") for r in dropped)
        if screening["status"] != "completed":
            # Rebuild with the ordinary shortlist, including its original excerpt budget.
            result = fit_catalogue(catalogue, text, language, rules, frequency_path,
                                   max_prompt_chars, max_meanings, meanings_per_term=meanings_per_term,
                                   semantic_index=semantic_index, json_mode=json_mode,
                                   output_format=output_format, include_notes=include_notes,
                                   title_prompt=title_prompt, frequency_index=(ranks, unknown_rank),
                                   book_title=book_title, quran=quran, plain_passage=plain_passage, h_context=h_context)
            result[0]["selection"]["preselection"] = screening
            return result
        for group in groups:
            accepted = [b for b in group["bundles"] if dropped.isdisjoint(b)]
            # Within accepted evidence prefer a named explanation over a passing mention.
            def priority(bundle):
                ref = bundle[0]
                block = by_reference[ref]
                spans = block.get("support_spans", [])
                explicit = any(s.get("explains_occurrence") and
                               s.get("normalized_label") == normalize(block["headword"]) for s in spans)
                return (not block.get("explained_quote"), group["reference_kinds"].get(ref) == "phrase_attestation", not explicit)
            group["bundles"] = sorted(accepted, key=priority)
        owners = {g["term"] for g in groups if g["bundles"]}
    # Keep archival meanings untouched. Size the actual filtered representation
    # before applying the occurrence, dependency and total prompt budgets.
    selected_spans = {}
    for ref, spans in segments.items():
        allowed = choices(spans)
        ids = screening.get("decisions", {}).get(ref, [s["id"] for s in allowed])
        selected_spans[ref] = [dict(s, selected=s["id"] in ids) for s in spans]
        if not ids or len(ids) != len(spans):
            excerpts[ref] = render(by_reference[ref], spans, ids)
    projection = build_translation_input(text, language, eligible, rules)
    sizer = make_sizer(projection)
    spent = defaultdict(int)
    share = remaining // 2 if len(owners) > 1 else remaining
    queues = {g["id"]: deque(g["bundles"]) for g in groups}
    owners_by_ref = defaultdict(list)
    for g in groups:
        for ref in g["eligible"]:
            owners_by_ref[ref].append(g)
    for _turn in range(3):
        for group in groups:
            # A failed first choice must not push this word behind somebody
            # else's second choice. A shared entry already covers this turn.
            queue = queues[group["id"]]
            while queue:
                bundle = queue.popleft()
                additions = [r for r in bundle if r not in sizer.selected]
                if not additions:
                    break
                # Enforce the occurrence limit only on accepted bundles, including dependencies.
                if any(len(g["eligible"] & (sizer.selected | set(additions))) > g["cap"]
                       for ref in additions for g in owners_by_ref[ref]):
                    rejected.update((ref, "occurrence_limit") for ref in additions)
                    continue
                if max_meanings and len(sizer.selected) + len(additions) > max_meanings:
                    rejected.update((ref, "max_meanings") for ref in additions)
                    continue
                trial = sizer.trial(additions)
                cost = trial[0] - sizer.size
                if trial[0] > max_prompt_chars or any(excerpts.get(r) == "" for r in additions):
                    rejected.update((ref, "prompt_budget") for ref in additions)
                    continue
                term = group["term"]
                if spent[term] + cost > share and (spent[term] or len(owners) >= 3):
                    rejected.update((ref, "term_budget") for ref in additions)
                    continue
                spent[term] += cost
                sizer.accept(additions, trial)
                ordered.extend(additions)
                break
    selected_refs = sizer.selected
    selected_blocks = []
    for reference in ordered:
        original = by_reference[reference]
        links = []
        for original_link in original.get("references", []):
            link = dict(original_link)
            targets = link.get("target_references", [])
            link["target_references"] = [target for target in targets if target in selected_refs]
            omitted = list(dict.fromkeys(link.get("omitted_target_references", []) +
                                         [target for target in targets if target not in selected_refs]))
            if omitted:
                link["omitted_target_references"] = omitted
            links.append(link)
        selected_blocks.append(dict(original, references=links))
    source_slugs = {block.get("lexicon_slug") for block in selected_blocks}
    priority = []
    for group in groups:
        included = len(group["eligible"].intersection(selected_refs))
        priority.append({"id": group["id"], "term": group["term"], "origin": group["origin"],
                         "corpus": group["corpus"], "priority_score": group["score"],
                         "frequency_rank": group["frequency_rank"], "frequency_match": group["frequency_match"],
                         "surface_frequency_form": group["surface_frequency_form"],
                         "surface_frequency_rank": group["surface_frequency_rank"],
                         "canonical_frequency_form": group["canonical_frequency_form"],
                         "canonical_frequency_rank": group["canonical_frequency_rank"],
                         "canonical_frequency_confidence": group["canonical_frequency_confidence"],
                         "selected_meanings": included, "omitted_meanings": len(group["references"]) - included,
                         "eligible_meanings": len(group["eligible"]), "review_limit": group["review_limit"],
                         "plausible_senses": group["ambiguity"], "reference_cap": group["cap"],
                         "equivalent_references": group["duplicates"]})
    retrieved_refs = list(dict.fromkeys(block["reference"] for block in catalogue.get("blocks", [])))
    selection = {
        "strategy": "coverage_rarity_ambiguity", "frequency_list": str(frequency_path),
        "excerpt_limit": excerpt_limit, "preselection": screening,
        "lexical_segments": {r: selected_spans[r] for r in ordered},
        "segment_exclusions": {r: [s for s in spans if s.get("excluded")]
                               for r, spans in segments.items() if any(s.get("excluded") for s in spans)},
        "frequency_rank_basis": "corpus rarity 1-10000; unknown 4500" if hasattr(ranks,"lookup") else "trusted canonical form, otherwise supported surface; first line most common; unlisted rarest",
        "prompt_char_limit": max_prompt_chars, "prompt_chars": 0,
        "output_format": output_format,
        "max_meanings": max_meanings, "meanings_per_term": meanings_per_term,
        "candidate_meanings": len(by_reference), "eligible_meanings": len(eligible_refs),
        "selected_meanings": len(selected_blocks), "omitted_meanings": len(by_reference) - len(selected_blocks),
        "omitted_references": [ref for ref in retrieved_refs if ref not in selected_refs],
        "omitted_words": list(dict.fromkeys(item["term"] for item in priority if item["omitted_meanings"])),
        "omission_reasons": {ref: rejected.get(ref, "relevance_or_occurrence_limit")
                             for ref in retrieved_refs if ref not in selected_refs},
        "word_priority": priority,
    }
    selected = dict(catalogue, blocks=selected_blocks,
                    prompt_excerpts={r: excerpts[r] for r in ordered if r in excerpts},
                    matches=_selected_matches(groups, selected_refs, by_reference),
                    sources=[source for source in catalogue.get("sources", [])
                             if source.get("slug", source.get("lexicon_slug")) in source_slugs],
                    supplied_references=ordered[:], selection=selection)
    manifest = dict(catalogue.get("retrieval_manifest", {}))
    manifest.setdefault("retrieved_references", retrieved_refs)
    manifest["supplied_references"] = ordered[:]
    selected["retrieval_manifest"] = manifest
    selected["warnings"] = list(catalogue.get("warnings", [])) + [
        f"Catalogue selection: {len(selected_blocks)}/{len(by_reference)} meaning blocks supplied "
        f"after relevance filtering and rarest-first fitting; {len(by_reference) - len(selected_blocks)} omitted."]
    messages = build_messages(text, language, selected, rules, json_mode=json_mode,
                              output_format=output_format, include_notes=include_notes,
                              title_prompt=title_prompt, book_title=book_title, quran=quran,
                              plain_passage=plain_passage, h_context=h_context)
    size = prompt_char_count(messages, output_format=output_format)
    if size != sizer.size or size > max_prompt_chars:
        raise ValueError("Internal readable prompt budget check failed; no model request was made")
    selection["prompt_chars"] = size
    return selected, messages, size
