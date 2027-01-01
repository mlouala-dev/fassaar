# Fassaar

Fassaar traduit des textes arabes et relie la traduction aux définitions
consultées dans son lexique. Les textes, traductions et rapports restent
accessibles depuis un projet `.fsr`.

[Sources publiques et conditions de redistribution](SOURCES.md) · [**Working demo — Hujja**](https://hujja.app/) · [Analyse des performances](BENCHMARKS.md) · [Comparer les traductions](benchmarks/comparaison.html) · [Notes de mise à jour](CHANGELOG.md)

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

## Démarrer

Sous Windows, lancer `Fassaar.exe` depuis le dossier distribué. Garder les
fichiers qui accompagnent l’exécutable dans ce dossier. Le mode complet
permet d’éditer les lignes dans **Writer** et de les relire dans **Overview**.
L’argument `--minimal` ouvre la fenêtre compacte. Dans les deux modes, un
chemin `.fsr` peut être passé en argument.

[Windows x64 portable](https://github.com/mlouala-dev/fassaar/releases/download/v0.2.0/Fassaar-0.2.0-Windows-x64.zip) — Extraire le dossier complet puis ouvrir **Fassaar.exe**.

Depuis les sources, avec Python 3.11 ou plus récent et Git LFS installé,
exécuter ces commandes à la racine du dépôt.

```powershell
git lfs pull --include="fassaar_engine/rsc/lexicon.sqlite"
python -m pip install -r requirements.txt
python Fassaar.py
python Fassaar.py --minimal "mon projet.fsr"
```

## Premier lancement

L’assistant propose quatre niveaux cumulés. Les six lexiques (447 057 définitions) et les statistiques agrégées de 29 livres sont inclus. Aucun accès à Hujja ou PostgreSQL n’est requis. Les index sont propres à l’utilisateur, dans `%LOCALAPPDATA%/Fassaar/.cache` sous Windows. **Lexicons → Setup and indexes** permet de relancer la configuration.

| Niveau | Apport | Espace indicatif cumulé |
| --- | --- | ---: |
| Search | Formes, alias, citations et trigrammes SQLite FTS5 | 440 Mo |
| Frequency | Rareté et répartition par livre | 580 Mo |
| Morphology | 531 165 formes, flexions, préfixes et suffixes | 800 Mo |
| Semantic | Voisins BGE-M3 et décisions locales Nemotron | Plusieurs Go hors modèles |

Les trois premiers niveaux fonctionnent sur CPU. Prévoir plusieurs minutes et de la place pour les fichiers temporaires. **Set up later** reporte la recherche au premier usage. L'index sémantique est facultatif. Pour le préparer, installer dans Python 3.11+ les dépendances de `requirements-semantic.txt`, disposer des poids locaux de `BAAI/bge-m3` et du modèle `nemotron-3.5-decision:8b` dans Ollama local. Indiquer si nécessaire le chemin complet de l'interpréteur dans `FASSAAR_PYTHON` et le dossier des poids dans `FASSAAR_BGE_DIR`. Le moteur construit les voisins avant les décisions à la demande. Relancer avec les mêmes paramètres pour reprendre un index interrompu. Il ne télécharge aucun modèle.

## Choisir les modèles

**Translation → Options → Models** règle le traducteur et le modèle chargé des définitions citées. **Processing** règle la présélection indépendante, désactivée initialement, et les lots. Une présélection distante transmet le texte arabe et les extraits candidats. Une traduction distante reçoit le texte et les extraits retenus. Pour rester en local, choisir Ollama local et un modèle installé sans suffixe cloud pour toutes les étapes actives.

| Fournisseur | Configuration |
| --- | --- |
| Ollama local | Serveur sur `127.0.0.1:11434` et nom exact du modèle installé |
| Ollama Cloud | `OLLAMA_API_KEY` et nom du modèle distant, par exemple `gemma4:31b` |
| OpenAI API | `OPENAI_API_KEY` et modèle accessible au compte |
| Codex CLI | Exécutable local connecté à ChatGPT. Par défaut `gpt-6.2-sol`, raisonnement medium. Fast est facultatif et peut augmenter la consommation. |

Le profil H cible GPT 6.2 Sol en mode texte. DeepSeek et Gemma utilisent B. Les lots groupés exigent le mode texte. Commencer par un passage par requête pour contrôler les citations. Régler la taille des lots dans **Processing** et le nombre de tâches parallèles dans **Limits**. Une définition déjà traduite ne remplace jamais la source arabe dans le prompt principal.

## Traduire et consulter les rapports

1. Dans **File**, ouvrir un projet, importer un texte UTF-8 ou coller les
   passages à traduire.
2. Dans **Translation → Options**, choisir la langue, le fournisseur et le
   modèle. Les options couvrent aussi la traduction des définitions, la
   validation des citations, les limites du modèle et le nombre de tâches
   parallèles. **Project rules** permet d’ajouter des consignes au projet.
3. Sélectionner une ligne et lancer **Translate selected line**, ou lancer
   **Translate remaining lines** pour les lignes sans traduction. Les actions
   **Preview prompt** préparent le catalogue et le prompt sans appel au modèle.
4. Dans **Reports**, consulter ou exporter le rapport détaillé ou sa version
   compacte en HTML, ainsi que les données en JSON. Le HTML détaillé et le JSON
   permettent de revalider les citations hors ligne. Enregistrer le projet
   pour conserver les résultats.

Le menu **Lexicons** affiche les sources installées et reconstruit l’index
local. Ses options permettent de choisir les sources, d’ajouter des lemmes et
de régler les limites de recherche. Le premier accès peut prendre du temps
pendant la construction de l’index dans `%LOCALAPPDATA%/Fassaar/.cache`.

Pour le mode historique configuré par YAML, configurer Ollama avec `OLLAMA_HOST` si le serveur n’est pas à l’adresse
locale par défaut. Pour OpenAI, fournir `OPENAI_API_KEY` dans l’environnement.
L’option Farasa est facultative et demande Java ainsi que le paquet
`farasapy`. La recherche intégrée fonctionne dès l’installation.

Dans le mode compact, l’action de fin **Mail** utilise `FASSAAR_SMTP_HOST`,
`FASSAAR_SMTP_USER`, `FASSAAR_SMTP_PASSWORD` et `FASSAAR_SMTP_TO`. Le port
STARTTLS peut être défini par `FASSAAR_SMTP_PORT` et vaut 587 par défaut.

## Construire le dossier Windows

Depuis la racine du projet, installer PyInstaller puis lancer le script qui
charge la configuration `scripts/build.json`.

```powershell
python -m pip install -r requirements.txt "PyInstaller>=6.10"
.\scripts\build.ps1
```

Installer aussi `farasapy` dans l’environnement de build pour inclure
l’option Farasa. Distribuer le dossier `output/Fassaar` complet.

Le CLI et les vérifications du moteur sont décrits dans
[fassaar_engine/README.md](fassaar_engine/README.md).
