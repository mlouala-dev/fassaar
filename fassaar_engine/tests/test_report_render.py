"""HTML output checks; no external model calls or browser required."""

from copy import deepcopy
from html.parser import HTMLParser
import unittest

from fassaar_engine.report_v2.render import render_html


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.links = []
        self.tags = []
        self.blockquote_depth = 0
        self.blockquote_text = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append(tag)
        if tag == 'blockquote':
            self.blockquote_depth += 1
        if 'id' in attrs:
            self.ids.append(attrs['id'])
        if tag == 'a':
            self.links.append(attrs)

    def handle_endtag(self, tag):
        if tag == 'blockquote':
            self.blockquote_depth -= 1

    def handle_data(self, data):
        if self.blockquote_depth:
            self.blockquote_text.append(data)


def fixture():
    return {
        'source_text': 'الصمد', 'target_language': 'English',
        'segments': [{'text': 'The Eternal Refuge', 'note_ids': [1]}, {'text': '.', 'note_ids': []}],
        'notes': [{'id': 1, 'source_word': 'الصمد', 'explanation': 'The sense supports refuge.',
                   'citations': [{'reference': 'm-42'}, {'reference': 'm-43'}]}],
        'summary': 'A lexical choice.', 'uncertainties': [], 'warnings': [],
        'catalogue': {
            'blocks': [
                {'reference': 'm-42', 'meaning_id': 42, 'sense_id': 5, 'entry_id': 2,
                 'lexicon_slug': 'one', 'lexicon_name': 'First lexicon', 'headword': 'صمد',
                 'definition_role': 'original_lexicon_definition', 'definition': 'A refuge or support.',
                 'source_rows': [{'source_row_id': 9, 'source_rowid': 17, 'page': '12', 'idx': 4,
                                  'raw_html': '<p>refuge</p>'}],
                 'article': {'text': 'An original author block.'}},
                {'reference': 'm-43', 'meaning_id': 43, 'sense_id': 6, 'entry_id': 3,
                 'lexicon_slug': 'two', 'lexicon_name': 'Second lexicon', 'headword': 'الصمد',
                 'definition_role': 'source_context', 'definition': 'A contextual paragraph.'},
                {'reference': 'm-44', 'meaning_id': 44, 'sense_id': 7, 'entry_id': 4,
                 'lexicon_slug': 'two', 'headword': 'صمد', 'definition_role': 'explicit_word_definition',
                 'definition': 'Uncited alternate meaning.'},
            ],
            'sources': [{'slug': 'one', 'name': 'First lexicon'}],
            'unmatched': ['قال'], 'matches': [{'term': 'الصمد'}],
            'warnings': ['Candidates were limited.'], 'database': {'schema_version': 3},
        },
        'prompt': {'messages': [{'role': 'system', 'content': 'Translate faithfully.'},
                                {'role': 'user', 'content': 'Original model prompt.'}],
                   'response_schema': {'type': 'object'}, 'request': {'payload': {'stream': False}}},
        'settings': {'provider': 'ollama', 'model': 'example', 'referenced_only': False}, 'generated_at': '2026-11-01T12:00:00Z',
    }


class ReportRenderTests(unittest.TestCase):
    def test_default_catalogue_contains_only_cited_definitions(self):
        report = fixture()
        report['settings'].pop('referenced_only')
        page = render_html(report)
        parsed = Links()
        parsed.feed(page)
        self.assertIn('m-42', parsed.ids)
        self.assertIn('m-43', parsed.ids)
        self.assertNotIn('m-44', parsed.ids)
        self.assertNotIn('<article class="meaning" id="m-44">', page)
        self.assertIn('<template id="uncited-archive">', page)
        self.assertIn('2 referenced definitions', page)
        for link in parsed.links:
            self.assertIn(link['href'][1:], parsed.ids)

    def test_showcase_renders_translated_definitions_sources_and_collapsed_original(self):
        report = fixture()
        report['settings'].update(showcase=True, referenced_only=True)
        report['definition_translations'] = [
            {'reference': 'm-42', 'status': 'completed', 'text': 'Un refuge ou un soutien.'}]
        page = render_html(report)
        self.assertIn('<main class="showcase">', page)
        self.assertIn('The Eternal Refuge', page)
        self.assertIn('<details><summary>Original Arabic text</summary>', page)
        self.assertIn('الصمد', page)
        self.assertIn('Un refuge ou un soutien.', page)
        self.assertIn('First lexicon · one', page)
        self.assertIn('<details><summary>Original definition</summary>', page)
        self.assertNotIn('Uncited alternate meaning.', page)
        self.assertNotIn('id="prompt"', page)
        self.assertNotIn('Original model prompt.', page)
        self.assertNotIn('Entry ID', page)
        parsed = Links()
        parsed.feed(page)
        self.assertEqual(len(parsed.ids), len(set(parsed.ids)))
        for link in parsed.links:
            self.assertIn(link['href'][1:], parsed.ids)

    def test_translated_definitions_are_escaped_in_both_views(self):
        report = fixture()
        report['definition_translations'] = [
            {'reference': 'm-42', 'status': 'completed', 'text': '<img src=x onerror=alert(1)>'}]
        for showcase in (False, True):
            report['settings']['showcase'] = showcase
            page = render_html(report)
            parsed = Links()
            parsed.feed(page)
            self.assertNotIn('img', parsed.tags)
            self.assertIn('&lt;img src=x onerror=alert(1)&gt;', page)

    def test_no_citations_hide_all_definitions_but_keep_unverified_notes(self):
        report = fixture()
        report['settings'].update(showcase=True, referenced_only=True)
        report['notes'][0]['citations'] = []
        page = render_html(report)
        self.assertIn('No definitions were referenced by translation notes.', page)
        self.assertNotIn('A refuge or support.', page)
        self.assertIn('id="unverified-note-1"', page)

    def test_translation_notes_target_original_meaning_and_return(self):
        page = render_html(fixture())
        parsed = Links()
        parsed.feed(page)
        note_link = next(link for link in parsed.links if link.get('id') == 'note-1')
        self.assertEqual(note_link['href'], '#m-42')
        self.assertIn('m-42', parsed.ids)
        self.assertIn('#note-1', [link['href'] for link in parsed.links])
        self.assertIn('#m-43', [link['href'] for link in parsed.links])
        self.assertEqual(len(parsed.ids), len(set(parsed.ids)))
        self.assertLess(page.index('The Eternal Refuge'), page.index('<hr>'))
        self.assertLess(page.index('id="catalogue"'), page.index('id="prompt"'))
        self.assertIn('Uncited alternate meaning.', page)
        self.assertIn('An original author block.', page)
        self.assertIn('Original model prompt.', page)
        self.assertIn('Candidates were limited.', page)
        self.assertIn('Archived page', page)
        self.assertIn('not an asserted semantic definition', page)

    def test_database_model_and_prompt_strings_are_never_markup(self):
        report = fixture()
        malicious = '<script>alert("x")</script><img src=x onerror=alert(1)>'
        report['segments'][0]['text'] = malicious
        report['notes'][0]['explanation'] = malicious
        report['notes'][0]['citations'][0]['quote'] = malicious
        report['catalogue']['blocks'][0]['definition'] = malicious
        report['catalogue']['blocks'][0]['headword'] = malicious
        report['catalogue']['sources'][0]['name'] = malicious
        report['prompt']['messages'][1]['content'] = malicious
        page = render_html(report)
        parsed = Links()
        parsed.feed(page)
        self.assertNotIn('script', parsed.tags)
        self.assertNotIn('img', parsed.tags)
        self.assertIn('&lt;script&gt;', page)
        self.assertIn('&lt;p&gt;refuge&lt;/p&gt;', page)

    def test_repeated_note_has_unique_anchors_and_no_missing_targets(self):
        report = fixture()
        report['segments'].append({'text': ' Again', 'note_ids': [1]})
        page = render_html(report)
        parsed = Links()
        parsed.feed(page)
        self.assertIn('note-1-2', parsed.ids)
        self.assertEqual(len(parsed.ids), len(set(parsed.ids)))
        for link in parsed.links:
            self.assertIn(link['href'][1:], parsed.ids)

    def test_missing_catalogue_can_still_show_translation_and_prompt(self):
        report = deepcopy(fixture())
        report['segments'] = [{'text': 'Hello.', 'note_ids': []}]
        report['notes'] = []
        report['catalogue']['blocks'] = []
        page = render_html(report)
        self.assertIn('Hello.', page)
        self.assertIn('No matching meaning blocks', page)
        self.assertIn('Original model prompt.', page)

    def test_prepared_report_never_claims_translation_or_model_call(self):
        report = fixture()
        report.update(status='prepared', segments=[], notes=[], summary='')
        page = render_html(report)
        self.assertIn('Catalogue and prompt preview', page)
        self.assertIn('no model was called and no translation was generated', page)
        self.assertIn('meaning blocks prepared for the model', page)
        self.assertIn('Prepared prompt (not sent)', page)
        self.assertNotIn('meaning blocks supplied to the model', page)
        self.assertNotIn('Prompt sent to the model', page)

    def test_citationless_note_links_to_unverified_evidence_section(self):
        report = fixture()
        report['notes'][0].update(citations=[], validation_warnings=['Unknown lexical reference was removed.'])
        page = render_html(report)
        parsed = Links()
        parsed.feed(page)
        note_link = next(link for link in parsed.links if link.get('id') == 'note-1')
        self.assertEqual(note_link['href'], '#unverified-note-1')
        self.assertIn('unverified-note-1', parsed.ids)
        self.assertIn('Unknown lexical reference was removed.', page)
        self.assertIn('The sense supports refuge.', page)
        self.assertIn('Notes without verified lexical evidence', page)
        self.assertLess(page.index('id="catalogue"'), page.index('id="unverified-notes"'))
        self.assertLess(page.index('id="unverified-notes"'), page.index('id="prompt"'))
        for link in parsed.links:
            self.assertIn(link['href'][1:], parsed.ids)

    def test_rejected_model_quote_is_not_a_verified_blockquote(self):
        report = fixture()
        note = report['notes'][0]
        note.update(validation_warnings=['The model quotation is not verbatim.'])
        note['citations'][0].update(quote='', rejected_quote='fabricated <em>quotation</em>')
        page = render_html(report)
        parsed = Links()
        parsed.feed(page)
        self.assertIn('Unverified model quotation (not a source quotation)', page)
        self.assertIn('fabricated &lt;em&gt;quotation&lt;/em&gt;', page)
        self.assertNotIn('fabricated', ''.join(parsed.blockquote_text))
        self.assertNotIn('em', parsed.tags)
        self.assertIn('The model quotation is not verbatim.', page)
        self.assertIn('href="#m-42"', page)

    def test_source_word_warning_and_rejected_citations_are_escaped(self):
        report = fixture()
        note = report['notes'][0]
        note.update(citations=[], source_word_verified=False,
                    original_source_word='<img src=x onerror=alert(1)>',
                    rejected_citations=[{'reference': 'm-999', 'quote': '<script>fake source</script>'}],
                    validation_warnings=['Lexical evidence requires review.'])
        page = render_html(report)
        parsed = Links()
        parsed.feed(page)
        self.assertIn('supplied source word was not verified', page)
        self.assertIn('Original model source word (before correction)', page)
        self.assertIn('Rejected model citations (unverified; not source quotations)', page)
        self.assertIn('&lt;script&gt;fake source&lt;/script&gt;', page)
        self.assertNotIn('script', parsed.tags)
        self.assertNotIn('img', parsed.tags)
        self.assertNotIn('fake source', ''.join(parsed.blockquote_text))

    def test_legacy_quote_fields_are_unverified_escaped_diagnostics(self):
        report = fixture()
        note = report['notes'][0]
        note['citations'][0].update(quote='<script>fabricated model quote</script>',
                                    original_quote='refuge without original spelling')
        page = render_html(report)
        parsed = Links()
        parsed.feed(page)
        self.assertEqual(parsed.blockquote_text, [])
        self.assertNotIn('blockquote', parsed.tags)
        self.assertNotIn('script', parsed.tags)
        self.assertIn('&lt;script&gt;fabricated model quote&lt;/script&gt;', page)
        self.assertIn('Legacy model quotation (unverified)', page)
        self.assertIn('Legacy original model quotation (unverified)', page)
        self.assertIn('A refuge or support.', page)

    def test_reference_only_citations_link_to_full_original_definitions(self):
        report = fixture()
        report['notes'][0]['citations'] = [{'reference': 'm-42'}]
        page = render_html(report)
        parsed = Links()
        parsed.feed(page)
        self.assertIn('A refuge or support.', page)
        self.assertIn('The sense supports refuge.', page)
        self.assertEqual(next(link for link in parsed.links if link.get('id') == 'note-1')['href'], '#m-42')
        self.assertNotIn('Legacy model quotation', page)
        self.assertNotIn('blockquote', parsed.tags)
        for link in parsed.links:
            self.assertIn(link['href'][1:], parsed.ids)

    def test_original_model_response_is_escaped_in_one_prompt_disclosure(self):
        report = fixture()
        raw = '{"unique_raw_payload": "<script>injected()</script><img src=x onerror=alert(1)>"}'
        report['model_response'] = {'text': raw}
        page = render_html(report)
        parsed = Links()
        parsed.feed(page)
        self.assertIn('Original model response (before citation checks)', page)
        self.assertEqual(page.count('unique_raw_payload'), 1)
        self.assertGreater(page.index('unique_raw_payload'), page.index('id="prompt"'))
        self.assertIn('&lt;script&gt;injected()&lt;/script&gt;', page)
        self.assertNotIn('script', parsed.tags)
        self.assertNotIn('img', parsed.tags)
        self.assertNotIn('unique_raw_payload', ''.join(parsed.blockquote_text))

    def test_selection_summary_shows_budget_and_escaped_priority_without_dangling_links(self):
        report = fixture()
        report['catalogue']['selection'] = {
            'strategy': 'rarest_first', 'frequency_list': 'rsc/<script>frequency</script>.txt',
            'prompt_char_limit': 20000, 'prompt_chars': 12000,
            'candidate_meanings': 120, 'selected_meanings': 3, 'omitted_meanings': 117,
            'omitted_words': ['<a href="#m-999">omitted word</a>'],
            'word_priority': [{'term': '<img src=x onerror=alert(1)>', 'frequency_rank': None,
                               'selected_meanings': 0, 'omitted_meanings': 4}],
        }
        page = render_html(report)
        parsed = Links()
        parsed.feed(page)
        self.assertIn('Catalogue selection', page)
        self.assertIn('Rarest first', page)
        self.assertIn('3 meaning blocks kept; 117 omitted.', page)
        self.assertIn('12000 / 20000', page)
        self.assertIn('Candidate meanings', page)
        self.assertIn('Full word priority and catalogue omissions', page)
        self.assertIn('Every selected block appears below', page)
        self.assertIn('&lt;script&gt;frequency&lt;/script&gt;', page)
        self.assertIn('&lt;img src=x onerror=alert(1)&gt;', page)
        self.assertNotIn('script', parsed.tags)
        self.assertNotIn('img', parsed.tags)
        self.assertNotIn('#m-999', [link['href'] for link in parsed.links])
        for link in parsed.links:
            self.assertIn(link['href'][1:], parsed.ids)


    def test_reference_annotations_hide_empty_explanations_and_keep_backlinks(self):
        report = fixture()
        report['summary'] = ''
        report['notes'][0]['explanation'] = ''
        page = render_html(report)
        self.assertNotIn('<aside class="rationale-box">', page)
        self.assertNotIn('<p class="rationale" dir="auto"></p>', page)
        self.assertIn('<aside class="citation-box">', page)
        self.assertIn('href="#note-1"', page)
        self.assertIn('A refuge or support.', page)

    def test_unplaced_annotations_are_escaped_review_data_without_guessed_links(self):
        report = fixture()
        report['unplaced_annotations'] = [{'annotation': {'term_id': 'missing',
            'target_text': '<img src=x onerror=alert(1)>', 'references': ['m-999']},
            'reason': 'Unknown term'}]
        page = render_html(report)
        parsed = Links()
        parsed.feed(page)
        self.assertIn('Annotations requiring review', page)
        self.assertIn('Unknown term', page)
        self.assertIn('&lt;img src=x onerror=alert(1)&gt;', page)
        self.assertNotIn('img', parsed.tags)
        self.assertNotIn('#m-999', [link['href'] for link in parsed.links])
        self.assertLess(page.index('id="annotation-review"'), page.index('id="prompt"'))

    def test_inline_gloss_classification_preserves_original_role(self):
        report = fixture()
        block = report['catalogue']['blocks'][1]
        block['evidence_kind'] = 'verified_inline_gloss'
        block['support_spans'] = [{'start': 0, 'end': 12, 'rule': 'explicit_colon'}]
        page = render_html(report)
        self.assertIn('source_context', page)
        self.assertIn('verified_inline_gloss', page)
        self.assertIn('original archival classification is preserved', page)
        self.assertIn('Original support spans and extraction evidence', page)
        self.assertEqual(block['definition_role'], 'source_context')

    def test_retrieval_supplied_and_cited_manifests_are_report_details(self):
        report = fixture()
        report['manifests'] = {'retrieved': ['m-42', 'm-999'], 'supplied': ['m-42'], 'cited': ['m-42']}
        report['timings'] = {'retrieval_seconds': 0.05}
        page = render_html(report)
        self.assertIn('Retrieved, supplied and cited meaning references', page)
        self.assertIn('Processing timings (seconds)', page)
        parsed = Links()
        parsed.feed(page)
        self.assertNotIn('#m-999', [link['href'] for link in parsed.links])


    def test_contextual_references_keep_links_and_their_original_roles(self):
        report = fixture()
        note = report['notes'][0]
        note.update(explanation='', evidence_status='contextual_reference',
                    reference_roles={'m-42': 'phrase_attestation', 'm-43': 'family_context'})
        page = render_html(report)
        parsed = Links()
        parsed.feed(page)
        self.assertEqual(next(link for link in parsed.links if link.get('id') == 'note-1')['href'], '#m-42')
        self.assertIn('Reference role: Phrase attestation', page)
        self.assertIn('Reference role: Source context', page)
        self.assertNotIn('id="unverified-note-1"', page)
        self.assertNotIn('Evidence validation warnings', page)
        for link in parsed.links:
            self.assertIn(link['href'][1:], parsed.ids)

    def test_offline_revalidation_metadata_does_not_claim_a_new_model_request(self):
        report = fixture()
        report['revalidation'] = {'model_called': False, 'restored_annotations': 3,
                                  'previous_warnings': ['<script>old rejected annotation</script>']}
        page = render_html(report)
        self.assertIn('Offline annotation revalidation', page)
        self.assertIn('&lt;script&gt;old rejected annotation&lt;/script&gt;', page)
        parsed = Links()
        parsed.feed(page)
        self.assertNotIn('script', parsed.tags)
        self.assertIn('Original model prompt.', page)


if __name__ == '__main__':
    unittest.main()
