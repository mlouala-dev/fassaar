# Fassaar

Fassaar is a Windows desktop app and command-line engine for translating Arabic text with dictionary evidence. A Fassaar project keeps the source text, translations, and linked reports together in a `.fsr` file.

![Fassaar Writer with two editable Arabic source lines and their French translations](docs/images/writer.png)

## Try it offline

From the repository root on Windows with Python 3.10 or later, install Fassaar and open the demo project.

```powershell
python -m pip install .
python Fassaar.py examples/demo.fsr
```

Use **Writer** to edit the source and translation, then switch to **Overview** to read the lines and look up words. Run `python Fassaar.py --minimal examples/demo.fsr` for the compact window. The demo supplies sample translations and uses the bundled synthetic dictionary.

To inspect what Fassaar would send to a translation model, use **Translation → Preview prompt for selected line** or run the report CLI. The preview builds the dictionary catalogue and prompt locally without calling a model.

```powershell
python -m fassaar_engine.translate_report --file examples/demo.ar.txt --prepare-only --html fassaar-report.html --json fassaar-report.json
```

## Annotated translation examples

These compact HTML reports come from translation tests. Each in-text marker links to its cited dictionary definition. Download either file and open it in a browser.

- [French annotated translation](examples/annotated-french.html)
- [German annotated translation](examples/annotated-german.html)

## Translate with a model

In **Translation → Options → Models**, set the target language, provider, and model. For Ollama, start an Ollama server with the model you want and set `OLLAMA_HOST` if it runs at a different address. For OpenAI, set `OPENAI_API_KEY` in your environment. Use **Translate selected line** on one passage or **Translate remaining lines** to fill the rest of the project. Set the number of workers in **Options** to process multiple lines in parallel.

For broader dictionary coverage, supply a compatible SQLite lexicon under **Translation → Options → Lexicons**. You can also supply a frequency list to control how definitions are prioritized. The CLI accepts these paths with `--lexicon-db` and `--frequency-list`. See the [report engine guide](fassaar_engine/README.md) for options.

## Build for Windows

```powershell
python -m pip install ".[build]"
.\scripts\build.ps1
```

Open `output/Fassaar/Fassaar.exe` and keep its companion files in the same folder. Farasa stemming is optional and requires Java and the `farasa` installation extra.

See the [feature snapshot](docs/features.md), [guide en français](docs/guide-fr.md), and [legacy Ollama CLI](standalone/README.md).
