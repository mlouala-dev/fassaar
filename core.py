import re
from PyQt6.QtCore import QRunnable
from farasa.stemmer import FarasaStemmer
from typing import List, AnyStr, Union, Generator, Any

from logger import LOG_INFO, LOG_WARNING
from config import Config
from rsc.generics import *
from rsc.lexicon import Lexicon
from virtual.word import Word
from virtual.llm import StandAlone


class _Memory:
    default_system_rule = "You answer the best you can in french language without any explanation except the translated text."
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


class Stemmer(QRunnable):
    def __init__(self, sentence:str, callback:callable):
        super().__init__()
        self.sentence = sentence
        self.callback = callback
    
    def run(self):
        stemmer = FarasaStemmer()
        stemmed_sentence = stemmer.stem(self.sentence)

        self.callback(stemmed_sentence)


def stem_sentence(sentence:str) -> str:
    stemmer = FarasaStemmer()
    stemmed_sentence = stemmer.stem(sentence)

    return stemmed_sentence


def find_word(word:str, sentence:str) -> Generator[Any, Any, Any]:
    word = arabic_harakat_tail.sub('', word)
    if clean(word) in arabic_stopwords or soft_clean(word) in arabic_stopwords:
        return [None]
    
    has_output = None    
    count = 0
        
    if word in Lexicon.words:
        LOG_INFO(f'best (for {word})')
        return Lexicon.words[word], Lexicon.words[word].explain(recursive=0)
    
    elif soft_clean(word) in Lexicon.raw_words:
        LOG_INFO(' ~ raw', word, 'found')
        right_word = None
        for w in Lexicon.raw_words[soft_clean(word)]:
            has_output = True
            if arabic_harakat_tail.sub('', w.word) in sentence:
                right_word = w
                LOG_INFO(f'from 1 (for {word}) :', w)
                yield right_word, w.explain(recursive=0)
                break
            else:
                LOG_INFO(f'from 2 (for {word}) :', w)
                yield w, w.explain(recursive=0)
                count += 1
                if count >= 2:
                    break

    if not has_output:
        count = 0
        
        pattern = wide_arabic_pattern(word)

        for lexword in Lexicon.words.values():
            found = lexword.find(pattern)
            if found:
                LOG_INFO(f'from 3 (for {word}) :', found)
                yield word, found
                count += 1
                if count >= 2:
                    break
    

def split_sentence(sentence:str, stemmed_sentence:str=None) -> Union[AnyStr, List]:
    if not stemmed_sentence:
        stemmed_sentence = stem_sentence(sentence)

    cleaned_sentence = re.sub(r'\s+', ' ', ''.join(re.findall(f'[,ﷺ،\.؟!?()\-:\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFBFF {arabic_numbers}A-Za-z0-9]+', sentence)))
    words = re.sub(r'\s+', ' ', ''.join(re.findall('[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFBFF ]+', stemmed_sentence))).split()

    return stemmed_sentence, cleaned_sentence, words


def collect(words, cleaned_sentence):
    collection = {}
    for word in words:
        for right_word, explanation in find_word(word, cleaned_sentence):
            if not isinstance(right_word, Word):
                collection[right_word] = {'meanings': explanation}

            elif right_word:
                collection[right_word.word] = explanation
                
    if Config.General['debug']:
        import json
        import time
        c = {k: v for k, v in collection.items()}
        c['source'] = cleaned_sentence
        c['words'] = words
        
        json.dump(c, open(Config.getLocalPath(Config.General['debug_path'], f'{str(int(time.time()))}.json'), mode="w", encoding='utf-8'), indent=2, ensure_ascii=False)
        
    return collection


def format_request(collection=None, cleaned_sentence='', base_rules=""):
    if collection:
        result = f"""Here are the definition of arabic words in english language, the definitions follows this scheme : ```{{`arabic_word`:{{`meanings`:[...], `references`: [...]}}}}```, the `references` refers to whats is explained in `meanings` section. If the arabic word has multiple meanings, pick the most adapted one depending on the context of the sentence and previous ones.
Pay attention to the examples and corresponding within the definitions.

Definitions : 
```
{collection}
```

Translate the best you can the following text in french language using the definitions above :
```
{cleaned_sentence}
```
{("ALWAYS keep in mind that :" + base_rules) if len(base_rules) else ''}
Do NOT explain your translation, only provide the translated text in french.
NEVER omit a part of the original arabic text and translate everything.
"""
    else:
        result = f"""
Translate the best you can the following text in french language :
```
{cleaned_sentence}
```
"""
    return result


def advanced_translate(sentence:str, output_fn:callable, writing_fn:callable, intermediate_writing_fn:callable, intermediate_fn:callable, error_fn:callable, lang:str, process_flow=False, stem=True, stemmed_sentence=None, diacritize=False, base_rules=None, context_size=-1) -> str:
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
        silent_call(f"wsl.exe", "-d", "Ubuntu", "-u", "root", "service" , f"atom_brain", "start", '1', 'fassaar')

    collection = collect(words, cleaned_sentence)

    llm_parameters = {
        "temperature": Config.LLM['temperature'],
        "repeat-penalty": 1.05,
        # "n-predict": len(txt) * 2,
        "mirostat": Config.LLM['mirostat'],
    }
    
    if context_size > 0:
        llm_parameters['ctx-size'] = context_size

    def finalize(txt:str):
        txt = clean_strips.sub('', txt)
        MEMORY.english.extend([
            {
                'role': 'user',
                'content': format_request(None, cleaned_sentence, base_rules)
            },
            {
                'role': 'assistant',
                'content': txt
            },
        ])
        output_fn(txt)
        if process_flow:
            silent_call(f"wsl.exe", "--shutdown")
    
    StandAlone(
        [MEMORY.english[0], {
            'role': 'user',
            'content': format_request(collection, cleaned_sentence, base_rules)
        }],
        llm_parameters=llm_parameters,
        # finished_callback=partial(commit, SRC_WORD, plain_text, definition),
        error_callback=error_fn,
        writing_callback=intermediate_writing_fn,
        finished_callback=finalize,
        limit=len(cleaned_sentence) * 3,
        autorun=True
    )

