"""Small, independent model adapters for the standalone translation report.

These adapters deliberately avoid the legacy runner, its mutable configuration,
and its translation-length limits. Requests are non-streaming so an incomplete
structured report can never be mistaken for a completed translation.
"""
from __future__ import annotations

import os
import math
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import yaml


def _positive_number(value, label):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0):
        raise ValueError(f"{label} must be a positive number")
    return value


def _positive_int(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{label} must be a positive integer")
    return value


def _section(config, name):
    section = config.get(name) or {}
    if not isinstance(section, dict):
        raise ValueError(f"Configuration section {name} must be a mapping")
    return section


def _ollama_host():
    host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").strip()
    if "://" not in host:
        host = "http://" + host
    parsed = urlsplit(host)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("OLLAMA_HOST must be an HTTP(S) endpoint without credentials, query, or fragment")
    try:
        parsed.port
    except ValueError as error:
        raise ValueError("OLLAMA_HOST has an invalid port") from error
    return host.rstrip("/")


def load_settings(config_path: Path, provider=None, model=None, thinking=None,
                  timeout=None, max_output_tokens=16384, context_size=None, *,
                  require_api_key=True, json_mode="auto") -> dict:
    """Read provider options without importing any legacy pipeline modules.

    OPENAI_API_KEY takes precedence over the YAML key. The returned internal
    settings contain credentials; only public_settings() is safe to serialize.
    """
    try:
        with Path(config_path).open(encoding="utf-8") as handle:
            config = yaml.safe_load(handle) or {}
    except yaml.YAMLError:
        raise ValueError("Could not parse configuration YAML; check its syntax") from None
    if not isinstance(config, dict):
        raise ValueError("Configuration must be a YAML mapping")
    llm = _section(config, "LLM")
    openai = _section(config, "OpenAI")
    general = _section(config, "General")
    language = general.get("target_language") or "french"
    if not isinstance(language, str) or not language.strip():
        raise ValueError("General.target_language must be a nonempty string")
    selected = provider if provider is not None else llm.get("provider", "ollama")
    if not isinstance(selected, str):
        raise ValueError("Provider must be ollama, openai, chatgpt, or codex")
    selected = selected.strip().lower()
    selected = "openai" if selected == "chatgpt" else selected
    route = selected
    if route in ("ollama_local", "ollama_cloud"):
        selected = "ollama"
    if selected not in ("ollama", "openai", "codex"):
        raise ValueError("Provider must be ollama, openai, chatgpt, or codex")
    if json_mode not in ("auto", "schema", "prompt"):
        raise ValueError("JSON mode must be auto, schema, or prompt")
    if selected == "codex":
        effort = thinking or "medium"
        if effort not in ("low", "medium", "high", "xhigh"):
            raise ValueError("Codex reasoning must be low, medium, high or xhigh")
        if json_mode != "auto":
            raise ValueError("Use --json-mode auto for Codex with inline references")
        return {"provider": "codex", "model": (model or "gpt-6.2-sol").strip(),
                "target_language": language.strip(), "reasoning": effort,
                "timeout": _positive_number(timeout if timeout is not None else 900, "Timeout"),
                "codex_path": "codex", "codex_batch_chars": 120000}
    section = openai if selected == "openai" else llm
    selected_model = model if model is not None else section.get("model")
    if route == "ollama_local" and (not model or model.lower().endswith((":cloud", "-cloud"))):
        raise ValueError("Select an installed local Ollama model without a cloud suffix.")
    if route == "ollama_cloud":
        selected_model = (model or "gemma4:31b").removesuffix(":cloud")
    if not isinstance(selected_model, str) or not selected_model.strip():
        raise ValueError(f"A model is required for {selected}; set --model or its YAML model option")
    settings = {
        "provider": selected,
        "model": selected_model.strip(),
        "target_language": language.strip(),
        "timeout": _positive_number(timeout if timeout is not None else llm.get("timeout", 900), "Timeout"),
        "max_output_tokens": _positive_int(max_output_tokens, "Maximum output tokens"),
    }
    if context_size is not None:
        _positive_int(context_size, "Context size")
    effort = thinking if thinking is not None else (openai.get("reasoning") if selected == "openai" else None)
    if selected == "openai":
        if effort is False or effort in ("off", "none"):
            effort = "none"
        if effort not in (None, "", "none", "minimal", "low", "medium", "high", "xhigh", "max"):
            raise ValueError("OpenAI reasoning must be off, none, minimal, low, medium, high, xhigh, or max")
        key = os.environ.get("OPENAI_API_KEY") or openai.get("api_key", "") or ""
        if not isinstance(key, str):
            raise ValueError("OpenAI.api_key must be a string")
        if require_api_key and not key.strip():
            raise ValueError("Set OPENAI_API_KEY or OpenAI.api_key before using OpenAI")
        settings.update(api_key=key.strip(), reasoning=effort or None)
        settings["json_mode"] = "schema" if json_mode == "auto" else json_mode
    else:
        if effort in ("off", "none"):
            effort = False
        elif effort == "on":
            effort = True
        if effort not in (None, False, True, "low", "medium", "high"):
            raise ValueError("Ollama thinking must be off, on, low, medium, or high (model support varies)")
        options = llm.get("default_params") or {}
        if not isinstance(options, dict):
            raise ValueError("LLM.default_params must be a mapping")
        options = dict(options)
        if route in ("ollama_local", "ollama_cloud"):
            # Avoid allocating the legacy million-token context on local devices.
            options.pop("num_ctx", None)
        options.setdefault("temperature", llm.get("temperature", 0.3))
        options["num_predict"] = max_output_tokens
        if context_size is not None:
            options["num_ctx"] = context_size
        host = ("https://ollama.com" if route == "ollama_cloud" else
                "http://127.0.0.1:11434" if route == "ollama_local" else _ollama_host())
        settings["route"] = route
        hostname = (urlsplit(host).hostname or "").lower()
        is_cloud = (settings["model"].lower().endswith((":cloud", "-cloud"))
                    or hostname == "ollama.com" or hostname.endswith(".ollama.com"))
        effective_mode = ("prompt" if is_cloud else "schema") if json_mode == "auto" else json_mode
        settings.update(ollama_host=host, thinking=effort, options=options, json_mode=effective_mode)
    return settings


def public_settings(settings) -> dict:
    """Whitelist report metadata; never serialize API keys or raw YAML."""
    names = ("provider", "route", "model", "target_language", "output_format", "json_mode", "timeout", "max_output_tokens", "reasoning",
             "ollama_host", "thinking", "options", "codex_batch_chars", "codex_fast")
    result = {name: settings[name] for name in names if name in settings}
    if settings.get("output_format") == "text":
        result.pop("json_mode", None)
    return result


def build_request(settings, messages, schema=None):
    """Return (URL, private headers, JSON body) for the chosen provider."""
    output_format = settings.get("output_format", "json")
    if output_format not in ("text", "json"):
        raise ValueError("Output format must be text or json")
    enforce_schema = output_format == "json" and settings.get("json_mode", "schema") == "schema"
    if enforce_schema and not isinstance(schema, dict):
        raise ValueError("A response schema is required for schema-enforced JSON output")
    if settings["provider"] == "openai":
        key = settings.get("api_key")
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Set OPENAI_API_KEY or OpenAI.api_key before using OpenAI")
        payload = {
            "model": settings["model"], "input": messages, "stream": False,
            "store": False, "max_output_tokens": settings["max_output_tokens"],
        }
        if settings.get("json_object"):
            payload["text"] = {"format": {"type": "json_object"}}
        if enforce_schema:
            payload["text"] = {"format": {"type": "json_schema", "name": "translation_report",
                                          "strict": True, "schema": schema}}
        if settings.get("reasoning"):
            payload["reasoning"] = {"effort": settings["reasoning"]}
        return ("https://api.openai.com/v1/responses",
                {"Authorization": f"Bearer {settings['api_key']}"}, payload)
    if settings["provider"] != "ollama":
        raise ValueError("Unsupported model provider")
    payload = {
        "model": settings["model"], "messages": messages, "stream": False,
        "options": settings["options"],
    }
    if enforce_schema:
        payload["format"] = schema
    if settings.get("json_object"):
        payload["format"] = "json"
    if settings.get("thinking") is not None:
        payload["think"] = settings["thinking"]
    host = settings["ollama_host"]
    headers = {}
    # A local daemon authenticates itself. Never forward a cloud token to a
    # user-configured daemon or proxy.
    if host == "https://ollama.com":
        key = os.environ.get("OLLAMA_API_KEY", "").strip()
        if not key:
            raise ValueError("Set OLLAMA_API_KEY for direct Ollama Cloud requests")
        headers["Authorization"] = f"Bearer {key}"
    return host + "/api/chat", headers, payload


def _openai_result(body):
    if body.get("error"):
        raise RuntimeError("OpenAI returned an error instead of a translation report")
    if body.get("status") != "completed":
        raise RuntimeError("OpenAI response was incomplete or failed; no translation report was saved")
    texts = []
    output = body.get("output")
    if not isinstance(output, list):
        raise RuntimeError("OpenAI response has no output list")
    for item in output:
        if not isinstance(item, dict):
            raise RuntimeError("OpenAI returned malformed output")
        if item.get("status") in ("in_progress", "incomplete", "failed"):
            raise RuntimeError("OpenAI returned an incomplete output item")
        contents = item.get("content", [])
        if not isinstance(contents, list):
            raise RuntimeError("OpenAI returned malformed content; expected a list")
        for content in contents:
            if not isinstance(content, dict):
                raise RuntimeError("OpenAI returned malformed content")
            if content.get("type") == "refusal":
                raise RuntimeError("OpenAI refused the translation request")
            if content.get("type") == "output_text":
                text = content.get("text")
                if not isinstance(text, str):
                    raise RuntimeError("OpenAI returned malformed output text")
                texts.append(text)
    return "".join(texts), body.get("usage") or {}


def _ollama_result(body):
    if body.get("error"):
        raise RuntimeError("Ollama returned an error; check the model and use --json-mode prompt if structured outputs are unsupported")
    if body.get("done") is not True or body.get("done_reason") not in (None, "stop"):
        raise RuntimeError("Ollama response was incomplete or truncated; increase --max-output-tokens if needed")
    message = body.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        raise RuntimeError("Ollama returned no translation report content")
    usage = {key: body[key] for key in ("prompt_eval_count", "eval_count", "total_duration",
                                      "load_duration", "prompt_eval_duration", "eval_duration") if key in body}
    return message["content"], usage


def generate(settings, messages, schema=None, *, before_request=None) -> dict:
    """Make one request and reject failures, refusals, and truncated responses."""
    if settings["provider"] == "codex":
        from .codex import generate as generate_codex
        if schema is not None:
            raise ValueError("Codex translations use text with inline references")
        return generate_codex(settings, messages, before_request)
    url, headers, payload = build_request(settings, messages, schema)
    provider_name = "OpenAI" if settings["provider"] == "openai" else "Ollama"
    try:
        with httpx.Client(timeout=settings["timeout"], trust_env=settings.get("route") != "ollama_local") as client:
            if before_request is not None:
                before_request()
            response = client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            try:
                body = response.json()
            except ValueError:
                raise RuntimeError(f"{provider_name} returned malformed JSON") from None
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        if provider_name == "Ollama":
            guidance = ("check the model and OLLAMA_HOST; use --json-mode prompt "
                        "if the model lacks structured-output support")
        else:
            guidance = "check the API key, model access, and structured-output support"
        raise RuntimeError(f"{provider_name} request failed (HTTP {status}); {guidance}") from None
    except httpx.TimeoutException:
        raise RuntimeError(f"{provider_name} request timed out; increase --timeout or check the service") from None
    except httpx.HTTPError:
        guidance = "check OLLAMA_HOST and that Ollama is running" if provider_name == "Ollama" else "check the internet connection and API service"
        raise RuntimeError(f"Could not reach {provider_name}; {guidance}") from None
    if not isinstance(body, dict):
        raise RuntimeError("The provider returned a malformed JSON response")
    text, usage = (_openai_result(body) if settings["provider"] == "openai" else _ollama_result(body))
    if not text.strip():
        raise RuntimeError("The provider returned an empty translation report")
    if not isinstance(usage, dict):
        raise RuntimeError("The provider returned malformed usage metadata")
    metadata = {"requested_model": settings["model"]}
    if isinstance(body.get("model"), str):
        metadata["returned_model"] = body["model"]
    status = body.get("status") if settings["provider"] == "openai" else body.get("done_reason")
    if isinstance(status, str):
        metadata["completion_status"] = status
    return {"text": text, "request": {"url": url, "payload": payload}, "usage": usage,
            "metadata": metadata}
