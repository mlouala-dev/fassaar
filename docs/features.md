# Fassaar feature snapshot

![Fassaar Overview showing two French translations with their Arabic source lines revealed](images/overview.png)

| Area | What you can do |
| --- | --- |
| Desktop projects | Open a `.fsr` project, import UTF-8 text, or paste passages. Edit lines in **Writer**, read and look up words in **Overview**, or work in the compact window. |
| Translation | Set a target language, provider, model, and project rules. Translate a single line or use parallel jobs to fill the remaining lines. |
| Dictionary evidence | Search the local index, select lexicon sources, supply known lemmas, and control lookup limits. Use the bundled synthetic lexicon for the demo or select a compatible SQLite dictionary. |
| Offline previews | Prepare the dictionary catalogue and prompt for selected lines without calling a model. Export previews as HTML or JSON. |
| Reports | Follow translation notes to their dictionary definitions. Export detailed or compact HTML and structured JSON. Open detailed HTML or JSON in Fassaar to revalidate citations offline. |
| Command line | Generate the same reports with `python -m fassaar_engine.translate_report`. The legacy standalone CLI provides text translation through Ollama. |

Open [the example project](../examples/demo.fsr) in Fassaar to see the sample text and translations. The [report engine guide](../fassaar_engine/README.md) covers the report CLI and how to supply a compatible lexicon.

Download a compact showcase to follow its in-text markers to the definitions used in a translation test. Use detailed HTML or JSON when you need to revalidate citations in the desktop app.

- [French showcase](../examples/annotated-french.html)
- [German showcase](../examples/annotated-german.html)
