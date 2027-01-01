# Notes de mise à jour

## Édition de bureau avec le moteur lexical de Hujja

### Ce qui change

- Les six lexiques locaux remplacent la base de quatre dictionnaires. Les 447 057 définitions restent consultables dans leur langue originale.
- L’assistant de premier lancement permet de choisir les index à calculer sur le poste. Le menu **Lexicons → Setup and indexes** permet de revoir ce choix. Le dossier de l’application ne contient ni accès PostgreSQL ni textes complets des livres de Hujja.
- La recherche traite les préfixes, les suffixes et les formes concurrentes. L’index morphologique conserve des hypothèses et des indices de confiance. Une racine commune ne suffit pas pour conclure à l’identité de sens.
- La fréquence tient compte de la répartition des termes entre livres. Les formules conventionnelles et les mots courants mobilisent moins de références. L’alignement FTS5 recherche des citations expliquées et distingue la citation, le sens lexical et le commentaire.
- BGE-M3 rapproche les définitions. Nemotron local décide de leur équivalence à la demande. Les relations plus larges, plus étroites ou simplement proches ne justifient pas une fusion.
- Le filtrage contextuel est indépendant du traducteur. Les groupes déjà validés peuvent être réutilisés pour une autre langue. Les requêtes réunissent au plus 36 références du même texte dans 18 000 caractères. Les décisions incomplètes ne sont pas mémorisées comme un groupe valide.
- Les profils H et B encadrent la restitution des concepts techniques et les citations. Le texte est traduit avant les définitions citées. Le rapport permet de confronter le résultat à la source.
- Ajout des chemins explicites Ollama local, Ollama Cloud et Codex CLI, en complément de l’API OpenAI et des anciens réglages Ollama. Le choix du modèle, le raisonnement, le mode Fast de Codex et les lots se règlent dans **Translation → Options**.
- La préparation du lot suivant peut avancer pendant la génération. Les réponses sont associées aux identifiants de passage. Un problème de citation peut ainsi être signalé sur la ligne concernée.

### Migration et précautions

1. Conserver une copie des projets et des réglages personnalisés avant de changer de version. Les projets `.fsr` existants restent lisibles. Les traductions enregistrées ne sont pas recalculées à l’ouverture.
2. Choisir le niveau d’indexation. L’application reconstruit les index dans le cache de l’utilisateur. Ceux d’une autre base lexicale ne sont pas interchangeables. Les fichiers de modèles ne sont pas fournis.
3. Vérifier le traducteur, la présélection et le modèle chargé des définitions. Le choix d’un fournisseur distant entraîne l’envoi des données de l’étape concernée. L’aperçu n’appelle aucun modèle de traduction ou de présélection.
4. Essayer **Preview prompt** sur un passage avant d’augmenter le nombre de tâches parallèles. Le profil H avec notes peut exiger plus de 5 000 caractères pour ses seules instructions. Le plafond de 5 000 testé sur des titres sans notes ne s’applique pas à tous les rapports.

Lire le [guide d’installation](README.md) et le [rapport des benchmarks](BENCHMARKS.md) pour les prérequis, les coûts constatés et les limites des comparaisons.
