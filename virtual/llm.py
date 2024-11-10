import socket
import re
import requests
import json
from PyQt6.QtCore import QRunnable, pyqtSignal, QObject

from config import Config
from logger import LOG_INFO, LOG_ERROR, LOG_WARNING


def is_host_reachable(ip=Config.General['host'], port=Config.General['port'], protocol=Config.General['protocol']):
    if protocol == 'socket':
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.1)
        try:
            s.connect((ip, int(port)))
            s.shutdown(2)
            return True
        except:
            return False
    elif protocol == 'requests':
        try:
            url = f"http://{ip}:{port}"
            res = requests.get(url, timeout=1)
        except:
            return False
        else:
            return res.status_code == 200


class WorkerSignals(QObject):
    writing = pyqtSignal(str)
    finished = pyqtSignal(str)
    error = pyqtSignal(Exception)
    done = pyqtSignal()


class LLM_Process(QRunnable):
    llm_default_params = Config.LLM['default_params']
    repeat = re.compile(fr'(.)\1{{{Config.LLM['repeat_max_count']},}}$', re.DOTALL)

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

    def formatConversation(self):
        if Config.LLM['model_type'] == 'llama':
            prompt_lines = ['']
            for message in (self.messages + [{'role': 'assistant', 'content': ''}]):
                if message['role'] == 'system':
                    prompt_lines[-1] += '<|begin_of_text|>'
                else:
                    prompt_lines[-1] += '<|eot_id|>'

                prompt_lines[-1] += f"<|start_header_id|>{message['role']}<|end_header_id|>"
                prompt_lines.append(message['content'])

            prompt_lines.extend(('', ''))
            
        elif Config.LLM['model_type'] == 'phi':
            prompt_lines = ['']
            for message in (self.messages + [{'role': 'assistant', 'content': ''}]):
                if message['role'] == 'system':
                    pass
                elif message['role'] == 'assistant':
                    role = 'assistant'
                else:
                    role = 'user'

                prompt_lines[-1] += f"<|{role}|>"
                prompt_lines.append(message['content'])
                prompt_lines.append('<|end|>')

        else:
            prompt_lines = ['']
            for message in self.messages:
                if message['role'] == 'system':
                    role = 'system'
                elif message['role'] == 'assistant':
                    role = 'assistant'
                else:
                    role = 'user'

                prompt_lines[-1] += f"<|im_start|>{role}"
                prompt_lines.append(message['content'] + '<|im_end|>')
            prompt_lines.append('<|im_start|>assistant')

        return '\n'.join(prompt_lines)

    def get_post_requests(self):
        return requests.post(
            f"http://{Config.General['host']}:{Config.General['port']}/{Config.General['route']}",
            headers={'Content-Type': 'application/json'},
            stream=self.llm_params['stream'],
            timeout=Config.LLM['timeout'],
            json={
                "prompt": self.formatConversation(),
                **self.llm_params
            }
        )

    @staticmethod
    def get_token_count(content):
        tokens = requests.post(
            f"http://{Config.General['host']}:{Config.General['port']}/tokenize",
            headers={'Content-Type': 'application/json'},
            timeout=Config.LLM['timeout'],
            json={
                "content": content,
            }
        )
        try:
            return len(tokens.json()['tokens'])
        except KeyError:
            return -1

    def run(self):
        # print(self.formatConversation())
        try:
            LOG_INFO(f"{self.__class__.__name__} started !")
            res = self.get_post_requests()
            result = ''

            for raw_rsvp in res.iter_lines():
                if self.terminate:
                    self.signals.finished.emit(result)
                    break

                if raw_rsvp:
                    rsvp = json.loads(raw_rsvp.strip(b'data: '))
                    if 'content' in rsvp:
                        if rsvp['stop']:
                            break

                        else:
                            chunk = rsvp["content"]
                            result += chunk
                            if self.llm_params['stream'] or Config.General['debug']:
                                self.signals.writing.emit(chunk)

                    if self.repeat.search(result) is not None:
                        break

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
            res = self.get_post_requests()
            result = ''

            for raw_rsvp in res.iter_lines():
                if self.terminate:
                    self.finished_callback(result)
                    break

                if raw_rsvp:
                    rsvp = json.loads(raw_rsvp.strip(b'data: '))
                    if 'content' in rsvp:
                        if rsvp['stop']:
                            break

                        else:
                            chunk = rsvp["content"]
                            result += chunk
                            if self.llm_params['stream'] or Config.General['debug']:
                                self.writing_callback(chunk)

                    if self.repeat.search(result) is not None:
                        break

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
