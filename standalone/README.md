# Fassaar Standalone Translator

A legacy command-line version of the [Fassaar](../README.md) translation
pipeline. For offline prompt previews and cited reports, use the
[report engine](../fassaar_engine/README.md).

1. **Farasa lemmatization** – the input sentence is stemmed/lemmatized.
2. **Word analysis** – Arabic words are extracted and cleaned.
3. **Lexicon lookup** – available word definitions, senses and cross-references
   are collected from `rsc/lexicon.json`, which contains sample entries.
4. **Context building** – definitions + references + the sentence + optional
   base rules are packed into a prompt.
5. **LLM translation** – the prompt is streamed to an Ollama-hosted model
   with reroll-on-overflow logic.

## Requirements

- Python 3.10+
- An [Ollama](https://ollama.com) server running with at least one model
  (e.g. `glm-5.2:cloud`, `gemma4:31b-cloud`, or a local model).

From the repository root, install the legacy dependencies and switch to this directory before running the examples below.

```powershell
python -m pip install -r standalone/requirements.txt
cd standalone
```

## Translate Arabic text

```powershell
# simple translation (French is the default target language)
python translate.py --text "السلام عليكم ورحمة الله وبركاته"

# choose the target language and the model
python translate.py --text "السلام عليكم" --lang english --model gemma4:31b-cloud

# control the model's thinking effort (off, low, high, or max)
python translate.py --text "السلام عليكم" --thinking high

# translate a whole file
python translate.py --file book.txt --lang french --out book-fr.txt

# pipe input
Get-Content -Raw -Encoding UTF8 document.txt | python translate.py --stdin --lang spanish

# show the collected lexicon definitions (JSON) alongside the translation
python translate.py --text "الحمد لله رب العالمين" --show-collection

# disable streaming, add prompt base rules
python translate.py --text "أعوذ بالله من الشيطان الرجيم" --quiet --rules "Use liturgical French vocabulary."
```

## Configuration

All settings live in `config.yml` next to `translate.py` (same sections and
keys as the original project: `LLM`, `General`). Use the following options to override the defaults.

- Use `--config myconfig.yml` to load a different YAML file.
- Use `--set` to override individual settings.

```powershell
python translate.py --text "النص" --set LLM.temperature=0.1 --set LLM.max_reroll=1
python translate.py --text "النص" --set General.target_language=english
```

Boolean, integer, and float values are automatically converted.

Use `FASSAAR_STANDALONE_LEXICON` to point to a compatible JSON dictionary you are authorized to use. `FASSAAR_STANDALONE_FREQUENCY_LIST` accepts an optional UTF-8 stopword list with one word on each line. Keep external data outside the repository. The sample entries in `rsc/lexicon.json` document the expected JSON structure.

## Command-line options

> **Note:** `General.recursive_limit` controls the depth of lexicon
> reference resolution (the `recursive` limit in `virtual/word.py::Word.explain`):
>
> | Value | Behavior |
> |-------|----------|
> | `0` | Disable reference resolution (meanings only) |
> | `1` | Direct references only (original project behavior — default) |
> | `2+` | Follow references of referenced words too (bigger prompts) |

| Flag | Description |
|------|-------------|
| `--text / -t` | Arabic text to translate (mutually exclusive with `--file`/`--stdin`) |
| `--lang / -l` | Target language (default: `General.target_language`, otherwise French) |
| `--model / -m` | Ollama model override |
| `--thinking / --thinking-level` | Model thinking level: `off`, `low`, `high`, or `max` |
| `--no-stem` | Skip Farasa lemmatization |
| `--diacritize` | Diacritize the input with Farasa first |
| `--rules / -r` | Extra base rules injected into the prompt |
| `--context-size` | `num_ctx` override for the request |
| `--show-collection` | Dump the collected word definitions as JSON |
| `--show-config` | Print the effective configuration and exit |
| `--quiet / -q` | Do not stream partial output |

## Layout

```
standalone/
├── translate.py       # CLI entry point
├── core.py            # translation pipeline (stem → collect → prompt → LLM)
├── config.py           # YAML config manager with CLI override support
├── config.yml          # default configuration
├── logger.py           # file logger (app.log)
├── requirements.txt
├── rsc/
│   ├── generics.py     # Arabic text cleaning helpers, regex patterns, stopwords
│   ├── lexicon.py      # lexicon loader (Word objects, raw-word indexes)
│   ├── lexicon.json    # sample Arabic definitions
│   └── freqlist.txt    # high-frequency word list (treated as stopwords)
└── virtual/
    ├── llm.py          # standalone Ollama streaming client (no Qt)
    └── word.py         # Word class: senses, references, explanation builder
```

## Notes

- `logger.py` writes `app.log` next to the script (mirroring the original
  behavior); use `General.log_level` in the config to adjust verbosity.
- The LLM request uses `ollama.chat(model, stream=True, options=...)`
  exactly like the original project — the Ollama host/port are those of
  your default `ollama` client configuration.
