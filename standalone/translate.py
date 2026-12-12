#!/usr/bin/env python
"""
Fassaar Standalone Translator — CLI tool

Translates an Arabic text into any target language using the original
Fassaar pipeline: Farasa lemmatization, lexicon word-definition lookup,
definitions/references collection, then a contextualized prompt sent to an
Ollama-hosted LLM.

Usage examples:
    python translate.py --text "السلام عليكم ورحمة الله"
    python translate.py --text "السلام عليكم" --lang english --model glm-5.2:cloud
    python translate.py --text "السلام عليكم" --thinking high
    python translate.py --file input.txt --lang french --out result.txt
    type book.txt | python translate.py --stdin --lang english

Configuration: the default config.yml (in this same folder) provides all
settings. Every setting can be overridden from the command line through
its dotted path, e.g.:
    --set LLM.temperature=0.1 --set LLM.model=gemma4:e4b
"""

import argparse
import os
import sys
import json


def build_parser():
    parser = argparse.ArgumentParser(
        prog='fassaar-translate',
        description='Standalone Arabic->X translator using the Fassaar pipeline '
                    '(Farasa lemmatization + lexicon definitions + LLM).'
    )

    # --- input ------------------------------------------------------------
    input_group = parser.add_mutually_exclusive_group()
    input_group.add_argument('--text', '-t', metavar='TEXT', dest='cli_text',
                             help='Arabic text to translate.')
    input_group.add_argument('--file', '-f', metavar='PATH',
                             help='Path to a UTF-8 text file to translate.')
    input_group.add_argument('--stdin', action='store_true',
                             help='Read the Arabic text from standard input.')

    # --- main parameters ---------------------------------------------------
    parser.add_argument('--config', '-c', metavar='PATH',
                        help='Path to an alternative YAML configuration file.')
    parser.add_argument('--lang', '-l', default=None,
                        help='Target language (e.g. french, english, spanish). '
                             'Default: General.target_language from the config, '
                             'or french.')
    parser.add_argument('--model', '-m', dest='llm_model', default=None,
                        help='Ollama model override (e.g. glm-5.2:cloud).')
    parser.add_argument('--out', '-o', metavar='PATH', default=None,
                        help='Write the translation to this file instead of stdout.')
    parser.add_argument('--rules', '-r', default=None,
                        help='Base rules appended to the prompt (the original '
                             '"WT_rules" free-text guidance).')
    parser.add_argument('--no-stem', action='store_true',
                        help='Skip Farasa lemmatization/stemming.')
    parser.add_argument('--diacritize', action='store_true',
                        help='Diacritize the input with Farasa before translating.')
    parser.add_argument('--context-size', type=int, default=-1,
                        help='num_ctx override for the LLM request.')
    parser.add_argument('--thinking', '--thinking-level',
                        choices=('off', 'low', 'high', 'max'), default=None,
                        help='Model thinking level: off, low, high, or max. '
                             'When omitted, use the model default.')
    parser.add_argument('--show-config', action='store_true',
                        help='Print the effective configuration and exit.')
    parser.add_argument('--show-collection', action='store_true',
                        help='Also print the collected word definitions (JSON).')
    parser.add_argument('--debug', action='store_true',
                        help='Enable debug mode (dump collection JSON files).')
    parser.add_argument('--quiet', '-q', action='store_true',
                        help='Do not stream partial output while translating.')
    parser.add_argument('--set', '-s', dest='overrides', action='append', default=[],
                        metavar='SECTION.PARAM=VALUE',
                        help='Override any config value by dotted path, '
                             'e.g. --set LLM.temperature=0.1. Repeatable.')

    return parser


def main():
    # force UTF-8 output so Arabic/JSON survives any console or pipe
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8')
        except Exception:
            pass

    parser = build_parser()
    args = parser.parse_args()

    # ---- config selection --------------------------------------------------
    if args.config:
        if not os.path.exists(args.config):
            print(f"Config file not found: {args.config}", file=sys.stderr)
            sys.exit(2)
        os.environ['FASSAAR_STANDALONE_CONFIG'] = os.path.abspath(args.config)

    # import AFTER the env var is set so config.py picks it up
    from config import Config

    # ---- individual overrides ----------------------------------------------
    def coerce(value):
        if value.lower() in ('true', 'yes'):
            return True
        if value.lower() in ('false', 'no'):
            return False
        try:
            return int(value)
        except ValueError:
            pass
        try:
            return float(value)
        except ValueError:
            pass
        return value

    overrides = {}
    for item in args.overrides:
        if '=' not in item:
            print(f"Bad --set syntax (expected SECTION.PARAM=VALUE): {item}", file=sys.stderr)
            sys.exit(2)
        path, value = item.split('=', 1)
        overrides[path] = coerce(value)

    if args.llm_model:
        overrides['LLM.model'] = args.llm_model
    if args.lang:
        overrides.setdefault('General.target_language', args.lang)
    if args.debug:
        overrides['General.debug'] = True
    if args.quiet:
        overrides['General.stream'] = False

    try:
        Config.apply_overrides(overrides)
    except ValueError as e:
        print(f"Invalid override: {e}", file=sys.stderr)
        sys.exit(2)

    if args.show_config:
        print(Config.display())
        return

    # ---- input reading ------------------------------------------------------
    if args.file:
        if not os.path.exists(args.file):
            print(f"Input file not found: {args.file}", file=sys.stderr)
            sys.exit(2)
        with open(args.file, 'r', encoding='utf-8') as f:
            text = f.read()
    elif args.stdin:
        text = sys.stdin.read()
    elif args.cli_text is not None:
        text = args.cli_text
    else:
        parser.error('provide the Arabic text (with --text, --file, or --stdin)')

    text = text.strip()
    if not text:
        print("Empty input, nothing to translate.", file=sys.stderr)
        sys.exit(2)

    # ---- run the pipeline -----------------------------------------------------
    import core

    lang = args.lang or Config.General.get('target_language', 'french')

    stream_to_stdout = not args.quiet and Config.General.get('stream', True) and sys.stdout.isatty()

    def on_chunk(chunk: str):
        if stream_to_stdout:
            sys.stdout.write(chunk)
            sys.stdout.flush()

    error = None

    def error_fn(e: Exception):
        nonlocal error
        error = e

    def output_fn(result: str):
        if args.show_collection:
            print()

    try:
        result = core.translate_sync(
            text,
            lang=lang,
            stem=not args.no_stem,
            diacritize=args.diacritize,
            base_rules=args.rules,
            context_size=args.context_size,
            thinking=args.thinking,
            on_chunk=on_chunk,
        )
    except Exception as e:
        import traceback
        tb = ''.join(traceback.format_exception(e))
        print(f"An error occurred:\n\n{tb}", file=sys.stderr)
        sys.exit(1)

    # ---- output ------------------------------------------------------------
    if not result or not result.strip():
        print("Warning: the LLM returned an empty translation. "
              "Try re-running or increasing LLM.max_reroll in the config.",
              file=sys.stderr)

    def emit(message: str):
        if args.out:
            with open(args.out, 'a', encoding='utf-8') as f:
                f.write(message + '\n')
        else:
            print(message)

    if args.show_collection:
        from core import stem_sentence, split_sentence, collect
        _, cleaned_sentence, words = split_sentence(text, stem_sentence(text))
        collection = collect(list(dict.fromkeys(words)), cleaned_sentence)
        emit(json.dumps(collection, indent=2, ensure_ascii=False, default=str))
        if not args.out:
            print()  # separator between collection and translation

    if stream_to_stdout and not args.out:
        print()  # newline after streamed chunks
    else:
        emit(result)


if __name__ == '__main__':
    main()
