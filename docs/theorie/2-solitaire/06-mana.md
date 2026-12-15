# 6. Le mana : terrains, couleurs et jouabilité

Vendredi soir, première partie. Tu gardes une main avec deux terrains et trois sorts à trois mana. Ton voisin dit : « Avec 24 terrains, t'as 79 % de chances d'avoir ton troisième terrain au tour 3. » Il a raison, et ce chapitre explique pourquoi son calcul est **exact** et pas seulement une bonne approximation. Il montre aussi à quel moment ce calcul cesse d'être exact, pourquoi trois terrains ne suffisent pas toujours à lancer un sort à trois mana, et comment calculer la probabilité de lancer une carte précise à un tour précis.

> **Le niveau 1 : le solitaire.** Les chapitres 6 à 10 forment le premier niveau du guide. On y fait quatre hypothèses très fortes :
>
> - **H1, pas d'adversaire.** On joue seul, contre un adversaire qui ne fait rien. Les joueurs disent « goldfish », jouer contre un poisson rouge.
> - **H2, un seul hasard.** Le mélange du deck est une permutation uniforme (2.4). Rien d'autre n'est aléatoire.
> - **H3, une information simple.** Je connais mon deck et ma main, mais pas l'ordre de ma bibliothèque.
> - **H4, un but simple.** Atteindre un objectif le plus tôt possible : lancer une carte, franchir un seuil, tuer un adversaire passif.
>
> Sous ces hypothèses, **tout se calcule**. Chaque question est une probabilité sur les mélanges. On la calcule exactement par combinatoire ou par programmation dynamique, ou on l'estime par simulation, avec une erreur qui baisse comme $1/\sqrt{n}$ pour $n$ tirages. Les statistiques classiques suffisent largement. Les niveaux suivants retireront ces hypothèses une à une.

**Les hypothèses propres à ce chapitre.** On ajoute :

- **H5.** On joue un terrain par tour dès qu'on en a un.
- **H6.** On pioche une carte par tour, sauf au premier tour du joueur qui commence (CR 103.8a). La section 6.2 relâche cette hypothèse.
- **H7.** Chaque terrain produit un seul mana. Il n'y a pas d'accélération de mana.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| les terrains vus au tour $t$ | la loi hypergéométrique | probabilités | Feller (1968) |
| les terrains **joués** au tour $t$ | un minimum sur des chemins ; un processus avec contrainte de débit | probabilités | — |
| la jouabilité d'une carte | une probabilité jointe ; la programmation dynamique | probabilités, optimisation | Bellman (1957) |
| payer un coût coloré | un couplage dans un graphe biparti ; le théorème de Hall | théorie des graphes | Hall (1935) |
| les terrains qui produisent plusieurs mana | un flot maximal dans un réseau | optimisation combinatoire | Ford et Fulkerson (1956) |
| delve, convoke, mana phyrexian ; choisir comment payer | de nouvelles sources dans le couplage ; le problème d'affectation | optimisation combinatoire | Hall (1935) ; Kuhn (1955) |

---

### 6.1 Les terrains vus et les terrains joués

**En bref.** Sans pioche supplémentaire, avoir vu $m$ terrains au tour $t$ suffit pour en avoir joué $m$, si $m \le t$. Le calcul hypergéométrique des joueurs est alors exact.

**Nature :** théorème.

**Énoncé (joueur) :** j'ai au tour $t$ autant de terrains en jeu que de terrains vus, sans dépasser un par tour.

**Modèle local.** Un deck de $N$ cartes contient $K$ terrains. Au tour $u$, j'ai vu $n_u = 7 + u - \mathbb{1}[\text{je commence}]$ cartes, dont $V_u$ terrains. On note $M_t$ le nombre de terrains en jeu au tour $t$.

**Représentation.** La suite $V_1, V_2, \dots$ est un **processus de comptage** : elle ne fait que monter. $M_t$ est un second processus, alimenté par le premier, mais avec un **débit limité** à un terrain par tour (CR 305.2). C'est la forme d'une file d'attente dont le serveur traite au plus un client par période. Les terrains vus attendent en main, puis passent un par un sur le champ de bataille.

**Théorème 1 (terrains joués, cas général).** Quelle que soit la façon de piocher :

$$M_t = \min_{0 \le u \le t}\big(V_u + (t - u)\big), \qquad \text{en posant } V_0 = 0.$$

*Preuve.* Au tour $u$, on ne peut pas avoir joué plus de terrains qu'on en a vus : au plus $V_u$. Ensuite, on en joue au plus un par tour, donc au plus $t - u$ de plus. Cela donne $M_t \le V_u + (t - u)$ pour tout $u$. La stratégie « jouer un terrain dès qu'on en a un » atteint le plus petit de ces majorants. $\square$

**Théorème 2 (sans pioche supplémentaire, le calcul hypergéométrique est exact).** Sous H6, on pioche exactement une carte par tour, donc $V_t \le V_u + (t - u)$ pour tout $u \le t$. Le minimum du théorème 1 est alors atteint en $u = t$ ou en $u = 0$ :

$$M_t = \min(V_t,\ t), \qquad P(M_t \ge m) = P\big(\mathrm{Hyp}(N, K, n_t) \ge m\big) \quad \text{pour } m \le t,$$

où $\mathrm{Hyp}(N, K, n)$ est la loi hypergéométrique : le nombre de terrains parmi $n$ cartes tirées sans remise (Feller, 1968).

*Preuve.* Chaque pioche apporte au plus un terrain, donc entre les tours $u$ et $t$, $V$ monte d'au plus $t - u$. Le terme $u = t$ vaut $V_t$, et tout autre terme $V_u + (t - u)$ lui est supérieur ou égal, sauf le terme $u = 0$, qui vaut $t$. $\square$

**Exemple (24 terrains sur 60 cartes).** La probabilité d'avoir joué un terrain par tour jusqu'au tour $t$ :

| Tour $t$ | En commençant | En piochant |
|---|---|---|
| 3 | 78,9 % | 85,6 % |
| 4 | 63,2 % | 72,6 % |
| 5 | 46,7 % | 57,3 % |

Ces nombres viennent de la loi hypergéométrique, et nous les avons vérifiés par programmation dynamique sur les tours (théorème 1). Ils montrent aussi le coût de commencer : une carte de moins, c'est 7 à 10 points de probabilité en moins d'avoir ses terrains à temps.

**Quand le « à temps » compte : la pioche supplémentaire.** Dès qu'on pioche plus d'une carte dans un tour, avec Brainstorm, Divination ou un cantrip, le théorème 2 tombe. Exemple : je commence avec un seul terrain, je pioche un sort au tour 2, et au tour 3 je lance un sort qui me fait piocher trois cartes, dont deux terrains. J'ai vu 3 terrains au tour 3 ($V_3 = 3$), mais je n'en ai joué que 2 ($M_3 = 2$). Le calcul hypergéométrique sur les cartes vues **surestime** alors les terrains joués, et il faut revenir au théorème 1.

**Lecture (joueur).** Rater un terrain au tour $u$ fait perdre une unité de $M_t$ **pour tous les tours suivants**, tant qu'on n'a pas un terrain de plus que de tours. Le droit de terrain est **périssable** (2.1) : un droit non utilisé ne se rattrape pas. C'est pourquoi une pioche supplémentaire tôt dans la partie vaut plus qu'une pioche supplémentaire tard : elle trouve un terrain à temps pour être joué.

**Domaine de validité :** H5 à H7. Les terrains qui produisent deux mana, les accélérations et les terrains qui arrivent engagés changent la relation entre terrains et mana. Ce sont des flux ajoutés au réseau du chapitre 5.

**Dans le code :** `effect_graph/line_odds.py` calcule exactement la probabilité d'avoir vu les pièces d'une ligne et le mana requis, ce qui est exact sans pioche supplémentaire d'après le théorème 2. `effect_graph/castability.py` simule le jeu d'un terrain par tour par Monte Carlo.

**Liens :** parents ← 2.2, 3.3 ; enfants → 6.3, 7 (le mulligan), 20.4 (le déni de ressources).

---

### 6.2 Les couleurs : le mana est un vecteur

**En bref.** Payer un coût coloré, c'est apparier chaque symbole à un terrain. Le théorème de Hall dit exactement quand c'est possible.

**Nature :** définition, puis un théorème.

**Énoncé (joueur) :** avoir 3 terrains ne suffit pas pour lancer un sort à {U}{U}{B} : il faut les bonnes couleurs.

**Représentation.** Un coût de mana est un vecteur de symboles : des symboles colorés (blanc, bleu, noir, rouge, vert) et une part générique. Chaque terrain produit une couleur parmi un **ensemble** : un terrain de base en produit une, un terrain double en produit deux. Payer un coût revient à **affecter** chaque symbole à un terrain distinct qui peut le produire.

C'est un **problème de couplage dans un graphe biparti**. D'un côté, on met les symboles du coût ; de l'autre, les terrains. On trace une arête quand un terrain peut produire le symbole. Un symbole générique est relié à tous les terrains. Payer, c'est trouver un **couplage** qui touche tous les symboles : chaque symbole reçoit son propre terrain.

**Théorème (condition de Hall pour le mana).** Un coût peut être payé avec un ensemble de terrains si et seulement si :

- le nombre de terrains est au moins égal au coût total ;
- pour tout ensemble de couleurs $C$, le nombre de terrains qui produisent au moins une couleur de $C$ est au moins égal au nombre de symboles du coût dont la couleur est dans $C$.

*Preuve.* C'est le théorème des mariages de Hall (Hall, 1935) appliqué au graphe biparti : un couplage qui touche tous les symboles existe si et seulement si tout ensemble de symboles a au moins autant de voisins que d'éléments. Si l'ensemble contient un symbole générique, son voisinage est l'ensemble de tous les terrains, et la condition se réduit à la première. Sinon, le voisinage d'un ensemble de symboles colorés ne dépend que de leurs couleurs, et la condition la plus forte pour un ensemble de couleurs $C$ s'obtient en prenant **tous** les symboles de ces couleurs. C'est la seconde condition. $\square$

**Exemple 1 : trois terrains, un sort à trois mana, et pourtant impossible.** J'ai une Île, une Plaine et un Watery Grave (bleu ou noir).

- Pour {1}{U}{B}, on vérifie les ensembles de couleurs. Pour $\{B\}$ : un terrain (Watery Grave) pour un symbole. Pour $\{U\}$ : deux terrains pour un symbole. Pour $\{U, B\}$ : deux terrains pour deux symboles. Il y a trois terrains pour un coût de trois. **Payable** : Watery Grave paie {B}, l'Île paie {U}, la Plaine paie {1}.
- Pour {U}{U}{B}, l'ensemble $\{U, B\}$ demande trois terrains qui produisent du bleu ou du noir, et je n'en ai que deux. **Impossible**, alors que j'ai trois terrains et que le sort coûte trois.

La condition de Hall dit **quel ensemble de couleurs bloque** : ici, il manque une source bleue ou noire, et la Plaine ne sert à rien.

**Exemple 2 : pourquoi un terrain double compte deux fois moins qu'on croit.** Avec Watery Grave et un Marais, le sort {U}{B} est payable, mais {U}{U} ne l'est pas : Watery Grave est une source bleue, mais une seule. Un terrain double augmente le nombre de couleurs couvertes, pas le nombre de symboles payables d'une couleur.

**Conséquence.** La question « puis-je lancer ce sort au tour $t$ ? » combine deux aléas : le nombre de terrains (6.1) et leurs couleurs (ce théorème). C'est la justification exacte des tables de sources de couleur de Frank Karsten, qui comptent combien de sources d'une couleur il faut pour lancer un sort à temps dans environ 90 % des parties.

**Comment on le calcule.** Avec cinq couleurs, il n'y a que $2^5 - 1 = 31$ ensembles $C$ à vérifier, ce qui est instantané. Pour des graphes plus grands, l'algorithme de Hopcroft et Karp (1973) trouve un couplage maximal en temps polynomial.

**Domaine de validité :** des terrains qui produisent un mana chacun. Les symboles hybrides et phyrexians, delve et convoke ajoutent des sources et des arêtes au graphe : c'est l'objet de 6.4. Les sources qui produisent plusieurs mana, comme un Sol Ring, demandent un **flot** dans un réseau plutôt qu'un couplage (Ford et Fulkerson, 1956) : chaque source a une capacité égale au nombre de mana qu'elle produit.

**Prédiction testable :** la probabilité de lancer un sort donné au tour $t$, calculée exactement avec la condition de Hall sur les terrains tirés, est égale à la fréquence simulée.

**Protocole :** comparer le calcul exact à des tirages simulés pour quelques bases de mana réelles.

**Statut :** théorème démontré, et condition vérifiée par force brute sur 3 000 cas aléatoires ; la comparaison sur des bases de mana réelles est à faire.

**Liens :** parents ← 6.1 ; enfants → 6.3, 7 (le mulligan), 18 (la valeur d'une carte).

---

### 6.3 La jouabilité : la probabilité de lancer la carte au tour t

**En bref.** Pour lancer une carte au tour $t$, il faut **la carte** et **le mana**. Les deux se calculent ensemble par une loi hypergéométrique à plusieurs classes de cartes.

**Nature :** théorème (calcul exact dans un modèle simple).

**Énoncé (joueur) :** une carte à un mana que j'ai dans ma main de départ, je la joue au tour 1. Une carte à trois mana, il me faut la carte **et** trois terrains. Quelles sont mes chances au tour 3 ?

**Modèle local.** On reprend le modèle de 6.1. La carte $c$ n'est pas un terrain ; elle a $k$ copies et un coût total $m \le t$ (on ignore les couleurs). La **jouabilité** de $c$ au tour $t$ est la probabilité de pouvoir la lancer à ce tour :

$$J_t(c) = P\big(\text{au moins une copie parmi les } n_t \text{ premières cartes, et } M_t \ge m\big).$$

**Théorème (jouabilité sans pioche supplémentaire).** Sous H5 à H7 :

$$J_t(c) = \sum_{v \ge m} P\big(V_t = v\big) \cdot \left[1 - \frac{\binom{N - K - k}{n_t - v}}{\binom{N - K}{n_t - v}}\right], \qquad V_t \sim \mathrm{Hyp}(N, K, n_t).$$

*Preuve.* D'après le théorème 2 de 6.1, $M_t \ge m$ équivaut à $V_t \ge m$. Sachant $V_t = v$, les $n_t - v$ autres cartes vues sont un tirage uniforme sans remise parmi les $N - K$ cartes qui ne sont pas des terrains, dont $k$ copies de $c$. La probabilité de n'en voir aucune est le rapport des coefficients binomiaux ; on prend le complément, et on somme sur $v$. $\square$

**Exemple.** Un deck de 60 cartes, 24 terrains, et 4 copies d'une carte à trois mana. Au tour 3 :

- en commençant, $J_3 = 35,8 \%$ ;
- en piochant, $J_3 = 43,2 \%$.

Une simulation de 200 000 parties donne 35,6 % et 43,1 %. Autrement dit, avec quatre copies, on lance sa carte à trois mana « dans les temps » un peu plus d'une fois sur trois. C'est l'une des raisons pour lesquelles les decks compétitifs jouent des cartes qui se ressemblent : huit cartes à trois mana qui font un travail proche ont une jouabilité bien plus haute que quatre.

**Avec de la pioche supplémentaire.** Le théorème 2 de 6.1 tombe, et il faut suivre la condition « à temps » du théorème 1 tour par tour. On le fait par **programmation dynamique** (Bellman, 1957) : on propage la loi de $V_u$ d'un tour au suivant, en retirant à chaque tour les valeurs qui violent $V_u \ge m - (t - u)$. La loi conditionnelle des terrains d'un tour sachant le passé reste hypergéométrique, parce que les cartes non vues forment un tirage uniforme du reste du deck :

$$V_{u+1} - V_u \mid V_u \sim \mathrm{Hyp}\big(N - n_u,\ K - V_u,\ n_{u+1} - n_u\big).$$

**De la jouabilité à l'activation.** Pour une carte à seuil, comme Moonshadow ou Dragon's Rage Channeler, ce qui compte est la probabilité de la lancer **et** de déclencher sa capacité à temps. Les deux événements ne sont pas indépendants : une main riche en terrains lance la carte plus sûrement, mais contient moins de cartes qui remplissent le cimetière. On calcule la probabilité jointe en ajoutant ces cartes comme une classe de plus dans la même loi hypergéométrique multivariée (chapitre 8).

**Domaine de validité :** H5 à H7, sans couleurs. Les couleurs s'ajoutent en séparant les terrains par couleur et en appliquant la condition de Hall (6.2). Les fetchlands et les cantrips changent le nombre de cartes vues et demandent la programmation dynamique ou une simulation.

**Prédiction testable :** dans les parties simulées sans cantrip ni accélération, la fréquence avec laquelle une carte est lançable au tour $t$ suit $J_t(c)$.

**Statut :** formule démontrée et vérifiée par Monte Carlo ; la comparaison sur des listes réelles est à faire.

**Dans le code :** `effect_graph/line_odds.py` calcule des probabilités exactes de lignes par une loi hypergéométrique multivariée sur les cartes vues au tour $T$, ce qui est exact sans pioche supplémentaire. `effect_graph/castability.py` simule le jeu d'un terrain par tour par Monte Carlo, ce qui couvre aussi les cas avec pioche supplémentaire.

**Liens :** parents ← 6.1, 6.2 ; enfants → 7 (le mulligan), 8 (les objectifs secondaires), 18.1, 18.2.

---

### 6.4 Payer autrement que par les terrains : delve, convoke, mana phyrexian

**En bref.** Les terrains ne sont pas la seule façon de payer. Delve paie avec le cimetière, convoke avec les créatures, le mana phyrexian avec la vie. Mathématiquement, ce sont de nouvelles sources dans le graphe de 6.2, et le théorème de Hall s'applique toujours.

**Nature :** représentation, un théorème et un exemple calculé.

**Énoncé (joueur) :** Treasure Cruise coûte huit mana, mais je le lance au tour 4 parce que mon cimetière paie le reste. Avec convoke, mes créatures paient. Avec Gitaxian Probe, je paie avec ma vie.

**Représentation : de nouvelles sources dans le graphe.** On reprend le graphe biparti de 6.2 : à gauche les symboles du coût, à droite les **sources** qui peuvent payer, et une arête quand une source peut payer un symbole. Chaque mécanique ajoute un type de source, avec ses propres arêtes (les règles de chacune sont celles de 3.5) :

| Mécanique | Nouvelle source | Elle peut payer | Elle disparaît comment |
|---|---|---|---|
| delve | chaque carte de mon cimetière | un symbole **générique** seulement | elle est exilée (3.3) |
| convoke | chaque créature dégagée que je contrôle | un symbole générique, ou un symbole d'une de ses couleurs | elle est engagée jusqu'à mon prochain tour |
| mana phyrexian | ma vie, par tranches de 2 points | seulement le symbole phyrexian, à la place de sa couleur | 2 points de vie par symbole |
| affinité, réductions de coût | aucune | — | elles **retirent** des symboles génériques du coût au lieu d'ajouter une source |

Une seule image couvre donc toutes ces façons de payer : un coût est payable s'il existe un **couplage** qui donne à chaque symbole sa propre source.

**Théorème (Hall avec delve).** Notons :

- $Q$ : la partie colorée du coût (la liste de ses symboles colorés) ;
- $q$ : le nombre de symboles génériques du coût ;
- $S$ : l'ensemble de mes terrains disponibles, $|S|$ leur nombre ;
- $y$ : le nombre de cartes dans mon cimetière.

Un sort avec delve est payable si et seulement si :

1. les terrains de $S$ peuvent payer à eux seuls la partie colorée $Q$ (condition de Hall de 6.2, appliquée à $Q$) ;
2. $|S| + y \ge |Q| + q$ : le nombre total de sources couvre le nombre total de symboles.

*Preuve.* Les cartes du cimetière ne sont reliées qu'aux symboles génériques. Un ensemble de symboles uniquement colorés n'a donc pour voisins que des terrains : la condition de Hall pour ces ensembles est la condition 1. Un ensemble qui contient un symbole générique a pour voisins **toutes** les sources, terrains et cartes du cimetière : la condition la plus forte est obtenue en prenant tous les symboles, c'est la condition 2. Le théorème de Hall (6.2) dit que ces deux familles de conditions suffisent. $\square$

**Convoke** n'a même pas besoin d'un nouveau théorème : une créature dégagée se comporte comme un terrain qui produit ses couleurs. Le théorème de 6.2 s'applique tel quel à l'ensemble « terrains et créatures dégagées ». Une conséquence de jeu : une créature engagée pour convoke ne peut plus attaquer ni bloquer ce tour-ci, ce qui donne à la source un **prix** (3.5).

**Choisir comment payer : un problème d'affectation.** Quand plusieurs couplages paient le coût, ils ne coûtent pas tous la même chose. Exiler une carte du cimetière peut casser le delirium (8.6) ; engager une créature lui retire son attaque ; payer 2 points de vie coûte le prix de la vie (11.3). Si l'on donne à chaque source un prix fictif (5.2), payer au mieux revient à chercher le couplage de **coût minimal**. C'est le **problème d'affectation**, que la méthode hongroise résout exactement en temps polynomial (Kuhn, 1955). C'est la forme précise de la proposition « payer au moindre prix » de 3.5.

**Exemple : quand lance-t-on Treasure Cruise ?** Un deck jouet de 60 cartes contient 20 terrains, 36 sorts à un mana qui piochent une carte (des *cantrips*, qui vont au cimetière après résolution) et 4 Treasure Cruise. Treasure Cruise coûte {7}{U} avec delve. Tous les terrains produisent du bleu. La politique : jouer un terrain, puis lancer Treasure Cruise dès que c'est possible, sinon lancer un cantrip et recommencer. On compte la probabilité d'avoir lancé un Treasure Cruise au plus tard au tour $t$, en commençant, sur 100 000 mélanges :

| Tour $t$ | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|
| sans delve (il faut 8 terrains) | 0 % | 0 % | 0 % | 0 % | 0 % | 74,0 % |
| avec delve | 0 % | 66,1 % | 82,8 % | 90,5 % | 94,7 % | 96,9 % |
| avec delve, et 8 des 20 terrains sont des fetchlands | 29,4 % | 71,1 % | 84,7 % | 92,7 % | 96,8 % | 98,6 % |

Delve transforme une carte de fin de partie en carte du tour 4. Au tour 3, c'est impossible sans fetchland : même en lançant un cantrip à chaque mana, on n'a que 5 cartes au cimetière et 1 mana libre, soit 6 sources pour 8 symboles. Le fetchland, qui va au cimetière dès qu'on l'utilise, est la source qui manquait. C'est le théorème en action : la condition 2 compte les terrains **et** le cimetière.

Voici une séquence qui lance Treasure Cruise au tour 3, avec trois fetchlands et deux cantrips :

| Tour | Ce que je fais | Cimetière à la fin du tour | Terrains en jeu |
|---|---|---|---|
| 1 | fetchland (il va au cimetière, j'en tire un terrain de base), puis un cantrip avec ce mana | 2 (le fetchland, le cantrip) | 1 |
| 2 | fetchland, puis un cantrip | 4 | 2 |
| 3 | fetchland, puis Treasure Cruise : 3 mana des terrains, dont le {U}, et 5 cartes exilées du cimetière | 5 au moment de payer | 3 |

On a bien $3 + 5 = 8$ sources pour les 8 symboles de {7}{U}. Le calcul « 3 fetchlands au cimetière et 3 terrains en jeu, soit 6 » oublie les **cantrips** lancés aux tours 1 et 2 : ils sont allés au cimetière eux aussi. Les 29,4 % sont la probabilité d'avoir, au tour 3, Treasure Cruise en main **et** assez de fetchlands et de cantrips pour une séquence de ce genre.

**Domaine de validité :** des sources qui paient un symbole chacune. Les sources qui paient plusieurs symboles (un Sol Ring) demandent un flot (6.2). Le modèle suppose aussi que le cimetière ne sert qu'à delve ; s'il sert aussi à autre chose (delirium, Moonshadow, flashback), le choix de ce qu'on exile est un vrai problème d'affectation à prix différents, et parfois un conflit d'objectifs (8.6).

**Statut :** théorème démontré ; exemple calculé par simulation.

**Liens :** parents ← 3.5 (les coûts comme taux de conversion), 6.2 ; enfants → 6.3 (la jouabilité), 8.6 (delve contre delirium), 9.3 (les pierres de mana comme moteurs).

---

## Ce qui existe

- **La loi hypergéométrique** est le premier outil des joueurs pour construire une base de mana. Frank Karsten l'a popularisée dans une série d'articles qui donnent le nombre de terrains et de sources de couleur recommandé selon le coût des sorts (Karsten, 2017). Ces tables sont le précédent direct de ce chapitre.
- **Le théorème de Hall** (1935) et les algorithmes de couplage (Hopcroft et Karp, 1973) sont des classiques de la théorie des graphes. À notre connaissance, leur application explicite au paiement du mana n'est pas publiée, mais elle est immédiate.
- **Le problème d'affectation** et sa méthode hongroise (Kuhn, 1955) sont des classiques de l'optimisation combinatoire ; les joueurs comptent le cimetière pour delve à la main, sans le relier au couplage.
- **Ce que ce chapitre ajoute :** la preuve que le calcul hypergéométrique est exact sans pioche supplémentaire (théorème 2 de 6.1), la condition exacte « à temps » quand il y en a (théorème 1), la jouabilité d'une carte précise, et une seule représentation pour toutes les façons de payer (6.4).

## Ce qui casse au niveau suivant

Tout ce chapitre suppose que l'adversaire ne touche pas à mes terrains. Un Wasteland, une Stone Rain ou une défausse change les terrains disponibles après coup, et le calcul ne porte plus seulement sur le mélange : il porte aussi sur les choix de l'adversaire. Le déni de ressources est traité en 20.4. De même, savoir que je peux lancer ma carte au tour 3 ne dit pas si c'est une bonne idée de la lancer : il faut savoir ce qu'elle fait contre ce que fait l'adversaire, ce qui demande les niveaux 2 et 3.

## À ta table

1. **Compte tes terrains avec la loi hypergéométrique, sans scrupule.** Sans pioche supplémentaire, c'est exact. Avec 24 terrains sur 60, tu as environ 79 % de chances d'avoir trois terrains au tour 3 en commençant, et 86 % en piochant.
2. **Une pioche supplémentaire tôt vaut plus qu'une tard.** Elle trouve des terrains qui seront joués à temps ; plus tard, elle en trouve qui attendront en main.
3. **Compte les sources par couleur, pas les terrains.** Un sort à {U}{U}{B} demande trois sources de bleu ou de noir, dont deux de bleu. La condition de Hall te dit quel ensemble de couleurs te bloque.
4. **Ton cimetière et tes créatures sont du mana.** Avec delve, compte terrains plus cimetière ; avec convoke, terrains plus créatures dégagées. Et choisis ce que tu exiles ou engages en pensant à ce que ça te coûte ailleurs.

## Références du chapitre

- Bellman, R. (1957). *Dynamic Programming*. Princeton University Press.
- Feller, W. (1968). *An Introduction to Probability Theory and Its Applications*, Vol. 1 (3e éd.). Wiley.
- Ford, L. R., & Fulkerson, D. R. (1956). *Maximal flow through a network*. Canadian Journal of Mathematics 8, 399–404.
- Hall, P. (1935). *On representatives of subsets*. Journal of the London Mathematical Society 10(1), 26–30.
- Hopcroft, J. E., & Karp, R. M. (1973). *An n^5/2 algorithm for maximum matchings in bipartite graphs*. SIAM Journal on Computing 2(4), 225–231.
- Kuhn, H. W. (1955). *The Hungarian method for the assignment problem*. Naval Research Logistics Quarterly 2(1–2), 83–97.
- Karsten, F. (2017). *How Many Lands Do You Need to Consistently Hit Your Land Drops?* ChannelFireball, 30 mai 2017.
- Wizards of the Coast. *Magic: The Gathering Comprehensive Rules*, règles 103.8a et 305.2.
