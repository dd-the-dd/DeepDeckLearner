# 26. La carte des concepts

Un joueur dit « Moonshadow est forte ici », un autre « je mulligane cette main », un troisième « je garde Force of Will pour la bonne menace ». Chacune de ces phrases tient en une ligne, mais derrière elle il y a une chaîne de raisonnement qui traverse tout le guide : un vocabulaire, des calculs exacts quand on joue seul, une course, de l'interaction, de l'information cachée, un méta, et enfin une estimation. Cette annexe ne démontre rien de nouveau. Elle rassemble le guide en trois vues :

- une **carte** des chapitres, rangée par niveaux de l'échelle ;
- un **tableau du pont**, discipline par discipline, avec le numéro de section où chaque outil sert ;
- trois **parcours** qui suivent un raisonnement de joueur à travers les niveaux.

Elle finit par la liste des questions ouvertes.

> **Ce que cette annexe pose.** Comme toutes les annexes, elle n'est pas un niveau de l'échelle et n'ajoute aucune hypothèse de jeu. Elle suppose le plan du guide décrit dans le [README](../README.md) : le langage (chapitres 2 à 5), puis six niveaux qui retirent chacun une hypothèse, puis les annexes de méthode (23 à 26). Les numéros de section cités ici ont été vérifiés sur les titres « ### » des chapitres au moment de la rédaction.

## Le pont

L'échelle du guide, en une phrase par niveau :

| Niveau | Ce qu'on retire | Ce qu'on sait faire | Chapitres |
|---|---|---|---|
| Langage | rien : on nomme les choses | décrire une partie comme un réseau de flux, définir le prix d'une ressource | 2 à 5 |
| 1. Le solitaire | — (pas d'adversaire, seul hasard le mélange, but simple) | **calculer** exactement : lois hypergéométriques, arrêt optimal, A\* | 6 à 10 |
| 2. La course | l'absence d'adversaire (H1) ; il ne touche que mes points de vie | comparer deux horloges, chaînes de Markov absorbantes | 11, 12 |
| 3. L'interaction visible | « on ne se touche pas » (H16) | jeux matriciels, prix fictifs des échanges, valeur d'une carte par parties appariées | 13 à 18 |
| 4. L'information cachée | « tout est visible » | croyances, valeur de l'information, ISMCTS, CFR | 19 |
| 5. Le méta | « un seul adversaire connu » | jeu matriciel entre decks, dynamique du réplicateur | 20 |
| 6. Le jeu complet | toute hypothèse | **estimer** et **apprendre** : évaluation décomposée, calibration, limites | 21, 22 |
| Annexes | — | établir un énoncé : tester, mesurer, hiérarchiser | 23 à 26 |

---

### 26.1 La carte

**En bref.** Le guide est une échelle : chaque niveau réutilise les outils du précédent et en ajoute un. Les flèches disent « sert à construire ».

Chaque flèche se lit « sert à construire ». Les numéros renvoient aux chapitres.

```mermaid
flowchart TD
    subgraph L0["Langage : on nomme les choses"]
        C2["2 · Ressources primaires<br/>inputs, règles par défaut, importation"]
        C3["3 · Ressources dérivées<br/>compteurs, seuils, coûts"]
        C4["4 · Déroulement<br/>tour, priorité, pile, zones"]
        C5["5 · Réseau de flux<br/>Petri, prix fictifs"]
    end
    subgraph N1["Niveau 1 : le solitaire, tout se calcule"]
        C6["6 · Le mana<br/>hypergéométrique, Hall"]
        C7["7 · Le mulligan<br/>arrêt optimal"]
        C8["8 · Objectifs secondaires<br/>temps d'atteinte"]
        C9["9 · L'horloge seule<br/>premier passage"]
        C10["10 · Lignes et combos<br/>A*, coût de risque"]
    end
    subgraph N2["Niveau 2 : la course"]
        C11["11 · Les courses<br/>Markov absorbante, prix de la vie"]
        C12["12 · Archétypes et rôles<br/>politiques, inévitabilité"]
    end
    subgraph N3["Niveau 3 : l'interaction visible"]
        C13["13 · Le combat<br/>Lanchester, échanges"]
        C14["14 · Combat sur plusieurs tours<br/>domination, board bloqué, redondance"]
        C15["15 · L'interaction<br/>réponses, jeu matriciel"]
        C16["16 · Règles réécrites<br/>θ, hosers, couches"]
        C17["17 · Ressources propres<br/>Sobol, numéraire"]
        C18["18 · Valeur d'une carte<br/>V(c|D), synergie, Shapley"]
    end
    subgraph N4["Niveau 4 : l'information cachée"]
        C19["19 · Timing et information<br/>croyances, option, ISMCTS"]
    end
    subgraph N5["Niveau 5 : le méta"]
        C20["20 · Matchups et méta<br/>saturation, Nash, réplicateur"]
    end
    subgraph N6["Niveau 6 : le jeu complet"]
        C21["21 · Évaluer un état<br/>W(s), pourquoi, boucle, Brier"]
        C22["22 · Les limites<br/>indécidabilité, statistiques"]
    end
    C2 --> C3
    C2 --> C4
    C3 --> C5
    C4 --> C5
    C5 --> C6
    C6 --> C7
    C6 --> C8
    C8 --> C9
    C6 --> C10
    C9 --> C11
    C11 --> C12
    C11 --> C13
    C13 --> C14
    C14 --> C18
    C14 --> C20
    C12 --> C15
    C5 --> C15
    C3 --> C16
    C2 --> C17
    C8 --> C17
    C17 --> C18
    C13 --> C18
    C15 --> C19
    C7 --> C19
    C10 --> C19
    C15 --> C20
    C12 --> C20
    C18 --> C20
    C19 --> C21
    C20 --> C21
    C18 --> C21
    C21 --> C22
```

Les annexes (23 à 25) ne sont pas dans la carte : elles disent comment **établir** chaque flèche, par démonstration (niveau de preuve 1 ou 2, 25.1) ou par mesure (niveau 3, avec les outils du chapitre 24).

**Lecture.** Trois fils traversent l'échelle :

- **le fil du prix** : le prix fictif d'une ressource (5.2) devient le prix de la vie dans une course (11.3), le prix d'un échange (13.4, 15.2), la valeur d'une contrainte (16.3), la valeur d'une carte dans son deck (18.1), puis un terme de l'évaluation (21.2) ;
- **le fil du temps** : l'horloge seule (9.1) devient une course (11.1), un rôle (12.3), une saturation (20.2), puis une caractéristique de l'évaluation (21.2) ;
- **le fil du hasard** : la permutation du mélange (2.4) se calcule exactement au niveau 1 (6.1), se mêle aux décisions de l'adversaire au niveau 3 (15.4), se double d'une croyance au niveau 4 (19.1), et ne s'estime plus qu'en échantillonnant au niveau 6 (21.4).

**Liens :** parents ← [README](../README.md) ; enfants → 26.2, 26.3.

---

### 26.2 Le pont, discipline par discipline

**En bref.** Le guide emprunte ses outils à sept disciplines. Ce tableau dit, pour chaque outil, la section où il sert.

| Discipline | Outils empruntés (section) |
|---|---|
| **Probabilités** | loi hypergéométrique (6.1, 6.3, 7.4) ; inclusion-exclusion (8.3) ; processus de comptage (6.1, 9.2) ; temps d'atteinte et premier passage (8.2, 9.1) ; chaînes de Markov absorbantes (8.2, 11.1) ; identité de Wald et dépassement (11.2) ; ruine du joueur (11.3) ; redondance et saturation face aux réponses (14.8, 20.2) |
| **Statistique** | nombres aléatoires communs (5.2, 18.1, 24.1) ; bootstrap (24.2) ; indices de Sobol (17.2) ; classification des archétypes (12.5) ; tests, puissance et SPRT (23.2) ; taux de fausses découvertes (23.3) ; règles de score et calibration (21.5, 24.3) ; Bradley-Terry et Elo (24.4) ; mise à jour bayésienne (25.2) |
| **Optimisation et recherche opérationnelle** | prix fictifs (5.2) ; variables adjointes (5.4, 13.6) ; multiplicateurs de Lagrange et théorème de l'enveloppe (16.3) ; couplage et théorème de Hall (6.2) ; plus court chemin, A\* (10.1) ; arrêt optimal (7.2) ; programmation dynamique et équation de Bellman (6.3, 7.2, 21.1) ; lois d'attrition de Lanchester (13.3) ; domination, concentration et compte de tours d'une armée (14.2, 14.3) |
| **Théorie des jeux** | jeux stochastiques partiellement observables (0.1, 4.5) ; forme développée et ensembles d'information (13.1, 19.1) ; meilleure réponse et rôles (12.3) ; résolution exacte d'un combat sur plusieurs tours, alpha-bêta et position nulle (14.1, 14.4) ; jeux matriciels et équilibre de Nash (15.4, 20.5) ; dynamique du réplicateur (20.6) ; jeux de signaux (19.5) ; avantage du suiveur (4.2, 19.3) ; valeur de Shapley (18.4, 21.3) |
| **Économie** | inputs primaires, exogène et endogène (2.1) ; coefficients techniques et taux de conversion (3.5) ; avantage du pionnier (2.5) ; le tempo comme taux (11.4) ; numéraire (17.3) ; valeur de l'information (19.2) ; options réelles (19.3) |
| **Informatique et IA** | ludèmes, règles ECA et GDL (2.7, 4.5) ; MDP factorisés et problème du cadre (3.1) ; chaînes définition-utilisation (3.6) ; pile LIFO (4.3) ; réseaux de Petri et T-invariants (5.1, 10.2) ; façonnage de récompense (8.5) ; ordre d'application des couches (16.4) ; déterminisation, ISMCTS et CFR (19.6) ; limites d'A\* face à l'adversaire (19.7) ; itération sur les politiques (21.4) ; complexité et indécidabilité (0.3, 22.1) |
| **Philosophie des sciences et méthode** | réfutabilité (23.1) ; préenregistrement et reproductibilité (23.4) ; niveaux de preuve (25.1) |

**Liens :** parents ← tous les chapitres ; enfant → [bibliographie](../bibliographie.md).

---

### 26.3 Trois parcours à travers les niveaux

**En bref.** Un argument de joueur est un chemin dans la carte. On en suit trois, niveau par niveau, en disant à chaque étape ce qui est démontré, calculé ou encore à mesurer.

**« Moonshadow est forte ici. »**

1. **Langage.** Moonshadow importe une variable que les règles de base ne suivent pas : les **événements** où des cartes de permanent vont à mon cimetière (2.7). Ces événements alimentent un compteur, et chaque événement retire un compteur -1/-1 : c'est un seuil (3.4). Un cimetière plein a donc un prix positif pour ce deck (5.3).
2. **Niveau 1.** La valeur de la carte demande deux probabilités jointes : la lancer tôt, et déclencher ses retraits à temps (6.3, 8.1). Garder ses terrains en jeu et nourrir le cimetière peuvent entrer en conflit (8.6). Le résultat est un gain d'horloge (9.1). *Calculé.*
3. **Niveau 2.** Une horloge plus courte gagne plus de courses (11.1). *Calculé.*
4. **Niveau 3.** Pour un mana, Moonshadow offre une grande capacité de combat (13.5). Le taux d'événements $\lambda(D)$ devient une ressource propre au deck (17.1), et la valeur $V(\text{Moonshadow} \mid D)$ croît avec lui (18.2). Avec les fetchlands, c'est une synergie, un effet d'interaction (18.3). *Hypothèse à mesurer* par le banc apparié (24.1).
5. **Niveau 6.** Le gain se lit comme un terme de l'évaluation décomposée (21.2), et l'explication attribue une part aux pourvoyeurs du cimetière (18.4, 21.3).

Ce que le parcours apprend : la phrase « Moonshadow est forte » est fausse sans « ici ». Elle est vraie pour un deck à fort $\lambda(D)$, et le guide dit comment le mesurer.

**« Je mulligane cette main. »**

1. **Langage.** La main de départ est le début d'une permutation uniforme (2.4) ; commencer ou piocher change le nombre de cartes vues (2.5).
2. **Niveau 1.** Le nombre de terrains d'une main suit une loi hypergéométrique (6.1). La règle de Londres (7.1) fait du mulligan un problème d'**arrêt optimal** : on garde si la main vaut plus que la valeur d'un mulligan joué de façon optimale (7.2). Dans le modèle jouet de 7.2, une main de sept cartes à cinq terrains vaut 30 %, sous le seuil de 45,3 % : on la mulligane. Comparer à « une six cartes quelconque » (43,1 %) place le seuil trop bas (7.3). La valeur d'une main est la probabilité d'exécuter le plan (7.4). *Démontré et calculé.*
3. **Niveau 2.** La même main vaut moins contre un deck plus rapide : elle dépend du matchup et du fait de commencer (7.5), et du rôle que le matchup impose (12.3). *Hypothèse.*
4. **Niveau 3.** Contre l'interaction, une main à une seule ligne est fragile (15.6). *Hypothèse.*
5. **Niveau 4.** Le mulligan est public : il change la croyance de l'adversaire sur ma main (19.1). *À mesurer.*
6. **Niveau 5.** En première manche, on ne connaît pas l'adversaire : la valeur de la main est une moyenne sur le méta (7.5, 20.1). Contre le déni de ressources, une main à deux terrains vaut moins (20.4).
7. **Niveau 6.** La décision finale compare deux estimations de $W$ (21.1), chacune avec son incertitude (25.3).

Ce que le parcours apprend : le cœur de la décision (le seuil) est démontré au niveau 1. Les niveaux suivants ne le remplacent pas : ils changent la valeur $W$ qu'on met dans la formule.

**« Je garde Force of Will pour la bonne menace. »**

1. **Langage.** Force of Will a un coût alternatif : une carte bleue et un point de vie au lieu de cinq mana (3.5). Il agit sur la pile, dans une fenêtre de priorité (4.2, 4.3). Son bilan s'écrit en ressources nettes, et aucun taux de change n'est fixe (5.4).
2. **Niveaux 1 et 2.** Force of Will ne vaut **rien** : sans adversaire qui lance des sorts, il n'y a rien à contrer. C'est un exemple pur de carte dont la valeur vient entièrement de l'hypothèse qu'on retire au niveau 3.
3. **Niveau 3.** Une réponse est un échange (15.1). Sa valeur est le prix fictif de ce qu'elle retire (15.2) : contrer une pièce de combo vaut la partie, contrer une créature à un mana vaut peu (15.3). Elle protège aussi mes propres lignes (15.6). *Calculé dans des modèles jouets, à mesurer en partie.*
4. **Niveau 4.** Garder Force of Will en main, c'est garder une **option** (19.2, 19.3). Le jouer révèle ma main (19.4) ; ne pas le jouer peut être un bluff (19.5).
5. **Niveau 5.** Le rendement d'un 2 contre 1 change de signe selon le matchup (20.3). Dans un deck agressif, il compte comme une menace de plus contre les réponses (20.2). *Théorème dans le modèle de 20.3.*
6. **Niveau 6.** « Garder ou lancer » se décide par l'écart de $W$ entre les deux coups, et l'explication dit quel prix a fait la différence (21.3, 25.3).

Ce que le parcours apprend : « Force of Will est mauvais contre l'aggro » n'est pas une propriété de la carte, mais le résultat d'un calcul de prix qui change avec la menace, le matchup et ce que l'adversaire sait.

**Liens :** parents ← 26.1 ; enfants → 26.4.

---

### 26.4 Ce qui reste ouvert

**En bref.** Le guide repose sur quelques hypothèses structurantes qui ne sont pas encore mesurées, et sur des limites que l'échelle ne franchit pas.

**Les hypothèses à mesurer d'abord.** Le guide pose beaucoup d'hypothèses au statut « à mesurer ». Voici les plus structurantes, celles dont dépend le reste :

1. **Les prix fictifs dépendent fortement de l'état et du matchup** (5.4). C'est la base de tout le guide, et la première mesure à faire, avec le banc apparié (24.1).
2. **Peu de variables suffisent par deck** (2.7, 17.2). C'est ce qui rend l'évaluation rapide et explicable. On la vérifie par les indices de Sobol.
3. **L'évaluation décomposée est bien calibrée** (21.2, 21.5, 24.3). C'est la condition pour que l'« AlphaGo de Magic » soit fiable **et** explicable.
4. **La boucle entre statistiques et décisions s'améliore** (21.4). C'est ce qui permet d'améliorer les agents sans tout réécrire.

**Les limites que l'échelle ne franchit pas.** Au niveau 6, on ne calcule plus : on estime et on apprend. Le chapitre 22 dit pourquoi aucune recherche ne résout Magic (22.1). Les statistiques classiques, qui supposent des parties indépendantes et de même loi, cessent aussi de suffire quand :

- **le méta et les politiques changent** pendant qu'on mesure (non-stationnarité, 20.6, 23.4) ;
- **le nombre de variables** dépasse ce que les parties disponibles peuvent estimer (17.2) ;
- **les interactions entre cartes** sont d'ordre élevé : une combo de trois pièces n'apparaît dans aucune paire (18.3) ;
- **l'événement décisif est rare**, comme une combo probabiliste qui ne se met en place que dans peu de parties (10.2) ;
- **il n'existe pas de vérité terrain** : la vraie valeur $W(s)$ d'une position n'est jamais observée, seulement le résultat de la partie (21.5) ;
- **l'adversaire s'adapte** à la mesure elle-même (19.7, 20.6).

Les outils qui manquent pour mesurer tout cela sont listés en 24.5.

**Liens :** parents ← 21, 22, 24.5.

---

## Ce qui existe

- **Les cartes de concepts** sont un outil classique d'enseignement, et les guides de stratégie de Magic organisent souvent leurs principes en listes ou en arbres. À notre connaissance, aucun ne relie chaque principe à un outil mathématique avec le numéro de la section qui le traite (non vérifié de façon exhaustive).
- **L'échelle de modèles**, qui part d'hypothèses fortes et les retire une à une, est la démarche ordinaire de la physique et de l'économie ; l'état de l'art propre à Magic est résumé au chapitre 1.
- **Ce que cette annexe ajoute :** la carte du guide par niveaux, le tableau du pont avec des renvois vérifiés, et trois parcours qui montrent quel maillon de chaque argument est démontré, calculé ou encore à mesurer.

## Où ça sert dans le guide

- Le [README](../README.md) renvoie ici pour la carte complète.
- Chaque chapitre peut se relire comme une étape d'un parcours : la section « Liens » de chaque fiche donne ses parents et ses enfants dans cette carte.
- Les annexes 23 à 25 disent comment faire passer un maillon de « hypothèse » à « mesuré » ; le tableau de 24.5 dit quels outils manquent pour cela.

## À ta table

1. **Quand tu justifies un coup, déroule le parcours.** « Je garde Force of Will » devient : quelle menace vaut deux cartes, dans ce matchup, sachant ce que l'adversaire sait de ma main ?
2. **Situe ton argument sur l'échelle.** Un calcul fait « comme si l'adversaire ne faisait rien » (niveau 1) est exact, mais il ne dit rien de ce qui se passe quand il interagit.
3. **Cherche le maillon faible.** Dans tout argument de joueur, un maillon est démontré et un autre est une intuition. C'est celui-là qu'il faut tester.

## Références du chapitre

Cette annexe n'introduit pas de référence nouvelle. Les références de chaque outil sont dans le chapitre cité, et la liste complète est dans la [bibliographie](../bibliographie.md).
