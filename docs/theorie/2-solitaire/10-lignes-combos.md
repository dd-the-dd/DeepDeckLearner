# 10. Les lignes et les combos

Un joueur dit « j'ai la ligne » quand il voit une suite de coups qui gagne, ou qui installe son plan : « je joue la fetchland, je cherche l'Île, je lance Brainstorm, et si je trouve le deuxième morceau, je gagne ». Ce chapitre donne à cette idée un statut mathématique. Une ligne est un **chemin** dans le graphe des états de la partie (5.1). La meilleure ligne n'est pas la plus courte, mais la plus **probable**. Avec un petit changement d'unité, le **coût de risque**, elle devient un **plus court chemin**, et l'algorithme A\*, celui qu'utilisent les GPS, la trouve. Le chapitre traite ensuite les combos infinis, qu'on reconnaît comme des boucles dans un réseau de Petri, et la pile de Doomsday, un vrai problème de planification sous incertitude.

> **Hypothèses.** Celles du niveau 1 (chapitre 6) : pas d'adversaire, un seul hasard (le mélange), un but simple : atteindre un état gagnant. On ajoute :
>
> - **H14.** Chaque étape d'une ligne réussit avec une probabilité connue, indépendamment des autres étapes une fois l'état connu.
> - **H15.** L'adversaire ne répond pas. La résilience d'une ligne face à ses réponses est traitée en 15.6, et ce qu'A\* ne sait pas faire contre un adversaire en 19.7.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| une ligne | un chemin dans un graphe d'états ; un plan | recherche heuristique, planification | Hart, Nilsson et Raphael (1968) |
| la ligne la plus probable | le plus court chemin pour le coût $-\log(1 - q)$ | optimisation combinatoire | notre dérivation, d'après Kushmerick, Hanks et Weld (1995) |
| « il me manque une pièce » | une heuristique admissible | recherche heuristique | Hart, Nilsson et Raphael (1968) ; Pearl (1984) |
| un combo infini | un T-invariant à bilan positif | réseaux de Petri | Murata (1989) ; 5.1 |
| la résilience d'une ligne | une coupe minimale entre le départ et le but | théorie des graphes | Menger (1927) |
| la pile de Doomsday | un plan contingent ; une contrainte de non-anticipation | planification sous incertitude, optimisation stochastique | Kaelbling, Littman et Cassandra (1998) ; Rockafellar et Wets (1991) |
| jouer autour d'une réponse adverse | un arbre à nœuds de hasard et de choix adverse | théorie des jeux | Ballard (1983) ; Zinkevich et al. (2007) |
| « qui gagne ? » n'a pas toujours de réponse | l'indécidabilité | théorie de la calculabilité | Churchill, Biderman et Herrick (2019) |

---

### 10.1 Une ligne, et son coût de risque

**En bref.** Une ligne est une suite de coups qui mène à la victoire. La meilleure n'est pas la plus courte, mais celle qui a le moins de chances de rater.

**Nature :** définition, puis un théorème.

**Énoncé (joueur) :** une ligne, c'est « je joue ceci, puis cela, et je gagne ». La meilleure ligne n'est pas la plus courte : c'est celle qui a le moins de chances de rater.

**Modèle local.** On reprend le réseau de Petri de la partie (5.1). Un **état** $s$ est un marquage ; un **coup** $a$ est le tir d'une transition. Un **objectif** est un ensemble d'états $G$, par exemple « l'adversaire a perdu » ou « Marit Lage est en jeu ». Une **ligne** est une suite de coups

$$\lambda = (a_1, a_2, \dots, a_n)$$

qui mène de l'état courant $s_0$ à un état de $G$.

Certaines étapes ne réussissent qu'avec une probabilité : piocher la pièce manquante, ne pas être contré, résoudre un déclencheur. On note $q_w$ la **probabilité d'échec de l'étape** $w$, **conditionnelle** à l'état atteint par les étapes précédentes. Par la règle de chaîne, la probabilité que la ligne aille au bout est

$$P(\lambda) = \prod_{w=1}^{n} (1 - q_w).$$

**Définition (coût de risque).** Le coût d'une étape est $c_w = -\log(1 - q_w)$, et le coût d'une ligne partielle est

$$g(\lambda) = \sum_{w} -\log(1 - q_w) = -\log P(\lambda).$$

**Théorème (la ligne la plus probable est un plus court chemin).** Parmi les lignes de $s_0$ vers $G$, maximiser $P(\lambda)$ revient à minimiser $g(\lambda)$. De plus, chaque coût est positif ou nul, et il est nul si et seulement si l'étape est certaine.

*Preuve.* La fonction $x \mapsto -\log x$ est strictement décroissante sur $]0, 1]$, donc $\arg\max P = \arg\min (-\log P)$. Le logarithme transforme le produit en somme. Enfin $0 \le q_w < 1$ donne $c_w = -\log(1 - q_w) \ge 0$. $\square$

**Pourquoi c'est la bonne transformation.** Les algorithmes de plus court chemin, Dijkstra et A\*, demandent un coût **additif** le long du chemin et **positif ou nul** sur chaque arc. La probabilité d'une ligne est multiplicative ; son logarithme négatif est additif et positif. Le coût de risque est donc ce qui permet d'appliquer A\* sans rien changer à l'algorithme. Le même logarithme sert à trouver la suite d'états la plus probable dans un modèle de Markov caché. En planification, chercher le plan qui atteint le but avec la plus forte probabilité est le problème que pose Kushmerick, Hanks et Weld (1995) ; la forme additive est **notre dérivation** pour Magic. Elle a été vérifiée numériquement : sur des graphes aléatoires, A\* avec ce coût retrouve toujours la probabilité maximale calculée par énumération de tous les chemins.

**A\*.** L'algorithme A\* (Hart, Nilsson et Raphael, 1968) développe d'abord le nœud de plus petite priorité

$$f(s) = g(s) + h(s),$$

où $g(s)$ est le coût de risque déjà payé et $h(s)$ une **estimation** du coût restant. Si $h$ ne surestime jamais le coût restant (elle est **admissible**), la première ligne complète qu'A\* sort est optimale. En Magic, une heuristique admissible naturelle est le risque de la **dernière étape obligatoire**. Par exemple, s'il manque une pièce, le risque de ne pas la piocher d'ici l'horizon est un minorant du risque restant, parce que toute ligne complète doit au moins la piocher.

**Lecture joueur.** Une étape certaine, comme jouer un terrain qu'on a en main, ne coûte rien. Une étape qui rate une fois sur deux coûte $\log 2$. Deux étapes à 70 % de réussite chacune coûtent plus qu'une seule à 50 %, parce que $0{,}7^2 = 0{,}49 < 0{,}5$. Le coût de risque rend ce calcul additif, comme une distance.

**Exemple : la ligne la plus longue peut être la plus sûre.** Deux lignes mènent à la victoire.

- La ligne A a trois étapes qui réussissent chacune à 90 %. Son coût de risque est $3 \times (-\log 0{,}9) = 0{,}316$, et sa probabilité $0{,}9^3 = 72,9 \%$.
- La ligne B a deux étapes, à 80 % et à 85 %. Son coût est $-\log 0{,}8 - \log 0{,}85 = 0{,}386$, et sa probabilité $68 \%$.

La ligne A est plus longue, mais plus sûre. Le coût de risque le dit tout de suite, comme une distance : A est « plus courte » que B.

**Représentation : le graphe des états.** On peut dessiner la recherche de ligne comme une carte routière. Chaque état de la partie est une ville, chaque coup une route, et chaque route a une longueur égale à son coût de risque. Chercher la ligne la plus probable, c'est chercher l'itinéraire le plus court sur cette carte. L'**heuristique** d'A\* est une estimation optimiste de la distance restante, comme la distance à vol d'oiseau pour un GPS : « il me manque encore une pièce, qui coûte au moins tant ».

**Domaine de validité.**
- Les $q_w$ doivent être **conditionnels** à l'état atteint. Les pioches se font sans remise : la probabilité de piocher la deuxième pièce dépend de la première. Le théorème reste exact si l'état du nœud contient tout ce qui conditionne la suite (la propriété de Markov). Si l'on prend des $q_w$ indépendants par commodité, le produit devient une approximation.
- Les $q_w$ doivent venir du **hasard** (le mélange) et pas d'un **adversaire qui choisit**. Un adversaire qui contre la pièce la plus importante ne tire pas au hasard. Ce cas sort du modèle (19.7).

**Dans le code :** `effect_graph/lines.py` (`LineSearch`) cherche les lignes d'un deck par une recherche best-first. Le nœud y est une ligne partielle : l'objectif, les groupes de pièces choisis et les exigences encore ouvertes. Sa priorité est une **borne supérieure** de sa valeur, l'impact de la menace fois la probabilité moyenne d'être en ligne d'ici l'horizon, car ajouter une pièce ou du mana ne peut que faire baisser la probabilité. C'est le même argument d'admissibilité, écrit sur la valeur plutôt que sur le coût. Les nœuds dont la borne passe sous un seuil sont élagués, avec leur raison. Les probabilités viennent de `effect_graph/line_odds.py` : une loi **hypergéométrique multivariée** exacte sur les classes de pièces et de terrains, calculée par programmation dynamique, avec un Monte Carlo de contrôle (Feller, 1968). `effect_graph/lethal.py` transforme ensuite une ligne en tour de mort : déployer une menace installe une horloge, ce n'est pas encore gagner (chapitre 11).

**Liens :** parents ← 5.1 (l'accessibilité), 11 (l'horloge) ; enfants → 15.6, 10.3, 7.4.

---

### 10.2 Combos infinis, déterministes et probabilistes

**En bref.** Un combo infini est une boucle qui revient au même état avec un surplus. Certains combos gagnent dès qu'ils sont assemblés, d'autres doivent encore bien piocher.

**Nature :** définitions.

**Énoncé (joueur) :** certains combos gagnent dès qu'ils sont assemblés ; d'autres doivent encore « bien piocher ». Et certains se répètent à l'infini.

**Le combo infini.** On reprend la définition de 5.1 : un combo infini est une suite de tirs $x \ge 0$ qui ramène au même marquage toutes les places qui la **conditionnent** (les permanents, les droits), avec un **bilan strictement positif** sur au moins une autre place. Avec $C$ la matrice d'incidence du réseau, restreinte aux places conditionnantes $P_c$, et $C_{\bar c}$ le reste :

$$C_{P_c}\, x = 0 \quad \text{et} \quad C_{\bar c}\, x \ge 0, \quad C_{\bar c}\, x \ne 0.$$

La première condition fait de $x$ un **T-invariant** de la partie conditionnante (Murata, 1989) ; la seconde donne le surplus. Le combo se répète autant de fois que le joueur veut, en annonçant un nombre fini d'itérations (les règles de raccourcis des CR), et le surplus est non borné.

**Exemple.** Splinter Twin sur Pestermite : la créature enchantée s'engage pour créer une copie avec la célérité, la copie la dégage en arrivant. Le champ de bataille revient à son marquage de départ, plus un attaquant avec la célérité. Le surplus est sur la place « attaquants », et il est non borné.

**Combo déterministe, combo probabiliste.** Soit $A$ l'événement « les pièces sont assemblées et la mise en route commence ».

- Un combo est **déterministe** si $P(\text{gagner} \mid A) = 1$ en l'absence d'interaction. Splinter Twin, ou la pile de Doomsday une fois résolue (10.3), sont déterministes : tout est connu, il reste seulement à résoudre.
- Il est **probabiliste** si $P(\text{gagner} \mid A) < 1$ même sans interaction. C'est le cas d'un deck Storm qui enchaîne rituels et pioches : chaque pioche est un tirage, et la chaîne peut s'arrêter faute de mana ou de pièce. Le coût de risque de 10.1 s'applique alors **à l'intérieur** du combo.

La probabilité de gagner par le combo se décompose donc en deux facteurs :

$$P(\text{gagner par le combo}) = P(A) \cdot P(\text{gagner} \mid A).$$

Le premier facteur est la loi d'assemblage, hypergéométrique (10.1). Le second vaut 1 pour un combo déterministe. Toute la difficulté d'un combo probabiliste est dans le second facteur, et toute celle d'un combo déterministe est dans le premier.

**Domaine de validité :** ces définitions supposent un adversaire passif. L'interaction modifie les deux facteurs ; c'est l'objet de 15.6.

**Dans le code :** `effect_graph/loops.py` (`LoopFinder`) cherche les combos infinis par un parcours en largeur dans un état abstrait (zones, engagé ou non, mana flottant, gain accumulé), avec au plus quelques pièces et quelques actions par itération. Une boucle est trouvée quand on revient au départ avec au moins le mana de départ et un gain positif. Tout est lu dans l'IR, jamais dans les noms. Les approximations sont écrites dans le module : l'adversaire ne répond pas, les couleurs de mana sont ignorées.

**Liens :** parents ← 5.1 ; enfants → 15.6, 10.3.

---

### 10.3 La pile de Doomsday : planifier sous incertitude

**En bref.** Après Doomsday, il faut construire la bonne pile de cinq cartes. C'est un problème de planification sous incertitude, qui dépend de l'adversaire.

**Nature :** définition d'un problème, puis une hypothèse.

**Énoncé (joueur) :** Doomsday ne gagne pas tout seul. Il faut construire la bonne pile de cinq cartes, et la bonne pile dépend de l'adversaire, de mon mana, de ma vie et de ce que j'ai en main.

**Les règles en jeu.** Doomsday cherche cinq cartes dans la bibliothèque et le cimetière, exile le reste, met les cinq cartes au-dessus de la bibliothèque dans l'ordre choisi, et fait perdre la moitié de ses points de vie, arrondie au supérieur. Thassa's Oracle, en arrivant, regarde les $X$ cartes du dessus, où $X$ est la dévotion au bleu, et fait gagner si $X$ est au moins égal au nombre de cartes de la bibliothèque. L'Oracle compte lui-même pour 2 dans la dévotion. Il gagne donc dès que la bibliothèque a au plus 2 cartes quand son déclencheur se résout. C'est le seuil $\ell \le \mathrm{dév}$ du prix négatif de la bibliothèque (5.3).

**Le problème.** Après Doomsday, $\ell = 5$. Il faut :
1. retirer des cartes de la bibliothèque, en piochant, jusqu'à $\ell \le 2$ ;
2. avoir l'Oracle en main au bon moment, avec $\{U\}\{U\}$ ;
3. survivre aux réponses adverses.

**Plusieurs piles, selon l'adversaire.** La pile est un **plan**, et son meilleur choix dépend de l'état :
- **une pile qui gagne dans le tour**, quand on a encore du mana et des pioches gratuites (des cycles). Elle est exposée aux contres pendant le tour, mais ne laisse aucun tour à l'adversaire ;
- **une pile avec un terrain**, par exemple Cavern of Souls, qui rend l'Oracle impossible à contrer. Un guide de joueurs donne cette pile parmi les plus simples : Consider, Deep Analysis, Lion's Eye Diamond, Cavern of Souls et Thassa's Oracle (Gabriel, 2023, cité comme précédent) ;
- **une pile qui passe le tour**, qui gagne avec la pioche naturelle du tour suivant. Elle demande moins de mana ce tour-ci, mais laisse un tour entier à l'adversaire, avec la moitié de ses points de vie en moins ;
- **des contraintes de ressources** : une pioche payée en vie, comme Gitaxian Probe, coûte des points de vie juste après que Doomsday a divisé la vie par deux. Contre un deck de burn, ce prix devient grand (11.3). Gabriel (2023) signale aussi ce risque contre le burn et contre Delver.

**Modèle local : une recherche paresseuse avec coût de risque.** Énumérer toutes les piles est coûteux : avec $k$ cartes candidates distinctes, il y a $k!/(k-5)!$ piles ordonnées. Mais la plupart des cartes d'une pile ne sont **jamais atteintes**, ou n'importent que par leur nombre. On cherche donc la pile **paresseusement** :
- un nœud est l'état de la ligne après Doomsday : la main, le mana, la vie, $\ell$, et le **préfixe** de la pile déjà fixé ;
- on ne fixe la carte suivante de la pile qu'au moment où la ligne la pioche. Les cases jamais atteintes restent libres ;
- chaque étape a un coût de risque $-\log(1 - q_w)$ (10.1), où $q_w$ est la probabilité qu'une réponse adverse arrête cette étape, sous la croyance $b$ sur sa main (chapitre 19) ;
- A\* sort la pile de plus faible risque.

La paresse est un gain de calcul, pas une tricherie sur les règles. La pile se fixe en entier à la résolution de Doomsday, avant ce que l'adversaire fera ensuite. Un préfixe fixé « au moment de la pioche » doit donc être **le même dans toutes les branches** où la ligne atteint cette carte, quelle que soit la réponse adverse. C'est la **contrainte de non-anticipation** de l'optimisation stochastique (Rockafellar et Wets, 1991) : une décision ne peut dépendre que de l'information disponible quand on la prend. La pile peut dépendre de tout ce qu'on sait à la résolution de Doomsday : la main, le mana ouvert de l'adversaire, les cartes qu'il a montrées. Elle ne peut pas dépendre du contre qu'il lancera ensuite.

**Le cadre général.** C'est un problème de **planification sous incertitude** :
- l'état n'est connu qu'à travers une croyance, la main adverse ;
- le résultat des actions est aléatoire, les réponses adverses ;
- le plan doit être **contingent** : « si l'adversaire contre le cantrip, alors… ».

Le cadre formel est le **processus de décision markovien partiellement observable** (POMDP ; Kaelbling, Littman et Cassandra, 1998). Une politique y est une fonction de la croyance, et non de l'état. Quand on traite les réponses adverses comme du hasard tiré de $b$, un plan contingent est un graphe ET-OU : les branches de hasard sont des nœuds ET, les choix du joueur des nœuds OU. Les algorithmes AO\* et LAO\* (Hansen et Zilberstein, 2001) généralisent A\* à ces graphes.

**Prédiction testable :** la pile choisie par la recherche change avec l'adversaire. Contre un deck sans contre, elle est la pile la moins chère en mana ; contre un deck à contres, elle contient plus souvent une protection (un terrain comme Cavern, un contre pour le contre) ; contre le burn, elle évite les pioches payées en vie. Et la pile choisie selon l'adversaire bat, en parties appariées, la meilleure pile fixe.

**Protocole :** sur un même état après Doomsday, rejouer $n$ parties appariées par adversaire, avec la pile adaptée et avec la meilleure pile fixe ; comparer les taux de victoire par bootstrap (Efron, 1979).

**Statut :** à mesurer. La recherche paresseuse de la pile n'est pas encore écrite.

**Dans le code :** `effect_graph/lines.py` (`LineSearch.library_lines`) trouve déjà la ligne de victoire « bibliothèque petite » à partir de l'IR. Il lit le seuil de victoire de l'Oracle (l'axe `win`, $\ell \le$ dévotion), la carte qui laisse $N$ cartes dans la bibliothèque (`factors.library_setter`) et les cartes de pioche nette. La ligne demande Doomsday, le mana de l'Oracle et, si $N$ dépasse le seuil, une pioche en main pour commencer à piocher la pile. Le contenu exact de la pile, et son choix selon l'adversaire, sont le pas suivant.

**Liens :** parents ← 5.3 (le prix négatif de la bibliothèque), 11.3 (le prix de la vie), 19 (la croyance), 10.1, 15.6 ; enfant → 19.7.

---

## Ce qui existe

- **A\*** (Hart, Nilsson et Raphael, 1968) et la planification probabiliste (Kushmerick, Hanks et Weld, 1995) sont des piliers de l'intelligence artificielle. Le coût $-\log(1-q)$ est classique pour trouver la suite la plus probable dans un modèle de Markov caché ; son usage pour les lignes de Magic est notre dérivation.
- **Les réseaux de Petri** (Murata, 1989) et leurs invariants servent depuis longtemps à analyser des systèmes concurrents et des économies de jeux (Araújo et Roque, 2009). Ici, ils reconnaissent les combos infinis.
- **Chez les joueurs,** la pile de Doomsday fait l'objet de guides détaillés, écrits à la main pour chaque situation. La recherche automatique de la pile adaptée à l'adversaire n'est pas publiée à notre connaissance.

## Ce qui casse au niveau suivant

Une ligne est un plan contre un adversaire passif. Dès que l'adversaire peut contrer une étape, la ligne la plus probable n'est plus la meilleure : il faut la ligne la plus **résistante**, celle qu'aucune réponse ne coupe facilement (15.6). Et dès que sa main est cachée, il faut jouer **autour** de réponses qu'on ne voit pas, ce qu'A\* ne sait pas faire (19.7). Enfin, la question « cette ligne gagne-t-elle ? » n'a pas toujours de réponse calculable (22.1).

## À ta table

1. **Multiplie les probabilités de tes étapes, ne les compte pas.** Trois étapes à 90 % (73 %) battent deux étapes à 80 % et 85 % (68 %).
2. **Joue d'abord les étapes certaines et les étapes qui informent.** Une étape certaine ne coûte rien ; une étape qui révèle de l'information (un Brainstorm) peut changer la ligne à suivre.
3. **Un combo infini est une boucle qui revient à son point de départ avec un gain.** Si tu peux l'écrire ainsi, tu peux le répéter autant que tu veux.

## Références du chapitre

Littérature académique :
- Ballard, B. W. (1983). *The \*-minimax search procedure for trees containing chance nodes*. Artificial Intelligence 21(3), 327–350. DOI 10.1016/S0004-3702(83)80015-0.
- Biderman, S. (2020). *Magic: the Gathering is as hard as arithmetic*. arXiv:2003.05119.
- Browne, C. B., Powley, E., Whitehouse, D., Lucas, S. M., Cowling, P. I., Rohlfshagen, P., Tavener, S., Perez, D., Samothrakis, S., & Colton, S. (2012). *A survey of Monte Carlo tree search methods*. IEEE Transactions on Computational Intelligence and AI in Games 4(1), 1–43.
- Brown, N., Bakhtin, A., Lerer, A., & Gong, Q. (2020). *Combining deep reinforcement learning and search for imperfect-information games*. NeurIPS 2020.
- Bylander, T. (1994). *The computational complexity of propositional STRIPS planning*. Artificial Intelligence 69(1–2), 165–204.
- Chatterjee, K., & Ibsen-Jensen, R. (2016). *The complexity of deciding legality of a single step of Magic: The Gathering*. ECAI 2016, Frontiers in Artificial Intelligence and Applications 285, 1432–1439. IOS Press. DOI 10.3233/978-1-61499-672-9-1432.
- Churchill, A., Biderman, S., & Herrick, A. (2019). *Magic: The Gathering is Turing complete*. arXiv:1904.09828.
- Cowling, P. I., Powley, E. J., & Whitehouse, D. (2012). *Information set Monte Carlo tree search*. IEEE Transactions on Computational Intelligence and AI in Games 4(2), 120–143.
- Cowling, P. I., Ward, C. D., & Powley, E. J. (2012). *Ensemble determinization in Monte Carlo tree search for the imperfect information card game Magic: The Gathering*. IEEE Transactions on Computational Intelligence and AI in Games 4(4), 241–257.
- Efron, B. (1979). *Bootstrap methods: Another look at the jackknife*. Annals of Statistics 7(1), 1–26.
- Feller, W. (1968). *An Introduction to Probability Theory and Its Applications*, Vol. 1 (3e éd.). Wiley.
- Hansen, E. A., & Zilberstein, S. (2001). *LAO\*: A heuristic search algorithm that finds solutions with loops*. Artificial Intelligence 129(1–2), 35–62. DOI 10.1016/S0004-3702(01)00106-0.
- Hart, P. E., Nilsson, N. J., & Raphael, B. (1968). *A formal basis for the heuristic determination of minimum cost paths*. IEEE Transactions on Systems Science and Cybernetics 4(2), 100–107.
- Kaelbling, L. P., Littman, M. L., & Cassandra, A. R. (1998). *Planning and acting in partially observable stochastic domains*. Artificial Intelligence 101(1–2), 99–134.
- Kocsis, L., & Szepesvári, C. (2006). *Bandit based Monte-Carlo planning*. ECML 2006, Lecture Notes in Computer Science 4212, 282–293. Springer.
- Kushmerick, N., Hanks, S., & Weld, D. S. (1995). *An algorithm for probabilistic planning*. Artificial Intelligence 76(1–2), 239–286. DOI 10.1016/0004-3702(94)00087-H.
- Madani, O., Hanks, S., & Condon, A. (2003). *On the undecidability of probabilistic planning and related stochastic optimization problems*. Artificial Intelligence 147(1–2), 5–34. DOI 10.1016/S0004-3702(02)00378-8.
- Menger, K. (1927). *Zur allgemeinen Kurventheorie*. Fundamenta Mathematicae 10, 96–115.
- Murata, T. (1989). *Petri nets: Properties, analysis and applications*. Proceedings of the IEEE 77(4), 541–580.
- Papadimitriou, C. H., & Tsitsiklis, J. N. (1987). *The complexity of Markov decision processes*. Mathematics of Operations Research 12(3), 441–450.
- Pearl, J. (1984). *Heuristics: Intelligent Search Strategies for Computer Problem Solving*. Addison-Wesley.
- Rockafellar, R. T., & Wets, R. J.-B. (1991). *Scenarios and policy aggregation in optimization under uncertainty*. Mathematics of Operations Research 16(1), 119–147.
- Schmid, M. et al. (2023). *Student of Games: A unified learning algorithm for both perfect and imperfect information games*. Science Advances 9(46).
- Silver, D. et al. (2016). *Mastering the game of Go with deep neural networks and tree search*. Nature 529, 484–489.
- Zinkevich, M., Johanson, M., Bowling, M., & Piccione, C. (2007). *Regret minimization in games with incomplete information*. NeurIPS 2007.

Règles :
- Wizards of the Coast. *Magic: The Gathering Comprehensive Rules*, version en vigueur au 6 novembre 2026 (règles de raccourcis et de boucles).

Littérature de joueurs (citée comme précédent) :
- Gabriel (« Raj ») (2023). *Doomsday: Legacy deck tech and sideboard guide*. Cardsrealm, 17 janvier 2023. https://mtg.cardsrealm.com/en-us/articles/doomsday-legacy-deck-tech-and-sideboard-guide
- Araújo, M., & Roque, L. (2009). *Modeling games with Petri nets*. DiGRA 2009.
