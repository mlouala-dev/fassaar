# Moteur Fassaar

Adaptation autonome du moteur de Hujja. La base lexicale s’ouvre en lecture seule. La recherche et les autres index sont stockés sous %LOCALAPPDATA%/Fassaar/.cache sur Windows. Les projets existants et les données de l’utilisateur restent séparés de cette base.

[Guide de démarrage](../README.md) · [Benchmarks](../BENCHMARKS.md) · [Working demo — Hujja](https://hujja.app/)

## Commandes depuis la racine du dépôt

~~~powershell
python -m fassaar_engine.translate_report --help
python -m fassaar_engine.translate_report --list-lexicons
python -m fassaar_engine.translate_report --provider codex --text 'كتاب العتق والولاء' --prepare-only --html apercu.html
python -m unittest discover -s fassaar_engine/tests -t .
python -m unittest discover -s tests
~~~

Le mode aperçu n’appelle aucun modèle de traduction ou de présélection. Pour une traduction, --screen-provider accepte off, ollama_local, ollama_cloud ou openai et --screen-model sélectionne le modèle. --semantic-mode accepte off, cache ou auto. La construction des voisins avec les poids locaux de BGE-M3 et le modèle Nemotron installé est accessible dans l’assistant de l’application.

La recherche des citations coraniques utilise les textes arabes verbatim de [Tanzil](https://tanzil.net/). Les fichiers simple-clean.txt et uthmani.txt conservent leurs notices originales. La distribution publique détecte les versets en arabe sans embarquer les traductions de Tanzil. Voir les [attributions](../SOURCES.md).
