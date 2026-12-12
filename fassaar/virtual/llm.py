import re
import ollama
from PyQt6.QtCore import QRunnable, pyqtSignal, QObject

from ..config import Config
from ..logger import LOG_INFO, LOG_ERROR, LOG_WARNING



class WorkerSignals(QObject):
    writing = pyqtSignal(str)
    finished = pyqtSignal(str)
    error = pyqtSignal(Exception)
    done = pyqtSignal()


class LLM_Process(QRunnable):
    llm_default_params = Config.LLM['default_params']
    repeat = re.compile(fr"(.)\1{{{Config.LLM['repeat_max_count']},}}$", re.DOTALL)

    def __init__(self, messages: list, **kwargs):
        super().__init__()
        self.setAutoDelete(True)

        self.messages = messages
        self.signals = WorkerSignals()
        self.terminate = False
        self.llm_params = {**self.llm_default_params}

        if 'llm_parameters' in kwargs:
            self.llm_params.update(kwargs['llm_parameters'])

        self.limit = kwargs.get('limit', -1)
        if self.limit >= 0 and self.limit <= 50:
            self.limit = 50

        self.reroll = 0

        LOG_INFO(f"{self.__class__.__name__} created, instruct : {repr(messages[-1])}")

    @staticmethod
    def get_token_count(content):
        # tokens = requests.post(
        #     f"{Config.General['host']}:{Config.General['port']}/tokenize",
        #     headers={'Content-Type': 'application/json'},
        #     timeout=Config.LLM['timeout'],
        #     json={
        #         "content": content,
        #     }
        # )
        # try:
        #     return len(tokens.json()['tokens'])
        # except KeyError:
        return -1

    def run(self):
        # print(self.formatConversation())
        try:
            LOG_INFO(f"{self.__class__.__name__} started !")

            stream = ollama.chat(
                Config.LLM['model'],
                messages=self.messages,
                stream=True,
                options=self.llm_params
            )
            result = ''

            for chunk in stream:
                # print(chunk.message.content)
                if self.terminate:
                    self.signals.finished.emit(result)
                    break

                result += chunk.message.content
                self.signals.writing.emit(chunk.message.content)

                if self.limit != -1 and len(result) >= self.limit:
                    raise InterruptedError()

            self.signals.finished.emit(result)

            LOG_INFO(f"{self.__class__.__name__} finished, output : ", repr(result))

        # except requests.exceptions.Timeout or requests.exceptions.ConnectionError:
        #     ServiceManager.start_service('brain')
        except InterruptedError:
            LOG_ERROR(f'Limit raised for {self.__class__.__name__} ({self.limit}) !')
            if self.reroll >= Config.LLM['max_reroll']:
                self.signals.finished.emit(result)

            else:
                self.llm_params['temperature'] += .2
                self.run()
                self.reroll += 1

        except Exception as e:
            self.signals.error.emit(e)
            LOG_ERROR(f"{self.__class__.__name__} error, err : ", repr(e))

        self.signals.done.emit()


class StandAlone(LLM_Process):
    def __init__(self, messages:list, finished_callback: callable = None, error_callback: callable = None, done_callback: callable = None, writing_callback: callable = None, autorun = True, **kwargs):
        self.finished_callback = finished_callback or (lambda x: None)
        self.error_callback = error_callback or (lambda x: None)
        self.done_callback = done_callback or (lambda: None)
        self.writing_callback = writing_callback or (lambda x: None)

        super().__init__(messages, **kwargs)

        if autorun:
            self.run()

    def run(self):
        LOG_WARNING(f'Token for request : {self.get_token_count(self.messages[-1]["content"])}')

        try:
            LOG_INFO(f"{self.__class__.__name__} started !")
            stream = ollama.chat(
                Config.LLM['model'],
                messages=self.messages,
                stream=True,
                options=self.llm_params
            )
            result = ''

            for chunk in stream:
                # print(chunk.message.content)
                if self.terminate:
                    self.finished_callback(result)
                    break

                result += chunk.message.content
                self.writing_callback(chunk.message.content)

                if self.limit != -1 and len(result) >= self.limit:
                    raise InterruptedError()

            self.finished_callback(result)
            LOG_INFO(f"{self.__class__.__name__} finished, output : ", repr(result))

        except InterruptedError:
            LOG_ERROR(f'Limit raised for {self.__class__.__name__} ({self.limit}, {self.reroll}) !')
            if self.reroll >= Config.LLM['max_reroll']:
                self.finished_callback(result)
                self.terminate = True
            else:
                self.llm_params['temperature'] += .1
                self.reroll += 1
                self.run()

        except Exception as e:
            self.error_callback(e)
            LOG_ERROR(f"{self.__class__.__name__} error, err : ", repr(e))

        else:
            self.done_callback()
