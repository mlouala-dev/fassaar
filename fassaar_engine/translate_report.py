#!/usr/bin/env python
"""Experimental standalone multi-lexicon translation report (no PostgreSQL)."""

import argparse
from copy import deepcopy
import json
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

from . import quran_context
from .report_v2.lexicon import build_catalogue, hydrate_catalogue, retrieve_catalogue
from .report_v2.pipeline import (RESPONSE_SCHEMA, TEXT_OUTPUT_VERSION, prompt_char_count,
                                translation_text, validate_response, validate_text_response)
from .report_v2.selection import fit_catalogue
from .report_v2.profiles import profile_for
from .report_v2.providers import generate, load_settings, public_settings
from .report_v2.render import render_html
from .report_v2.projection import INPUT_VERSION


from . import DEFAULT_INDEX

HERE = Path(__file__).resolve().parent


def positive(value):
    value = int(value)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return value


def nonnegative(value):
    value = int(value)
    if value < 0:
        raise argparse.ArgumentTypeError("must be zero or greater")
    return value


def build_parser(*, language_help="Target language; defaults to the YAML setting or french."):
    parser = argparse.ArgumentParser(
        description="Experimental source-grounded Arabic translation with a linked HTML report. "
                    "Reads the multi-lexicon SQLite database without modifying it.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--text", "-t", help="Arabic source text.")
    source.add_argument("--file", "-f", type=Path, help="UTF-8 source text file.")
    source.add_argument("--stdin", action="store_true", help="Read the complete source from stdin.")
    parser.add_argument("--lang", "-l", help=language_help)
    parser.add_argument("--provider", type=str.lower, choices=("ollama", "openai", "chatgpt", "codex", "ollama_local", "ollama_cloud"),
                        help="chatgpt is an alias for OpenAI's API.")
    parser.add_argument("--codex-fast", action="store_true",
                        help="Request Codex Fast mode (higher usage, subject to availability).")
    parser.add_argument("--codex-path", default="codex", help="Codex CLI executable (ChatGPT login).")
    parser.add_argument("--codex-batch-chars", type=positive, default=120000,
                        help="Split Codex batches above this many prompt characters.")
    parser.add_argument("--model", "-m", help="Override the selected provider's configured model.")
    parser.add_argument("--definitions-model",
                        help="Model for cited definitions; defaults to the main translation model.")
    parser.add_argument("--definitions-provider", type=str.lower, choices=("ollama", "openai", "chatgpt", "codex", "ollama_local", "ollama_cloud"),
                        help="Provider for cited definitions; defaults to the main provider.")
    parser.add_argument("--definitions-thinking", choices=("off", "on", "none", "minimal", "low", "medium", "high", "xhigh", "max"),
                        help="Override reasoning/thinking for the definition translation model.")
    parser.add_argument("--output-format", choices=("text", "json"),
                        help="Model response: natural text with inline [m-ID] notes (default), or the original JSON contract.")
    parser.add_argument("--json-mode", choices=("auto", "schema", "prompt"), default="auto",
                        help="JSON enforcement; explicit schema/prompt also selects JSON output unless --output-format is given.")
    parser.add_argument("--config", "-c", type=Path, default=HERE / "config.yml")
    parser.add_argument("--lexicon-db", type=Path, default=HERE / "rsc" / "lexicon.sqlite")
    parser.add_argument("--lexicon-index", type=Path,
                        default=DEFAULT_INDEX,
                        help="Disposable local search index; built automatically and reused.")
    parser.add_argument("--rebuild-index", action="store_true",
                        help="Rebuild the local search index without modifying the lexicon.")
    from .report_v2.frequency import default_path
    parser.add_argument("--frequency-list", type=Path, default=default_path(),
                        help="Corpus SQLite index or custom frequency list, most frequent first.")
    parser.add_argument("--lexicon", action="append", dest="lexicons", metavar="SLUG",
                        help="Restrict lookup to this lexicon slug (repeatable); default: all.")
    parser.add_argument("--list-lexicons", action="store_true", help="List sources and exit without a model call.")
    parser.add_argument("--lemma", action="append", default=[], metavar="ARABIC",
                        help="Add a known dictionary form for lookup (repeatable).")
    stemming = parser.add_mutually_exclusive_group()
    stemming.add_argument("--stem", action="store_true", help="Add optional aligned Farasa stem hints; requires Java/Farasa.")
    stemming.add_argument("--no-stem", action="store_true", help="Use built-in lookup only (the default).")
    parser.add_argument("--reference-depth", type=nonnegative, default=1,
                        help="Follow unambiguous lexical cross-references this many levels (default: 1).")
    parser.add_argument("--max-meanings", type=nonnegative, default=0,
                        help="Extra total definition limit; 0 leaves per-term and prompt limits active.")
    from .report_v2.demand import add_options
    add_options(parser)
    parser.set_defaults(semantic_mode="off")
    parser.add_argument("--screen-provider", choices=("off", "ollama_local", "ollama_cloud", "openai"), default="off")
    parser.add_argument("--screen-model", default="gemma4:31b")
    parser.add_argument("--meanings-per-term", type=positive, default=3,
                        help="Upper bound on the adaptive one-to-three references per occurrence.")
    parser.add_argument("--max-prompt-chars", type=positive, default=500000,
                        help="Automatically fit rare-word definitions within this prompt budget (default: 500000).")
    parser.add_argument("--max-output-tokens", type=positive, default=16384)
    parser.add_argument("--context-size", type=positive, help="Override Ollama num_ctx.")
    parser.add_argument("--timeout", type=positive, help="HTTP timeout in seconds.")
    parser.add_argument("--thinking", choices=("off", "on", "none", "minimal", "low", "medium", "high", "xhigh", "max"))
    parser.add_argument("--rules", "-r", default="", help="Additional translation guidance.")
    parser.add_argument("--strict-citations", action="store_true",
                        help="Fail on invalid annotation evidence instead of saving the translation with review warnings.")
    parser.add_argument("--html", type=Path, default=Path("fassaar-report.html"),
                        help="HTML destination (default: ./fassaar-report.html; replaced on success).")
    parser.add_argument("--showcase", action="store_true",
                        help="Render a compact HTML proof of concept with translation, original text and definitions.")
    parser.add_argument("--referenced-only", action=argparse.BooleanOptionalAction, default=True,
                        help="Show only definitions cited by translation notes in HTML (default: enabled).")
    parser.add_argument("--translate-definitions", action=argparse.BooleanOptionalAction, default=True,
                        help="Translate cited definitions into the target language without notes (default: enabled).")
    parser.add_argument("--json", "--out", "-o", dest="json_path", type=Path,
                        help="Save the report as UTF-8 JSON, independently of the model's --output-format.")
    parser.add_argument("--prepare-only", "--dry-run", action="store_true",
                        help="Write a clearly labeled catalogue/prompt preview without calling a model.")
    return parser


def _check_destinations(args):
    destinations = ([args.html] if args.html else []) + ([args.json_path] if args.json_path else [])
    resolved = [path.resolve() for path in destinations]
    index_protected = {args.lexicon_db.resolve(), args.config.resolve(), args.frequency_list.resolve(),
                       quran_context.DATABASE.resolve(), quran_context.EDITION_FILE.resolve(),
                       *(p.resolve() for p in quran_context.ARABIC_DIR.glob("*.txt"))}
    if args.file:
        index_protected.add(args.file.resolve())
    if args.lexicon_index.resolve() in index_protected:
        raise ValueError("Search index would overwrite an input file")
    protected = index_protected | {args.lexicon_index.resolve()}
    if len(set(resolved)) != len(resolved):
        raise ValueError("HTML and JSON destinations must be different files")
    for path in resolved:
        if path in protected:
            raise ValueError(f"Output would overwrite an input file: {path}")
        if not path.parent.is_dir():
            raise ValueError(f"Output directory does not exist: {path.parent}")
        if path.exists() and not path.is_file():
            raise ValueError(f"Output destination is not a file: {path}")


def _write_outputs(args, report):
    # Serialize both artifacts before touching either destination.
    html = render_html(report) if args.html else None
    data = json.dumps(report, ensure_ascii=False, indent=2) + "\n" if args.json_path else None
    if args.html:
        args.html.write_text(html, encoding="utf-8")
    if args.json_path:
        args.json_path.write_text(data, encoding="utf-8")


def _codex_options(args, settings):
    if settings["provider"] == "codex":
        settings.update(codex_path=args.codex_path, codex_batch_chars=args.codex_batch_chars,
                        codex_fast=args.codex_fast)


def _definition_settings(args, settings):
    """Reuse the main model unless an independent definition model is selected."""
    if not any((args.definitions_provider, args.definitions_model, args.definitions_thinking)):
        result = deepcopy(settings)
    else:
        provider = args.definitions_provider or settings.get("route", settings["provider"])
        same_provider = ("openai" if provider == "chatgpt" else provider) == settings.get("route", settings["provider"])
        result = load_settings(
            args.config, provider=provider,
            model=args.definitions_model or (settings["model"] if same_provider else None),
            thinking=(args.definitions_thinking if args.definitions_thinking is not None else
                      args.thinking if same_provider else None),
            timeout=args.timeout, max_output_tokens=args.max_output_tokens,
            context_size=args.context_size, require_api_key=not args.prepare_only)
    _codex_options(args, result)
    result["target_language"] = settings["target_language"]
    result["output_format"] = "text"
    return result


def _plain_translation(raw, kind):
    """Reject machine contracts/annotation markers instead of publishing them as prose."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{kind} model returned empty text")
    text = raw.strip()
    if "```" in text or re.search(r"\[(?:m-\d|\d+\])|</?[A-Za-z][^>]*>", text):
        raise ValueError(f"{kind} model returned notes or formatting instead of plain text")
    if text.startswith(("{", "[")):
        try:
            json.loads(text)
        except ValueError:
            pass
        else:
            raise ValueError(f"{kind} model returned JSON instead of plain text")
    return text


def _plain_definition(raw, source=""):
    text = _plain_translation(raw, "Definition")
    # A standalone Arabic gloss sometimes triggers a heading followed by a
    # whole dictionary entry. Fail validation before persisting such a note.
    if (re.fullmatch(r"[\u0621-\u063a\u0641-\u065f\u0670\u0671]+", source.strip())
            and re.search(r"\n\s*\n", text)):
        raise ValueError("A one-word definition returned multiple paragraphs")
    return text


def _plain_book_title(raw):
    title = _plain_translation(raw, "Book title")
    if len(title.splitlines()) != 1 or re.search(
        r"\b[mM]-\d+\b|\[|\]|\*|`|__|^_.+_$|^#{1,6}\s|^[-+>]\s|^\{", title
    ):
        raise ValueError("Expected a single-line book title without annotations or formatting")
    return title


def translate_definition(args, block, language, settings):
    """Translate one definition with fresh evidence; never generate further notes."""
    record = {"reference": block["reference"], "lexicon_slug": block.get("lexicon_slug", ""),
              "lexicon_name": block.get("lexicon_name", block.get("lexicon_slug", "")),
              "target_language": language}
    try:
        text = block["definition"]
        candidates = retrieve_catalogue(
            args.lexicon_db, text, lexicons=args.lexicons,
            reference_depth=args.reference_depth, index_path=args.lexicon_index)
        from .report_v2.preparation import resolve
        semantic_path = resolve(args,text,candidates,definition=True)
        selected, messages, _size = fit_catalogue(
            candidates, text, language, args.rules, args.frequency_list,
            args.max_prompt_chars, max_meanings=args.max_meanings,
            meanings_per_term=args.meanings_per_term, semantic_index=semantic_path, output_format="text", include_notes=False)
        response = generate(settings, messages)
        record.update(supplied_references=selected.get("supplied_references", []),
                      prompt={"messages": messages, "request": response["request"]},
                      usage=response.get("usage", {}),
                      model_response={"text": response["text"], **response.get("metadata", {})})
        record.update(status="completed", text=_plain_definition(response["text"], text))
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        record.update(status="failed", error=str(exc))
    return record


def _translate_definitions(args, report, settings):
    """Translate each cited block once, with fresh lexical evidence and no recursion."""
    cited = set(report["manifests"]["cited"])
    blocks = [block for block in report["catalogue"]["blocks"] if block["reference"] in cited]
    translations = report["definition_translations"] = []
    for index, block in enumerate(blocks, 1):
        reference = block["reference"]
        print(f'Translating cited definition {index}/{len(blocks)} ({reference}) '
              f'with {settings["provider"]}: {settings["model"]}...', file=sys.stderr)
        record = translate_definition(args, block, report["target_language"], settings)
        if record["status"] == "failed":
            report["warnings"].append(f"Definition {reference} could not be translated: {record['error']}")
            report["status"] = "completed_with_warnings"
        translations.append(record)


def report_settings(args):
    """Load and validate model settings without running a translation."""
    output_format = args.output_format or ("json" if args.json_mode != "auto" else "text")
    if output_format == "text" and args.json_mode != "auto":
        raise ValueError("--json-mode schema/prompt requires --output-format json")
    settings = load_settings(args.config, provider=args.provider, model=args.model,
                             thinking=args.thinking, timeout=args.timeout,
                             max_output_tokens=args.max_output_tokens, context_size=args.context_size,
                             require_api_key=not args.prepare_only, json_mode=args.json_mode)
    _codex_options(args, settings)
    if settings["provider"] == "codex" and output_format != "text":
        raise ValueError("Codex translations require --output-format text")
    language = args.lang or settings.get("target_language", "french")
    if not language.strip():
        raise ValueError("Target language is empty")
    settings["target_language"] = language
    settings["output_format"] = output_format
    return settings


def lookup_candidates(args, text, definition_ranges, catalogue_retriever):
    lookup_text = text
    if definition_ranges is not None:
        characters = [" " for _ in text]
        for start, end in definition_ranges:
            if not 0 <= start < end <= len(text):
                raise ValueError("Definition lookup range is outside the translation input")
            characters[start:end] = text[start:end]
        lookup_text = "".join(characters)
    stem_hints = None
    if args.stem:
        try:
            from farasa.stemmer import FarasaStemmer
            stem_hints = FarasaStemmer().stem(lookup_text).split()
        except Exception as exc:
            raise ValueError("Farasa stemming failed; check Java/Farasa or omit --stem") from exc
    retrieval_options = {
        "lemmas": list(args.lemma),
        "stem_hints": stem_hints,
        "reference_depth": args.reference_depth,
    }
    kind = getattr(args, "source_context", {}).get("type")
    if kind in ("bab", "kitab", "fasl"):
        retrieval_options["source_kind"] = kind
    if catalogue_retriever is None:
        candidates = retrieve_catalogue(args.lexicon_db, lookup_text, lexicons=args.lexicons,
                                        index_path=args.lexicon_index, rebuild_index=args.rebuild_index,
                                        **retrieval_options)
    else:
        candidates = catalogue_retriever(lookup_text, **retrieval_options)
    return candidates


def generate_report(args, text, *, settings=None, definition_ranges=None,
                    translate_definitions=None, catalogue_retriever=None, book_title=False,
                    quran_matches=None, defer=False):
    """Build a report once, without writing artifacts or importing the legacy pipeline."""
    if not text.strip():
        raise ValueError("Source text is empty")
    settings = deepcopy(settings) if settings is not None else report_settings(args)
    if book_title:
        settings["output_format"] = "text"
        translate_definitions = False
    language, output_format = settings["target_language"], settings["output_format"]
    quran = [] if book_title else quran_context.references(text, language, quran_matches)
    enabled = args.translate_definitions if translate_definitions is None else translate_definitions
    definition_settings = _definition_settings(args, settings) if enabled else None
    started = perf_counter()
    candidates = lookup_candidates(args, text, definition_ranges, catalogue_retriever)
    retrieved_at = perf_counter()
    from .report_v2.preparation import resolve
    semantic_path = resolve(args,text,candidates)
    from .report_v2.preselection import enabled as screening_enabled
    context = getattr(args, "source_context", {"type": "book_title" if book_title else "passage"})
    # Keep explicit JSON and bibliographic output contracts separate from passage prompts.
    profile = profile_for(settings.get("model")) if output_format == "text" and not book_title else "B"
    screening = None
    if screening_enabled(args):
        route = args.screen_provider
        screening = load_settings(args.config, provider=route, model=args.screen_model,
                                  thinking=None if route == "openai" else "off",
                                  timeout=args.timeout or 160, require_api_key=False)
        screening.update(output_format="text", json_object=True)
        if route != "openai":
            screening["options"] = {"temperature": 0}
    catalogue, messages, prompt_size = fit_catalogue(
        candidates, text, language, args.rules, args.frequency_list,
        args.max_prompt_chars, max_meanings=args.max_meanings,
        meanings_per_term=args.meanings_per_term, semantic_index=semantic_path,
        json_mode=settings.get("json_mode", "schema"), output_format=output_format,
        include_notes=not book_title, book_title=book_title, quran=quran,
        preselection=context if screening else None, screen_settings=screening,
        h_context=context if profile == "H" else None)
    selected_at = perf_counter()
    expected_definitions = {block["reference"]: block["definition"] for block in catalogue["blocks"]}
    catalogue = hydrate_catalogue(args.lexicon_db, catalogue)
    if {block["reference"]: block["definition"] for block in catalogue["blocks"]} != expected_definitions:
        raise ValueError("Lexicon definitions changed during preparation; rebuild the index and retry")
    hydrated_at = perf_counter()
    print(f'Catalogue: {len(catalogue["blocks"])}/{len(candidates["blocks"])} meaning blocks; '
          f'{prompt_size:,}/{args.max_prompt_chars:,} prompt characters (coverage, rarity and ambiguity).',
          file=sys.stderr)
    # The archival catalogue is hydrated after projection and cannot add
    # provenance fields to the already prepared model input.
    prompt_size = prompt_char_count(messages, output_format=output_format)
    if prompt_size > args.max_prompt_chars:
        raise ValueError("Internal catalogue budget check failed; no model request was made")
    report = {"format_version": 2, "status": "prepared" if args.prepare_only else "completed",
              "generated_at": datetime.now(timezone.utc).isoformat(),
              "source_text": text, "target_language": language,
              "settings": public_settings(settings), "catalogue": catalogue,
              "warnings": list(catalogue["warnings"]), "segments": [], "notes": [],
              "summary": "", "uncertainties": [],
              "contracts": {"input": INPUT_VERSION,
                            "output": TEXT_OUTPUT_VERSION if output_format == "text" else "fassaar.translation-output/1"},
              "timings": {"retrieval_seconds": retrieved_at - started,
                          "selection_seconds": selected_at - retrieved_at,
                          "hydration_seconds": hydrated_at - selected_at},
              "manifests": {"retrieved": candidates.get("retrieval_manifest", {}).get(
                  "retrieved_references", [block["reference"] for block in candidates["blocks"]]),
                  "supplied": catalogue.get("supplied_references", [block["reference"] for block in catalogue["blocks"]]),
                  "cited": []},
              "prompt": {"profile": profile, "messages": messages,
                         "response_schema": RESPONSE_SCHEMA if output_format == "json" else None}}
    if quran:
        report["quran_references"] = quran
    audit = catalogue.get("selection", {}).get("preselection") or {}
    if audit.get("status") == "fallback":
        report["warnings"].append("Screening unavailable. Used the local lexical ranking.")
    if audit.get("invalid_decisions"):
        report["warnings"].append("Some screening decisions were missing or invalid and were excluded.")
    report["settings"]["strict_citations"] = args.strict_citations
    report["settings"].update(showcase=args.showcase, referenced_only=args.referenced_only,
                             translate_definitions=False if book_title else args.translate_definitions)
    report["definition_translations"] = []
    if definition_settings is not None:
        report["definition_translation_settings"] = public_settings(definition_settings)
    if output_format == "json" and settings.get("json_mode") == "prompt":
        report["warnings"].append("JSON format was requested through the prompt; provider schema "
                                  "enforcement is disabled. The script still validates the complete response.")
    def complete(response):
        if getattr(args, "progress", None):
            args.progress("references")
        generated_at = perf_counter()
        report["model_response"] = {"text": response["text"], **response.get("metadata", {})}
        if book_title:
            title = _plain_book_title(response["text"])
            report.update(translation=title, segments=[{"text": title, "note_ids": []}],
                          annotations=[], unplaced_annotations=[], cited_references=[])
        else:
            validator = validate_text_response if output_format == "text" else validate_response
            report.update(validator(response["text"], catalogue, text,
                                    strict_citations=args.strict_citations))
        if report.get("validation_warnings"):
            report["warnings"].extend(report["validation_warnings"])
            report["status"] = "completed_with_warnings"
        report["translation"] = translation_text(report)
        report["manifests"]["cited"] = list(dict.fromkeys(
            citation["reference"] for note in report["notes"] for citation in note["citations"]))
        report["prompt"]["request"] = response["request"]
        report["usage"] = response.get("usage", {})
        report["timings"]["generation_seconds"] = generated_at - hydrated_at
        if definition_settings is not None:
            definitions_started = perf_counter()
            _translate_definitions(args, report, definition_settings)
            report["timings"]["definition_translation_seconds"] = perf_counter() - definitions_started
        report["timings"]["total_seconds"] = perf_counter() - started
        return report

    if args.prepare_only:
        report["warnings"].append("PREVIEW ONLY: no model was called and no translation was generated.")
        report["timings"]["total_seconds"] = perf_counter() - started
        return report
    if defer:
        from .report_v2.codex import Pending
        return Pending(messages, set(report["manifests"]["supplied"]), complete)
    print(f'Translating with {settings["provider"]}: {settings["model"]} '
          f'({len(catalogue["blocks"])} meaning blocks; {prompt_size:,} prompt characters)...',
          file=sys.stderr)
    return complete(generate(settings, messages, RESPONSE_SCHEMA if output_format == "json" else None,
                             before_request=getattr(args, "before_main_request", None)))


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.list_lexicons:
            catalogue = build_catalogue(args.lexicon_db, "")
            for source in catalogue["sources"]:
                print(f'{source["slug"]}\t{source["name"]}')
            return 0
        if args.text is None and args.file is None and not args.stdin:
            parser.error("choose --text, --file or --stdin (or use --list-lexicons)")
        text = (args.text if args.text is not None else
                args.file.read_text(encoding="utf-8-sig") if args.file else sys.stdin.read())
        if not text.strip():
            raise ValueError("Source text is empty")
        _check_destinations(args)
        report = generate_report(args, text)
        _write_outputs(args, report)
        if not args.prepare_only:
            print(translation_text(report))
        print(f"HTML report: {args.html.resolve()}", file=sys.stderr)
        if args.json_path:
            print(f"JSON report: {args.json_path.resolve()}", file=sys.stderr)
        for warning in report["warnings"]:
            print(f"Warning: {warning}", file=sys.stderr)
        return 0
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        print(f"fassaar-report: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
