# Fassaar

Fassaar translates Arabic texts and links each translation to the dictionary definitions it draws on. A single `.fsr` project file keeps the source text, translations, and reports together.

[Public sources and redistribution terms](SOURCES.md) · [**Working demo — Hujja**](https://hujja.app/) · [Benchmarks](BENCHMARKS.md) · [Compare translations](benchmarks/comparaison.html) · [Release notes](CHANGELOG.md)

Hujja shows how dictionary evidence can support Arabic translation in a book reader. [Open a passage in the Muwaṭṭaʾ](https://hujja.app/books/muwatta?from_element_id=147929) and look for the translation action in the passage menu. Its live configuration may differ from the desktop settings below.

## What changes with Fassaar?

On **50 Arabic passages translated into French**, each model was scored on one specific difficulty per passage (0–2 points). Each percentage is a share of the 100 available points. The profiles were chosen after reviewing these results. This is a targeted comparison, not a general accuracy estimate.

| Model | Simple prompt | With Fassaar | Change |
| --- | ---: | ---: | ---: |
| GPT 6.2 Sol medium | 97% | 98% (H) | +1 point |
| DeepSeek V4.1 Flash | 80% | 91% (B) | +11 points |
| Gemma 4 31B | 73% | 80% (B) | +7 points |

**What was paid?** In passage T11, the Arabic phrase **مِائَةَ وَسْقٍ مِنْ تَمْرٍ** includes a unit of measure. The French excerpts below come from the same passage. Citation markers and emphasis have been removed.

| Model | Simple prompt | With Fassaar |
| --- | --- | --- |
| GPT 6.2 Sol | cent wasqs de dattes | cent mesures de dattes |
| DeepSeek | cent wasq de dattes | cent charges de dattes |
| Gemma 4 | cent wasq de dattes | cent mesures de dattes |

All three make the quantity easier to understand. “Charges” suggests loads, while “mesures” stays closer to the dictionary gloss. Both lose the unit’s original name. A useful definition can also introduce details absent from the source. [See the counterexamples, scoring method and token costs](BENCHMARKS.md#risques-de-contamination).

## Getting started

[Download Fassaar for Windows x64 (portable)](https://github.com/mlouala-dev/fassaar/releases/download/v0.2.0/Fassaar-0.2.0-Windows-x64.zip). Extract the entire folder and open **Fassaar.exe**. Keep the companion files in the same folder as the executable.

In the full window, edit lines in **Writer** and review them in **Overview**. Use `--minimal` to open the compact window. Both modes accept a path to a `.fsr` project.

To run Fassaar from source, install Python 3.11 or later and Git LFS, then run these commands from the repository root.

```powershell
git lfs pull --include="fassaar_engine/rsc/lexicon.sqlite"
python -m pip install -r requirements.txt
python Fassaar.py
python Fassaar.py --minimal "my project.fsr"
```

## First launch

The setup wizard offers four levels. Each level includes the previous ones. Fassaar comes with six dictionaries (447,057 definitions) and aggregate statistics from 29 books. It runs without access to Hujja or PostgreSQL.

| Level | What it adds | Approximate total disk space |
| --- | --- | ---: |
| Search | Word forms, aliases, citations, and SQLite FTS5 trigrams | 440 MB |
| Frequency | Word rarity and distribution by book | 580 MB |
| Morphology | 531,165 forms, inflections, prefixes, and suffixes | 800 MB |
| Semantic | BGE-M3 nearest neighbors and local Nemotron decisions | Several GB, excluding models |

The first three levels run on the CPU. Allow several minutes and leave room for temporary files. Windows stores each user’s indexes in `%LOCALAPPDATA%/Fassaar/.cache`. Choose **Set up later** to build the search index on first use. To reopen the wizard, go to **Lexicons → Setup and indexes**.

### Optional semantic index

1. Install the dependencies in `requirements-semantic.txt` using Python 3.11 or later.
2. Make the `BAAI/bge-m3` weights available locally and install `nemotron-3.5-decision:8b` in your local Ollama instance. Fassaar does not download models.
3. If needed, set `FASSAAR_PYTHON` to the full path of the Python interpreter and `FASSAAR_BGE_DIR` to the folder containing the weights.

The engine builds the nearest-neighbor index first, then asks Nemotron for decisions on demand. To resume an interrupted indexing run, restart it with the same settings.

## Choosing models

In **Translation → Options → Models**, choose one model for the main translation and another for cited definitions. Under **Processing**, configure batching and optional screening of candidate definitions. Screening is off by default.

A remote screening provider receives the Arabic text and candidate excerpts. A remote translation provider receives the text and selected excerpts. To keep all processing on your computer, choose **Ollama local** for every active step and use installed models without a cloud suffix.

| Provider | Setup |
| --- | --- |
| Ollama local | Run the server at `127.0.0.1:11434` and enter the exact name of the installed model. |
| Ollama Cloud | Set `OLLAMA_API_KEY` and enter the remote model name, such as `gemma4:31b`. |
| OpenAI API | Set `OPENAI_API_KEY` and choose a model available to your account. |
| Codex CLI | Sign in to ChatGPT through the local CLI. The default is `gpt-6.2-sol` with medium reasoning effort. Optional Fast mode may increase usage. |

Profile H targets GPT 6.2 Sol in text mode. DeepSeek and Gemma use profile B. The main prompt always keeps the original Arabic definitions, even when translations are available.

Start with one passage per request so you can check the citations. Sending multiple passages in one request requires text mode. Set the batch size under **Processing** and the number of parallel tasks under **Limits**.

## Translating and reviewing reports

1. Under **File**, open a project, import a UTF-8 text file, or paste the passages you want to translate.
2. In **Translation → Options**, choose the target language, provider, and model. You can also configure definition translation, citation validation, model limits, and parallel tasks. Add project-specific instructions under **Project rules**.
3. Select a line and choose **Translate selected line**, or use **Translate remaining lines** to process all untranslated lines. The **Preview prompt** actions prepare the dictionary catalogue and prompt without calling a model.
4. Under **Reports**, view or export a detailed or compact HTML report, or export the data as JSON. You can recheck citations offline using the detailed HTML report or the JSON file. Save the project to keep your results.

Use **Lexicons** to view installed sources, select dictionaries, add lemmas, adjust search limits, or rebuild the local index. The first lookup may take a while if Fassaar needs to build the index.

### Legacy and compact mode settings

In the legacy YAML configuration, set `OLLAMA_HOST` if your Ollama server uses a different address from the local default. For OpenAI, set the `OPENAI_API_KEY` environment variable. Built-in search works out of the box. Optional Farasa support requires Java and the `farasapy` package.

In compact mode, the **Mail** action runs on completion and uses `FASSAAR_SMTP_HOST`, `FASSAAR_SMTP_USER`, `FASSAAR_SMTP_PASSWORD`, and `FASSAAR_SMTP_TO`. Set `FASSAAR_SMTP_PORT` to override the default STARTTLS port of 587.

## Building the Windows package

From the repository root, install PyInstaller and run the build script. The script reads `scripts/build.json`.

```powershell
python -m pip install -r requirements.txt "PyInstaller>=6.10"
.\scripts\build.ps1
```

To include Farasa support, install `farasapy` in the build environment. Distribute the entire `output/Fassaar` folder.

See the [engine guide](fassaar_engine/README.md) for command-line options and tests.
