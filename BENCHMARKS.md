# Performances de traduction de Fassaar

[Working demo — Hujja](https://hujja.app/) · [README](README.md) · [Comparer les 600 traductions hors ligne](benchmarks/comparaison.html) · [600 notes élémentaires](benchmarks/scores-50.csv)

Dans Hujja, [ouvrir un passage du Muwaṭṭaʾ](https://hujja.app/books/muwatta?from_element_id=147929) et chercher l’action **Traduire** dans le menu du passage. La démonstration illustre le principe de l’assistance lexicale. La configuration du service, la disponibilité des modèles et les traductions déjà sauvegardées peuvent différer des essais.

## Ce que mesurent les scores

Le résultat le plus net sur 50 passages concerne DeepSeek, qui passe de 80 à 91 points avec B. Gemma progresse de 73 à 80 avec B, mais seules 158 de ses 474 citations y ont été jugées utiles. GPT atteint déjà 97 avec le prompt simple. Son gain d’un point avec H s’accompagne de quatre ajouts lexicaux possibles. Le choix du profil dépend donc aussi du besoin de justification et de la tolérance aux ajouts.

**Évaluation éditoriale assistée par GPT 6.3 Astra High.** Ce modèle et ce niveau de raisonnement sont ceux indiqués pour la session d’analyse. Les archives attribuent la lecture à l’assistant, sans enregistrer une identité de juge pour chaque note. Les comptages d’identifiants, les sommes et les contrôles de format sont programmatiques. Aucun nouveau jugement indépendant ou benchmark de traduction n’a été réalisé pour ce rapport.

Chaque difficulté ciblée obtient 2 points pour une restitution fidèle et claire, 1 pour une formulation partielle, ambiguë ou trop développée, 0 pour une erreur de sens, une omission ou une expression opaque. Le taux présenté dans le README est la somme divisée par le maximum. Un gain de 80 à 91 vaut 11 points de pourcentage. Une réponse peut réussir la difficulté et manquer une autre nuance.

Les lectures sont généralement non aveugles. Les passages ont été choisis pour leurs difficultés, l’ordre est fixe et la plupart des configurations n’ont été exécutées qu’une fois. Les profils recommandés ont été choisis sur cet échantillon. Les écarts ne constituent ni un test statistique ni une validation humaine indépendante. Les essais sur 8, 14 et 50 passages ne forment pas une série chronologique comparable.

## Comparaison principale sur 50 textes

Trente hadiths longs, dix courts et dix titres, en six lots de huit puis un lot de deux. Les passages sont identiques pour les trois modèles et les quatre variantes, sans la chaîne extérieure de transmission. Chaque score est sur 100. Les sous-scores sont sur 60, 20 et 20.

- **A** demande la traduction des textes numérotés.
- **B** fournit les consignes Fassaar et les extraits lexicaux.
- **G** ajoute le contexte parent, la priorité des sources, une structure XML, une vérification interne et trois exemples.
- **H** précise la sélection finale des citations et corrige une ambiguïté du format de sortie.

La comparaison A–B porte sur l’ensemble consignes, notes et définitions. G et H combinent plusieurs changements. Aucune de ces comparaisons n’isole l’effet du XML. Les profils de bureau reprennent les principes évalués et les adaptent au format des rapports.


| Modèle | Profil | Score | Long | Court | Titre | Citations utiles / citées | Hors catalogue | Ajouts lexicaux | Reprises du contexte |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| GPT 6.2 Sol medium | A | 97 | 57 | 20 | 20 | — | 0 | 0 | 0 |
| GPT 6.2 Sol medium | B | 96 | 58 | 19 | 19 | 92/141 (65,2 %) | 1 | 3 | 0 |
| GPT 6.2 Sol medium | G | 98 | 59 | 20 | 19 | 91/141 (64,5 %) | 0 | 4 | 0 |
| GPT 6.2 Sol medium | H | 98 | 59 | 20 | 19 | 72/85 (84,7 %) | 0 | 4 | 0 |
| DeepSeek V4.1 Flash | A | 80 | 47 | 16 | 17 | — | 0 | 0 | 0 |
| DeepSeek V4.1 Flash | B | 91 | 54 | 18 | 19 | 56/77 (72,7 %) | 1 | 1 | 0 |
| DeepSeek V4.1 Flash | G | 89 | 53 | 17 | 19 | 73/105 (69,5 %) | 0 | 0 | 0 |
| DeepSeek V4.1 Flash | H | 90 | 54 | 17 | 19 | 53/65 (81,5 %) | 0 | 1 | 0 |
| Gemma 4 31B | A | 73 | 41 | 16 | 16 | — | 0 | 0 | 0 |
| Gemma 4 31B | B | 80 | 48 | 16 | 16 | 158/474 (33,3 %) | 9 | 0 | 0 |
| Gemma 4 31B | G | 77 | 46 | 14 | 17 | 144/416 (34,6 %) | 4 | 2 | 0 |
| Gemma 4 31B | H | 75 | 43 | 15 | 17 | 67/177 (37,9 %) | 1 | 1 | 3 |

Une citation est pertinente si elle figure dans la liste d’extraits jugés utiles pour le passage. Un identifiant cité plusieurs fois dans la même traduction ne compte qu’une fois. Cela ne garantit ni son placement ni la fidélité de la phrase. Les compteurs de contamination portent sur des textes et peuvent se recouper. Une réponse sans note ne permet pas de mesurer la pertinence des citations.

**Pourquoi H pour GPT et B pour les deux autres ?** GPT obtient le même score avec G et H. H atteint 84,7 % de citations pertinentes, contre 64,5 % avec G, mais cite moins d’extraits utiles en valeur absolue. DeepSeek obtient sa meilleure note avec B. H reste intéressant si la précision des références prime. Pour Gemma, H perd cinq points face à B et reprend trois fois du contexte parent.

### Temps et consommation

Durées cumulées des requêtes en secondes, hors préparation. La dernière colonne inclut les tentatives infructueuses chronométrées. Les tokens d’entrée incluent les entrées en cache quand le fournisseur les renseigne. Les modèles et les fournisseurs n’ont pas la même comptabilité.


| Modèle | Profil | Entrée | Cache signalé | Sortie | Total | Secondes utiles | Avec reprises |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GPT 6.2 Sol medium | A | 153 911 | 136 192 | 7 356 | 161 267 | 258.4 | 258.4 |
| GPT 6.2 Sol medium | B | 205 105 | 136 192 | 9 690 | 214 795 | 316.9 | 316.9 |
| GPT 6.2 Sol medium | G | 214 863 | 136 192 | 9 803 | 224 666 | 317.3 | 317.3 |
| GPT 6.2 Sol medium | H | 214 840 | 136 192 | 9 668 | 224 508 | 295.1 | 295.1 |
| DeepSeek V4.1 Flash | A | 10 827 | — | 25 687 | 36 514 | 125.1 | 125.1 |
| DeepSeek V4.1 Flash | B | 60 827 | — | 120 644 | 181 471 | 490.8 | 561.2 |
| DeepSeek V4.1 Flash | G | 71 200 | — | 121 629 | 192 829 | 531.3 | 673.9 |
| DeepSeek V4.1 Flash | H | 71 165 | — | 143 801 | 214 966 | 643.6 | 778.3 |
| Gemma 4 31B | A | 9 918 | — | 7 215 | 17 133 | 39.4 | 39.4 |
| Gemma 4 31B | B | 65 129 | — | 12 184 | 77 313 | 107.4 | 107.4 |
| Gemma 4 31B | G | 73 332 | — | 12 078 | 85 410 | 117.3 | 117.3 |
| Gemma 4 31B | H | 73 332 | — | 9 294 | 82 626 | 176.8 | 176.8 |

La préparation commune a comptabilisé 450 appels de présélection, 1 011 261 tokens, 13 accès au cache et trois expirations de délai. Elle a fourni 622 références et occupé une fenêtre de 824 s. La traduction a occupé une fenêtre de 926 s avec parallélisme. Cinq tentatives DeepSeek incomplètes ajoutent 347,75 s. Leurs tokens sont absents des compteurs. Le compteur hebdomadaire Codex est passé de 18 à 19 % pendant la mesure. L’arrondi et l’activité simultanée empêchent d’isoler la part exacte d’une configuration. Les tokens Ollama ne donnent pas directement le pourcentage du forfait.

## Risques de contamination

| Cas archivé | Ce qui se passe | Contrôle conseillé |
| --- | --- | --- |
| T11 · élément 167908 · مِائَةَ وَسْقٍ مِنْ تَمْرٍ | Les trois modèles passent de 1 à 2. La glose m-262378, مِكْيَلَة مَعْلُومَةٌ, éclaire la mesure. « Cent mesures » facilite la lecture. « Cent charges » privilégie une autre nuance. | Conserver le nom de l’unité en note si la précision métrologique importe. |
| T50 · الْجَنَابَةِ | GPT A rend « impureté majeure ». GPT H ajoute « consécutive à un rapport sexuel ou à une émission de sperme ». La définition m-99811 est pertinente, mais ces causes sont absentes du titre. Score de 2 à 1. | Séparer la définition détaillée du titre traduit. |
| T28 · mesures | DeepSeek B ajoute un rapport de quatre à un fourni par une glose. | Vérifier nombres, quantités et conversions contre le passage arabe. |
| T13 · récipients | Gemma H préfixe le hadith par un chapitre et sa conclusion sur l’abrogation. | Garder le titre parent comme indice. Vérifier les changements de locuteur et les conclusions doctrinales. |
| T15 · الجلالة | Gemma A explique l’alimentation de l’animal. Gemma B cite deux définitions utiles mais laisse « animaux jalāla ». La note tombe de 2 à 0. | Vérifier la lisibilité même si les citations sont correctes. |
| الولاء dans كتاب العتق والولاء | « Clientèle » est équivoque pour le lecteur moderne. Une conséquence successorale seule réduit le concept. | Préférer une relation intelligible, par exemple « lien juridique issu de l’affranchissement ». Cette formulation est une cible éditoriale. |

La correspondance avec une glose signale un risque, sans prouver sa cause. Une erreur de sens, un ajout doctrinal, un identifiant inventé et une translittération opaque sont quatre problèmes différents. Le contrôle automatique rejette les identifiants étrangers aux éléments d’un lot. Il ne sait pas garantir qu’une phrase française découle du texte arabe. Conserver les notes séparément et relire le passage avant publication.

## Évolution sur les autres corpus

### Huit passages et huit variantes

Notes sur 16 par modèle et sur 48 pour l'ensemble. Les modifications de consigne s’accumulent au fil des variantes. Les définitions, exemples et titres parents changent aussi le volume d’entrée. Les agrégats de tokens servent à décrire cette expérience, pas à calculer un prix commun.


| Variante | Modification | GPT | DeepSeek | Gemma | Total | Ajouts signalés | Tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | Textes numérotés et seule demande de traduction. | 16 | 14 | 14 | 44 | 0 | 22 657 |
| B | Consigne et lexique du test précédent. | 16 | 11 | 11 | 38 | 1 | 38 441 |
| C | Ajout du Kitab pour les chapitres et du Bab pour les hadiths. | 16 | 12 | 10 | 38 | 1 | 38 915 |
| D | Priorité donnée au passage, distinction entre sens, exemples et conséquences. | 16 | 12 | 10 | 38 | 2 | 40 437 |
| E | Structure XML avec regroupement par terme et rôle des extraits. | 15 | 14 | 10 | 39 | 2 | 41 699 |
| F | Demande de traduction préliminaire et de vérification dans le même appel. | 16 | 13 | 8 | 37 | 2 | 40 987 |
| G | Trois exemples extérieurs au test, sur la bête non traite, les objets trouvés et le gage. | 16 | 15 | 8 | 39 | 1 | 41 116 |
| H | Références ajoutées après la traduction, limitées aux choix difficiles. La consigne de sortie contradictoire sur le JSON est aussi corrigée. | 14 | 16 | 11 | 41 | 1 | 41 506 |

L’essai de simplification sur huit textes avait déjà montré que la longueur seule est un mauvais indicateur. Les témoins utilisent les sorties archivées. « Actuel » désigne la version utilisée au moment de ce test.


| Consigne | GPT /16 | DeepSeek /16 | Gemma /16 |
| --- | --- | --- | --- |
| Actuel | 16 | 11 | 11 |
| N1 · Condensé | 15 | 11 | 9 |
| N2 · Court | 15 | 11 | 5 |
| N3 · Minimal | 13 | 7 | 7 |
| Simple sans lexique | 16 | 14 | 14 |

### Granularité des requêtes

Même sélection de 41 extraits, quatre chapitres et quatre hadiths. Chaque cellule donne la note sur 16, les secondes cumulées et les tokens. Les modèles ont tourné en parallèle, chacun dans l’ordre 8, 4, 2, 1. Les lots de quatre séparaient les titres des hadiths.

| Modèle | 1 | 2 | 4 | 8 |
| --- | --- | --- | --- | --- |
| GPT | 15 · 143,33 s · 177 177 | 15 · 64,39 s · 90 350 | 15 · 41,14 s · 50 101 | 15 · 22,17 s · 28 904 |
| DeepSeek | 14 · 42,52 s · 19 142 | 14 · 39,47 s · 18 073 | 9 · 62,48 s · 23 136 | 13 · 21,89 s · 12 867 |
| Gemma | 10 · 10,08 s · 14 361 | 12 · 5,58 s · 10 977 | 11 · 3,44 s · 9 190 | 9 · 3,31 s · 8 416 |

GPT conserve sa note sur les quatre tailles. DeepSeek ajoute deux passages à quatre et Gemma un en individuel. Un lot de huit est intéressant pour le débit de GPT. Un lot de deux mérite un contrôle initial pour Gemma ou DeepSeek. Ces constats portent sur huit textes, sans valeur de réglage universel.

### Quatorze expressions techniques

Quatre titres de livres, sept titres de chapitres, trois extraits de hadiths. Deux lots de huit et six. Les notes sont sur 28. Les deux séries utilisent les mêmes 41 extraits et les mêmes prompts. Les différences de cette répétition ne mesurent donc pas un effet de la segmentation.


| Série | Modèle | Mode | Note | Secondes | Tokens |
| --- | --- | --- | --- | --- | --- |
| Initiale | GPT 6.2 Sol medium | Simple | 26 | 24.5 | 41 449 |
| Initiale | GPT 6.2 Sol medium | Fassaar | 26 | 52.59 | 49 172 |
| Initiale | DeepSeek V4.1 Flash | Simple | 19 | 10.38 | 2 116 |
| Initiale | DeepSeek V4.1 Flash | Fassaar | 23 | 37.64 | 15 673 |
| Initiale | Gemma 4 31B | Simple | 19 | 4.03 | 806 |
| Initiale | Gemma 4 31B | Fassaar | 23 | 6.94 | 8 531 |
| Répétition | GPT 6.2 Sol medium | Simple | 25 | 27.67 | 41 537 |
| Répétition | GPT 6.2 Sol medium | Fassaar | 26 | 38.09 | 49 000 |
| Répétition | DeepSeek V4.1 Flash | Simple | 19 | 10.66 | 2 429 |
| Répétition | DeepSeek V4.1 Flash | Fassaar | 25 | 48.97 | 18 879 |
| Répétition | Gemma 4 31B | Simple | 19 | 4.56 | 808 |
| Répétition | Gemma 4 31B | Fassaar | 22 | 5.44 | 8 440 |

### Quatorze nouvelles phrases fléchies

Neuf chapitres et cinq extraits. Dans cette seule série, A signifie segmentation et B désigne l’index permanent. Ces lettres sont indépendantes des profils de prompt. Le nombre de formes ciblées retrouvées progresse de 0 à 7 puis 14 sur 14. Après filtrage, 13 textes disposent d’une référence ciblée avec les deux améliorations. La meilleure couverture ne garantit pas une meilleure traduction. DeepSeek gagne 3 points face au moteur initial, tandis que Gemma reste à 19 et GPT revient à 26.


| Modèle | Configuration | Note /28 | Secondes | Tokens |
| --- | --- | --- | --- | --- |
| GPT 6.2 Sol medium | Simple | 28 | 31.0 | 42 021 |
| GPT 6.2 Sol medium | Fassaar initial | 26 | 40.52 | 54 576 |
| GPT 6.2 Sol medium | Segmentation | 28 | 39.95 | 57 311 |
| GPT 6.2 Sol medium | Segmentation et index | 26 | 35.12 | 58 353 |
| DeepSeek V4.1 Flash | Simple | 21 | 13.72 | 3 728 |
| DeepSeek V4.1 Flash | Fassaar initial | 22 | 69.5 | 29 291 |
| DeepSeek V4.1 Flash | Segmentation | 23 | 68.81 | 30 641 |
| DeepSeek V4.1 Flash | Segmentation et index | 25 | 73.06 | 33 192 |
| Gemma 4 31B | Simple | 22 | 4.39 | 1 268 |
| Gemma 4 31B | Fassaar initial | 19 | 5.92 | 13 875 |
| Gemma 4 31B | Segmentation | 19 | 6.19 | 16 701 |
| Gemma 4 31B | Segmentation et index | 19 | 6.55 | 18 003 |

Le filtrage des mots ordinaires et des formules avait réduit de 78 à 41 les extraits du test de huit textes (−47,4 %), en conservant les 29 références citées auparavant. Sur les formes fléchies, le cache de présélection réutilisait certains groupes. Les 36, 31 puis 16 appels observés ne mesurent pas isolément le coût des trois méthodes.

### Quatorze hadiths et citations expliquées

Même corpus sur cinq configurations. Les trois premières séries sont reprises des rapports précédents. Les deux dernières partagent les mêmes prompts. « Risques » compte les détails des gloses retrouvés dans la traduction. Le temps par ligne est celui de la traduction.


| Modèle | Version | Note /28 | Risques | Citations invalides | Secondes | Tokens |
| --- | --- | --- | --- | --- | --- | --- |
| GPT 6.2 Sol medium | Avant FTS5 enrichi | 23 | 3 | 0 | 43.12 | 68 593 |
| GPT 6.2 Sol medium | Citations FTS5 | 22 | 3 | 0 | 44.92 | 68 579 |
| GPT 6.2 Sol medium | Segments | 23 | 2 | 0 | 45.64 | 55 711 |
| GPT 6.2 Sol medium | Nouveau · vide | 24 | 1 | 0 | 52.2 | 52 662 |
| GPT 6.2 Sol medium | Nouveau · rempli | 24 | 1 | 0 | 42.59 | 52 370 |
| DeepSeek V4.1 Flash | Avant FTS5 enrichi | 24 | 2 | 0 | 89.2 | 46 882 |
| DeepSeek V4.1 Flash | Citations FTS5 | 25 | 1 | 0 | 120.25 | 54 779 |
| DeepSeek V4.1 Flash | Segments | 23 | 1 | 0 | 105.53 | 39 603 |
| DeepSeek V4.1 Flash | Nouveau · vide | 23 | 1 | 0 | 80.86 | 30 308 |
| DeepSeek V4.1 Flash | Nouveau · rempli | 25 | 1 | 0 | 87.25 | 31 922 |
| Gemma 4 31B | Avant FTS5 enrichi | 23 | 1 | 0 | 6.56 | 27 198 |
| Gemma 4 31B | Citations FTS5 | 22 | 0 | 1 | 6.94 | 27 280 |
| Gemma 4 31B | Segments | 22 | 0 | 1 | 5.89 | 15 386 |
| Gemma 4 31B | Nouveau · vide | 22 | 0 | 0 | 5.73 | 12 018 |
| Gemma 4 31B | Nouveau · rempli | 21 | 0 | 0 | 6.41 | 12 000 |

La présélection à froid a pris 81,47 s, 56 appels et 106 637 tokens. Avec les 56 groupes en cache, la préparation a pris 35,69 s sans appel de présélection, soit environ 56 % de temps gagné à cette étape. Les deux exécutions ont retenu les mêmes 91 références. Le score cumulé des trois modèles passe de 69 à 70 sur 84. Comme les entrées sont identiques, ce point ne démontre aucun effet du cache sur le sens.

### Présélection Gemma 4 sur 100 éléments

50 titres de clusters, 40 hadiths et 10 chapitres. La comparaison porte sur les définitions proposées au traducteur. **Aucune traduction finale** dans cet essai. Les coûts ci-dessous sont exprimés en appels et tokens. La limite de 36 porte sur les références d’un même texte et reste soumise à un plafond de 18 000 caractères, distinct du plafond de traduction.

| Mesure | 12 références | Jusqu’à 36 |
| --- | ---: | ---: |
| Appels pour les titres | 117 | 57 |
| Appels pour les passages | 437 | 164 |
| Appels totaux | 554 | 221 |
| Tokens totaux | 1 140 363 | 995 817 |
| Temps moyen de préparation par titre | 2,99 s | 3,52 s |
| Temps moyen par passage | 43,04 s | 10,71 s |
| Références finales | 841 | 789 |
| Décisions invalides ou absentes | 0 | 6 |

Les appels diminuent de 60,1 % et les tokens de 12,7 %. Les temps proviennent d’exécutions distinctes, avec une charge variable. Le témoin à 12 a réutilisé les archives et nécessité 55 appels supplémentaires pour aligner les candidats. L’exécution de comparaison a donc consommé 276 appels et 1 099 984 tokens.

Les décisions concordent sur 5 835 des 6 221 candidats. Une revue à l’aveugle de 64 références exclusives à l’une des configurations a trouvé, pour les titres, 11 utiles sur 18 à 12 contre 3 sur 14 à 36. Pour les passages, 9 sur 22 contre 2 sur 10. Cet échantillon de divergences exclut les accords et ne mesure pas la précision globale. Exemple de faux positif à 36, عبد dans عبد الرحمن a déclenché une définition d’esclave. Pour النقير, 36 a au contraire retrouvé une description du bois de palmier pertinente.

## Essais exploratoires et autres modèles

Le titre كِتَابُ الْعِتْقِ وَالْوَلَاءِ a été traduit avec deux consignes et trois répétitions par configuration ci-dessous. Le tableau montre systématiquement le premier essai sous chaque consigne. Aucune note comparable au test sur 50 n’est disponible. Le relevé HY4 sans raisonnement est distinct de la tentative initiale isolée.


| Modèle demandé | Consigne initiale | Consigne proposée |
| --- | --- | --- |
| glm-5.3-flash | Livre de l'affranchissement et de la clientèle | Livre de l'affranchissement et du lien de clientèle |
| beam | Livre de l'affranchissement et du walâʾ . | Livre de l'affranchissement et du walâ'. |
| minimax-m3.1-flash | Livre de l’affranchissement et de la walâʾ | Livre de l’affranchissement et du wâlâʾ |
| nemotron-3.5-super | Livre de l'affranchissement  et du walâ' | Livre de l'affranchissement et du patronage. |
| inkling-2-small | Livre de l’affranchissement et du walâʾ | Livre de l’affranchissement et du walāʾ |
| gpt-6.2-sol | Livre de l’affranchissement et du droit de patronage | Livre de l’affranchissement et du droit de l’affranchisseur ou de ses héritiers à la succession de l’affranchi |
| deepseek-v4.1-flash:1214 | Livre de l'affranchissement et du walâʾ | Livre de l’affranchissement et de la clientèle . |
| hy4 (sans raisonnement) | Livre de l’affranchissement et du walâ’ | Livre de l’affranchissement et du walâ’ |
| gemma4:31b | Livre de l'affranchissement et du walâʾ | Livre de l'affranchissement et du walâʾ |
| nemotron-3-ultra | Livre de l’affranchissement et du patronage | Livre de l’affranchissement et du patronage |

Les essais de consignes sur 17 termes ont donné 77 lectures classées « sens clair » sur 85 pour GPT et 48 sur 85 pour DeepSeek, en cumulant les variantes. Une comparaison distincte a inversé l’ordre de traduction des définitions. Sur 19 comparaisons par modèle, répétitions incluses, GPT donne 17 égalités et une préférence dans chaque sens. DeepSeek donne 13 égalités, quatre préférences pour l’arabe original et deux pour l’anglais préalable. Cette expérience n’établit pas d’avantage régulier à la traduction préalable. Le moteur conserve donc les définitions originales et traduit ensuite les définitions citées.

L’essai de 50 titres sous GPT H comportait 25 titres anglais et 25 titres français distincts sans notes. Exemple anglais réel, مسائل فقهية وآداب متنوعة → “Miscellaneous questions of Islamic law and etiquette”. Il ne fournit pas de témoin anglais comparable pour les trois modèles. Le README garde donc les six sorties françaises du passage T11.

## Vérification de l’édition de bureau

La reconstruction isolée sur Windows a retrouvé 369 158 termes et les mêmes effectifs par terme pour le corps des livres et les lexiques que dans la base de Hujja. La fréquence pondérée par livre concorde à 0,00001 près. Les 29 livres représentent 8 177 698 occurrences de corps de texte après déduplication. Les chaînes de transmission, titres et entrées des dictionnaires sont comptabilisés séparément. Le fichier livré contient des comptages et un inventaire de formes, sans texte suivi des livres.

L’index morphologique a parcouru 531 165 formes et produit 623 925 analyses pour 231 619 formes couvertes. Une forme peut avoir plusieurs analyses. Pour les autres, la segmentation à la demande reste disponible. Les 14 cas ciblés du test morphologique ne permettent donc pas d’annoncer une couverture générale de 100 %.

Sur le titre كِتَابُ الْعِتْقِ وَالْوَلَاءِ avec un plafond de 12 000 caractères, les aperçus sans appel de modèle retiennent cinq références, dont m-325156. Le profil H utilise 7 344 caractères et B en utilise 4 790. Le minimum de H, même sans les définitions, était de 6 035 caractères dans ce cas. Ces mesures concernent les prompts du rapport avec notes et ne préjugent pas de la qualité d’une traduction.

## Traçabilité

Le [fichier de notes](benchmarks/scores-50.csv) contient les 600 lectures du test principal, leurs critères et les compteurs par réponse. Pour retrouver les résultats, regrouper par modèle et profil et additionner les notes. Pour la pertinence, diviser le total des citations utiles par celui des citations. Les identifiants T01, T02, etc. sont propres à chaque expérience.

Les tableaux récapitulent les archives locales suivantes, sans inclure les journaux bruts des fournisseurs.

- Essai principal et variantes · `Fassaar-50-ABGH.json`, `Fassaar-A-H-8.json`, `Fassaar-simplification-8.json`.
- Groupement et présélection · `Fassaar-lots-1-2-4-8.html`, `Fassaar-8-frequences.html`, `Fassaar-Gemma-12-36.csv` et son rapport associé.
- Formes techniques · `Fassaar-vs-simple-14.json`, `Fassaar-vs-simple-14-apres-segmentation.json`, `Fassaar-morphologie-14.json`.
- Citations et cache · `Fassaar-trigrammes-14.json`, `Fassaar-segments-14.json`, `Fassaar-cache-14.json`.
- Essais exploratoires · `Fassaar-wala-modeles-plus.csv`, `Fassaar-30.csv`, `Fassaar-17-original-vs-anglais.csv`, `Fassaar-H-AR-EN.csv` et `Fassaar-H-AR-FR.csv`.

Les benchmarks mesurent les versions expérimentales de Hujja. La reprise des profils dans l’application autonome fait l’objet de tests fonctionnels distincts. Aucune équivalence chiffrée avec une installation personnalisée, un autre modèle de présélection ou la version en ligne n’est présumée.
