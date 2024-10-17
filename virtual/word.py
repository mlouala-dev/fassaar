from rsc.generics import clean, digits_numbers, arabic_harakat_tail


class Word:
    def __init__(self, word, root, itype, senses, lexicon):
        self.word = word
        self.raw_word = clean(word)
        self.root = root
        self.itype = itype
        self.senses = senses

        self.lexicon = lexicon
    
    def __repr__(self):
        return self.word

    def explain(self, recursive: int = 0):
        print('   /? explaining ', self.word, f'({recursive})')
        result = { 'meanings': [] }
        # print(self.senses)
        for sense in self.senses:
            result['meanings'].extend(sense['meanings'])
            # for meaning in sense['meanings']:
                # result += f'\n\t - {meaning}'
            if recursive < 1:
                for ref in sense['refs']:
                    print('    - searching reference', ref)
                    if ref.startswith('+') or ref.startswith('-'):
                        print('      ! relative reference', ref)
                        if 'references' not in result:
                            result['references'] = {}
                            
                        pass
                    elif digits_numbers.match(ref):
                        # continue
                        print('      ! digital reference', ref)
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
                        print('      ! textual reference', ref)
                        if 'references' not in result:
                            result['references'] = {}

                        w = self.lexicon.words[arabic_harakat_tail.sub('', ref)]
                        result["references"][w.word] = w.explain(recursive=recursive + 1)
                        # result += '\n\t'
                        # result += lexicon_words[arabic_harakat_tail.sub('', ref)].explain(recursive=False)
                        pass

        return result
