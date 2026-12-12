"""Offline contract tests for the independent report-v2 model adapters."""
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import httpx
import yaml

from fassaar_engine.report_v2 import providers


SCHEMA = {"type": "object", "properties": {"translation": {"type": "string"}},
          "required": ["translation"], "additionalProperties": False}
MESSAGES = [{"role": "system", "content": "Return JSON"},
            {"role": "user", "content": "السلام"}]


class ReportProviderTests(unittest.TestCase):
    def setUp(self):
        self.config_path = Path("test-config.yml")
        self.config = {
            "LLM": {"model": "local-test", "timeout": 20, "temperature": 0.2,
                    "default_params": {"num_ctx": 8192, "top_p": 0.9}},
            "OpenAI": {"api_key": "yaml-secret", "model": "openai-test", "reasoning": "medium"},
        }
        self.addCleanup(patch.stopall)
        patch.object(Path, "open", side_effect=lambda **kwargs:
                     io.StringIO(yaml.safe_dump(self.config))).start()
        patch.dict(os.environ, {"OPENAI_API_KEY": "", "OLLAMA_HOST": "http://ollama.test:11434"}).start()
        self.requests = []
        self.reply = {}
        self.status = 200
        original_client = httpx.Client

        def handle(request):
            self.requests.append(request)
            return httpx.Response(self.status, json=self.reply)

        transport = httpx.MockTransport(handle)
        patch.object(providers.httpx, "Client", side_effect=lambda **kwargs:
                     original_client(transport=transport, **kwargs)).start()

    def settings(self, **overrides):
        return providers.load_settings(self.config_path, **overrides)

    @staticmethod
    def openai_reply(text='{"translation":"Peace"}'):
        return {"status": "completed", "output": [
            {"type": "reasoning", "summary": []},
            {"type": "message", "status": "completed", "content": [
                {"type": "output_text", "text": text}]}], "usage": {"output_tokens": 7}}

    def test_ollama_structured_body_and_completion(self):
        self.reply = {"done": True, "done_reason": "stop", "message": {
            "content": '{"translation":"Peace"}', "thinking": "private"}, "eval_count": 7}
        settings = self.settings(thinking="off", max_output_tokens=512, context_size=4096)
        result = providers.generate(settings, MESSAGES, SCHEMA)
        request = self.requests[0]
        self.assertEqual(str(request.url), "http://ollama.test:11434/api/chat")
        self.assertNotIn("authorization", request.headers)
        self.assertEqual(json.loads(request.content), {
            "model": "local-test", "messages": MESSAGES, "stream": False, "format": SCHEMA,
            "think": False, "options": {"num_ctx": 4096, "num_predict": 512, "top_p": 0.9, "temperature": 0.2}})
        self.assertEqual(result["text"], '{"translation":"Peace"}')
        self.assertEqual(result["usage"], {"eval_count": 7})
        self.assertEqual(result["request"]["payload"], json.loads(request.content))

    def test_openai_structured_body_and_no_secrets_in_metadata(self):
        os.environ["OPENAI_API_KEY"] = "environment-secret"
        settings = self.settings(provider="chatgpt", model="override", thinking="off", max_output_tokens=512)
        self.reply = self.openai_reply()
        result = providers.generate(settings, MESSAGES, SCHEMA)
        request = self.requests[0]
        self.assertEqual(request.headers["Authorization"], "Bearer environment-secret")
        self.assertEqual(str(request.url), "https://api.openai.com/v1/responses")
        self.assertEqual(json.loads(request.content), {
            "model": "override", "input": MESSAGES, "stream": False, "store": False,
            "max_output_tokens": 512, "reasoning": {"effort": "none"},
            "text": {"format": {"type": "json_schema", "name": "translation_report", "strict": True, "schema": SCHEMA}}})
        serialized = json.dumps({"settings": providers.public_settings(settings), "result": result})
        self.assertNotIn("environment-secret", serialized)
        self.assertNotIn("yaml-secret", serialized)
        self.assertNotIn("Authorization", serialized)
        self.assertEqual(result["usage"], {"output_tokens": 7})

    def test_config_defaults_and_provider_specific_reasoning(self):
        openai = self.settings(provider="openai")
        self.assertEqual(openai["api_key"], "yaml-secret")
        self.assertEqual(openai["reasoning"], "medium")
        self.assertEqual(openai["model"], "openai-test")
        self.assertEqual(self.settings()["provider"], "ollama")
        self.assertEqual(self.settings()["json_mode"], "schema")
        self.assertEqual(openai["json_mode"], "schema")
        self.assertEqual(self.settings()["target_language"], "french")
        self.config["General"] = {"target_language": "english"}
        self.assertEqual(providers.public_settings(self.settings())["target_language"], "english")
        self.assertIsNone(self.settings()["thinking"])
        self.assertTrue(self.settings(thinking="on")["thinking"])
        self.assertEqual(self.settings(thinking="high")["thinking"], "high")
        self.assertEqual(self.settings(provider="openai", thinking="xhigh")["reasoning"], "xhigh")
        os.environ["OLLAMA_HOST"] = "ollama.test:1234"
        self.assertEqual(self.settings()["ollama_host"], "http://ollama.test:1234")

    def test_bad_settings_fail_before_network(self):
        cases = ({"provider": "deepinfra"}, {"timeout": 0}, {"max_output_tokens": 0},
                 {"context_size": -1}, {"provider": "openai", "thinking": "invalid"},
                 {"thinking": "max"}, {"model": " "}, {"json_mode": "invalid"})
        for overrides in cases:
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.settings(**overrides)
        self.config["OpenAI"]["api_key"] = ""
        with self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
            self.settings(provider="openai")
        os.environ["OLLAMA_HOST"] = "http://fixture-user:fixture-password@ollama.invalid"
        with self.assertRaisesRegex(ValueError, "without credentials"):
            self.settings()
        self.assertEqual(self.requests, [])

    def test_ollama_rejects_truncation_error_and_empty_output(self):
        settings = self.settings()
        replies = [
            {"done": True, "done_reason": "length", "message": {"content": "partial"}},
            {"done": False, "message": {"content": "partial"}},
            {"done": True, "message": {"content": " "}},
            {"done": True, "message": {"thinking": "private"}},
            {"error": "busy"},
        ]
        for reply in replies:
            with self.subTest(reply=reply), self.assertRaises(RuntimeError):
                self.reply = reply
                providers.generate(settings, MESSAGES, SCHEMA)
        self.assertEqual(len(self.requests), len(replies))

    def test_openai_rejects_incomplete_refusal_and_empty_output(self):
        settings = self.settings(provider="openai")
        incomplete = self.openai_reply("partial")
        incomplete.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
        refusal = self.openai_reply()
        refusal["output"][1]["content"] = [{"type": "refusal", "refusal": "Cannot translate"}]
        replies = [incomplete, refusal, self.openai_reply(" "), {"status": "failed"},
                   {"status": "completed", "output": []}, {"error": {"message": "busy"}}]
        for reply in replies:
            with self.subTest(reply=reply), self.assertRaises(RuntimeError):
                self.reply = reply
                providers.generate(settings, MESSAGES, SCHEMA)
        self.assertEqual(len(self.requests), len(replies))

    def test_http_failure_is_not_rerolled(self):
        self.status, self.reply = 429, {"error": {"message": "busy"}}
        with self.assertRaisesRegex(RuntimeError, "OpenAI request failed \\(HTTP 429\\)"):
            providers.generate(self.settings(provider="openai"), MESSAGES, SCHEMA)
        self.assertEqual(len(self.requests), 1)

    def test_prepare_only_can_omit_key_but_cannot_send_request(self):
        self.config["OpenAI"]["api_key"] = ""
        settings = self.settings(provider="openai", require_api_key=False)
        self.assertEqual(settings["api_key"], "")
        self.assertNotIn("api_key", providers.public_settings(settings))
        for action in (providers.build_request, providers.generate):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
                action(settings, MESSAGES, SCHEMA)
        self.assertEqual(self.requests, [])

    def test_yaml_parse_error_does_not_echo_config_contents(self):
        with patch.object(Path, "open", return_value=io.StringIO("OpenAI: [private-secret")):
            with self.assertRaises(ValueError) as error:
                self.settings()
        self.assertIn("YAML", str(error.exception))
        self.assertNotIn("private-secret", str(error.exception))

    def test_malformed_content_shapes_are_reported_clearly(self):
        settings = self.settings(provider="openai")
        for contents in (None, "unexpected", [None], ["unexpected"]):
            self.reply = self.openai_reply()
            self.reply["output"][1]["content"] = contents
            with self.subTest(contents=contents), self.assertRaisesRegex(RuntimeError, "malformed content"):
                providers.generate(settings, MESSAGES, SCHEMA)

    def test_connection_and_timeout_errors_are_clear_and_safe(self):
        client = Mock()
        client.__enter__ = Mock(return_value=client)
        client.__exit__ = Mock(return_value=False)
        for failure, expected in ((httpx.ConnectError("private-network-detail"), "Could not reach Ollama"),
                                  (httpx.ReadTimeout("private-network-detail"), "timed out")):
            client.post.side_effect = failure
            with patch.object(providers.httpx, "Client", return_value=client):
                with self.assertRaises(RuntimeError) as error:
                    providers.generate(self.settings(), MESSAGES, SCHEMA)
            self.assertIn(expected, str(error.exception))
            self.assertNotIn("private-network-detail", str(error.exception))

    def test_ollama_rejection_suggests_structured_output_support(self):
        self.status, self.reply = 400, {"error": "unsupported format"}
        with self.assertRaisesRegex(RuntimeError, "structured-output support"):
            providers.generate(self.settings(), MESSAGES, SCHEMA)

    def test_ollama_cloud_automatically_uses_prompt_json_without_format(self):
        settings = self.settings(model="example:cloud")
        self.assertEqual(settings["json_mode"], "prompt")
        self.assertEqual(providers.public_settings(settings)["json_mode"], "prompt")
        _, _, body = providers.build_request(settings, MESSAGES, SCHEMA)
        self.assertNotIn("format", body)
        self.assertEqual(body["messages"], MESSAGES)
        os.environ["OLLAMA_HOST"] = "https://ollama.com"
        self.assertEqual(self.settings()["json_mode"], "prompt")

    def test_explicit_schema_can_override_cloud_detection(self):
        settings = self.settings(model="example:cloud", json_mode="schema")
        self.assertEqual(settings["json_mode"], "schema")
        _, _, body = providers.build_request(settings, MESSAGES, SCHEMA)
        self.assertEqual(body["format"], SCHEMA)

    def test_returned_model_and_completion_status_are_saved_without_an_extra_request(self):
        self.reply = self.openai_reply()
        self.reply['model'] = 'returned-model-id'
        settings = self.settings(provider='openai')
        result = providers.generate(settings, MESSAGES, SCHEMA)
        self.assertEqual(result['metadata'], {'requested_model': settings['model'],
                         'returned_model': 'returned-model-id', 'completion_status': 'completed'})
        self.assertEqual(len(self.requests), 1)
        self.assertNotIn('environment-secret', json.dumps(result))

    def test_natural_text_has_no_output_grammar_and_wire_json_preserves_message_text(self):
        messages = [{'role': 'system', 'content': 'Translate faithfully.'},
                    {'role': 'user', 'content': 'Source text:\n"كِتَابٌ"\n\nLexical notes:\n[m-1] A book.'}]
        for provider in ('openai', 'ollama'):
            with self.subTest(provider=provider):
                self.requests.clear()
                settings = self.settings(provider=provider)
                settings['output_format'] = 'text'
                self.reply = (self.openai_reply('A book[m-1].') if provider == 'openai' else
                              {'done': True, 'done_reason': 'stop', 'message': {'content': 'A book[m-1].'}})
                result = providers.generate(settings, messages)
                self.assertEqual(result['text'], 'A book[m-1].')
                self.assertEqual(len(self.requests), 1)
                payload = json.loads(self.requests[0].content)
                self.assertNotIn('text', payload)
                self.assertNotIn('format', payload)
                received = payload.get('input', payload.get('messages'))
                self.assertIsInstance(received, list)
                self.assertEqual(received, messages)
                self.assertEqual(received[1]['content'], messages[1]['content'])
                self.assertNotIn('json_mode', providers.public_settings(settings))
                self.assertEqual(providers.public_settings(settings)['output_format'], 'text')

    def test_explicit_prompt_mode_omits_schema_enforcement_for_both_providers(self):
        for provider in ("openai", "ollama"):
            with self.subTest(provider=provider):
                settings = self.settings(provider=provider, json_mode="prompt")
                _, _, body = providers.build_request(settings, MESSAGES, SCHEMA)
                self.assertEqual(settings["json_mode"], "prompt")
                self.assertNotIn("text", body)
                self.assertNotIn("format", body)


if __name__ == "__main__":
    unittest.main()
