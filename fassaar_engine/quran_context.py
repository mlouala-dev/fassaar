"""Resolve Quran quotations using Hujja's annotations and offline editions."""

import json
import sqlite3
from contextlib import ExitStack, closing
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
ARABIC_DIR = HERE / "rsc/quran"
DATABASE = HERE / "rsc/quran-translations/tanzil.sqlite"
EDITION_FILE = HERE / "rsc/tanzil-editions.json"
EDITIONS = json.loads(EDITION_FILE.read_text(encoding="utf-8"))

from .quran_alignment import QuranIndex, verse_tokens
from .quran_corpus import read_verses

LANGUAGE_ALIASES = {
    "english": "en",
    "french": "fr",
    "fra": "fr",
    "fre": "fr",
    "français": "fr",
    "francais": "fr",
    "arabic": "ar",
    "urdu": "ur",
    "spanish": "es",
    "german": "de",
}


@lru_cache(maxsize=1)
def arabic_index():
    return QuranIndex(read_verses(ARABIC_DIR))


@lru_cache(maxsize=1)
def arabic_verses():
    # Database jobs only need keyed lookup. Building the detector in every
    # worker would repeat the full alignment index for already reviewed texts.
    return {
        (s, a): text
        for edition, s, a, text in read_verses(ARABIC_DIR)
        if edition == "uthmani"
    }


def original_verse(surah, ayah):
    text = arabic_verses().get((surah, ayah))
    if text is None:
        raise ValueError(f"Unknown Quran verse {surah}:{ayah}")
    if ayah == 1:
        text = text[verse_tokens(surah, ayah, text)[0].start :]
    return text


def free_text_matches(text):
    return [hit for hit in arabic_index().detect(text) if hit["status"] == "auto"]


def _translation(db, language, edition, surah, ayah):
    row = db.execute(
        """SELECT e.translator, t.translation, e.metadata FROM translations t
           JOIN editions e USING (language)
           WHERE t.language=? AND e.edition=? AND t.surah=? AND t.ayah=?""",
        (language, edition, surah, ayah),
    ).fetchone()
    if row is None:
        raise ValueError(
            f"Missing {edition} {surah}:{ayah}. Run setup_tanzil.py again."
        )
    translator, translation, metadata = row
    result = {"edition": edition, "translator": translator, "translation": translation}
    if edition == "fr.chiadmi":
        result["surah_title"] = json.loads(metadata)["SurahTitles"][str(surah)]
    return result


def references(text, language, matches):
    """Resolve only this passage and language. None means unannotated free text."""
    if matches is None:
        matches = free_text_matches(text)
    if not matches:
        return []
    code = language.strip().lower().replace("_", "-").split("-")[0]
    code = LANGUAGE_ALIASES.get(code, code)
    edition = EDITIONS.get(code)
    result = []
    with ExitStack() as stack:
        if edition:
            if not DATABASE.is_file():
                raise ValueError(
                    "Missing Quran translations. Repair the bundled Tanzil data."
                )
            db = stack.enter_context(
                closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro", uri=True))
            )
        for match in matches:
            segments = [
                {"start": a, "end": b, "text": text[a:b]} for a, b in match["segments"]
            ]
            verses = []
            for ref in match["refs"]:
                surah, ayah = ref["surah"], ref["ayah"]
                verse = {
                    "surah": surah,
                    "ayah": ayah,
                    "complete": ref["complete"],
                    "arabic": original_verse(surah, ayah),
                }
                if edition:
                    verse.update(_translation(db, code, edition, surah, ayah))
                verses.append(verse)
            result.append({"segments": segments, "verses": verses})
    return result
