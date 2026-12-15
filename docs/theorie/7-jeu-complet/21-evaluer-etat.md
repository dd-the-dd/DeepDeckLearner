# 21. Lire et évaluer un état

Fin de partie, tour 9. Tu as 12 points de vie, ton adversaire 10. Il a trois cartes en main, deux îles dégagées, et toi une condition de victoire dans la main. Ton voisin, qui regarde, dit : « T'es devant. » Il a sans doute raison, mais de combien ? Et faut-il lancer ta menace maintenant, ou attendre ? Ce chapitre montre comment on répond à ces questions quand on ne peut plus rien calculer exactement : on **estime** la probabilité de victoire par une évaluation découpée en morceaux qu'un joueur comprend, on **explique** le coup choisi par les contributions de ces morceaux, et on **améliore** décisions et statistiques à tour de rôle. Il montre aussi comment juger une évaluation quand personne ne connaît la bonne réponse.

> **Le niveau 6 : le jeu complet.** Les chapitres 21 et 22 forment le dernier niveau du guide. On ne fait **plus aucune hypothèse** sur le jeu : deux joueurs qui interagissent, de l'information cachée, des cartes qui réécrivent les règles, un méta qui bouge. La valeur $W$ d'une position existe toujours (21.1), mais on ne peut plus la calculer : l'arbre de jeu est trop grand, et la question est même indécidable dans le cas général (22.1). On change donc de méthode :
>
> - on **estime** $W$ par une **évaluation décomposée**, une formule dont chaque terme est un concept du guide (21.2) ;
> - on **explique** une décision par la part de chaque terme (21.3) ;
> - on **apprend** en bouclant entre décisions et statistiques, par l'**itération sur les politiques** (21.4) ;
> - on **juge** l'évaluation par des règles de score, sans connaître la vraie valeur (21.5).
>
> Le chapitre 22 fait le bilan : ce qui reste calculable, ce qui s'estime, et à partir d'où les statistiques classiques ne suffisent plus.

> **Hypothèses.** Le jeu n'en a plus aucune. Les hypothèses qui suivent portent sur **notre méthode** d'estimation, pas sur Magic :
>
> - **H45, des politiques nommées.** La valeur $W$ est toujours mesurée sous un couple de politiques fixé, nommé et versionné $(\pi^1, \pi^2)$ (23.4). Changer de politique change $W$.
> - **H46, une évaluation par caractéristiques.** On approche $W$ par une fonction d'un petit nombre de caractéristiques interprétables $x_k(s)$, combinées par un lien logistique.
> - **H47, des parties échangeables.** Les parties qui servent à apprendre l'évaluation et celles qui servent à la juger sont tirées de la même loi (mêmes politiques, même méta), indépendamment les unes des autres. Le chapitre 22 retire cette hypothèse (22.4, 22.5).

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| « qui a l'avantage » | fonction de valeur $W(s)$ ; probabilité de victoire | décision séquentielle | Bellman (1957) ; Sutton et Barto (2018) |
| « je ne sais pas ce qu'il a en main » | valeur sous une croyance : moyenne sur l'ensemble d'information | théorie des jeux | Kuhn (1953) ; 19.1 |
| une évaluation par critères | fonction d'évaluation pondérée par des caractéristiques ; régression logistique | IA des jeux, statistique | Shannon (1950) |
| apprendre l'évaluation | approximation de la fonction de valeur ; réseau de valeur | apprentissage par renforcement | Silver et al. (2018) |
| le meilleur coup | $\arg\max$ de la valeur d'action $Q(s, a)$ | décision séquentielle | Bellman (1957) |
| améliorer les décisions et les statistiques à tour de rôle | itération sur les politiques | programmation dynamique | Howard (1960) |
| expliquer l'évaluation | attribution par la valeur de Shapley | théorie des jeux, IA explicable | Shapley (1953) ; Lundberg et Lee (2017) |
| juger l'évaluation | calibration ; score de Brier, règles de score propres | statistique | Brier (1950) ; Gneiting et Raftery (2007) |

---

### 21.1 Ce qu'on évalue : la probabilité de victoire

**En bref.** « Je suis devant » veut dire « je gagne plus souvent que je ne perds depuis ici ». Cette probabilité dépend de la façon dont les deux joueurs vont jouer, et de ce que je sais.

**Nature :** définition.

**Énoncé (joueur) :** « je suis devant » veut dire « je gagne plus souvent que je ne perds depuis cette position ».

**Modèle local.** Avec l'utilité déclarée en 0.4, la **valeur** d'un état $s$ pour le joueur $i$ est sa probabilité de gagner la partie, quand les deux joueurs suivent leurs politiques $\pi$ :

$$W^i(s) = P_\pi(\text{le joueur } i \text{ gagne} \mid s).$$

L'**avantage** est l'écart à l'équilibre, $W^i(s) - \tfrac12$ à deux joueurs. La valeur d'un **coup** $a$ est la valeur de l'état qui en résulte, $Q^i(s, a)$, et le meilleur coup est celui qui la maximise (Bellman, 1957).

**Deux précisions qui comptent.**

- **$W$ dépend des politiques.** La valeur d'une position n'est pas la même si l'adversaire joue parfaitement ou s'il joue comme un agent faible. Le guide mesure toujours $W$ sous des politiques **nommées et versionnées** (H45, 23.4).
- **$W$ dépend de la croyance.** Avec de l'information cachée, un joueur ne connaît pas l'état exact, seulement sa croyance $b^i$ sur son ensemble d'information (19.1). La valeur qu'il peut calculer est une moyenne sur les états compatibles avec ce qu'il sait : $W^i(b) = \sum_s b^i(s)\, W^i(s)$.

**Exemple : la même position, trois valeurs.** Je lance ma condition de victoire. L'adversaire joue 4 Counterspell ; 7 de ses 60 cartes sont visibles (en jeu, au cimetière), aucune n'est un Counterspell, et sa main est donc un tirage au hasard parmi les 53 autres. Pour simplifier, je gagne si le sort résout, et je garde 30 % de chances s'il est contré (nombre illustratif). Les probabilités qu'il ait au moins un Counterspell sont hypergéométriques, $1 - \binom{49}{h} / \binom{53}{h}$ pour une main de $h$ cartes :

| Main adverse | $P(\text{au moins un contre})$ | $W$ contre un adversaire qui contre toujours | $W$ contre un adversaire qui oublie une fois sur deux |
|---|---|---|---|
| 1 carte | 7,5 % | 94,7 % | — |
| 3 cartes | 21,4 % | 85,1 % | 92,5 % |
| 7 cartes | 44,3 % | 69,0 % | — |

La même menace, sur la même table, vaut entre 69 % et 95 % selon ce que je sais de sa main, et 7 points de plus si l'adversaire joue mal. Il n'y a pas « une » valeur de la position : il y a une valeur **sous une croyance et sous des politiques**.

**Liens :** parents ← 0.4, 5.2, 19.1 ; enfants → 21.2, 21.3.

---

### 21.2 Approcher la valeur : une évaluation décomposée

**En bref.** On ne calcule plus $W$ : on l'estime par une formule qui additionne des morceaux compréhensibles (l'écart d'horloges, les ressources, les lignes), puis transforme la somme en probabilité.

**Nature :** hypothèse de modélisation (H46).

**Énoncé (joueur) :** pour juger une position, je regarde les horloges, les ressources, les objectifs en cours et ce que je sais de la main adverse.

**Modèle local.** On ne peut pas calculer $W$ exactement (0.3, 22.1). On l'approche par une **fonction d'évaluation** qui combine des caractéristiques interprétables, comme Shannon (1950) le proposait pour les échecs. Le guide fournit ces caractéristiques :

- **les horloges** des deux joueurs (chapitres 9 et 11) : le nombre de tours avant de tuer, sous forme de distribution ;
- **les ressources nettes pondérées par leurs prix** (5.4) : $\sum_R \Delta_R W \cdot N_R$ ;
- **les objectifs secondaires** atteints ou proches (chapitre 8) ;
- **les lignes disponibles** et leur probabilité (chapitre 10) ;
- **la croyance** sur les réponses adverses (chapitre 19).

On les combine par une **fonction de lien logistique**, qui transforme un score en probabilité :

$$\hat W(s) = \frac{1}{1 + e^{-z(s)}}, \qquad z(s) = \sum_k \beta_k \, x_k(s),$$

où les $x_k$ sont les caractéristiques et les $\beta_k$ des poids appris sur des parties, par **régression logistique** : on choisit les $\beta_k$ qui rendent les résultats observés les plus probables. C'est le même lien que dans le modèle de Bradley-Terry (24.4).

**Exemple : une évaluation à deux poids, apprise sur une course jouet.** On prend une course où l'on peut calculer la vraie valeur, pour voir ce que l'estimation perd. Chaque joueur attaque à son tour pour sa puissance, plus 3 dégâts de burn avec probabilité 1/2. Les vies sont tirées entre 1 et 20, les puissances entre 1 et 5, et c'est à moi de jouer. La vraie valeur $W$ se calcule exactement par récurrence (11.1). L'évaluation, elle, ne voit qu'une caractéristique : l'**écart d'horloges naïves**,

$$x = \Big\lceil \tfrac{L^1}{q + 1{,}5} \Big\rceil - \Big\lceil \tfrac{L^2}{p + 1{,}5} \Big\rceil,$$

le nombre de tours que l'adversaire met à me tuer moins celui que je mets à le tuer, avec les dégâts moyens par attaque. Sur 5 000 positions, chacune jouée une fois (seed 20), la régression logistique donne :

$$\hat W = \frac{1}{1 + e^{-(1{,}04 + 1{,}82\, x)}}.$$

Les deux poids se lisent. La constante $1{,}04$ dit qu'à horloges égales, celui qui joue gagne $\hat W = 73{,}9\,\%$ : c'est l'avantage de frapper le premier (11.1). Le poids $1{,}82$ dit qu'un tour d'avance d'horloge vaut beaucoup : à $x = -1$, l'estimation tombe à $31{,}4\,\%$. Dans la position du début du chapitre ($L^1 = 12$, $L^2 = 10$, $p = 3$, $q = 4$), les deux horloges naïves valent 3 tours, l'évaluation dit $73{,}9\,\%$, la vraie valeur est $23/32 = 71{,}9\,\%$. Deux paramètres suffisent à se tromper de 2 points seulement ; 21.5 mesure cette erreur sur toutes les positions.

**Pourquoi ne pas tout confier à un réseau de neurones ?** Un réseau de valeur comme celui d'AlphaZero (Silver et al., 2018) peut être plus précis, mais il n'explique pas ses jugements. Le guide vise une évaluation **explicable** : chaque terme de $z(s)$ correspond à un concept du guide. Les deux approches se combinent : le réseau peut prendre ces caractéristiques en entrée, ou servir de référence pour mesurer ce que l'évaluation décomposée manque.

**Prédiction testable :** l'évaluation décomposée est bien calibrée (24.3), et son score de Brier s'approche de celui d'un réseau entraîné sur les mêmes parties.

**Protocole :** entraîner les deux évaluations sur les mêmes parties, et comparer leur calibration et leur score sur des parties réservées (21.5).

**Statut :** à mesurer.

**Liens :** parents ← 5.4, 8, 9, 10, 11, 19 ; enfants → 21.3, 21.5, 24.3.

---

### 21.3 Expliquer : pourquoi ce coup

**En bref.** Une bonne explication découpe l'avantage d'un coup en contributions : tant pour l'horloge, tant pour les cartes, tant pour la ligne. La valeur de Shapley fait ce découpage de la seule façon équitable.

**Nature :** définition, et une règle.

**Énoncé (joueur) :** ne me dis pas seulement quoi jouer, dis-moi pourquoi.

**Modèle local.** Pour expliquer un coup $a$, on décompose l'écart de valeur avec le meilleur coup suivant $a'$ :

$$Q(s, a) - Q(s, a') = \sum_k \phi_k,$$

où $\phi_k$ est la contribution du concept $k$ : une horloge, une ressource, un objectif, une ligne. On attribue ces contributions par la **valeur de Shapley** (Shapley, 1953), la seule répartition qui respecte des axiomes d'équité (efficacité, symétrie, joueur nul, additivité). SHAP en est l'adaptation aux modèles de prédiction (Lundberg et Lee, 2017). Pour une évaluation à $K$ caractéristiques, on compare l'état $s$ à un état de référence $s_0$, et la contribution de $k$ est la moyenne, sur tous les ordres d'arrivée des caractéristiques, du gain qu'apporte $k$ quand elle passe de sa valeur de référence à sa valeur dans $s$.

**Exemple : pourquoi le lien logistique change l'explication.** On prend une évaluation à trois caractéristiques, avec des poids **illustratifs** : $0{,}8$ par tour d'avance d'horloge, $0{,}3$ par carte nette, $0{,}6$ si une ligne de victoire est disponible. Dans la position $s$, j'ai un tour d'avance, deux cartes de retard et une ligne disponible. La référence $s_0$ est la position neutre, où $\hat W = 50\,\%$. Alors $z(s) = 0{,}8 - 0{,}6 + 0{,}6 = 0{,}8$ et $\hat W(s) = 69{,}0\,\%$. Les valeurs de Shapley, calculées exactement sur les 6 ordres :

| Caractéristique | Terme dans $z$ | Contribution de Shapley à $\hat W$ |
|---|---|---|
| un tour d'avance d'horloge | $+0{,}8$ | $+18{,}5$ points |
| deux cartes de retard | $-0{,}6$ | $-13{,}4$ points |
| une ligne disponible | $+0{,}6$ | $+13{,}8$ points |
| **total** | $0{,}8$ | $+19{,}0$ points $= 69{,}0 - 50$ |

Dans le score, les cartes et la ligne s'annulent exactement. En probabilité, elles ne s'annulent pas : la courbe logistique est plus plate loin de 50 %, et l'ordre d'arrivée compte. La valeur de Shapley moyenne ces ordres, et la somme tombe juste (l'axiome d'efficacité).

Une explication complète donne :

1. **le coup**, et l'écart avec le deuxième, avec son incertitude ;
2. **les deux ou trois contributions principales**, chacune renvoyant à une fiche du guide ;
3. **le niveau de preuve** de chaque contribution (25.1).

**Le seul bon coup.** On déclare qu'un coup est le **seul** bon coup quand son écart avec le deuxième dépasse nettement l'incertitude, par exemple deux erreurs-types (25.3).

**Exemple : combien de parties pour dire « seul bon coup ».** Le coup $a$ gagne 58 % des parties jouées depuis la position, le coup $a'$ 52 %. Avec deux échantillons indépendants de $n$ parties, l'erreur-type de l'écart vaut $\sqrt{0{,}58 \cdot 0{,}42 / n + 0{,}52 \cdot 0{,}48 / n}$. Pour $n = 200$, elle vaut 5,0 points : deux erreurs-types font 9,9 points, et l'écart de 6 points ne suffit pas. Pour $n = 1\,000$, elle vaut 2,2 points : deux erreurs-types font 4,4 points, et $a$ est le seul bon coup. Les parties appariées (24.1) font baisser ces nombres, parce que les deux coups partagent le même hasard.

**Exemple de forme attendue.** « Lance Orcish Bowmasters en réponse à Brainstorm plutôt que de garder le counterspell. Écart estimé : +6 points de probabilité de victoire. Raisons : les dégâts et le jeton réduisent ton horloge d'un tour (chapitre 11, mesuré) ; l'adversaire perd la carte qu'il cherchait (chapitre 15, mesuré) ; garder le counterspell ne protège que contre une menace improbable dans sa main (chapitre 19, croyance). » Les chiffres d'un tel exemple viendront des mesures ; celui-ci illustre la forme.

**Liens :** parents ← 18.4, 21.2, 25 ; enfant → 26.

---

### 21.4 La boucle : décisions et statistiques s'améliorent ensemble

**En bref.** Les statistiques dépendent de la façon de jouer, et la façon de jouer dépend des statistiques. On sort du cercle en alternant : mesurer sous la politique actuelle, puis améliorer chaque décision. Dans un petit problème, deux tours suffisent.

**Nature :** méthode, avec un résultat classique.

**Énoncé (joueur) :** les statistiques ne valent que si les décisions sont bonnes, et les décisions ne sont bonnes que si les statistiques le sont.

**Modèle local.** C'est le problème de l'œuf et de la poule que l'utilisateur appelle le « ping-pong » entre statistiques et décisions. La programmation dynamique le résout par l'**itération sur les politiques** (Howard, 1960), qui alterne deux étapes :

1. **évaluer** : mesurer $W$ sous la politique actuelle (les prix, les horloges, les valeurs des cartes) ;
2. **améliorer** : choisir, dans chaque état, le coup qui maximise la valeur mesurée.

Dans un problème de décision markovien fini, chaque itération améliore la politique, et la boucle converge vers une politique optimale en un nombre fini d'étapes (Howard, 1960 ; Puterman, 1994). Magic n'est ni fini en pratique ni à un seul joueur, donc cette garantie ne s'applique pas telle quelle. La boucle reste le bon principe, et on vérifie à chaque tour qu'elle améliore réellement les résultats, par un banc apparié (24.1).

**Représentation : un tout petit processus de décision markovien.** Un deck hybride peut gagner de deux façons : par une combo à deux pièces, ou en attaquant. Deux états : **A**, aucune pièce de combo en main ; **B**, une pièce. À chaque tour, je choisis :

- **creuser** : en A, je trouve la première pièce avec probabilité 1/2 (je passe en B) ; en B, je trouve la seconde avec probabilité 1/2, et je gagne ;
- **attaquer** : je gagne ce tour avec probabilité 3/10, et sinon rien ne change.

Si je n'ai pas gagné, l'adversaire me tue avec probabilité 1/4 avant mon tour suivant. Les nombres sont illustratifs ; les calculs sont exacts (fractions). Pour une politique fixée, les valeurs $W_A$ et $W_B$ sont la solution d'un système linéaire de deux équations : c'est l'étape « évaluer ».

**Exemple : la boucle, calculée exactement.** On part de la politique « tout combo » (creuser partout).

| Itération | Politique (A, B) | $W_A$ | $W_B$ | $Q(A, \text{creuser})$ | $Q(A, \text{attaquer})$ | $Q(B, \text{creuser})$ | $Q(B, \text{attaquer})$ |
|---|---|---|---|---|---|---|---|
| 0 | creuser, creuser | $12/25 = 0{,}480$ | $4/5 = 0{,}800$ | 0,480 | $69/125 = 0{,}552$ | 0,800 | 0,720 |
| 1 | attaquer, creuser | $12/19 = 0{,}632$ | $4/5 = 0{,}800$ | $51/95 = 0{,}537$ | 0,632 | 0,800 | 0,720 |

À l'itération 0, l'étape « améliorer » voit qu'en A, attaquer (0,552) vaut mieux que creuser (0,480), et change ce seul choix. À l'itération 1, aucun choix ne change : la politique « attaquer sans pièce, creuser avec une pièce » est optimale. En partant de « tout attaquer » ($W_A = W_B = 12/19$), la boucle change le choix en B ($Q(B, \text{creuser}) = 14/19 = 0{,}737$) et arrive au même optimum, aussi en deux évaluations.

**La leçon pour les statistiques.** Sous la politique « tout combo », l'état A « vaut » 48 %. Sous la politique optimale, il vaut 63,2 %. Une statistique comme « la valeur d'une main sans pièce de combo » mesurée sous une mauvaise politique se trompe de 15 points, et elle pousse à de mauvaises décisions (mulliganer ces mains, par exemple). C'est pourquoi chaque mesure du guide dit sous quelle politique elle a été obtenue (H45).

**Dans le code :** les playbooks compilés par deck sont l'étape « améliorer » : ils transforment les statistiques mesurées en poids de décision pour les agents.

**Liens :** parents ← 7.2, 21.1, 23.4 ; enfants → 22.8, [le modèle de force des decks](../../modele-force-deck.md).

---

### 21.5 Juger une évaluation : calibration et score de Brier

**En bref.** Une évaluation qui dit « 70 % » doit avoir raison 7 fois sur 10. On la juge par l'écart au carré entre ses prédictions et les résultats, le score de Brier, et on le compare à celui d'une évaluation de référence.

**Nature :** définition, et une mesure sur un modèle jouet.

**Énoncé (joueur) :** une bonne lecture de la partie, c'est une lecture qui ne se trompe pas en moyenne, et qui ose dire « c'est plié » quand c'est plié.

**Modèle local.** Une évaluation $f$ prédit une probabilité $f(s)$ ; la partie donne un résultat $Y \in \{0, 1\}$. Le **score de Brier** est l'erreur quadratique moyenne (Brier, 1950) :

$$\mathrm{BS}(f) = \frac{1}{n} \sum_{j=1}^n \big(f(s_j) - Y_j\big)^2.$$

C'est une **règle de score propre** (Gneiting et Raftery, 2007) : en moyenne, on obtient le meilleur score en annonçant sa vraie croyance. Une évaluation est **calibrée** si, parmi les positions où elle annonce $p$, la fréquence de victoire observée vaut $p$ (24.3). Même la vraie valeur $W$ n'a pas un score nul : il reste le hasard de la partie, $\mathbb{E}[W(1-W)]$, qu'aucune évaluation ne peut retirer.

**Exemple : trois évaluations sur la course jouet de 21.2.** Sur 20 000 positions nouvelles, chacune jouée une fois :

| Évaluation | Paramètres | Score de Brier |
|---|---|---|
| constante (la fréquence de victoire de l'entraînement, 59,4 %) | 1 | 0,2421 |
| logistique sur les vies et les puissances brutes | 5 | 0,0799 |
| logistique sur l'écart d'horloges (21.2) | 2 | 0,0815 |
| la vraie valeur $W$, calculée exactement | — | 0,0661 |

Le plancher, le hasard irréductible $\mathbb{E}[W(1-W)]$, vaut 0,0666 sur ces positions (la vraie valeur passe un peu en dessous par hasard d'échantillon). L'évaluation à deux paramètres fait presque aussi bien que celle à cinq : choisir la bonne caractéristique (l'horloge) vaut mieux qu'ajouter des variables brutes. Il reste 0,015 d'écart au plancher : c'est ce que l'évaluation décomposée ne voit pas.

**Exemple : sa calibration.** Les mêmes 20 000 positions, regroupées par prédiction :

| Prédiction annoncée | 0 à 20 % | 20 à 40 % | 60 à 80 % | 80 à 100 % |
|---|---|---|---|---|
| prédiction moyenne | 3,3 % | 31,4 % | 73,9 % | 97,7 % |
| victoires observées | 3,5 % | 28,2 % | 75,6 % | 97,6 % |
| positions | 5 182 | 2 987 | 3 622 | 8 209 |

Aucune prédiction ne tombe entre 40 et 60 % : avec une seule caractéristique entière, l'évaluation ne sait dire que quelques valeurs. Elle est bien calibrée à 3 points près.

**Prédiction testable :** sur des parties réelles du moteur, l'évaluation décomposée a un score de Brier plus bas que la constante et que les évaluations à poids fixes des agents actuels, et une courbe de calibration à moins de 5 points de la diagonale.

**Protocole :** enregistrer $\hat W(s)$ à chaque tour de parties jouées sous des politiques versionnées, comparer les scores de Brier par paires sur les mêmes positions, avec un intervalle par bootstrap (24.2). Le chapitre 22 montre pourquoi cette comparaison reste valable sans connaître $W$ (22.7).

**Statut :** à mesurer ; l'exemple jouet est calculé.

**Liens :** parents ← 21.2, 24.3 ; enfants → 22.7.

---

## Ce qui existe

- **L'évaluation par caractéristiques pondérées** remonte à Shannon (1950) pour les échecs ; elle a dominé les programmes de jeux jusqu'aux réseaux de valeur appris par autojeu d'AlphaZero (Silver et al., 2018).
- **L'itération sur les politiques** (Howard, 1960) et la théorie des processus de décision markoviens (Puterman, 1994 ; Sutton et Barto, 2018) donnent la boucle entre évaluation et amélioration, avec garantie de convergence dans le cas fini.
- **L'explication par valeur de Shapley** (Shapley, 1953 ; Lundberg et Lee, 2017) et **les règles de score propres** (Brier, 1950 ; Gneiting et Raftery, 2007) sont les outils standard pour expliquer et juger une prédiction.
- **Ce que ce chapitre ajoute :** l'assemblage de ces outils autour des concepts du guide (horloges, prix, lignes, croyance), pour une évaluation de Magic qui s'explique et se juge.

## Ce qui reste ouvert

On sait maintenant **estimer** $W$, mais l'estimation repose sur H47 : des parties échangeables, sous des politiques fixes. Or le méta bouge, l'adversaire s'adapte, les interactions entre cartes sont trop nombreuses pour être toutes mesurées, et les combos sont des événements rares. Le chapitre 22 retire H47 et montre où ces outils cessent de suffire.

## À ta table

1. **« T'es devant » ne veut rien dire sans « contre qui ».** La même menace vaut 69 % ou 95 % selon la taille de la main adverse et selon qu'il contre toujours ou non (21.1).
2. **Compte d'abord l'écart d'horloges.** Dans la course jouet, un tour d'avance fait passer de 31 % à 74 %, et cette seule caractéristique explique presque tout ce qu'expliquent toutes les vies et les puissances (21.2, 21.5).
3. **Ne juge pas une main sous un plan que tu ne joues pas.** Une main sans pièce de combo vaut 48 % si tu t'acharnes à creuser, 63 % si tu attaques en attendant : mesure, puis change ta façon de jouer, puis remesure (21.4).

## Références du chapitre

- Bellman, R. (1957). *Dynamic Programming*. Princeton University Press.
- Brier, G. W. (1950). *Verification of forecasts expressed in terms of probability*. Monthly Weather Review 78(1), 1–3.
- Gneiting, T., & Raftery, A. E. (2007). *Strictly proper scoring rules, prediction, and estimation*. Journal of the American Statistical Association 102(477), 359–378.
- Howard, R. A. (1960). *Dynamic Programming and Markov Processes*. Technology Press of MIT ; Wiley.
- Kuhn, H. W. (1953). *Extensive games and the problem of information*. Dans *Contributions to the Theory of Games II*, Annals of Mathematics Studies 28, 193–216.
- Lundberg, S. M., & Lee, S.-I. (2017). *A unified approach to interpreting model predictions*. NeurIPS 2017.
- Puterman, M. L. (1994). *Markov Decision Processes: Discrete Stochastic Dynamic Programming*. Wiley.
- Shannon, C. E. (1950). *Programming a computer for playing chess*. Philosophical Magazine 41(314), 256–275.
- Shapley, L. S. (1953). *A value for n-person games*. Dans *Contributions to the Theory of Games II*, Annals of Mathematics Studies 28. Princeton University Press.
- Silver, D., et al. (2018). *A general reinforcement learning algorithm that masters chess, shogi, and Go through self-play*. Science 362(6419), 1140–1144. DOI 10.1126/science.aar6404.
- Sutton, R. S., & Barto, A. G. (2018). *Reinforcement Learning: An Introduction* (2e éd.). MIT Press.
