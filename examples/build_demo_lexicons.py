"""Build the bundled dictionary assets from original demonstration entries."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
ENTRIES = (
    ("كتب", "كِتَابٌ", "مجموعة صفحات مرتّبة للقراءة."),
    ("طول", "طَاوِلَةٌ", "سطح مستوٍ توضع عليه الأشياء."),
    ("صغر", "صَغِيرٌ", "قليل الحجم أو قليل السن."),
    ("قرأ", "يَقْرَأُ", "ينظر في كلام مكتوب ليفهمه."),
    ("طفل", "طِفْلٌ", "إنسان في أول سنوات حياته."),
    ("قصص", "قِصَّةٌ", "كلام يروي أحداثًا مترابطة."),
    ("قصر", "قَصِيرَةٌ", "قليلة الطول أو المدّة."),
)
COMMON_WORDS = "في\nمن\nعلى\nإلى\nعن\nمع\n"

SCHEMA = """
PRAGMA user_version=3;
CREATE TABLE lexicons(id INTEGER PRIMARY KEY, slug TEXT, name TEXT, description TEXT);
CREATE TABLE roots(id INTEGER PRIMARY KEY, lexicon_id INTEGER, root_text TEXT);
CREATE TABLE entries(id INTEGER PRIMARY KEY, lexicon_id INTEGER, root_id INTEGER,
    headword TEXT, entry_type TEXT, position INTEGER);
CREATE TABLE senses(id INTEGER PRIMARY KEY, entry_id INTEGER, position INTEGER);
CREATE TABLE meanings(id INTEGER PRIMARY KEY, sense_id INTEGER, meaning_text TEXT, position INTEGER);
CREATE TABLE sense_references(id INTEGER PRIMARY KEY, sense_id INTEGER, reference_text TEXT, position INTEGER);
CREATE TABLE article_terms(entry_id INTEGER, role TEXT);
CREATE TABLE source_sense_units(sense_id INTEGER, entry_id INTEGER, unit_kind TEXT,
    extraction_method TEXT, extraction_metadata_json TEXT, source_book_id INTEGER, article_id INTEGER);
CREATE TABLE book_articles(id INTEGER PRIMARY KEY, heading TEXT, article_text TEXT);
CREATE TABLE sense_source_rows(sense_id INTEGER, source_row_id INTEGER, position INTEGER);
CREATE TABLE book_rows(id INTEGER PRIMARY KEY, source_book_id INTEGER, source_rowid INTEGER,
    page INTEGER, idx INTEGER, row_kind TEXT, content BLOB);
"""


def build_database(destination):
    with TemporaryDirectory(dir=destination.parent) as directory:
        database = Path(directory) / destination.name
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.executescript(SCHEMA)
            connection.execute(
                "INSERT INTO lexicons VALUES (1, 'demo', 'Fassaar demo lexicon', ?)",
                ("Original sample entries for the offline demonstration.",),
            )
            for entry_id, (root, headword, definition) in enumerate(ENTRIES, 1):
                connection.execute("INSERT INTO roots VALUES (?, 1, ?)", (entry_id, root))
                connection.execute("INSERT INTO entries VALUES (?, 1, ?, ?, '', 1)",
                                   (entry_id, entry_id, headword))
                connection.execute("INSERT INTO senses VALUES (?, ?, 1)", (entry_id, entry_id))
                connection.execute("INSERT INTO meanings VALUES (?, ?, ?, 1)",
                                   (entry_id, entry_id, definition))
        database.replace(destination)


def main():
    engine_data = ROOT / "fassaar_engine" / "rsc"
    engine_data.mkdir(parents=True, exist_ok=True)
    build_database(engine_data / "demo-lexicon.sqlite")
    (engine_data / "freqlist.txt").write_text(COMMON_WORDS, encoding="utf-8", newline="\n")

    legacy_data = {}
    for root, headword, definition in ENTRIES:
        legacy_data.setdefault(root, {})[headword] = {
            "type": "", "senses": [{"meanings": [definition], "refs": []}],
        }
    encoded = json.dumps(legacy_data, ensure_ascii=False, indent=2) + "\n"
    for package in ("fassaar", "standalone"):
        resources = ROOT / package / "rsc"
        resources.mkdir(parents=True, exist_ok=True)
        (resources / "lexicon.json").write_text(encoded, encoding="utf-8", newline="\n")
        (resources / "freqlist.txt").write_text(COMMON_WORDS, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
