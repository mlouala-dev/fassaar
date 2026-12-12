import re
import json
import ollama

from config import Config
from logger import LOG_INFO, LOG_ERROR, LOG_WARNING


class StandAlone:
    """
    Standalone (non-Qt) LLM request wrapper around ollama.chat.

    Mirrors the behavior of the original `virtual.llm.StandAlone`:
      - streams the response chunk by chunk
      - calls writing_callback on every chunk
      - enforces a soft output length limit with rerolls at increasing temperature
      - calls finished_callback with the final text, error_callback on failure
    """
    llm_default_params = Config.LLM.get('default_params', {})
    repeat = re.compile(fr'(.)\1{{{Config.LLM.get("repeat_max_count", 3)},}}$', re.DOTALL)

    def __init__(self, messages: list, finished_callback: callable = None,
                 error_callback: callable = None, done_callback: callable = None,
                 writing_callback: callable = None, autorun=True, **kwargs):
        self.finished_callback = finished_callback or (lambda x: None)
        self.error_callback = error_callback or (lambda x: None)
        self.done_callback = done_callback or (lambda: None)
        self.writing_callback = writing_callback or (lambda x: None)

        self.messages = messages
        self.terminate = False
        self.reroll = 0

        self.llm_params = {**self.llm_default_params}
        if 'llm_parameters' in kwargs:
            self.llm_params.update(kwargs['llm_parameters'])

        thinking = kwargs.get('thinking')
        self.thinking = False if thinking == 'off' else thinking

        self.limit = kwargs.get('limit', -1)
        if self.limit >= 0 and self.limit <= 50:
            self.limit = 50

        LOG_INFO(f"{self.__class__.__name__} created, instruct : {repr(messages[-1])}")

        if autorun:
            self.run()

    @staticmethod
    def get_token_count(content):
        # token counting endpoint not available — mirroring the original stub
        return -1

    def _chat_stream(self):
        if self.thinking is None:
            yield from ollama.chat(
                Config.LLM['model'],
                messages=self.messages,
                stream=True,
                options=self.llm_params
            )
            return

        client = ollama.Client(timeout=Config.LLM.get('timeout', 900))
        request_body = {
            'model': Config.LLM['model'],
            'messages': self.messages,
            'stream': True,
            'options': self.llm_params,
            'think': self.thinking,
        }

        try:
            with client._client.stream('POST', '/api/chat', json=request_body) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    chunk = json.loads(line)
                    if error := chunk.get('error'):
                        raise RuntimeError(error)
                    yield chunk
        finally:
            client._client.close()

    def run(self):
        LOG_WARNING('Running LLM request...')
        result = ''

        try:
            LOG_INFO(f"{self.__class__.__name__} started !")
            stream = self._chat_stream()

            for chunk in stream:
                if self.terminate:
                    self.finished_callback(result)
                    break

                content = (chunk.get('message') or {}).get('content', '') \
                    if isinstance(chunk, dict) else chunk.message.content
                result += content
                self.writing_callback(content)

                if self.limit != -1 and len(result) >= self.limit:
                    raise InterruptedError()

            self.finished_callback(result)
            LOG_INFO(f"{self.__class__.__name__} finished, output : ", repr(result))

        except InterruptedError:
            LOG_ERROR(f'Limit raised for {self.__class__.__name__} ({self.limit}, {self.reroll}) !')
            if self.reroll >= Config.LLM.get('max_reroll', 3):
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
