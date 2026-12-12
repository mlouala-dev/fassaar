import json
import os
from pathlib import Path

from rsc.generics import arabic_harakat_tail_dhamma, soft_clean
import virtual.word


class _Lexicon:
    def __init__(self, lexicon:list):
        self.lexicon = lexicon
        self.words = {}
        self.raw_words = {}

lexicon_path = Path(os.environ.get('FASSAAR_STANDALONE_LEXICON') or Path(__file__).with_name('lexicon.json'))
with lexicon_path.open(encoding='utf-8') as lexicon_file:
    Lexicon = _Lexicon(json.load(lexicon_file))


for root, root_content in Lexicon.lexicon.items():
    for word, word_infos in root_content.items():
        word_obj = virtual.word.Word(word, root, word_infos['type'], word_infos['senses'], lexicon=Lexicon, index=len(Lexicon.words))
        Lexicon.words[arabic_harakat_tail_dhamma.sub('', word)] = word_obj

        try:
            Lexicon.raw_words[soft_clean(word)].append(word_obj)

        except KeyError:
            Lexicon.raw_words[soft_clean(word)] = [word_obj]

# print(Lexicon.words[list(Lexicon.words.keys())[3]])
# Lexicon.words[list(Lexicon.words.keys())[3]].explain()
# print(Lexicon.raw_words['حراسة'][0].explain())
# print(Lexicon.words[list(Lexicon.words.keys())[4]])[]
