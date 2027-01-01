"""Desktop adapter for the standalone Fassaar report engine."""

from collections import deque
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, ThreadPoolExecutor, wait
from contextlib import ExitStack, closing
import multiprocessing
from multiprocessing.util import Finalize
from pathlib import Path
import os
import re
import sqlite3

from fassaar_engine import translate_report as engine
from fassaar_engine.report_v2.lexicon import open_catalogue_lookup, retrieve_catalogue
from fassaar_engine.report_v2.search_index import open_search_index


_TEXT_OPTIONS = (
    "screen_provider", "screen_model", "semantic_mode", "codex_path",
    "lang", "provider", "model", "thinking", "definitions_provider",
    "definitions_model", "definitions_thinking", "output_format", "json_mode",
)
_PROVIDER_OPTIONS = ("provider", "definitions_provider")
_PATH_OPTIONS = ("config", "lexicon_db", "lexicon_index", "frequency_list")
_LIST_OPTIONS = ("lexicons", "lemma")
_FLAG_OPTIONS = ("codex_fast", "stem", "strict_citations", "showcase", "referenced_only", "translate_definitions")
_NUMBER_OPTIONS = {
    "reference_depth": 0, "max_meanings": 0, "meanings_per_term": 1,
    "max_prompt_chars": 1, "max_output_tokens": 1, "context_size": 1,
    "timeout": 1, "workers": 1, "batch_size": 1, "codex_batch_chars": 1,
}
_OPTIONAL_NUMBERS = ("timeout", "context_size")
_PROTECTED_KEYS = {"authorization", "api_key", "apikey", "password", "access_token", "token", "secret"}
_SECRET_TEXT = re.compile(r"(?i)\bBearer\s+[^\s,;\"']+|\bsk-[a-zA-Z0-9_-]{8,}")
_WORKER = None


def default_options():
    """Return JSON-compatible options using the engine's parser defaults."""
    return _options_from(engine.build_parser().parse_args([]))


def _options_from(defaults):
    result = {name: getattr(defaults, name) or "" for name in _TEXT_OPTIONS}
    result.update({name: str(getattr(defaults, name)) for name in _PATH_OPTIONS})
    result.update({name: list(getattr(defaults, name) or []) for name in _LIST_OPTIONS})
    result.update({name: getattr(defaults, name) for name in _FLAG_OPTIONS})
    result.update({name: getattr(defaults, name) for name in _NUMBER_OPTIONS if name not in ("workers", "batch_size")})
    result.update(output_format="text", workers=4, batch_size=1)
    return result


def arguments(options, *, rules=None, prepare_only=False):
    """Convert project options into the upstream report Namespace."""
    args = engine.build_parser().parse_args([])
    values = _options_from(args)
    values.update(options)
    for name in _TEXT_OPTIONS:
        value = values[name]
        if value is not None and not isinstance(value, str):
            raise ValueError(f"{name} must be text.")
        setattr(args, name, (value or "").strip() or None)
    for name in _PATH_OPTIONS:
        value = values[name]
        if not isinstance(value, (str, Path)) or not str(value).strip():
            raise ValueError(f"The {name} path is required.")
        setattr(args, name, Path(str(value).strip()).expanduser().resolve())
    for name in _LIST_OPTIONS:
        value = values[name]
        if not isinstance(value, (list, tuple)) or any(not isinstance(item, str) for item in value):
            raise ValueError(f"{name} must be a list of strings.")
        setattr(args, name, [item.strip() for item in value if item.strip()])
    for name in _FLAG_OPTIONS:
        value = values[name]
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be enabled or disabled.")
        setattr(args, name, value)
    for name, minimum in _NUMBER_OPTIONS.items():
        value = values[name]
        if value is None and name in _OPTIONAL_NUMBERS:
            continue
        if type(value) is not int or value < minimum:
            raise ValueError(f"{name} must be an integer of at least {minimum}.")
        setattr(args, name, value)
    if args.screen_provider not in ("off", "ollama_local", "ollama_cloud", "openai"):
        raise ValueError("Invalid screening provider")
    if args.screen_provider != "off" and not args.screen_model:
        raise ValueError("Choose a model to screen definitions.")
    if args.screen_provider == "ollama_local" and args.screen_model.lower().endswith((":cloud", "-cloud")):
        raise ValueError("Choose an installed local screening model.")
    if args.semantic_mode not in ("off", "cache", "auto"):
        raise ValueError("Invalid semantic mode")
    if args.batch_size > 64:
        raise ValueError("Select 1–64 passages per request.")
    if args.batch_size > 1 and args.output_format != "text":
        raise ValueError("Use inline text for grouped translations or set the batch size to 1.")
    if not args.codex_path:
        args.codex_path = "codex"
    if args.workers > 61:
        raise ValueError("The number of worker processes must be between 1 and 61.")
    if args.output_format not in ("text", "json") or args.json_mode not in ("auto", "schema", "prompt"):
        raise ValueError("The model output format or JSON mode is invalid.")
    if args.output_format == "text" and args.json_mode != "auto":
        raise ValueError("Schema and prompt JSON modes require the JSON output format.")
    for name in _PROVIDER_OPTIONS:
        provider = getattr(args, name)
        if provider is None:
            continue
        provider = provider.lower()
        if provider not in ("ollama", "ollama_local", "ollama_cloud", "openai", "chatgpt", "codex"):
            raise ValueError("Choose Ollama, OpenAI or Codex as the model provider.")
        setattr(args, name, provider)
    if args.lexicon_index in (args.lexicon_db, args.config, args.frequency_list):
        raise ValueError("Choose a search index path separate from the lexicon, configuration, and frequency list.")
    args.rules = rules or ""
    args.prepare_only = prepare_only
    return args


def _lexicon_path(args):
    with args.lexicon_db.open("rb") as handle:
        header = handle.read(64)
    if header.startswith(b"version https://git-lfs.github.com/spec/v1"):
        raise ValueError("The lexicon is a Git LFS pointer. Fetch the SQLite file with Git LFS.")
    if not header.startswith(b"SQLite format 3\x00"):
        raise ValueError("Choose a valid SQLite lexicon database.")
    return args.lexicon_db


def list_lexicons(options):
    args = arguments(options)
    path = _lexicon_path(args)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute("SELECT id, slug, name FROM lexicons ORDER BY id")]


def rebuild_index(options):
    args = arguments(options)
    with open_search_index(_lexicon_path(args), args.lexicon_index, rebuild=True) as (_, _, warnings):
        if any("in-memory" in warning for warning in warnings):
            raise RuntimeError(f"Could not write the search index to {args.lexicon_index}.")
    return args.lexicon_index


def lookup_word(options, word):
    args = arguments(options)
    return retrieve_catalogue(
        _lexicon_path(args), word.strip(), lexicons=args.lexicons,
        reference_depth=args.reference_depth, index_path=args.lexicon_index,
    )


def _redact_text(text, secrets=()):
    configured = set(secrets)
    configured.update(os.getenv(name) for name in ("OPENAI_API_KEY", "OLLAMA_API_KEY"))
    for secret in sorted(filter(None, configured), key=len, reverse=True):
        text = text.replace(secret, "[redacted]")
    return _SECRET_TEXT.sub("[redacted]", text)


def error_message(error, *, secrets=()):
    message = str(error).strip() or type(error).__name__
    return _redact_text(message, secrets)


def _redact_config(value, secrets=()):
    if isinstance(value, dict):
        return {key: _redact_config(item, secrets) for key, item in value.items()
                if str(key).lower().replace("-", "_") not in _PROTECTED_KEYS}
    if isinstance(value, list):
        return [_redact_config(item, secrets) for item in value]
    return _redact_text(value, secrets) if isinstance(value, str) else value


def public_config(options):
    """Describe effective configuration without requiring or returning credentials."""
    args = arguments(options, prepare_only=True)
    settings = engine.report_settings(args)
    result = engine.public_settings(settings)
    definitions = {}
    if args.translate_definitions:
        definitions = engine._definition_settings(args, settings)
        result["definition_translation_settings"] = engine.public_settings(definitions)
    result.update({name: str(getattr(args, name)) for name in _PATH_OPTIONS})
    result.update({name: getattr(args, name) for name in (*_LIST_OPTIONS, *_FLAG_OPTIONS)})
    result.update({name: getattr(args, name) for name in ("workers", "batch_size", "screen_provider", "screen_model", "semantic_mode", "reference_depth", "max_meanings",
                                                          "meanings_per_term", "max_prompt_chars")})
    return _redact_config(result, (settings.get("api_key"), definitions.get("api_key")))


def _open_lookup(args):
    return open_catalogue_lookup(args.lexicon_db, lexicons=args.lexicons, index_path=args.lexicon_index)


def _generate(args, settings, definitions, text, lookup):
    secrets = (settings.get("api_key"), definitions.get("api_key"))
    try:
        report = engine.generate_report(args, text, settings=settings, catalogue_retriever=lookup.retrieve)
        return _clean_report(report, secrets), None
    except Exception as error:
        return None, error_message(error, secrets=secrets)


def _clean_report(report, secrets):
    report["warnings"] = [_redact_text(warning, secrets) for warning in report["warnings"]]
    for key in ("settings", "definition_translation_settings"):
        if key in report:
            report[key] = _redact_config(report[key], secrets)
    prompts = [report["prompt"]]
    for definition in report["definition_translations"]:
        if definition.get("error"):
            definition["error"] = _redact_text(definition["error"], secrets)
        if "prompt" in definition:
            prompts.append(definition["prompt"])
    for prompt in prompts:
        payload = prompt.get("request", {}).get("payload", {})
        if "options" in payload:
            payload["options"] = _redact_config(payload["options"], secrets)
    return report


def _initialize_worker(args, settings, definitions):
    global _WORKER
    resources = ExitStack()
    Finalize(None, resources.close, exitpriority=0)
    _WORKER = (args, settings, definitions, resources, None)


def _generate_in_worker(text):
    global _WORKER
    args, settings, definitions, resources, lookup = _WORKER
    if lookup is None:
        lookup = resources.enter_context(_open_lookup(args))
        _WORKER = (args, settings, definitions, resources, lookup)
    return _generate(args, settings, definitions, text, lookup)


def _fail_remaining(jobs, on_result, error, stop_event):
    while jobs and not stop_event.is_set():
        identifier, _ = jobs.popleft()
        on_result(identifier, None, error)


def _run_parallel(jobs, args, settings, definitions, on_result, stop_event):
    count = min(args.workers, len(jobs))
    try:
        pool = ProcessPoolExecutor(
            max_workers=count, mp_context=multiprocessing.get_context("spawn"),
            initializer=_initialize_worker, initargs=(args, settings, definitions),
        )
    except Exception as error:
        _fail_remaining(jobs, on_result, error_message(error), stop_event)
        return

    with pool:
        pending = {}
        while jobs or pending:
            while jobs and len(pending) < count and not stop_event.is_set():
                identifier, text = jobs[0]
                try:
                    future = pool.submit(_generate_in_worker, text)
                except Exception as error:
                    _fail_remaining(jobs, on_result, error_message(error), stop_event)
                    break
                jobs.popleft()
                pending[future] = identifier
            if not pending:
                break
            completed, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in completed:
                identifier = pending.pop(future)
                try:
                    report, error = future.result()
                except Exception as exception:
                    report, error = None, error_message(exception)
                on_result(identifier, report, error)


def run_jobs(jobs, options, *, rules, prepare_only, on_result, on_status, stop_event):
    """Execute (identifier, text) jobs and call back with each completed report or error.

    Call from a background thread. Cancel lets in-flight work finish and leaves
    rows that have not yet been submitted untouched.
    """
    jobs = deque(jobs)
    if not jobs or stop_event.is_set():
        return
    execution_status = "Preparing reports…" if prepare_only else "Translating…"
    try:
        args = arguments(options, rules=rules, prepare_only=prepare_only)
        settings = engine.report_settings(args)
        definitions = engine._definition_settings(args, settings) if args.translate_definitions else {}
        path = _lexicon_path(args)
        on_status("Preparing the lexicon index…")
        if stop_event.is_set():
            return
        if len(jobs) > 1:
            if args.stem:
                from farasa.stemmer import FarasaStemmer
                FarasaStemmer()
            with open_search_index(path, args.lexicon_index):
                pass
        if stop_event.is_set():
            return
    except Exception as error:
        _fail_remaining(jobs, on_result, error_message(error), stop_event)
        return

    if len(jobs) > 1 and not prepare_only:
        on_status(execution_status)
        _run_batches(jobs, args, settings, definitions, on_result, stop_event)
        return
    if len(jobs) > 1:
        on_status(execution_status)
        _run_parallel(jobs, args, settings, definitions, on_result, stop_event)
        return

    identifier, text = jobs.popleft()
    try:
        with _open_lookup(args) as lookup:
            if stop_event.is_set():
                return
            on_status(execution_status)
            report, error = _generate(args, settings, definitions, text, lookup)
    except Exception as exception:
        report, error = None, error_message(exception)
    on_result(identifier, report, error)


def _run_batches(jobs, args, settings, definitions, on_result, stop):
    """Bound preparation to one extra batch per translator. Emit callbacks on the owner thread."""
    from fassaar_engine.report_v2 import codex

    secrets = (settings.get("api_key"), definitions.get("api_key"))
    width = min(args.workers, (len(jobs) + args.batch_size - 1) // args.batch_size)

    def prepare(chunk):
        ready, failed = [], []
        with _open_lookup(args) as lookup:
            for ident, text in chunk:
                if stop.is_set():
                    break
                try:
                    pending = engine.generate_report(args, text, settings=settings,
                                                     catalogue_retriever=lookup.retrieve, defer=True)
                    ready.append((ident, pending))
                except Exception as exc:
                    failed.append((ident, exc))
        return ready, failed

    def translate(ready):
        if stop.is_set():
            return []
        ids, pending = zip(*ready)
        if len(ready) == 1:
            item = pending[0]
            response = engine.generate(settings, item.messages,
                                       engine.RESPONSE_SCHEMA if args.output_format == "json" else None)
            return [(ids[0], item.finish(response))]
        transport = dict(settings, codex_batch_chars=args.codex_batch_chars)
        return list(zip(ids, codex.translate(transport, pending), strict=True))

    def emit(ident, value):
        if isinstance(value, Exception):
            on_result(ident, None, error_message(value, secrets=secrets))
        else:
            on_result(ident, _clean_report(value, secrets), None)

    with ThreadPoolExecutor(width) as prep, ThreadPoolExecutor(width) as translations:
        pending = {}
        while pending or (jobs and not stop.is_set()):
            while jobs and len(pending) < 2 * width and not stop.is_set():
                chunk = [jobs.popleft() for _ in range(min(args.batch_size, len(jobs)))]
                pending[prep.submit(prepare, chunk)] = (True, chunk)
            if not pending:
                break
            for future in wait(pending, return_when=FIRST_COMPLETED).done:
                preparing, chunk = pending.pop(future)
                try:
                    result = future.result()
                except Exception as exc:
                    for ident, _ in chunk:
                        emit(ident, exc)
                    continue
                if preparing:
                    ready, failures = result
                    for ident, error in failures:
                        emit(ident, error)
                    if ready and not stop.is_set():
                        pending[translations.submit(translate, ready)] = (False, ready)
                else:
                    for ident, report in result:
                        emit(ident, report)
