import re

class Regex:
    all_spaces = re.compile(r'\s+')


class Line:
    def __init__(self, arabic: str, latin='', stem=None, time=-1, tokens=-1, report=None):
        self.arabic = arabic
        self.latin = latin
        self.tokens = tokens
        self.stemmed_sentence = stem
        self.start_time = 0
        self.time = time
        self.report = report

        self.progress = 0

    def export(self):
        result = {
            'arabic': self.arabic,
            'latin': self.latin,
            'time': self.time,
            'tokens': self.tokens
        }
        if self.stemmed_sentence:
            result['stem'] = self.stemmed_sentence
        if self.report is not None:
            result['report'] = self.report

        return result

    def text(self, index:int):
        if index == 1:
            return self.latin
        else:
            return self.arabic

    @staticmethod
    def human_readable_time(time:int):
        # Convertir les millisecondes en secondes
        seconds = time
        # Calculer les minutes et les secondes restantes
        minutes = seconds // 60
        seconds %= 60
        # Calculer les heures et les minutes restantes
        hours = minutes // 60
        minutes %= 60

        time_str = ""
        if hours:
            time_str = f"{int(hours)}h"
        time_str += f" {int(minutes)}m {int(seconds)}s"

        return time_str

    @staticmethod
    def precleaning(text:str):
        text = Regex.all_spaces.sub(' ', text)
        return text
