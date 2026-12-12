from re import Pattern

from config import Config
from rsc.generics import clean, digits_numbers, arabic_harakat_tail, sentence_split, reformat_hamza, wide_arabic_pattern
from logger import LOG_INFO


class Word:
    def __init__(self, word, root, itype, senses, lexicon, index=0):
        self.word = word
        self.raw_word = clean(word)
        self.wide_word = wide_arabic_pattern(word)

        self.root = root
        self.itype = itype
        self.senses = senses

        self.index = index
        self.lexicon = lexicon

    def __repr__(self):
        lines = f'Word: {self.word}\n'
        lines+=f' root: {self.root}\n'
        lines+=f' itype: {self.itype}\n'
        lines+=f' senses: {self.senses}\n'
        return lines

    def find(self, pattern:Pattern):
        for sense in self.senses:
            for meaning in sense['meanings']:
                if pattern.search(reformat_hamza(meaning)):
                    return meaning

    def find_in_reference(self, senses):
        for internal_sense in senses:
            for internal_meaning in internal_sense['meanings']:
                if self.wide_word.search(internal_meaning):
                    sentences = sentence_split.split(internal_meaning)
                    for sentence in sentences:
                        if self.wide_word.search(sentence):
                            return sentence

    def explain(self, recursive: int = 0):
        recursive_limit = Config.General.get('recursive_limit', 1)
        LOG_INFO('   /? explaining ', self.word, f'({recursive}/{recursive_limit})')
        result = { 'meanings': [] }
        # print(self.senses)
        for sense in self.senses:
            result['meanings'].extend(sense['meanings'])
            # for meaning in sense['meanings']:
                # result += f'\n\t - {meaning}'
            if recursive < recursive_limit:
                for ref in sense['refs']:
                    LOG_INFO('    - searching reference', ref)
                    if ref.startswith('+') or ref.startswith('-'):
                        LOG_INFO('      ! relative reference', ref)
                        if 'references' not in result:
                            result['references'] = {}
                        try:
                            answer = self.find_in_reference(self.lexicon.words[list(self.lexicon.words.keys())[self.index + 1]].senses)
                            if answer:
                                result['references'][ref] = answer

                        except IndexError:
                            pass
                        pass
                    elif digits_numbers.match(ref):
                        # continue
                        LOG_INFO('      ! digital reference', ref)
                        if 'references' not in result:
                            result['references'] = {}
                            num = digits_numbers.match(ref).group()
                            for word, word_infos in self.lexicon.lexicon[self.root].items():
                                if word_infos['type'] == num:
                                    answer = self.find_in_reference(word_infos['senses'])
                                    if answer:
                                        result['references'][num] = answer
                                    else:
                                        result["references"][num] = Word(clean(word), self.root, word_infos['type'], word_infos['senses'], lexicon=self.lexicon).explain(recursive=recursive + 1)
                                    break
                            # print(digits_numbers.match(ref).group())

                        pass
                    elif arabic_harakat_tail.sub('', ref) in self.lexicon.words:
                        LOG_INFO('      ! textual reference', ref)
                        if 'references' not in result:
                            result['references'] = {}

                        w = self.lexicon.words[arabic_harakat_tail.sub('', ref)]
                        answer = self.find_in_reference(w.senses)
                        if answer:
                            result['references'][w.word] = answer
                        else:
                            result["references"][w.word] = w.explain(recursive=recursive + 1)
                        # result["references"][w.word] = w.explain(recursive=recursive + 1)
                        # result += '\n\t'
                        # result += lexicon_words[arabic_harakat_tail.sub('', ref)].explain(recursive=False)
                        pass

        return result
