import unittest
from pathlib import Path
from unittest.mock import patch

from fassaar_engine.report_v2.lexical_segments import choices, render, segment
from fassaar_engine.report_v2.preselection import _validate
from fassaar_engine.report_v2.quotations import align, excerpt
from fassaar_engine.report_v2.selection import fit_catalogue
from fassaar_engine.report_v2.pipeline import prompt_char_count
from fassaar_engine.tests.test_report_selection import block, catalogue


class SegmentTests(unittest.TestCase):
    def setUp(self):
        cache = patch.dict("os.environ", FASSAAR_PRESELECTION_CACHE="off")
        cache.start()
        self.addCleanup(cache.stop)

    source = "لا تصحب الملائكة رفقة فيها جرس"
    definition = "وفي الحديث «لا تصحب الملائكة رفقة فيها جرس» هُوَ الجُلْجُل الذي يعلق على الدواب، قيل إنما كرهه لأنه يدل على أصحابه."

    def item(self, source, definition):
        b = block(1,"جرس",definition=definition)
        [(hit,_)] = align(source,lambda _: [b])
        b["explained_quote"] = hit
        return b

    def fit(self, b, preselection=None):
        return fit_catalogue(catalogue([b]), self.source, "fr", "", Path(__file__), 12000,
                             screen_settings=dict(provider="ollama", route="ollama_cloud", model="gemma4:31b"), preselection=preselection, frequency_index=({},100))

    def test_usage_and_reason(self):
        b = self.item(self.source,self.definition)
        spans = segment(b,excerpt(self.definition,b["explained_quote"],280))
        self.assertEqual([s["kind"] for s in spans],
                         ["QUOTATION","LEXICAL_GLOSS","USAGE_CONTEXT","INTERPRETATION"])
        self.assertEqual([s["id"] for s in choices(spans)],["2"])
        self.assertEqual(render(b,spans,["1","2","3","4"]), "هُوَ الجُلْجُل")

    def test_metaphor_and_following_clause(self):
        text = "أتاني يمشي أتيته هرولة"
        definition = "«أتاني يمشي أتيته هرولة» الهرولة: بين المشي والعدو وهو كناية عن سرعة الإجابة، وقبول التوبة."
        b = self.item(text,definition)
        spans = segment(b, excerpt(definition,b["explained_quote"],280))
        self.assertEqual([s["kind"] for s in spans],
                         ["QUOTATION","LEXICAL_GLOSS","INTERPRETATION","INTERPRETATION"])

    def test_mixed_technical_entry(self):
        raw = "الولاء: رابطة شرعية تنشأ عن العتق، ويترتب عليه حكم آخر."
        b = block(1,"الولاء",definition=raw)
        spans = segment(b,raw)
        self.assertEqual(render(b,spans,["2","1"]), "الولاء: رابطة شرعية تنشأ عن العتق")
        self.assertEqual(raw[spans[0]["start"]:spans[0]["end"]],render(b,spans,["1"]))

    def test_no_interpretation_only_record(self):
        src = "لا تسبوا الدهر فإن الله هو الدهر"
        raw = "«لا تسبوا الدهر فإن الله هو الدهر» قد قيل معناه: إن الله فاعل ما يضاف إلى الدهر من الخير والشر."
        b = self.item(src,raw)
        self.assertFalse(choices(segment(b,excerpt(raw,b["explained_quote"],280))))
        with patch("fassaar_engine.report_v2.preselection._decide") as request:
            self.assertFalse(self.fit(b,{})[0]["supplied_references"])
            request.assert_not_called()

    def test_id_contract(self):
        batch = {"m-1":{"segments":{"2":[]}}}
        self.assertEqual(_validate({"m-1":[2]},batch), {"m-1":["2"]})
        for raw in ({}, {"m-1":["1"]}, {"m-1":"KEEP"}, {"m-1":["2",2]},
                    {"m-1":[True]}, {"m-1":["invented text"]}, {"m-1":[], "m-2":[]}):
            with self.assertRaises(ValueError):
                _validate(raw,batch)

    def test_sizing_offsets_and_archive(self):
        b = self.item(self.source,self.definition)
        with patch.dict("os.environ", OLLAMA_API_KEY="test"), patch(
                "fassaar_engine.report_v2.preselection._decide", return_value={"m-1":["2"]}) as request:
            selected, messages, size = self.fit(b,{})
            request.assert_called_once()
            options = request.call_args.args[1]["references"]["m-1"]["segments"]
            self.assertEqual(options,{"2":["LEXICAL_GLOSS","هُوَ الجُلْجُل"]})
        self.assertEqual(self.definition,selected["blocks"][0]["definition"])
        self.assertEqual(size,prompt_char_count(messages,output_format="json"))
        self.assertNotIn("الدواب",messages[1]["content"])
        self.assertIn("هُوَ الجُلْجُل",messages[1]["content"])
        self.assertEqual([s["id"] for s in selected["selection"]["lexical_segments"]["m-1"]
                          if s["selected"]], ["2"])

    def test_off_and_invalid_response_stay_filtered(self):
        b = self.item(self.source,self.definition)
        local = self.fit(b)[0]
        with patch.dict("os.environ", OLLAMA_API_KEY="test"), patch(
                "fassaar_engine.report_v2.preselection._decide", side_effect=TimeoutError), self.assertWarns(UserWarning):
            fallback = self.fit(b,{})[0]
        self.assertEqual(fallback["selection"]["preselection"]["status"],"fallback")
        for result in (local,fallback):
            self.assertEqual(result["prompt_excerpts"],{"m-1":"هُوَ الجُلْجُل"})

    def test_isolate_malformed_decision(self):
        data = catalogue([block(1,"جرس",definition="جرس: جلجل"),block(2,"رفقة",definition="رفقة: جماعة")])
        with patch.dict("os.environ", OLLAMA_API_KEY="test"), patch(
                "fassaar_engine.report_v2.preselection._decide", return_value={"m-1":["1"],"m-2":["invented text"]}):
            selected, messages, _ = fit_catalogue(data,self.source,"fr","",Path(__file__),12000,
                                                  screen_settings=dict(provider="ollama", route="ollama_cloud", model="gemma4:31b"),
                                                  preselection={},frequency_index=({},100))
        self.assertEqual(selected["supplied_references"], ["m-1"])
        self.assertEqual(selected["selection"]["preselection"]["invalid_decisions"], ["m-2"])
        self.assertNotIn("invented text",messages[1]["content"])

    def test_non_contiguous_selection_keeps_source_order(self):
        b = block(1,"جرس", definition="الجرس: صوت، عبارة أخرى، الجرس: جلجل")
        with patch.dict("os.environ", OLLAMA_API_KEY="test"), patch(
                "fassaar_engine.report_v2.preselection._decide", return_value={"m-1":["3","1"]}):
            selected = self.fit(b,{})[0]
        self.assertEqual(selected["prompt_excerpts"]["m-1"],"الجرس: صوت … الجرس: جلجل")
