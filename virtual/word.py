from re import Pattern

from rsc.generics import clean, digits_numbers, arabic_harakat_tail, sentence_split, reformat_hamza
from logger import LOG_INFO


class Word:
    def __init__(self, word, root, itype, senses, lexicon, index=0):
        self.word = word
        self.raw_word = clean(word)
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

    def explain(self, recursive: int = 0):
        LOG_INFO('   /? explaining ', self.word, f'({recursive})')
        result = { 'meanings': [] }
        # print(self.senses)
        for sense in self.senses:
            result['meanings'].extend(sense['meanings'])
            # for meaning in sense['meanings']:
                # result += f'\n\t - {meaning}'
            if recursive < 1:
                for ref in sense['refs']:
                    LOG_INFO('    - searching reference', ref)
                    if ref.startswith('+') or ref.startswith('-'):
                        LOG_INFO('      ! relative reference', ref)
                        if 'references' not in result:
                            result['references'] = {}
                        try:
                            for internal_sense in self.lexicon.words[list(self.lexicon.words.keys())[self.index + 1]].senses:
                                for internal_meaning in internal_sense['meanings']:
                                    if self.word in internal_meaning:
                                        LOG_INFO(self.word, 'found in relative reference')
                                        sentences = sentence_split.split(internal_meaning)
                                        for sentence in sentences:
                                            if self.word in sentence:
                                                result['references'][ref] = sentence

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
                                    result["references"][num] = Word(clean(word), self.root, word_infos['type'], word_infos['senses'], lexicon=self.lexicon).explain(recursive=recursive + 1)
                                    break
                            # print(digits_numbers.match(ref).group())
                            
                        pass
                    elif arabic_harakat_tail.sub('', ref) in self.lexicon.words:
                        LOG_INFO('      ! textual reference', ref)
                        if 'references' not in result:
                            result['references'] = {}

                        w = self.lexicon.words[arabic_harakat_tail.sub('', ref)]
                        result["references"][w.word] = w.explain(recursive=recursive + 1)
                        # result += '\n\t'
                        # result += lexicon_words[arabic_harakat_tail.sub('', ref)].explain(recursive=False)
                        pass

        return result
