# Fassaar report engine

The engine retrieves Arabic dictionary entries from SQLite, prepares a translation prompt with lexical evidence, and writes linked HTML and JSON reports. It opens the lexicon in read-only mode and builds a separate local search index when needed.

## Offline preview

Run these commands from the repository root after installing the package.

```powershell
python -m fassaar_engine.translate_report --list-lexicons
python -m fassaar_engine.translate_report --file examples/demo.ar.txt --prepare-only --html fassaar-report.html --json fassaar-report.json
```

The preview shows the selected definitions and model prompt using the bundled seven-entry sample lexicon. Regenerate the sample assets with `python examples/build_demo_lexicons.py`.

## Configuration and lexicons

- Use `--config` to load a different YAML file. For translation, choose an available model with `--model`. Set `OLLAMA_HOST` for a custom Ollama server or use `--provider openai` with `OPENAI_API_KEY` set in the environment.
- Use `--lexicon-db` with a compatible SQLite dictionary you are authorized to use. It needs Fassaar's multi-lexicon schema for lexicons, roots, entries, senses, meanings, and reference tables. The demo generator contains an example schema. Set `--frequency-list` to customize prioritization with a UTF-8 list of words ordered from most to least frequent.
- Use `--lexicon-index` to keep a separate cache for a particular dictionary. On Windows the default cache lives under `%LOCALAPPDATA%/Fassaar/.cache/`.
- Use `--stem` to add optional Farasa hints. This requires Java and `farasapy`.

Use `python -m fassaar_engine.translate_report --help` for the full list of options.

## Tests

```powershell
python -m unittest discover -s fassaar_engine/tests -p "test_report*.py"
```

The existing narrator-honorific retrieval test currently fails because retrieval admits the extra reference `m-121`.
