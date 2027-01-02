# Fassaar engine

Fassaar adapts the Hujja translation engine for standalone use. It opens the dictionary database in read-only mode and keeps projects and user data separate. On Windows, it stores the search index and other indexes in `%LOCALAPPDATA%/Fassaar/.cache`.

[Getting started](../README.md) · [Benchmarks](../BENCHMARKS.md) · [Working demo — Hujja](https://hujja.app/)

## Preview a translation prompt

Run these commands from the repository root. The last command writes a preview to `preview.html` without calling a translation or screening model.

~~~powershell
python -m fassaar_engine.translate_report --help
python -m fassaar_engine.translate_report --list-lexicons
python -m fassaar_engine.translate_report --provider codex --text 'كتاب العتق والولاء' --prepare-only --html preview.html
~~~

## Translation options

| Option | Purpose |
| --- | --- |
| `--screen-provider` | Select a provider to screen candidate definitions. Accepted values are `off`, `ollama_local`, `ollama_cloud`, and `openai`. |
| `--screen-model` | Choose the screening model. |
| `--semantic-mode` | Set semantic lookup to `off`, `cache`, or `auto`. |

Use the desktop setup wizard to build the nearest-neighbor index with local BGE-M3 weights and the installed Nemotron model.

## Run the tests

~~~powershell
python -m unittest discover -s fassaar_engine/tests -t .
python -m unittest discover -s tests
~~~

## Quranic quotations

The engine matches quotations against the original Arabic texts from [Tanzil](https://tanzil.net/). Both `simple-clean.txt` and `uthmani.txt` retain their original notices. The public release detects Arabic verses without bundling Tanzil translations. See the [source credits](../SOURCES.md).
