"""Select relevant lexical evidence, then fit rare terms to a hard prompt cap.

A large context window never authorizes supplying an entire lexical family:
each occurrence gets a bounded shortlist before prompt fitting begins.
"""

from __future__ import annotations

from collections import defaultdict, deque
from pathlib import Path

from .lexicon import _tokens, normalize
from .pipeline import build_messages, prompt_char_count
from .projection import (SEMANTIC_KINDS, build_translation_input,
                         evidence_kind, render_lexical_entry,
                         render_qualifier_entry, source_terms)


_MATCH_STRENGTH = {
    "exact_phrase": 0, "phrase_exact": 0, "exact": 0, "attested_phrase": 0,
    "normalized": 1, "normalized_phrase": 1, "phrase_normalized": 1,
    "attested_alias": 2, "explicit_alias": 2, "article_variant": 2,
    "explicit_plural": 2, "explicit_noun_of_unity": 2, "inline_gloss_label": 2,
    "clitic_candidate": 3, "clitic_article_candidate": 3,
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


def _priority_groups(catalogue, text, ranks, unknown_rank, meanings_per_term):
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
        context = _content_words(match.get("context", "")) - _content_words(match["term"])
        keys, direct, diagnostic_refs, reference_kinds, chosen_candidates = {}, [], set(), {}, {}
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
                    definition_words[reference] = _content_words(_definition_context(block))
                overlap = len(context.intersection(definition_words[reference]))
                alias = detail.get("alias_support") or {}
                alias_support = bool(alias and alias.get("meaning_id") == block.get("meaning_id"))
                relevance = (kind not in SEMANTIC_KINDS,
                             bool(detail.get("vocalization_conflict")),
                             not alias_support, _MATCH_STRENGTH.get(match_type, 10), -overlap)
                if reference not in keys:
                    direct.append(reference)
                    keys[reference] = relevance
                    reference_kinds[reference] = kind
                    chosen_candidates[reference] = candidate_index
                else:
                    if relevance < keys[reference]:
                        keys[reference] = relevance
                        reference_kinds[reference] = kind
                        chosen_candidates[reference] = candidate_index
        ordered = _source_balanced(direct, keys, by_reference)
        semantic, targeted, bundles, eligible = set(), set(), [], set()
        for reference in ordered:
            bundle = _required_bundle(reference, by_reference, meanings_per_term + 1, reference_kinds)
            if bundle is None:
                continue
            new = set(bundle) - eligible
            sem = {ref for ref in new if reference_kinds.get(ref, evidence_kind(by_reference[ref])) in SEMANTIC_KINDS}
            ctx = new - sem
            if len(semantic | sem) > meanings_per_term or len(targeted | ctx) > 1:
                continue
            semantic.update(sem)
            targeted.update(ctx)
            eligible.update(new)
            if new:
                bundles.append(bundle)
        bundles.sort(key=lambda bundle: any(reference_kinds.get(ref, evidence_kind(by_reference[ref])) == "phrase_attestation"
                                             for ref in bundle))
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
                       "score": unknown_rank if rank is None else rank,
                       "references": diagnostic_refs, "eligible": eligible, "bundles": bundles,
                       "reference_kinds": reference_kinds, "chosen_candidates": chosen_candidates})
    return sorted(groups, key=lambda group: (-group["score"], group["position"]))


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
                  max_prompt_chars, max_meanings=0, *, meanings_per_term=4,
                  json_mode="schema", output_format="json", include_notes=True,
                  title_prompt=None, frequency_index=None):
    """Return selected catalogue, exact messages and exact character count.

    Per-occurrence relevance limits apply even when everything would fit. Then
    eligible terms receive space in reverse frequency order. Input is immutable.
    Definitions and explicitly required dependencies are selected whole.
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
    groups = _priority_groups(catalogue, text, ranks, unknown_rank, meanings_per_term)
    by_reference = {block["reference"]: block for block in catalogue.get("blocks", [])}
    eligible_refs = set().union(*(group["eligible"] for group in groups)) if groups else set()
    eligible = dict(catalogue, blocks=[block for block in catalogue.get("blocks", [])
                                     if block["reference"] in eligible_refs],
                    matches=_selected_matches(groups, eligible_refs, by_reference),
                    supplied_references=sorted(eligible_refs))
    projection = build_translation_input(text, language, eligible, rules)
    empty = dict(eligible, blocks=[], matches=[], supplied_references=[])
    baseline_messages = build_messages(text, language, empty, rules, json_mode=json_mode,
                                       output_format=output_format, include_notes=include_notes,
                                       title_prompt=title_prompt)
    baseline_size = prompt_char_count(baseline_messages, output_format=output_format)
    if baseline_size > max_prompt_chars:
        raise ValueError(
            f"Cannot fit the source text and required prompt instructions in --max-prompt-chars "
            f"{max_prompt_chars:,}, even with no lexicon definitions (minimum {baseline_size:,} characters). "
            "Use a shorter source or raise the limit.")
    sizer = _ProjectionSizer(projection, baseline_size, include_term_ids=output_format == "json")
    ordered, rejected = [], {}
    for group in groups:
        for bundle in group["bundles"]:
            additions = [reference for reference in bundle if reference not in sizer.selected]
            if not additions:
                continue
            if max_meanings and len(sizer.selected) + len(additions) > max_meanings:
                rejected.update((ref, "max_meanings") for ref in additions)
                continue
            trial = sizer.trial(additions)
            if trial[0] > max_prompt_chars:
                rejected.update((ref, "prompt_budget") for ref in additions)
                continue
            sizer.accept(additions, trial)
            ordered.extend(additions)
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
        included = len(group["references"].intersection(selected_refs))
        priority.append({"id": group["id"], "term": group["term"], "origin": group["origin"],
                         "frequency_rank": group["frequency_rank"], "frequency_match": group["frequency_match"],
                         "surface_frequency_form": group["surface_frequency_form"],
                         "surface_frequency_rank": group["surface_frequency_rank"],
                         "canonical_frequency_form": group["canonical_frequency_form"],
                         "canonical_frequency_rank": group["canonical_frequency_rank"],
                         "canonical_frequency_confidence": group["canonical_frequency_confidence"],
                         "selected_meanings": included, "omitted_meanings": len(group["references"]) - included,
                         "eligible_meanings": len(group["eligible"])})
    retrieved_refs = list(dict.fromkeys(block["reference"] for block in catalogue.get("blocks", [])))
    selection = {
        "strategy": "relevant_occurrences_rarest_first", "frequency_list": str(frequency_path),
        "frequency_rank_basis": "trusted canonical form, otherwise supported surface; first line most common; unlisted rarest",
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
                              title_prompt=title_prompt)
    size = prompt_char_count(messages, output_format=output_format)
    if size != sizer.size or size > max_prompt_chars:
        raise ValueError("Internal readable prompt budget check failed; no model request was made")
    selection["prompt_chars"] = size
    return selected, messages, size
