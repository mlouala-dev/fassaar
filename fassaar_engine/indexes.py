"""Build desktop indexes from bundled resources only, outside the application directory."""
import gzip
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from . import DEFAULT_INDEX, DEFAULT_LEXICON
from . import frequency_index as frequency, morphology_index as morphology
from .report_v2.search_index import open_search_index
from .semantic_index import readonly, writer_lock

SEED = DEFAULT_LEXICON.parent / "corpus.tsv.gz"


def _seed(db, seed, lexicon_hash):
    """The snapshot contains normalized vocabulary and de-duplicated body counts only."""
    with gzip.open(seed, 'rt', encoding='utf8') as stream, db:
        version, source, books, tokens = next(stream).strip().split('\t')
        if version != 'fassaar/1' or source != lexicon_hash:
            raise ValueError('Corpus statistics and dictionary versions differ.')
        if not db.execute("SELECT 1 FROM sources WHERE source='corpus'").fetchone():
            for line in stream:
                row = line.rstrip('\n').split('\t')
                if len(row) == 2:
                    db.execute('INSERT INTO forms VALUES (?,?)', row)
                else:
                    book, term, n = row
                    db.execute("INSERT INTO counts VALUES (?,'body',?,?,?)",
                               ('book:' + book, term, int(n), int(n)))
            db.execute("INSERT INTO sources VALUES ('corpus',?)", (source,))
        return int(books), int(tokens)


def build_frequency(index, stats, output, notify, *, seed=SEED, lexicon=DEFAULT_LEXICON):
    identity = json.dumps(dict(version=frequency.VERSION, lexicon=stats['source_sha256'],
                               seed=frequency.sha(seed)), sort_keys=True)
    if output.exists():
        with closing(readonly(output)) as old:
            meta = dict(old.execute('SELECT * FROM meta'))
            if meta.get('ready') == '1' and meta.get('identity') == identity:
                return
            if 'tokens' not in meta:
                raise ValueError('Unrecognized frequency database')
    work = output.with_name(output.name + '.building')
    with closing(sqlite3.connect(work)) as db, closing(readonly(lexicon)) as lex:
        db.executescript(frequency.SCHEMA)
        with db:
            db.execute("INSERT OR IGNORE INTO meta VALUES('identity',?)", (identity,))
            if dict(db.execute('SELECT * FROM meta'))['identity'] != identity:
                raise ValueError(f'Incompatible checkpoint. Move {work} before retrying.')
        notify('Reading aggregated Arabic word counts…')
        books, tokens = _seed(db, seed, stats['source_sha256'])
        known = {r[0] for r in index.execute(
            "SELECT normalized FROM entry_keys UNION SELECT form FROM form_aliases UNION SELECT form FROM gloss_forms")}
        canonical = frequency.counter_for(known)
        for key, name in lex.execute('SELECT id,slug FROM lexicons ORDER BY id'):
            notify('Counting dictionary words · ' + name)
            frequency.count_source(db, 'lex:' + name, name, frequency.lexical_records(lex, key), canonical)
        notify('Combining corpus and dictionary frequencies…')
        nb, nl, nt = frequency.finish(db, identity)
        if (nb, nt) != (books, tokens) or db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('Invalid corpus counts or damaged database')
    os.replace(work, output)


def build_local(level='search', notify=print, *, search=DEFAULT_INDEX):
    if level not in ('search', 'frequency', 'morphology'):
        raise ValueError('Unknown lexical index')
    search = Path(search).resolve()
    search.parent.mkdir(parents=True, exist_ok=True)
    notify('Preparing dictionary and phrase search…')
    with writer_lock(search), open_search_index(DEFAULT_LEXICON, search) as (index, stats, warnings):
        if not search.exists() or any('in-memory' in warning for warning in warnings):
            raise RuntimeError('Could not persist the search index')
        if level == 'search':
            return
        freq = search.parent / 'frequency.sqlite'
        build_frequency(index, stats, freq, notify)
        if level == 'morphology':
            notify('Analysing Arabic forms…')
            with closing(readonly(freq)) as db:
                morphology.generate(db, index, stats, search.parent / 'morphology.sqlite')
