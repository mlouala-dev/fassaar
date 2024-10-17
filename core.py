import re
import subprocess
from rsc.generics import *
from rsc.lexicon import Lexicon
from virtual.llm import StandAlone


class _Memory:
    def __init__(self):
        self.english = [{
            'role': 'system',
            'content': f"You answer the best you can in english language without any explanation except the translated text."
        }]
        self.internal = [{
            'role': 'system',
            'content': f"You answer the best you can in asked language."
        }]

MEMORY = _Memory()


def advanced_translate(sentence:str, process_flow:bool, output_fn:callable, writing_fn:callable, intermediate_writing_fn:callable, intermediate_fn:callable, lang:str, stem=True, diacritize=False, verbose:bool=True) -> str:
    if process_flow:
        subprocess.Popen(
            [f"wsl.exe", "-d", "Ubuntu", "-u", "root", "service" , f"atom_brain", "stop"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        )

    if diacritize:
        from farasa.diacratizer import FarasaDiacritizer 
        diacritizer = FarasaDiacritizer()
        # print(stemmed_sentence)
        if verbose:
            print('diacritizing...')
        sentence = diacritizer.diacritize(sentence)

    if stem:
        from farasa.stemmer import FarasaStemmer
        stemmer = FarasaStemmer()
        if verbose:
            print('stemming...')
        stemmed_sentence = stemmer.stem(sentence)
        del stemmer
    else:
        stemmed_sentence = sentence

    clean_sentence = re.sub(r'\s+', ' ', ''.join(re.findall(f'[,ﷺ،\.؟!?()\-:\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFBFF {arabic_numbers}A-Za-z0-9]+', sentence)))
    words = re.sub(r'\s+', ' ', ''.join(re.findall('[,ﷺ،\.؟!?()\-:\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFBFF ]+', stemmed_sentence))).split()

    if process_flow:
        subprocess.Popen(
            [f"wsl.exe", "-d", "Ubuntu", "-u", "root", "service" , f"atom_brain", "start", '1'],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        )

    # if verbose:
    #     print('loaded lexicon of :', len(Lexicon.words), 'words')

    collection = {}

    for word in words:
        # print('searching', word)
        # print('removing tail harakat...', arabic_harakat_tail.sub('', word))
        word = arabic_harakat_tail.sub('', word)
        if clean(word) in arabic_stopwords or soft_clean(word) in arabic_stopwords:
            # print(' x passing', word)
            continue

        res = ''
        if word in Lexicon.words:
            # print('  = word', word, 'found')
            w = Lexicon.words[word]
            collection[w.word] = w.explain(recursive=0)
        
        elif soft_clean(word) in Lexicon.raw_words:
            # print(' ~ raw', word, 'found')
            right_word = None
            for w in Lexicon.raw_words[soft_clean(word)]:
                if arabic_harakat_tail.sub('', w.word) in clean_sentence    :
                    right_word = w
                    # print(' == found best word', right_word)
                    break

            if not right_word:
                for w in Lexicon.raw_words[soft_clean(word)]:
                    collection[w.word] = w.explain(recursive=0)

            else:
                collection[right_word.word] = right_word.explain(recursive=0)

    def finalize(txt:str):
        MEMORY.internal.append(
            {
                'role': 'assistant',
                'content': txt
            }
        )
        output_fn(txt)


    def final_translation(txt:str):
        if verbose:
            print('translated to english: ', txt)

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
'''
})

        StandAlone(
            MEMORY.internal,
            llm_parameters={
                    "temperature": 0.1,
                    "repeat-penalty": 1,
                    "mirostat": 0,
                },
            finished_callback=finalize,
            writing_callback=writing_fn,
            autorun=True
        )


    MEMORY.english.append({
                'role': 'user',
                'content': f"""Here are the definition of arabic words in english language : 
```
{collection}
```

Translate the best you can the following text in english language using the definitions above :
```
{clean_sentence}
```
Do NOT explain your translation, only provide the translated text.
"""
})

    StandAlone(
        MEMORY.english,
        llm_parameters={
                "temperature": 0.1,
                "repeat-penalty": 1,
                "mirostat": 0,
            },
        # finished_callback=partial(commit, SRC_WORD, plain_text, definition),
        writing_callback=intermediate_writing_fn,
        finished_callback=final_translation,
        autorun=True
    )
