# Guide de Fassaar

Fassaar traduit des textes arabes et relie la traduction aux définitions consultées dans son lexique. Les textes, traductions et rapports restent accessibles depuis un projet `.fsr`.

## Démarrer

Sous Windows, lancer `Fassaar.exe` depuis le dossier distribué. Garder les fichiers qui accompagnent l’exécutable dans ce dossier. Le mode complet permet d’éditer les lignes dans **Writer** et de les relire dans **Overview**. L’argument `--minimal` ouvre la fenêtre compacte. Dans les deux modes, un chemin `.fsr` peut être passé en argument.

Depuis les sources, avec Python 3.10 ou plus récent, exécuter ces commandes à la racine du dépôt.

```powershell
python -m pip install .
python Fassaar.py examples/demo.fsr
python Fassaar.py --minimal examples/demo.fsr
```

Le projet de démonstration contient des traductions d’exemple et utilise un petit lexique synthétique.

## Traduire et consulter les rapports

1. Dans **File**, ouvrir un projet, importer un texte UTF-8 ou coller les passages à traduire.
2. Dans **Translation → Options**, choisir la langue, le fournisseur et le modèle. Les options couvrent aussi la traduction des définitions, la validation des citations, les limites du modèle et le nombre de tâches parallèles. **Project rules** permet d’ajouter des consignes au projet.
3. Sélectionner une ligne et lancer **Translate selected line**, ou lancer **Translate remaining lines** pour les lignes sans traduction. Les actions d’aperçu préparent le catalogue et le prompt sans appel au modèle.
4. Dans **Reports**, consulter ou exporter le rapport détaillé ou sa version compacte en HTML, ainsi que les données en JSON. Le HTML détaillé et le JSON permettent de revalider les citations hors ligne. Enregistrer le projet pour conserver les résultats.

Le menu **Lexicons** affiche les sources installées et reconstruit l’index local. Dans **Translation → Options → Lexicons**, il est possible de choisir les sources, d’ajouter des lemmes et de régler les limites de recherche. Pour utiliser un lexique compatible fourni séparément, indiquer son fichier SQLite dans **Lexicon database**, ainsi que sa liste de fréquences dans **Frequency list**. Le premier accès peut prendre du temps pendant la construction de l’index dans `%LOCALAPPDATA%/Fassaar/.cache`.

Pour voir les annotations de traduction, télécharger cet exemple HTML et l’ouvrir dans un navigateur. Les repères dans le texte mènent aux définitions citées. [Exemple de traduction annotée en français](../examples/annotated-french.html)

Configurer Ollama avec `OLLAMA_HOST` si le serveur est à une autre adresse. Pour OpenAI, fournir `OPENAI_API_KEY` dans l’environnement. L’option Farasa est facultative et demande Java ainsi que le paquet `farasapy`. La recherche intégrée fonctionne dès l’installation.

Dans le mode compact, l’action de fin **Mail** utilise `FASSAAR_SMTP_HOST`, `FASSAAR_SMTP_USER`, `FASSAAR_SMTP_PASSWORD` et `FASSAAR_SMTP_TO`. La variable `FASSAAR_SMTP_PORT` permet de changer le port STARTTLS, qui vaut 587 par défaut.

## Construire le dossier Windows

Depuis la racine du projet, installer PyInstaller avec l’option `build`, puis lancer le script de construction.

```powershell
python -m pip install ".[build]"
.\scripts\build.ps1
```

Pour inclure Farasa dans l’environnement de build, installer `.[build,farasa]`. Distribuer le dossier `output/Fassaar` complet.

Consulter le [guide du moteur de rapports](../fassaar_engine/README.md) pour les commandes et les vérifications.
