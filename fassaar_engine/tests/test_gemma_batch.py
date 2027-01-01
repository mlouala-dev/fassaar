"""Gemma request packing is independent of persistent v1 cache boundaries."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fassaar_engine.report_v2 import preselection as pre, screen_cache


class GemmaBatchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict("os.environ", OLLAMA_API_KEY="fixture",
                         FASSAAR_PRESELECTION_CACHE=str(Path(folder.name) / "screen.sqlite"))
        env.start()
        self.addCleanup(env.stop)
        self.refs = [f"m-{n}" for n in range(1, 50)]
        self.projection = {"terms": [], "meanings": {
            ref: dict(headword="لفظ", source="lexicon", definition='شرح "لفظ"')
            for ref in self.refs}}
        self.segments = {ref: [dict(id="1", kind="LEXICAL_GLOSS", start=0, end=9)]
                         for ref in self.refs}
        self.calls = []
        mock = patch.object(pre, "_decide", side_effect=self.reply)
        mock.start()
        self.addCleanup(mock.stop)

    def reply(self, key, payload):
        self.calls.append(payload)
        return {ref: ["1"] for ref in payload["references"]}

    def screen(self):
        return pre.screen(self.projection, "نص", {"type": "hadith"}, self.segments, dict(provider="ollama", route="ollama_cloud", model="gemma4:31b"))[1]

    def test_new_batches_and_legacy_reader(self):
        self.assertEqual(self.screen()["requests"], 2)
        self.assertEqual([len(x["references"]) for x in self.calls], [36, 13])
        with patch.object(pre, "_MAX_REFERENCES", 12):
            result = self.screen()
        self.assertEqual((result["requests"], result["cache_hits"]), (0, 5))

    def test_old_keys_hit_and_only_missing_groups_are_sent(self):
        self.screen()
        refs = {k: v for call in self.calls for k, v in call["references"].items()}
        with screen_cache.open_cache() as db:
            db.execute("DELETE FROM gemma_selections")
            for offset in (0, 24):
                batch = {ref: refs[ref] for ref in self.refs[offset:offset+12]}
                payload = dict(source="نص", context={"type":"hadith"}, references=batch)
                digest = screen_cache.fingerprint(pre.MODEL, pre.GUIDE, payload)
                screen_cache.write(db, digest, {ref: [] for ref in batch})
        self.calls.clear()
        info = self.screen()
        self.assertEqual((info["requests"], info["cache_hits"]), (1, 2))
        self.assertEqual(list(self.calls[0]["references"]), self.refs[12:24] + self.refs[36:])
        self.assertEqual(info["decisions"]["m-1"], [])
        self.assertEqual(self.screen()["requests"], 0)

    def test_character_limit_includes_guide_escaping_and_context(self):
        with patch.object(pre, "_MAX_PROMPT_CHARS", 1800):
            info = self.screen()
        self.assertEqual(info["status"], "completed")
        self.assertGreater(len(self.calls), 5)
        self.assertLessEqual(max(len(pre._prompt(p)) for p in self.calls), 1800)
        self.assertEqual([k for p in self.calls for k in p["references"]], self.refs)
        self.assertEqual(self.screen()["cache_hits"], 5)

    def test_invalid_decision_never_poisoned_sibling_groups(self):
        def bad(key, payload):
            result = self.reply(key, payload)
            result.pop("m-20", None)
            return result
        with patch.object(pre, "_decide", side_effect=bad):
            self.assertEqual(self.screen()["invalid_decisions"], ["m-20"])
        self.calls.clear()
        self.assertEqual(self.screen()["cache_hits"], 4)
        self.assertEqual(list(self.calls[0]["references"]), self.refs[12:24])

    def test_oversized_single_entry_falls_back_without_sending(self):
        with patch.object(pre, "_MAX_PROMPT_CHARS", 100), self.assertWarns(UserWarning):
            self.assertEqual(self.screen()["status"], "fallback")
        self.assertFalse(self.calls)
