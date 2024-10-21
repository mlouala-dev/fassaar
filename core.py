import re
import subprocess
from typing import List, AnyStr, Union, Generator, Any

from logger import LOG_WARNING
from config import Config
from rsc.generics import *
from rsc.lexicon import Lexicon
from virtual.word import Word
from virtual.llm import StandAlone


class _Memory:
    default_system_rule = "You answer the best you can in english language without any explanation except the translated text."
    def __init__(self):
        self.english = [{
            'role': 'system',
            'content': self.default_system_rule
        }]
        self.internal = [{
            'role': 'system',
            'content': f"You answer the best you can in asked language."
        }]
    
    def getInternal(self):
        return [self.internal[0]] + self.internal[-min(len(self.internal) - 1, Config.LLM['memory_length']):]
    
    def getEnglish(self):
        return [self.english[0]] + self.english[-min(len(self.english) - 1, Config.LLM['memory_length']):]


MEMORY = _Memory()


def stem_sentence(sentence:str) -> str:
    from farasa.stemmer import FarasaStemmer
    stemmer = FarasaStemmer()
    stemmed_sentence = stemmer.stem(sentence)

    return stemmed_sentence


def find_word(word:str, sentence:str) -> Generator[Any, Any, Any]:
    word = arabic_harakat_tail.sub('', word)
    if clean(word) in arabic_stopwords or soft_clean(word) in arabic_stopwords:
        return [None]
    
    has_output = None    

    if word in Lexicon.words:
        return Lexicon.words[word]
    
    elif soft_clean(word) in Lexicon.raw_words:
        # print(' ~ raw', word, 'found')
        right_word = None
        for w in Lexicon.raw_words[soft_clean(word)]:
            if arabic_harakat_tail.sub('', w.word) in sentence:
                right_word = w
                has_output = True
                yield right_word

        if not right_word:
            for w in Lexicon.raw_words[soft_clean(word)]:
                has_output = True
                yield w

    if not has_output:
        if arabic_harakat.fullmatch(word):
            word = arabic_harakat.sub('', word)

        pattern = re.compile(re.sub(f'([{"".join(arabic_hurufs)}])', r'\1[ًٌٍَُِّْ]{0,2}', word))

        for lexword in Lexicon.words.values():
            found = lexword.find(pattern)
            if found:
                yield (word, found)
    


def split_sentence(sentence:str, stemmed_sentence:str=None) -> Union[AnyStr, List]:
    if not stemmed_sentence:
        stemmed_sentence = stem_sentence(sentence)

    cleaned_sentence = re.sub(r'\s+', ' ', ''.join(re.findall(f'[,ﷺ،\.؟!?()\-:\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFBFF {arabic_numbers}A-Za-z0-9]+', sentence)))
    words = re.sub(r'\s+', ' ', ''.join(re.findall('[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFBFF ]+', stemmed_sentence))).split()

    return stemmed_sentence, cleaned_sentence, words


def advanced_translate(sentence:str, output_fn:callable, writing_fn:callable, intermediate_writing_fn:callable, intermediate_fn:callable, lang:str, process_flow=False, stem=True, stemmed_sentence=None, diacritize=False, base_rules=None) -> str:
    if diacritize:
        from farasa.diacratizer import FarasaDiacritizer 
        diacritizer = FarasaDiacritizer()
        sentence = diacritizer.diacritize(sentence)

    if stem and not stemmed_sentence:
        stemmed_sentence = stem_sentence(sentence)
    elif not stemmed_sentence:
        stemmed_sentence = sentence

    _, cleaned_sentence, words = split_sentence(sentence, stemmed_sentence)

    if process_flow:
        subprocess.Popen(
            [f"wsl.exe", "-d", "Ubuntu", "-u", "root", "service" , f"atom_brain", "start", '1'],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        )

    collection = {}

    for word in words:
        for right_word in find_word(word, cleaned_sentence):
            if isinstance(right_word, tuple):
                rword, explanation = right_word
                collection[rword] = {'meanings': explanation}

            elif right_word:
                collection[right_word.word] = right_word.explain(recursive=0)

    def finalize(txt:str):
        txt = clean_strips.sub('', txt)
        MEMORY.internal.append(
            {
                'role': 'assistant',
                'content': txt
            }
        )

        output_fn(txt)

        if process_flow:
            # subprocess.Popen(
            #     [f"wsl.exe", "-d", "Ubuntu", "-u", "root", "service" , f"atom_brain", "stop"],
            #     stdout=subprocess.PIPE,
            #     stderr=subprocess.PIPE,
            #     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            # )
            subprocess.Popen(
                [f"wsl.exe", "--shutdown"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            )


    def final_translation(txt:str):
        txt = clean_strips.sub('', txt)
        LOG_WARNING('translated to english: ', txt)

        intermediate_fn(txt)

        MEMORY.english.append(
            {
                'role': 'assistant',
                'content': txt
            }
        )
        MEMORY.internal.append(
                {
                    'role': 'user',
                    'content': f'''translate in {lang} the following text :
```
{txt}
```
Do NOT explain your translation, only provide the translated text.
NEVER add note after your translation.
'''
})

        StandAlone(
            MEMORY.getInternal(),
            llm_parameters={
                    "temperature": 0.1,
                    "repeat-penalty": 1.05,
                    # "n-predict": len(txt) * 2,
                    "mirostat": 0,
                },
            finished_callback=finalize,
            writing_callback=writing_fn,
            limit=len(txt) * 2,
            autorun=True
        )


    MEMORY.english.append({
                'role': 'user',
                'content': f"""Here are the definition of arabic words in english language, the definitions follows this scheme : ```{{`arabic_word`:{{`meanings`:[...], `references`: [...]}}}}```, the `references` refers to whats is explained in `meanings` section. If the arabic word has multiple meanings, pick the most adapted one depending on the context of the sentence and previous ones.
Definitions : 
```
{collection}
```

Translate the best you can the following text in english language using the definitions above :
```
{cleaned_sentence}
```
{("ALWAYS keep in mind that :" + base_rules) if len(base_rules) else ''}
Do NOT explain your translation, only provide the exact translated text without adding or removing anything from the original arabic.
NEVER add quotes around your translation.
"""
})

    StandAlone(
        MEMORY.getEnglish(),
        llm_parameters={
                "temperature": 0.1,
                # "n-predict": len(clean_sentence) * 3,
                "repeat-penalty": 1.05,
                "mirostat": 0,
            },
        # finished_callback=partial(commit, SRC_WORD, plain_text, definition),
        writing_callback=intermediate_writing_fn,
        finished_callback=final_translation,
        limit=len(cleaned_sentence) * 3,
        autorun=True
    )
