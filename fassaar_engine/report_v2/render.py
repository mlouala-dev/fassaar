"""Render a self-contained, escaped HTML translation report."""

from __future__ import annotations

from collections import defaultdict
from html import escape
import json


def _e(value) -> str:
    return escape(str(value if value is not None else ""), quote=True)


def _json(value) -> str:
    return _e(json.dumps(value, ensure_ascii=False, indent=2))


def _details(title: str, value, *, text: bool = False) -> str:
    content = _e(value) if text else _json(value)
    return f'<details><summary>{_e(title)}</summary><pre dir="auto">{content}</pre></details>'


def _metadata(pairs) -> str:
    return '<dl class="metadata">' + ''.join(
        f'<div><dt>{_e(key)}</dt><dd dir="auto">{_e(value)}</dd></div>'
        for key, value in pairs if value is not None and value != ""
    ) + '</dl>'


def _note_validation(note: dict) -> str:
    """Show evidence issues without presenting rejected model text as a quote."""
    warnings = list(note.get('validation_warnings', []))
    if note.get('source_word_verified') is False:
        warning = 'The supplied source word was not verified in the original text.'
        if warning not in warnings:
            warnings.append(warning)
    output = []
    if warnings:
        output.append('<div class="notice"><strong>Evidence validation warnings</strong><ul>' + ''.join(
            '<li dir="auto">' + _e(warning) + '</li>' for warning in warnings
        ) + '</ul></div>')
    if note.get('original_source_word') is not None:
        output.append(_details('Original model source word (before correction)',
                               note['original_source_word'], text=True))
    for citation in note.get('citations', []):
        if citation.get('quote'):
            output.append(_details('Legacy model quotation (unverified)',
                                   citation['quote'], text=True))
        if citation.get('rejected_quote'):
            output.append(_details('Unverified model quotation (not a source quotation)',
                                   citation['rejected_quote'], text=True))
        if citation.get('original_quote'):
            output.append(_details('Legacy original model quotation (unverified)',
                                   citation['original_quote'], text=True))
    if note.get('rejected_citations'):
        output.append(_details('Rejected model citations (unverified; not source quotations)',
                               note['rejected_citations']))
    return ''.join(output)


def _selection_summary(selection: dict, selected_count: int) -> str:
    """Expose prompt fitting decisions without creating links to omitted IDs."""
    strategy = selection.get('strategy', '')
    strategy_name = {'rarest_first': 'Rarest first',
                     'relevant_occurrences_rarest_first': 'Relevant meanings, rarest words first'}.get(
                         strategy, str(strategy))
    selected = selection.get('selected_meanings', selected_count)
    omitted = selection.get('omitted_meanings', 0)
    prompt_size = selection.get('prompt_chars')
    prompt_limit = selection.get('prompt_char_limit')
    prompt_usage = (f'{prompt_size} / {prompt_limit}'
                    if prompt_size is not None and prompt_limit is not None else prompt_size)
    output = ['<aside class="selection-summary"><h3>Catalogue selection</h3>']
    output.append('<p><strong>' + _e(strategy_name) + '</strong>: ' + _e(selected) +
                  ' meaning blocks kept; ' + _e(omitted) + ' omitted.</p>')
    output.append(_metadata([
        ('Candidate meanings', selection.get('candidate_meanings')),
        ('Semantic meanings per occurrence', selection.get('meanings_per_term')),
        ('Prompt characters / limit', prompt_usage),
        ('Frequency list', selection.get('frequency_list')),
    ]))
    output.append(_details('Full word priority and catalogue omissions', selection))
    output.append('</aside>')
    return ''.join(output)


def render_html(report: dict) -> str:
    """Return static HTML; every model/database string is treated as plain text.

    Numbered translation links target the original meaning block, where the
    note's references and the original SQLite definition appear.
    Notes without verified citations link to a clearly labeled evidence section.
    The caller checks citation IDs and segment/note consistency first.
    """
    catalogue = report.get('catalogue', {})
    settings = report.get('settings', {})
    showcase = settings.get('showcase', False)
    prepared = report.get('status') == 'prepared'
    all_blocks = catalogue.get('blocks', [])
    blocks = all_blocks
    notes = {note['id']: note for note in report.get('notes', [])}
    notes_by_reference = defaultdict(list)
    for note in notes.values():
        for citation in note.get('citations', []):
            notes_by_reference[citation['reference']].append((note, citation))
    supplied_count = len(blocks)
    referenced_only = settings.get('referenced_only', True) and not prepared
    if referenced_only:
        blocks = [block for block in blocks if block['reference'] in notes_by_reference]
    definitions = {item['reference']: item for item in report.get('definition_translations', [])}
    seen_notes = defaultdict(int)
    translated = []
    for segment in report.get('segments', []):
        translated.append(_e(segment['text']))
        for number in segment.get('note_ids', []):
            note = notes[number]
            citations = note.get('citations', [])
            target = citations[0]['reference'] if citations else f'unverified-note-{number}'
            seen_notes[number] += 1
            anchor = f'note-{number}'
            if seen_notes[number] > 1:
                anchor += f'-{seen_notes[number]}'
            translated.append(
                f'<a class="note-link" id="{_e(anchor)}" href="#{_e(target)}" '
                f'aria-label="Note {_e(number)}: {_e(note["source_word"])}">[{_e(number)}]</a>'
            )

    warnings = list(dict.fromkeys(
        str(item) for item in report.get('warnings', []) + catalogue.get('warnings', [])
    ))
    if showcase:
        warnings = [warning for warning in warnings if warning not in catalogue.get('warnings', [])]
    output = ['''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Fassaar · Translation report</title>
<style>
:root{color-scheme:light;--ink:#1e2938;--muted:#536477;--accent:#126c64;--line:#d9e3e5;--paper:#fff;--wash:#f4f7f8}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:1.5rem}
body{margin:0;background:var(--wash);color:var(--ink);font:16px/1.7 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1060px;margin:0 auto;padding:3rem 2rem 5rem;background:var(--paper);min-height:100vh}
h1,h2,h3{line-height:1.25;letter-spacing:-.025em}h1{font-size:2rem;margin:0 0 1rem}h2{font-size:1.55rem;margin:0 0 1rem}h3{font-size:1.25rem;margin:.15rem 0 .8rem}
p{margin:.7rem 0}a{color:var(--accent);text-underline-offset:3px}a:focus-visible,summary:focus-visible{outline:3px solid var(--accent);outline-offset:4px}
.eyebrow{font-size:.78rem;text-transform:uppercase;letter-spacing:.14em;color:var(--muted);margin:0 0 .65rem}
.translation{font-size:1.3rem;line-height:1.95;white-space:pre-wrap;overflow-wrap:anywhere;padding:1.25rem 0}
.note-link{font-size:.72em;font-weight:700;text-decoration:none;vertical-align:super;margin-inline-start:.12em;white-space:nowrap}
.metadata{display:flex;flex-wrap:wrap;gap:.55rem 1.8rem;font-size:.85rem;color:var(--muted);margin:.8rem 0}
.metadata div{min-width:5rem}.metadata dt{font-size:.72rem;text-transform:uppercase;letter-spacing:.05em}.metadata dd{margin:0;color:var(--ink);overflow-wrap:anywhere}
hr{border:0;border-top:1px solid var(--line);margin:2.4rem 0}.muted{color:var(--muted)}
.meaning{border:1px solid var(--line);border-radius:10px;padding:1.5rem;margin:1.3rem 0;scroll-margin-top:1.5rem}
.meaning:target{border-color:var(--accent);box-shadow:0 0 0 3px #126c6420;background:#f6fcfa}
.definition,.rationale,.source-text{white-space:pre-wrap;overflow-wrap:anywhere}.definition{font-size:1.1rem;line-height:1.9}
.badge{display:inline-block;border-radius:4px;padding:.1rem .45rem;background:#eaf3f1;color:#175c56;font-size:.76rem;margin-inline-end:.4rem}
.rationale-box,.citation-box{margin:1rem 0;padding:1rem 1.1rem;border-inline-start:3px solid var(--accent);background:#f0f7f6;border-radius:3px}
.rationale-box p:first-child{margin-top:0}.rationale-box p:last-child{margin-bottom:0}
details{margin:.75rem 0;border-top:1px solid var(--line);padding-top:.6rem}summary{cursor:pointer;color:var(--accent);font-size:.9rem}
pre{margin:.75rem 0 0;padding:1rem;border-radius:5px;background:#f5f7f8;white-space:pre-wrap;overflow-wrap:anywhere;font:.82rem/1.65 ui-monospace,Consolas,monospace;tab-size:2}
.notice{border-inline-start:3px solid #b76b14;background:#fff8e9;padding:.7rem 1rem;margin:1rem 0}.notice ul{margin:.3rem 0;padding-inline-start:1.4rem}
.coverage{font-size:.9rem;color:var(--muted)}.source-name{font-size:.8rem;color:var(--muted);margin:0 0 .55rem}
.selection-summary{border:1px solid var(--line);border-radius:8px;background:#f7faf9;padding:1rem 1.2rem;margin:1rem 0}.selection-summary h3{font-size:1rem}
.prompt-message{margin:1.2rem 0}.prompt-message h3{font-size:.9rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted)}
.showcase{max-width:860px;margin:2.5rem auto;border:1px solid var(--line);border-radius:16px;min-height:auto;box-shadow:0 16px 55px #1e29380a}
.showcase .translation{font-size:.87rem;padding:.5rem 0 1.5rem}
.showcase .definition{font-size:.88rem}
.showcase .meaning{background:#fbfdfc}
.showcase .source-name{font-size:.85rem}
@media(max-width:600px){main{padding:1.5rem 1rem 3rem}.translation{font-size:1.15rem}.meaning{padding:1rem}.metadata{gap:.55rem 1rem}h1{font-size:1.7rem}}
@media(max-width:600px){.showcase{margin:0;border:0;border-radius:0;box-shadow:none}.showcase .translation{font-size:.69rem}}
@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}}
@media print{body,main{background:white}main{padding:0;max-width:none}.meaning{break-inside:avoid;box-shadow:none}a{color:inherit}details>pre{display:block}summary{color:inherit}.note-link{font-size:.7em}}
@media print{
  .showcase{max-width:none;margin:0;border:0;border-radius:0;box-shadow:none}
  .showcase .meaning{break-inside:auto;border-inline:0;border-radius:0;padding-inline:0}
  .showcase :is(h1,h2,h3,.source-name){break-after:avoid-page}
}
</style></head><body><main>
<p class="eyebrow">Fassaar · Standalone lexicon report</p>
''']
    output.append('<h1 id="translation">' + ('Catalogue and prompt preview' if prepared else 'Translation') + '</h1>')
    if prepared:
        output.append('<p class="notice"><strong>PREVIEW ONLY</strong>: no model was called and no translation was generated.</p>')
    elif translated:
        output.append('<div class="translation" dir="auto">' + ''.join(translated) + '</div>')
    else:
        output.append('<p class="notice">No translation is available in this report.</p>')
    if showcase:
        output[0] = output[0].replace('<main>', '<main class="showcase">').replace(
            'Standalone lexicon report', 'Translation showcase')
    output.append(_metadata([
        ('Target language', report.get('target_language')),
    ] if showcase else [
        ('Target language', report.get('target_language')),
        ('Provider', settings.get('provider')),
        ('Model', settings.get('model')),
        ('Output format', settings.get('output_format')),
        ('Generated', report.get('generated_at')),
    ]))
    if report.get('summary'):
        output.append('<p class="rationale" dir="auto">' + _e(report['summary']) + '</p>')
    if warnings:
        output.append('<aside class="notice"><strong>Report warnings</strong><ul>' + ''.join(
            '<li dir="auto">' + _e(warning) + '</li>' for warning in warnings
        ) + '</ul></aside>')
    if report.get('uncertainties'):
        output.append('<aside class="notice"><strong>Translation uncertainties</strong><ul>' + ''.join(
            '<li dir="auto">' + _e(item) + '</li>' for item in report['uncertainties']
        ) + '</ul></aside>')
    output.append(_details('Original Arabic text', report.get('source_text', ''), text=True))
    output.append('<hr><section id="catalogue"><h2>' +
                  ('Referenced definitions' if referenced_only else 'Translation catalogue') + '</h2>')
    if referenced_only:
        output.append('<p class="coverage">' +
                      ('' if showcase else _e(supplied_count) + ' meaning blocks supplied to the model; ') +
                      _e(len(blocks)) + ' referenced definitions · ' + _e(len(notes)) + ' translation notes.</p>')
    else:
        output.append('<p class="coverage">' + _e(supplied_count) + (' meaning blocks prepared for the model; ' if prepared else ' meaning blocks supplied to the model; ')
                      + _e(len(notes)) + ' translation notes. Every selected block appears below, including uncited candidates.</p>')
    if not showcase and catalogue.get('selection') is not None:
        output.append(_selection_summary(catalogue['selection'], supplied_count))
    if not showcase and catalogue.get('unmatched'):
        output.append('<p class="coverage">No lexicon match: <span dir="auto">' +
                      _e(', '.join(catalogue['unmatched'])) + '</span></p>')
    if not showcase:
        output.append(_details('Lexicon sources and book metadata', catalogue.get('sources', [])))
        output.append(_details('Lookup matches and candidate provenance', catalogue.get('matches', [])))
        output.append(_details('Lexicon database identity', catalogue.get('database', {})))
    if not showcase and catalogue.get('retrieval_manifest'):
        output.append(_details('Local index and retrieval diagnostics', catalogue['retrieval_manifest']))
    if not showcase and report.get('manifests'):
        output.append(_details('Retrieved, supplied and cited meaning references', report['manifests']))
    if not showcase and report.get('timings'):
        output.append(_details('Processing timings (seconds)', report['timings']))
    for block in blocks:
        reference = block['reference']
        output.append(f'<article class="meaning" id="{_e(reference)}">')
        source_name = block.get('lexicon_name', block.get('lexicon_slug', ''))
        source_slug = block.get('lexicon_slug', '')
        output.append('<p class="source-name" dir="auto">' + _e(source_name) +
                      (' · ' + _e(source_slug) if source_slug and source_slug != source_name else '') + '</p>')
        output.append('<h3 dir="auto">' + _e(block.get('headword', '')) + '</h3>')
        output.append('<span class="badge">' + _e(reference) + '</span>')
        if not showcase:
            output.append('<span class="badge">' + _e(block.get('definition_role', '')) + '</span>')
        if not showcase and block.get('evidence_kind'):
            output.append('<span class="badge">' + _e(block['evidence_kind']) + '</span>')
        if not showcase:
            output.append(_metadata([
                ('Lexicon', block.get('lexicon_slug')),
                ('Entry ID', block.get('entry_id')),
                ('Sense ID', block.get('sense_id')),
                ('Meaning ID', block.get('meaning_id')),
                ('Unit kind', block.get('unit_kind')),
                ('Extraction', block.get('extraction_method')),
            ]))
        if block.get('definition_role') == 'source_context':
            if block.get('evidence_kind') == 'verified_inline_gloss':
                output.append('<p class="coverage">Original source context containing an explicitly identified lexical gloss. '
                              'The original archival classification is preserved.</p>')
            elif block.get('evidence_kind') == 'phrase_attestation':
                output.append('<p class="coverage">Phrase attestation; occurrence of the expression does not itself define its meaning.</p>')
            else:
                output.append('<p class="coverage">Source context; this block is not an asserted semantic definition.</p>')
        if not showcase and block.get('support_spans'):
            output.append(_details('Original support spans and extraction evidence', block['support_spans']))
        definition = definitions.get(reference, {})
        if definition.get('status') == 'completed':
            output.append('<div class="definition translated-definition" dir="auto">' +
                          _e(definition['text']) + '</div>')
            output.append(_details('Original definition', block.get('definition', ''), text=True))
        else:
            if definition.get('status') == 'failed':
                output.append('<p class="notice">Definition translation unavailable; original text shown.</p>')
            output.append('<div class="definition" dir="auto">' + _e(block.get('definition', '')) + '</div>')
        for note, citation in notes_by_reference.get(reference, []):
            number = note['id']
            box_class = 'rationale-box' if note.get('explanation') else 'citation-box'
            output.append(f'<aside class="{box_class}">')
            output.append(f'<p><a href="#note-{_e(number)}">[{_e(number)}] Back to translation</a> · '
                          f'<span dir="auto">{_e(note["source_word"])}</span></p>')
            reference_role = note.get('reference_roles', {}).get(reference)
            if reference_role:
                role_label = {'lexical_definition': 'Lexical definition',
                              'verified_inline_gloss': 'Inline gloss',
                              'phrase_attestation': 'Phrase attestation',
                              'family_context': 'Source context'}.get(reference_role, reference_role)
                output.append('<p class="coverage">Reference role: ' + _e(role_label) + '</p>')
            if note.get('explanation'):
                output.append('<p class="rationale" dir="auto">' + _e(note['explanation']) + '</p>')
            output.append(_note_validation(note))
            others = [item for item in note.get('citations', []) if item['reference'] != reference]
            if others:
                output.append('<p class="coverage">Other evidence: ' + ', '.join(
                    f'<a href="#{_e(item["reference"])}">{_e(item["reference"])}</a>' for item in others
                ) + '</p>')
            output.append('</aside>')
        if showcase:
            output.append('</article>')
            continue
        for row in block.get('source_rows', []):
            output.append('<div class="source-row">' + _metadata([
                ('Source row', row.get('source_rowid')),
                ('Local row ID', row.get('source_row_id')),
                ('Book ID', row.get('source_book_id')),
                ('Archived page', row.get('page')),
                ('Source index', row.get('idx')),
                ('Row kind', row.get('row_kind')),
            ]) + '</div>')
        if block.get('article'):
            output.append(_details('Original author meaning block / article', block['article']))
        if block.get('references'):
            output.append(_details('Original lexicon cross-references', block['references']))
        if block.get('notes'):
            output.append(_details('Associated editorial notes', block['notes']))
        # Includes raw source HTML as escaped text, together with any extra
        # schema fields; no information in the selected catalogue is omitted.
        output.append(_details('Complete original catalogue record and archived source HTML', block))
        if definition:
            output.append(_details('Definition translation request and result', definition))
        output.append('</article>')
    if not blocks:
        output.append('<p class="muted">' + ('No definitions were referenced by translation notes.'
                      if referenced_only else 'No matching meaning blocks were selected for the model.') + '</p>')
    output.append('</section>')
    unverified_notes = [note for note in notes.values() if not note.get('citations')]
    if unverified_notes:
        output.append('<section id="unverified-notes"><h2>Notes without verified lexical evidence</h2>')
        output.append('<p class="coverage">The translation is preserved. These model explanations have no verified lexicon citation and should be reviewed against the original text.</p>')
        for note in unverified_notes:
            number = note['id']
            output.append(f'<article class="meaning" id="unverified-note-{_e(number)}">')
            output.append(f'<h3>[{_e(number)}] <span dir="auto">{_e(note.get("source_word", ""))}</span></h3>')
            output.append('<p class="notice"><strong>No verified lexical evidence</strong>: the following explanation is supplied by the model.</p>')
            output.append('<p class="rationale" dir="auto">' + _e(note.get('explanation', '')) + '</p>')
            output.append(_note_validation(note))
            output.append(f'<p><a href="#note-{_e(number)}">[{_e(number)}] Back to translation</a></p>')
            output.append('</article>')
        output.append('</section>')
    if not showcase and report.get('unplaced_annotations'):
        output.append('<section id="annotation-review"><h2>Annotations requiring review</h2>')
        output.append('<p class="coverage">The translation is preserved. These annotations could not be safely '
                      'linked to a translated phrase and verified supplied evidence.</p>')
        output.append(_details('Unresolved annotations and validation reasons', report['unplaced_annotations']))
        output.append('</section>')
    if not showcase and report.get('revalidation'):
        output.append(_details('Offline annotation revalidation', report['revalidation']))
    if showcase:
        output.append('</main></body></html>')
        return '\n'.join(output)
    # Inert records keep offline replay complete without displaying uncited definitions.
    if referenced_only and len(blocks) != len(all_blocks):
        output.append('<template id="uncited-archive">')
        for block in all_blocks:
            if block['reference'] not in notes_by_reference:
                output.append(_details('Complete original catalogue record and archived source HTML', block))
        output.append('</template>')
    if 'definition_translations' in report or 'showcase' in settings or 'referenced_only' in settings:
        output.append(_details('Report presentation and definition translations', {
            'settings': settings, 'definition_translations': report.get('definition_translations', []),
            'definition_translation_settings': report.get('definition_translation_settings', {}),
        }))
    output.append('<hr><section id="prompt"><h2>' + ('Prepared prompt (not sent)' if prepared else 'Prompt sent to the model') + '</h2>')
    prompt = report.get('prompt', {})
    for message in prompt.get('messages', []):
        output.append('<div class="prompt-message"><h3>' + _e(message.get('role', 'message')) + '</h3><pre dir="auto">' +
                      _e(message.get('content', '')) + '</pre></div>')
    if prompt.get('response_schema') is not None:
        output.append(_details('Structured response schema', prompt['response_schema']))
    elif settings.get('output_format') == 'text':
        output.append('<p class="coverage">Natural-text response with inline meaning references; no JSON response schema was sent.</p>')
    if prompt.get('request') is not None:
        output.append(_details('Exact provider request (credentials excluded)', prompt['request']))
    if report.get('model_response') is not None:
        output.append(_details('Original model response (before citation checks)',
                               report['model_response'].get('text', ''), text=True))
    output.append('</section></main></body></html>')
    return '\n'.join(output)
