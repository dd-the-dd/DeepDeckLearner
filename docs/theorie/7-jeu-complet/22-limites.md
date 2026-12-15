# 22. Les limites du calcul et des statistiques

Dimanche, fin de tournoi. Ton deck a gagné 56 % de ses parties sur les trois derniers mois, d'après un site de statistiques. Tu l'inscris. Tu perds trois rondes contre un deck que personne ne jouait il y a un mois, et que tout le monde joue maintenant, précisément parce qu'il bat le tien. Les 56 % n'étaient pas faux : ils mesuraient un monde qui n'existe plus. Au niveau 1, tout se calculait exactement. À chaque niveau, une hypothèse est tombée, et avec elle une partie des outils. Ce chapitre fait le bilan au sommet de l'échelle : pourquoi aucune recherche ne résout Magic, ce qu'on calcule encore à chaque niveau, et, **exemples calculés à l'appui**, à partir d'où les méthodes statistiques classiques cessent de suffire : trop de dimensions, un monde qui bouge, un adversaire qui réagit à ce qu'on mesure, des événements trop rares, et personne pour donner la bonne réponse.

> **Hypothèses.** Aucune. Ce chapitre retire aussi l'hypothèse de méthode H47 du chapitre 22 (des parties échangeables, tirées d'une loi fixe) et regarde ce qui se passe sans elle.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| « personne ne peut calculer qui gagne » | indécidabilité ; classes de complexité | informatique théorique | Churchill, Biderman et Herrick (2019) |
| « combien de parties pour être sûr » | taille d'échantillon, puissance d'un test | statistique | 23.2 |
| les synergies à trois, quatre cartes | malédiction de la dimension ; interactions d'ordre élevé | statistique, programmation dynamique | Bellman (1957) |
| le méta qui bouge | non-stationnarité ; glissement de la loi des données | apprentissage statistique | Quiñonero-Candela et al. (2009) |
| « dès qu'on le sait, ça ne marche plus » | loi de Goodhart ; exploitabilité | économie, théorie des jeux | Goodhart (1975) ; Strathern (1997) |
| la main parfaite, la combo au tour 1 | événement rare ; échantillonnage préférentiel | Monte Carlo | Kahn et Marshall (1953) ; Owen (2013) |
| « personne ne connaît la vraie valeur » | règles de score propres ; borne d'exploitabilité | statistique, théorie des jeux | Brier (1950) ; Lisý et Bowling (2017) |
| s'entraîner contre soi-même | autojeu ; jeu fictif | apprentissage, théorie des jeux | Robinson (1951) ; Silver et al. (2018) |

---

### 22.1 La complexité : pourquoi aucune recherche ne résout Magic

**En bref.** Il n'existe aucun programme qui dise toujours qui gagne. Et même dans les positions ordinaires, l'arbre des possibles est trop grand pour être parcouru.

**Nature :** théorèmes cités.

**Énoncé (joueur) :** il existe des positions où personne, ni humain ni ordinateur, ne peut calculer qui gagne.

**Les résultats.**
- **Indécidabilité.** Churchill, Biderman et Herrick (2019) plongent une machine de Turing universelle dans une partie légale de Magic, de sorte que le premier joueur gagne si et seulement si la machine s'arrête. Savoir qui gagne depuis une position est donc **indécidable** dans le cas général : Magic est Turing-complet (0.3).
- **Au-delà.** Biderman (2020) montre que le problème du « mat en $n$ » de Magic est $\Delta^0_n$-difficile, et que le jeu optimal n'est en général pas arithmétique : il est plus dur que tout problème qu'on peut écrire avec un nombre fini d'alternances de quantificateurs sur les entiers.
- **Même un seul pas.** Chatterjee et Ibsen-Jensen (2016) montrent que décider si une action particulière d'un seul pas de jeu est légale est un problème coNP-complet.
- **Les cadres voisins.** La planification classique propositionnelle (STRIPS) est déjà PSPACE-complète (Bylander, 1994). Un POMDP à horizon fini est PSPACE-complet (Papadimitriou et Tsitsiklis, 1987). À horizon infini, l'existence d'une politique qui atteint un objectif avec une probabilité donnée est indécidable (Madani, Hanks et Condon, 2003).

**Exemple : les tailles, sans même parler d'infini.** Quelques nombres exacts, pour des positions tout à fait ordinaires :

- un deck de 60 cartes a $60! \approx 8{,}3 \times 10^{81}$ ordres ; si ce sont 15 cartes en quatre exemplaires, il reste $60!/(4!)^{15} \approx 1{,}6 \times 10^{61}$ ordres distincts ;
- la main de 7 cartes de l'adversaire, parmi 53 cartes que je n'ai pas vues, peut prendre $\binom{53}{7} = 154\,143\,080$ valeurs : c'est la taille de mon ensemble d'information sur sa main seule ;
- un arbre de 30 coups possibles par décision, sur 20 décisions, a $30^{20} \approx 3{,}5 \times 10^{29}$ feuilles. Un ordinateur qui en lit un milliard par seconde y passerait environ $10^{13}$ ans.

**Ce qu'on en tire.**
- Une recherche de ligne est toujours **bornée** : un horizon (6 tours dans `lines.py`), un nombre de nœuds, un nombre de pièces par boucle dans `loops.py`. Ces bornes ne sont pas des défauts d'implémentation : le théorème dit qu'il en faut.
- Les positions indécidables sont construites exprès et n'apparaissent pas en tournoi. La difficulté **pratique** vient d'ailleurs : la taille de l'arbre, l'information cachée et l'adversaire (19.7).
- Le guide ne cherche donc pas une solution exacte, mais des **modèles locaux** avec un domaine de validité écrit (0.7).

**Liens :** parents ← 0.3, 1.1 ; enfants → 22.2, 23 (comment un principe devient théorie).

---

### 22.2 Un tableau des niveaux : ce qu'on calcule, ce qu'on estime, ce qu'on ne peut plus que comparer

**En bref.** En montant l'échelle, on passe de « je calcule la réponse » à « je l'estime avec une marge d'erreur », puis à « je sais seulement dire lequel de deux choix est meilleur ». Et chaque marche multiplie le nombre de parties nécessaires.

**Nature :** bilan, avec un calcul de taille d'échantillon.

**Énoncé (joueur) :** pour savoir si mon miroir de Bolts est à 54 %, je calcule. Pour savoir si mon deck est à 52 % contre le méta, il me faut des milliers de parties, et encore.

**Le tableau.**

| Niveau | Ce qu'on **calcule** exactement | Ce qu'on **estime** | Ce qu'on ne peut plus que **comparer** | L'outil qui cesse de marcher |
|---|---|---|---|---|
| 1, le solitaire (ch. 6–10) | jouabilité, mulligan, horloge solitaire, probabilité de combo | lignes longues (Monte Carlo sur les mélanges) | — | — |
| 2, la course (ch. 11–12) | victoire d'une course pure, prix d'un point de vie, prix d'un tour | archétypes (classification) | — | la loi d'un seul joueur : il faut deux horloges |
| 3, l'interaction visible (ch. 13–18) | petits combats, échanges, valeur de réponses dans des modèles jouets | valeur d'une carte, synergies (parties appariées) | — | la récurrence exacte : l'état contient tout le plateau |
| 4, l'information cachée (ch. 19) | valeur de l'information dans des modèles jouets | croyance sur la main adverse | les politiques de bluff, par exploitabilité | la recherche sur l'état exact : il faut des ensembles d'information |
| 5, le méta (ch. 20) | l'équilibre d'une matrice de matchups donnée | la matrice elle-même, semaine après semaine | les decks, par meilleure réponse au méta | la moyenne sur une loi fixe (22.4) |
| 6, le jeu complet (ch. 21–22) | presque rien : quelques bornes et quelques identités | $W$ par une évaluation décomposée | les politiques et les évaluations, par parties appariées et par score | la statistique « i.i.d. » : les données dépendent de ce qu'on fait (22.5) |

**Exemple : le prix d'une décimale.** Au niveau 1, une simulation de 10 000 mélanges estime une probabilité de 79 % avec une erreur-type de 0,4 point, et un mélange coûte une microseconde. Au niveau 6, l'unité de mesure est la **partie jouée**, qui coûte des secondes au moteur et une demi-heure à un humain. Pour détecter, avec un test à 5 % et une puissance de 80 % (23.2), qu'un deck gagne $50\,\% + \delta$ plutôt que $50\,\%$, il faut :

$$n = \left( \frac{z_{0{,}975}\sqrt{p_0(1-p_0)} + z_{0{,}8}\sqrt{p_1(1-p_1)}}{p_1 - p_0} \right)^2$$

| Écart à détecter $\delta$ | 10 points | 5 points | 2 points | 1 point |
|---|---|---|---|---|
| parties nécessaires | 194 | 783 | 4 903 | 19 620 |

Diviser l'écart par deux multiplie le nombre de parties par quatre. Or, en haut de l'échelle, les écarts qui comptent (une carte de plus ou de moins, une ligne de jeu) valent souvent un ou deux points.

**Liens :** parents ← 22.1, 23.2 ; enfants → 22.3 à 22.7.

---

### 22.3 La malédiction de la dimension

**En bref.** Mesurer l'effet d'une carte demande quelques milliers de parties. Mesurer l'effet d'une paire, d'un trio, d'un quatuor de cartes ensemble en demande quatre fois plus à chaque carte ajoutée, et il y a des milliers de trios possibles.

**Nature :** théorème (un calcul de variance), et une démonstration par simulation.

**Énoncé (joueur) :** je sais que Thassa's Oracle est forte avec Demonic Consultation. Je ne saurai jamais, par les statistiques seules, quelles combinaisons de quatre cartes de mon deck se renforcent.

**Modèle local.** La **malédiction de la dimension** est le nom que Bellman (1957) donne à la croissance exponentielle des calculs quand on ajoute des variables. Ici, les variables sont les cartes. On veut l'**interaction d'ordre $k$** entre $k$ cartes : la différence $k$-ième de $W$ (18.3), qui généralise la synergie $I(A, B)$ à plus de deux cartes,

$$\Delta^k W = \sum_{S \subseteq \{1, \dots, k\}} (-1)^{k - |S|}\, W(\text{les cartes de } S \text{ présentes}).$$

**Théorème (le coût d'une interaction d'ordre $k$).** Dans un plan équilibré de $N$ parties réparties également sur les $2^k$ combinaisons présent/absent, l'erreur-type de $\Delta^k W$ estimée est au plus $\sqrt{4^k / (4N)}$. Pour une erreur-type de 1 point, il faut donc $N = 2\,500 \cdot 4^k$ parties.

*Preuve.* Chaque cellule reçoit $N/2^k$ parties ; la variance d'une fréquence de victoire y est au plus $\tfrac14 \cdot 2^k / N$. La différence $k$-ième somme $2^k$ cellules indépendantes avec des signes $\pm 1$ : sa variance est au plus $2^k \cdot \tfrac14 \cdot 2^k / N = 4^k / (4N)$. On l'égale à $0{,}01^2$. $\square$

**Exemple : le nombre de parties, ordre par ordre.** On ajoute un second facteur : dans des parties naturelles, une interaction ne joue que si les $k$ cartes sont **vues ensemble**. Pour $k$ cartes jouées en quatre exemplaires dans un deck de 60, la probabilité de voir au moins un exemplaire de chacune parmi 12 cartes vues (la main et environ cinq pioches) se calcule par inclusion-exclusion sur la loi hypergéométrique :

| Ordre $k$ | Parties, plan contrôlé | $P(\text{les } k \text{ cartes vues ensemble})$ | Parties naturelles équivalentes |
|---|---|---|---|
| 1 | 10 000 | 60,1 % | 16 640 |
| 2 | 40 000 | 34,9 % | 114 474 |
| 3 | 160 000 | 19,6 % | 818 103 |
| 4 | 640 000 | 10,5 % | 6 112 464 |

Et ce coût vaut **pour une seule** combinaison de $k$ cartes. Le nombre de paramètres d'un modèle complet jusqu'à l'ordre $k$, pour $m$ cartes candidates, est $\sum_{j \le k} \binom{m}{j}$ :

| Cartes candidates $m$ | Jusqu'aux paires | Jusqu'aux trios | Modèle complet $2^m$ |
|---|---|---|---|
| 20 | 211 | 1 351 | $1{,}0 \times 10^6$ |
| 40 | 821 | 10 701 | $1{,}1 \times 10^{12}$ |
| 75 (deck et réserve) | 2 851 | 70 376 | $3{,}8 \times 10^{22}$ |

Tester tous ces effets à la fois coûte encore plus : avec la correction de Bonferroni (23.3), le seuil passe de $z = 1{,}96$ à $z = 4{,}00$ pour les 780 paires de 40 cartes, et à $z = 4{,}56$ pour les 9 880 trios, ce qui multiplie le nombre de parties par 3,0 et 3,7.

**Exemple : quand le modèle riche perd contre le modèle pauvre.** On simule des « decks » où 20 cartes sont présentes ou absentes au hasard. La vraie valeur suit un modèle logistique avec 20 effets simples et 3 synergies de paire (sur l'échelle du score : $+0{,}8$, $-0{,}6$, $+0{,}5$). On ajuste deux modèles : **additif** (21 paramètres) et **avec toutes les paires** (211 paramètres), puis on mesure le score de Brier sur 50 000 parties nouvelles (seed 213 ; le plancher, avec la vraie valeur, est 0,2357) :

| Parties d'entraînement | Additif | Toutes les paires |
|---|---|---|
| 500 | 0,2509 | 0,4042 |
| 2 000 | 0,2420 | 0,2667 |
| 10 000 | 0,2404 | 0,2412 |
| 50 000 | 0,2401 | **0,2366** |

Le modèle avec les paires contient la vérité, et pourtant il perd jusqu'à environ 10 000 parties : il ajuste le bruit de 190 synergies qui n'existent pas. Il ne gagne qu'à 50 000 parties. Avec les trios (1 351 paramètres), le seuil serait bien plus loin.

**Ce qu'on en tire.** Les statistiques seules ne trouvent pas les interactions d'ordre élevé. Il faut une **structure a priori** qui dise lesquelles chercher : c'est le rôle du graphe d'effets lu dans l'IR (3.6, 10.2), qui propose les quelques combinaisons qui partagent des ressources, et des parties appariées qui ne mesurent que celles-là (18.3).

**Statut :** théorème démontré ; simulation calculée.

**Liens :** parents ← 17.2, 18.3, 23.3 ; enfants → 22.8.

---

### 22.4 La non-stationnarité : un méta qui bouge rend les moyennes trompeuses

**En bref.** Une moyenne sur beaucoup de semaines est précise, mais elle décrit un méta passé. Quand le méta tourne, la meilleure estimation utilise peu de semaines : on échange du bruit contre de la fraîcheur.

**Nature :** démonstration par simulation.

**Énoncé (joueur) :** « mon deck est à 50 % sur l'année » ne me dit pas ce qu'il fera samedi.

**Modèle local.** Une série de données est **stationnaire** si sa loi ne change pas dans le temps. Le méta ne l'est pas : la part $x_j(t)$ de chaque deck bouge (20.6), donc mon taux de victoire du moment, $W(t) = \sum_j x_j(t) A_j$, bouge aussi. Quand la loi des données change entre le moment où l'on apprend et celui où l'on s'en sert, on parle de **glissement de la loi des données** (*dataset shift* ; Quiñonero-Candela et al., 2009). La moyenne sur $w$ semaines a alors deux erreurs : le **bruit**, qui baisse comme $1/\sqrt{w}$, et le **biais**, qui grandit avec $w$ parce qu'on moyenne des méta différents.

**Exemple : un méta qui tourne en 30 semaines.** Trois decks, aggro, midrange et contrôle. Le mien les bat à 70 %, 50 % et 30 % (nombres illustratifs). Leurs parts tournent en cycle (20.6), chacune entre 3 % et 63 %, avec une période de 30 semaines. Mon vrai taux de victoire oscille entre 39,7 % et 60,3 %, autour de 50 %. Je joue 100 parties par semaine, et j'estime le taux de la semaine suivante par la moyenne des $w$ dernières semaines. Erreur quadratique moyenne, sur 2 000 simulations (seed 2140) :

| Fenêtre $w$ (semaines) | 1 | 2 | 3 | 4 | 6 | 10 | 20 | 50 |
|---|---|---|---|---|---|---|---|---|
| erreur (points) | 5,2 | **4,2** | **4,2** | 4,5 | 5,5 | 7,6 | 9,5 | 8,2 |

La moyenne sur 50 semaines porte sur 5 000 parties : son erreur-type « classique » est de 0,7 point, et elle affiche donc une précision trompeuse. Son erreur réelle est de 8,2 points, près de douze fois plus. La meilleure fenêtre, 2 à 3 semaines, accepte plus de bruit pour suivre le méta. Si le méta tournait plus vite (période de 10 semaines), la meilleure fenêtre tomberait à une semaine, avec une erreur de 6,7 points : il n'y aurait plus aucun moyen de faire mieux que ce bruit-là avec 100 parties par semaine.

**Ce qu'on en tire.** Un intervalle de confiance classique suppose la stationnarité ; sans elle, il mesure la précision, pas l'exactitude. On préfère : des estimations **par matchup** $A_j$, qui bougent peu, combinées aux parts **du moment** $x_j(t)$, qui bougent vite. C'est exactement la décomposition de la matrice du méta (20.5).

**Statut :** simulation calculée.

**Liens :** parents ← 20.5, 20.6 ; enfants → 22.5.

---

### 22.5 L'adversaire qui s'adapte : la loi des données dépend de ta politique

**En bref.** Dès que tu joues selon tes statistiques, l'adversaire voit ce que tu fais et change de jeu. Tes statistiques décrivaient l'ancien adversaire. La seule garantie qui reste est l'exploitabilité : ce que tu perds contre le pire adversaire.

**Nature :** théorème (un équilibre de matrice 2 × 2), et une dynamique calculée.

**Énoncé (joueur) :** « il ne garde jamais de contre, je joue mes menaces dans ses îles ouvertes » marche deux semaines. Ensuite il garde son contre.

**Modèle local.** En statistique classique, la loi des données ne dépend pas de ce qu'on en fait. En Magic, si : l'adversaire observe ma politique et y répond. C'est une forme de la **loi de Goodhart** : une régularité statistique tend à disparaître dès qu'on s'appuie dessus pour agir (Goodhart, 1975), souvent résumée par Strathern (1997) en « quand une mesure devient une cible, elle cesse d'être une bonne mesure ». La garantie qui reste est l'**exploitabilité** d'une politique $\pi$ : l'écart entre la valeur du jeu $v^*$ et ce que $\pi$ obtient contre la meilleure réponse adverse (15.4, 19.5),

$$\mathrm{expl}(\pi) = v^* - \min_{\sigma} W(\pi, \sigma).$$

**Représentation : la menace dans les îles ouvertes, comme matrice de gains.** Je choisis de **lancer** ma menace ou d'**attendre** ; l'adversaire choisit de **garder** son contre ou de **développer**. Mes probabilités de victoire (nombres illustratifs) :

| Moi ↓ / lui → | garde son contre | développe |
|---|---|---|
| lancer | 30 % | 75 % |
| attendre | 60 % | 45 % |

**L'équilibre.** En égalisant les gains, je lance avec probabilité $1/4$, il garde son contre avec probabilité $1/2$, et la valeur du jeu est $v^* = 52{,}5\,\%$. Cette politique a une exploitabilité nulle : quoi qu'il fasse, je gagne 52,5 %.

**Exemple : ce que disent les statistiques, et ce qui arrive.** Pendant un mois, l'adversaire ne garde son contre que 20 % du temps. Mes statistiques disent : lancer gagne 66 %, attendre 48 %. Je lance donc toujours. L'adversaire le voit et garde toujours : je tombe à 30 %. L'exploitabilité de « toujours lancer » est de $52{,}5 - 30 = 22{,}5$ points ; celle de « toujours attendre », de 7,5 points. Si chacun répond chaque semaine à ce que l'autre a fait la semaine précédente, les taux de victoire tournent en rond : 66 %, 30 %, 60 %, 45 %, 75 %, 30 %, 60 %, 45 %… Chaque semaine, la statistique de la semaine passée conseille le mauvais coup ou un coup déjà démodé.

**Ce qu'on en tire.** La loi des parties dépend de ma propre politique : c'est un glissement de loi (22.4) que je provoque moi-même. Une évaluation apprise contre un adversaire fixe (H47) surestime donc les politiques qui l'exploitent. Les mesures du guide rapportent, à côté du taux de victoire contre les adversaires du banc, une **borne d'exploitabilité** (22.7).

**Statut :** théorème démontré dans le modèle 2 × 2 ; la dynamique est calculée.

**Liens :** parents ← 15.4, 19.5, 20.6 ; enfants → 22.7, 22.8.

---

### 22.6 Les événements rares et les combos : estimer une probabilité de 1/1000

**En bref.** Pour estimer une probabilité d'une chance sur mille à 10 % près, il faut environ cent mille essais. En tirant plus souvent les cartes qui comptent, et en corrigeant ensuite par un poids, on en divise le nombre par plus de cent.

**Nature :** théorème (sans biais de l'échantillonnage préférentiel), et un exemple calculé.

**Énoncé (joueur) :** « la combo au tour 1, ça arrive une fois sur mille » : je ne le vérifierai pas en jouant.

**Modèle local.** Pour une probabilité $p$ estimée par la fréquence sur $n$ essais, l'erreur-type relative vaut $\sqrt{(1-p)/(np)}$. Pour la garder à 10 %, il faut $n \approx 100/p$ : cent mille essais pour $p = 1/1000$. Et si l'on n'observe aucun succès en $n$ essais, la **règle de trois** dit seulement que $p < 3/n$ à 95 % (Hanley et Lippman-Hand, 1983).

L'**échantillonnage préférentiel** (*importance sampling* ; Kahn et Marshall, 1953 ; Owen, 2013) tire les essais selon une autre loi $q$, qui rend l'événement fréquent, et corrige chaque essai par le **rapport de vraisemblance** $p(x)/q(x)$ :

$$\hat p_{\mathrm{IS}} = \frac{1}{n} \sum_{j=1}^n \mathbf{1}[x_j \in E]\, \frac{p(x_j)}{q(x_j)}, \qquad x_j \sim q.$$

**Théorème.** Si $q(x) > 0$ partout où $p(x)\,\mathbf{1}[x \in E] > 0$, alors $\mathbb{E}_q[\hat p_{\mathrm{IS}}] = P_p(E)$.

*Preuve.* $\mathbb{E}_q\big[\mathbf{1}[x \in E]\, p(x)/q(x)\big] = \sum_x q(x)\, \mathbf{1}[x \in E]\, p(x)/q(x) = \sum_{x \in E} p(x)$. $\square$

**Exemple : la main de départ qui contient toute la combo.** Une combo à quatre pièces : deux cartes jouées en quatre exemplaires, deux en un seul exemplaire, dans un deck de 60. La probabilité que la main de 7 contienne les quatre pièces se calcule exactement par inclusion-exclusion : $p = 0{,}000973$, soit **1 sur 1 028**.

- **Le tirage naïf.** Trois séries de 10 000 mains (seed 216) donnent 9, 9 et 5 succès : l'erreur-type relative est de 32 %. Pour 10 % d'erreur-type, il faudrait 102 654 mains ; pour un intervalle à 95 % de ±10 %, 394 355 mains.
- **Le tirage préférentiel.** On tire la main carte par carte ; à chaque pioche, une pièce encore manquante a un poids 10 fois plus grand, et on multiplie le rapport de vraisemblance par $p/q$ de la carte tirée. Avec 10 000 mains : estimation $0{,}000972$, erreur-type relative 2,7 %. Il faudrait environ 1,4 million de mains naïves pour la même précision, soit **139 fois plus**.
- **Le réglage compte.** Avec un poids 5, l'erreur relative est de 4,1 % ; avec un poids 40, elle remonte à 5,5 %, parce que les quelques mains sans combo tirées reçoivent alors des poids extrêmes.

**Ce qu'on en tire.** Pour les combos, les lignes rares et les « outs » d'une fin de partie, un banc de parties naïf ne suffit pas. On calcule exactement quand c'est possible (niveau 1, chapitre 10), et sinon on biaise le tirage vers l'événement, en le corrigeant. Dans une partie complète, la difficulté est de trouver un bon $q$ : il faut savoir à l'avance quelles cartes comptent, ce que fournit le graphe d'effets.

**Statut :** théorème démontré ; exemple calculé.

**Liens :** parents ← 8.2, 10.2 ; enfants → 22.8.

---

### 22.7 Pas de vérité terrain : comment valider quand personne ne connaît W

**En bref.** On ne connaît jamais la vraie valeur d'une position réelle. Mais l'écart de score de Brier entre deux évaluations mesure, sans biais, lequel des deux est le plus proche de cette valeur inconnue. Et l'exploitabilité se borne en cherchant une bonne réponse adverse.

**Nature :** théorème, et deux exemples calculés.

**Énoncé (joueur) :** personne ne peut me dire si « 70 % » était la bonne évaluation de cette position. Je peux quand même savoir si mon évaluation est meilleure que la tienne.

**Modèle local.** En apprentissage supervisé, on compare une prédiction à une **vérité terrain**, la bonne réponse connue. Ici, la bonne réponse serait $W(s)$, qu'on ne connaît pas : chaque partie ne donne qu'un résultat $Y \in \{0, 1\}$, tiré avec probabilité $W(s)$.

**Théorème (le score de Brier mesure la distance à une valeur inconnue).** Pour toute évaluation $f$ et toute position $s$,

$$\mathbb{E}\big[(f(s) - Y)^2 \mid s\big] = \big(f(s) - W(s)\big)^2 + W(s)\big(1 - W(s)\big).$$

Le second terme ne dépend pas de $f$. Donc la différence des scores de Brier de deux évaluations, sur les mêmes positions, estime sans biais la différence de leurs erreurs quadratiques **par rapport à $W$**, sans jamais connaître $W$.

*Preuve.* On écrit $f - Y = (f - W) + (W - Y)$ et on développe. $\mathbb{E}[W - Y \mid s] = 0$ annule le terme croisé, et $\mathbb{E}[(W - Y)^2 \mid s] = W(1-W)$ est la variance d'une loi de Bernoulli. $\square$

**Exemple : trois évaluations, une seule vérité cachée.** Sur la course jouet de 21.2, on prend 200 000 positions nouvelles. L'évaluation **A** est celle de 21.2 ; **B** est trop sûre d'elle (son score $z$ multiplié par 2) ; **C** est trop prudente ($z$ divisé par 2).

| | Brier observé | Écart de Brier avec A (erreur-type) | Écart vrai d'erreur à $W$ avec A |
|---|---|---|---|
| A | 0,0825 | — | — |
| B, trop sûre | 0,0888 | $+0{,}0063$ (0,0002) | $+0{,}0062$ |
| C, trop prudente | 0,0937 | $+0{,}0112$ (0,0001) | $+0{,}0112$ |

La colonne du milieu se calcule sans connaître $W$ ; elle retrouve la colonne de droite, qui en a besoin. La calibration montre en plus **comment** B se trompe : quand elle annonce 6,6 %, la fréquence de victoire est de 13,0 % ; quand elle annonce 96,5 %, elle est de 90,8 %.

**L'exploitabilité, bornée par une meilleure réponse approchée.** Calculer l'exploitabilité exacte demande la meilleure réponse adverse, aussi dure à trouver que le jeu lui-même. Mais **toute** réponse adverse trouvée donne une borne : si une réponse $\sigma$ bat ma politique, alors $\mathrm{expl}(\pi) \ge v^* - W(\pi, \sigma)$, et en pratique on rapporte « ma politique ne garantit pas plus que $W(\pi, \sigma)$ ». C'est la méthode de la meilleure réponse locale (*local best response*), qui a montré que des programmes de poker réputés forts étaient très exploitables (Lisý et Bowling, 2017) ; Lanctot et al. (2017) mesurent de même l'écart à l'équilibre de politiques apprises par des meilleures réponses approchées.

**Exemple.** Dans le jeu de 22.5, une politique apprise qui lance 40 % du temps semble correcte. Contre « il garde toujours son contre », elle ne gagne que 48 % : on sait donc, sans connaître la valeur du jeu, qu'elle ne garantit pas plus de 48 %. Ici, la valeur est connue (52,5 %), et l'exploitabilité vraie est de 4,5 points.

**Les trois outils, ensemble.** Sans vérité terrain, on valide par : (1) des **parties appariées** (24.1), qui comparent deux politiques sur le même hasard ; (2) des **règles de score propres** et la calibration (21.5), qui comparent deux évaluations ; (3) des **bornes d'exploitabilité**, qui disent ce que la politique ne garantit pas.

**Statut :** théorème démontré ; exemples calculés.

**Liens :** parents ← 21.5, 22.5, 24.1, 24.3 ; enfants → 22.8, 25.1.

---

### 22.8 Ce qui reste : apprentissage, autojeu, et ce qu'on peut encore prouver

**En bref.** Quand on ne peut plus calculer, on apprend en jouant contre soi-même, et certaines méthodes d'autojeu ont une garantie de convergence. Ce qu'on peut encore prouver, ce sont des modèles locaux, des bornes et des propriétés des mesures.

**Nature :** bilan, avec un théorème cité et un exemple calculé.

**Énoncé (joueur) :** on ne résoudra pas Magic, mais on peut jouer de mieux en mieux, et savoir de combien.

**L'autojeu.** Une politique qui joue contre elle-même produit ses propres données, ce qui contourne l'absence de parties humaines en nombre suffisant. AlphaZero (Silver et al., 2018) apprend ainsi les échecs, le shogi et le go à partir des seules règles, avec un réseau de valeur et une recherche arborescente. Mais l'autojeu naïf peut tourner en rond (22.5). Le **jeu fictif** de Brown (1951) y remédie : à chaque étape, chaque joueur répond au mieux à la **moyenne** de tout ce que l'autre a joué jusque-là. Robinson (1951) montre que, dans un jeu à somme nulle à deux joueurs, les fréquences moyennes convergent vers un équilibre.

**Exemple : le jeu fictif sur la menace dans les îles ouvertes.** Dans le jeu de 22.5, on part de « toujours lancer » contre « toujours développer » :

| Itérations | Fréquence de « lancer » | Fréquence de « garder le contre » | Exploitabilité de ma moyenne (points) |
|---|---|---|---|
| 10 | 27,3 % | 90,9 % | 0,68 |
| 100 | 24,8 % | 61,4 % | 0,07 |
| 1 000 | 25,1 % | 49,0 % | 0,02 |
| 100 000 | 25,0 % | 50,3 % | 0,01 |

Là où la réponse « à la semaine précédente » tournait en rond, la réponse à la moyenne rejoint l'équilibre (25 %, 50 %). C'est l'idée qui, à grande échelle, donne la minimisation du regret (Zinkevich et al., 2007) et les oracles de meilleure réponse (Lanctot et al., 2017), et la boucle de 21.4 en est le cas à un seul joueur.

**Ce qu'on peut encore prouver.**

- **Des modèles locaux exacts**, avec leur domaine de validité : le mana (chapitre 6), le mulligan (7.2), la course (chapitre 11). Ils servent de caractéristiques à l'évaluation (21.2) et de tests pour le moteur.
- **Des propriétés des mesures** : le sans-biais de l'échantillonnage préférentiel (22.6), la propriété du score de Brier (22.7), les tailles d'échantillon (22.2, 22.3).
- **Des bornes** : une borne d'exploitabilité par une réponse trouvée (22.7), une borne de recherche par l'horizon (22.1).
- **Des comparaisons** : « la politique $\pi_{k+1}$ bat $\pi_k$ de 3 points ± 1 sur 10 000 parties appariées », sous des versions nommées (23.4). C'est moins qu'une solution, mais c'est vrai, et c'est vérifiable.

**Statut :** théorème cité (Robinson, 1951) ; exemple calculé.

**Liens :** parents ← 21.4, 22.3 à 22.7 ; enfants → 23, 25.

---

## Ce qui existe

- **La complexité de Magic** est établie : Turing-complet (Churchill, Biderman et Herrick, 2019), et au-delà (Biderman, 2020).
- **Les limites statistiques** ont chacune leur littérature : la malédiction de la dimension (Bellman, 1957), le glissement de la loi des données (Quiñonero-Candela et al., 2009), la loi de Goodhart (Goodhart, 1975 ; Strathern, 1997), l'échantillonnage préférentiel pour les événements rares (Kahn et Marshall, 1953 ; Owen, 2013), les règles de score propres (Brier, 1950 ; Gneiting et Raftery, 2007).
- **Les jeux à information imparfaite** ont développé des outils de validation sans vérité terrain : l'exploitabilité, et ses bornes par meilleure réponse locale (Lisý et Bowling, 2017 ; Lanctot et al., 2017). L'autojeu à grande échelle (Silver et al., 2018) et le jeu fictif (Brown, 1951 ; Robinson, 1951) sont les deux bouts de la même idée.
- **Ce que ce chapitre ajoute :** un bilan par niveau de ce que l'on calcule, estime ou compare, et pour chaque limite un exemple calculé sur une situation de Magic.

## Ce qui reste ouvert

- **Les interactions d'ordre élevé.** Le graphe d'effets propose des combinaisons à mesurer ; on ne sait pas encore dire combien il en manque.
- **Le méta qui bouge.** On sait choisir une fenêtre dans un modèle de cycle ; on ne sait pas prévoir un changement de méta causé par une carte nouvelle.
- **L'exploitabilité de Magic.** On sait borner l'exploitabilité d'une politique par une réponse trouvée ; on ne sait pas calculer, même approximativement, celle des agents actuels.
- **Les événements rares en partie complète.** On sait biaiser un tirage de main ; on ne sait pas encore biaiser une partie entière vers une ligne rare sans perdre le contrôle des poids.
- **Le lien entre explication et vérité.** Une évaluation peut être bien calibrée et mal expliquée, ou l'inverse. Juger une explication reste ouvert.

## À ta table

1. **Méfie-toi des moyennes longues.** Un taux de victoire sur trois mois peut être précis à un point près et faux de huit ; regarde plutôt tes matchups un par un, et le méta de la semaine.
2. **Ne crois pas une synergie à quatre cartes parce que tes statistiques la montrent.** Même un effet de paire demande des dizaines de milliers de parties ; une synergie qui sort de tes données sans raison mécanique est probablement du bruit.
3. **Quand tu exploites un adversaire, sache ce que tu risques.** « Toujours lancer dans ses îles » gagne 66 % tant qu'il ne garde pas son contre, et 30 % dès qu'il le garde ; un mélange qui lance une fois sur quatre garantit 52,5 % quoi qu'il fasse.

## Références du chapitre

Complexité :
- Biderman, S. (2020). *Magic: the Gathering is as hard as arithmetic*. arXiv:2003.05119.
- Bylander, T. (1994). *The computational complexity of propositional STRIPS planning*. Artificial Intelligence 69(1–2), 165–204.
- Chatterjee, K., & Ibsen-Jensen, R. (2016). *The complexity of deciding legality of a single step of Magic: the Gathering*. ECAI 2016, 1432–1439.
- Churchill, A., Biderman, S., & Herrick, A. (2019). *Magic: The Gathering is Turing complete*. arXiv:1904.09828.
- Madani, O., Hanks, S., & Condon, A. (2003). *On the undecidability of probabilistic planning and related stochastic optimization problems*. Artificial Intelligence 147(1–2), 5–34.
- Papadimitriou, C. H., & Tsitsiklis, J. N. (1987). *The complexity of Markov decision processes*. Mathematics of Operations Research 12(3), 441–450.

Statistique et Monte Carlo :
- Bellman, R. (1957). *Dynamic Programming*. Princeton University Press. (L'expression « malédiction de la dimension » y apparaît dès la préface.)
- Brier, G. W. (1950). *Verification of forecasts expressed in terms of probability*. Monthly Weather Review 78(1), 1–3.
- Gneiting, T., & Raftery, A. E. (2007). *Strictly proper scoring rules, prediction, and estimation*. Journal of the American Statistical Association 102(477), 359–378.
- Hanley, J. A., & Lippman-Hand, A. (1983). *If nothing goes wrong, is everything all right? Interpreting zero numerators*. JAMA 249(13), 1743–1745.
- Kahn, H., & Marshall, A. W. (1953). *Methods of reducing sample size in Monte Carlo computations*. Journal of the Operations Research Society of America 1(5), 263–278. DOI 10.1287/opre.1.5.263.
- Owen, A. B. (2013). *Monte Carlo theory, methods and examples*. Livre en ligne, Stanford University (artowen.su.domains/mc/).
- Quiñonero-Candela, J., Sugiyama, M., Schwaighofer, A., & Lawrence, N. D. (dir.) (2009). *Dataset Shift in Machine Learning*. MIT Press.

Mesure et institutions :
- Goodhart, C. A. E. (1975). *Problems of monetary management: the U.K. experience*. Papers in Monetary Economics, vol. 1. Reserve Bank of Australia. (Volume publié en 1976.)
- Strathern, M. (1997). *« Improving ratings »: audit in the British University system*. European Review 5(3), 305–321. DOI 10.1017/S1062798700002660.

Théorie des jeux et apprentissage :
- Brown, G. W. (1951). *Iterative solution of games by fictitious play*. Dans T. C. Koopmans (dir.), *Activity Analysis of Production and Allocation*, 374–376. Wiley.
- Lanctot, M., Zambaldi, V., Gruslys, A., Lazaridou, A., Tuyls, K., Pérolat, J., Silver, D., & Graepel, T. (2017). *A unified game-theoretic approach to multiagent reinforcement learning*. NeurIPS 2017 (Advances in Neural Information Processing Systems 30), 4191–4204. arXiv:1711.00832.
- Lisý, V., & Bowling, M. (2017). *Equilibrium approximation quality of current no-limit poker bots*. AAAI-17 Workshop on Computer Poker and Imperfect Information Games. arXiv:1612.07547.
- Robinson, J. (1951). *An iterative method of solving a game*. Annals of Mathematics 54(2), 296–301.
- Silver, D., et al. (2018). *A general reinforcement learning algorithm that masters chess, shogi, and Go through self-play*. Science 362(6419), 1140–1144. DOI 10.1126/science.aar6404.
- Zinkevich, M., Johanson, M., Bowling, M., & Piccione, C. (2007). *Regret minimization in games with incomplete information*. NeurIPS 2007.
