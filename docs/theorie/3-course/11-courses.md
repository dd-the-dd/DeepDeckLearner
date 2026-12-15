# 11. Les courses

Vendredi soir, deux decks agressifs s'affrontent. Personne ne bloque, chacun vise la tête de l'autre, et la partie se résume à une question : qui tue le premier ? C'est le **niveau 2** du guide, la **course**. On garde le hasard du mélange, mais l'adversaire existe maintenant : il a sa propre horloge, et la mienne ne vaut que comparée à la sienne. Ce chapitre traite la course comme une **chaîne de Markov absorbante**, montre que les dégâts qui débordent sont perdus, donne le prix exact d'un point de vie, et définit le tempo comme une vitesse. Il explique au passage pourquoi le lien de vie peut changer une partie perdue d'avance en partie gagnée.

> **Le niveau 2 : la course.** Les chapitres 11 et 12 ajoutent un adversaire, mais un adversaire qui ne me touche pas autrement que par les dégâts. On garde les hypothèses H2 et H3 du niveau 1 (un seul hasard, le mélange ; je connais mon deck), et on remplace H1 et H4 par :
>
> - **H16, deux joueurs qui ne se touchent pas.** Chacun inflige des dégâts aux points de vie de l'autre, mais personne ne bloque, ne contre ni ne détruit les cartes de l'autre.
> - **H17, un but relatif.** Il ne suffit plus de tuer vite : il faut tuer **avant** l'adversaire.
>
> Les outils restent exacts : chaînes de Markov, identité de Wald, comparaison de deux lois. Mais une nouveauté apparaît : la valeur d'une ressource dépend maintenant de **l'autre** joueur. L'alpha strike, qui suppose des blocages, est traité au niveau 3 (13.6).

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| l'horloge, le « nombre de tours pour tuer » | temps de premier passage d'une marche aléatoire au-dessus d'un seuil | probabilités | Feller (1968) |
| la course | chaîne de Markov absorbante, matrice fondamentale | processus stochastiques | Kemeny et Snell (1960) |
| les dégâts gaspillés (*overkill*) | excès au-dessus de la barrière, identité de Wald, inégalité de Lorden | théorie du renouvellement | Wald (1944) ; Lorden (1970) |
| la vie qui ne compte qu'aux seuils de létalité | prix fictif $P(D = L)$ (11.3), arrondi supérieur | optimisation, probabilités | chapitre 11.3 |
| le tempo | un taux de conversion de ressources par tour ; le prix d'un tour | économie, processus stochastiques | 2.1 ; Wizards of the Coast (2014) |
| les créatures qui se bloquent (et non la course) | lois d'attrition de Lanchester | recherche opérationnelle | Lanchester (1916) |

---

### 11.1 La course est une chaîne de Markov absorbante

**En bref.** Une course, c'est deux horloges qui tournent en même temps. Celui dont l'horloge sonne la première gagne, et on calcule exactement qui.

**Nature :** théorème, dans un modèle de course pure.

**Énoncé (joueur) :** je tape pour 3 avec lien de vie, l'adversaire tape pour 3 sans lien de vie, nous sommes tous les deux à 20. Je gagne, et peu importe qui commence.

**Modèle local.** Une **course pure** est une partie où chaque joueur attaque les points de vie de l'autre et où personne ne bloque. L'état utile est le couple $(L^1, L^2)$ et le joueur actif. Les états où l'une des vies est $\le 0$ sont **absorbants** (2.3). La partie est donc une **chaîne de Markov absorbante**. Pour une telle chaîne, on écrit $Q$ la matrice des transitions entre états non absorbants et $R$ celle des états non absorbants vers les états absorbants. Kemeny et Snell (1960) montrent que :

- la **matrice fondamentale** $N = (I - Q)^{-1}$ donne le nombre moyen de passages par chaque état ;
- la matrice $B = N R$ donne la probabilité de finir dans chaque état absorbant, donc la probabilité de victoire de chaque joueur.

En pratique, on calcule $B$ par récurrence sur les vies, ce qui revient au même.

**Théorème 1 (horloges indépendantes).** Supposons que les deux horloges sont **indépendantes** : ce que fait un joueur ne change pas les dégâts de l'autre. Le joueur 1 commence. Il gagne s'il tue à son tour $T^1$ avant que l'adversaire n'ait joué son tour $T^1$, donc :

$$P(\text{le joueur 1 gagne}) = P(T^1 \le T^2) = \sum_{t \ge 1} P(T^1 = t)\, P(T^2 \ge t).$$

Le joueur qui joue second gagne si $T^2 < T^1$. Les égalités de tour vont donc au joueur qui commence. Cette formule, simple, est notre écriture ; elle est vérifiée par la récurrence exacte sur la chaîne dans l'exemple ci-dessous.

*Preuve.* Les tours alternent 1, 2, 1, 2… Le tour $t$ du joueur 1 précède le tour $t$ du joueur 2. Le joueur 1 gagne si et seulement si son tour de kill arrive avant celui de l'adversaire, c'est-à-dire si $T^1 \le T^2$. On conditionne sur $T^1 = t$ et on utilise l'indépendance. $\square$

**Le lien de vie couple les horloges.** Avec le lien de vie (*lifelink*), mes dégâts font aussi monter ma vie : l'horloge adverse dépend de la mienne, et le théorème 1 ne s'applique plus. Il faut alors la chaîne entière. Dans le cas déterministe, avec une puissance $p$ et lien de vie pour moi, une puissance $q$ pour l'adversaire, je commence et nous sommes à $L^1$ et $L^2$ :

- je tue à mon attaque numéro $k_1 = \lceil L^2 / p \rceil$ ;
- après $k$ tours complets, ma vie vaut $L^1 + k p - k q$. L'adversaire ne me tue donc jamais si $q \le p$, et sinon à son attaque numéro $\lceil L^1 / (q - p) \rceil$.

Dans l'exemple, $p = q = 3$ : ma vie ne baisse jamais, et je gagne au tour 7, que je commence ou non. Sans lien de vie, les deux horloges valent $\lceil 20 / 3 \rceil = 7$, et c'est **celui qui commence** qui gagne. Le lien de vie transforme un pile ou face (qui commence) en victoire certaine. En termes de course, chaque point de lien de vie compte deux fois : un point de moins pour l'adversaire, un point de plus pour moi.

**Exemple aléatoire, calculé exactement.** Ajoutons à l'adversaire du burn : à chacune de ses attaques, avec probabilité $1/2$, il inflige 4 dégâts de plus. Je commence, nous sommes à 20, je tape pour 3.

- Je tue à ma 7ᵉ attaque. L'adversaire attaque 6 fois avant. Soit $J \sim \mathrm{Bin}(6, 1/2)$ son nombre de burns.
- **Sans lien de vie**, ma vie après ses 6 attaques vaut $20 - 18 - 4J$. Je survis seulement si $J = 0$ : $P(\text{victoire}) = 1/64$.
- **Avec lien de vie**, ma vie baisse seulement de $4$ à chaque burn ; elle vaut $20 - 4J$ après 6 attaques, et c'est son minimum. Je survis si $J \le 4$ : $P(\text{victoire}) = 57/64$.

Le calcul par récurrence sur la chaîne donne les mêmes valeurs, et une simulation de Monte Carlo les retrouve (vérification faite pour ce guide).

**Exemple : le miroir de Lightning Bolt.** Deux decks jouets identiques (20 terrains, 40 sorts à 3 dégâts) se tirent dessus sans jamais se bloquer : chacun ne vise que l'autre joueur. Les deux horloges sont indépendantes, et le théorème 1 s'applique. Sur 200 000 paires de mélanges, le joueur qui commence gagne **53,9 %** des parties. C'est un avantage net, alors que les decks sont identiques : il vient de l'ordre des tours, et il coûte une carte au joueur qui commence (2.5).

**Ce que la course n'est pas : Lanchester.** Les lois de Lanchester (1916) décrivent deux armées qui se détruisent l'une l'autre ; dans sa loi « carrée », la force d'une armée croît comme le carré de son effectif. Une course pure en est l'opposé : les créatures ne se touchent pas, elles visent les points de vie. Le modèle de Lanchester redevient pertinent quand les joueurs bloquent et échangent leurs créatures, ce qui relève du combat (chapitre 13).

**Domaine de validité :** pas de blocage, pas de réponse, des dégâts qui ne dépendent que du tour. Dès que l'adversaire peut bloquer, la transition dépend des créatures en jeu, et l'état doit les contenir. La chaîne reste absorbante, mais elle grossit vite.

**Prédiction testable :** dans des parties réelles où aucun joueur ne bloque, le taux de victoire observé du joueur qui commence suit $P(T^1 \le T^2)$, calculé à partir des deux horloges seules estimées séparément. L'écart augmente avec le couplage entre les horloges : lien de vie, gain de vie, blocages.

**Protocole :** estimer les deux horloges seules par Monte Carlo (`Clock.lethal`), calculer la formule, puis la comparer aux taux de victoire de parties jouées par le moteur, avec intervalles de confiance par bootstrap (Efron, 1979). Séparer les matchups selon la présence de gain de vie.

**Statut :** théorème démontré pour la course pure ; l'écart au jeu réel est à mesurer.

**Liens :** parents ← 2.3, 11.3 ; enfants → 13.6, 11.4, 13.2 (bloquer ou prendre).

---

### 11.2 Le dépassement de dégâts : les points en trop sont perdus

**En bref.** Les dégâts en trop sont perdus. Plus tes dégâts arrivent par gros paquets, plus tu en gaspilles, et plus ton horloge est lente.

**Nature :** théorème (deux énoncés), avec une application de résultats classiques.

**Énoncé (joueur) :** passer de 5 à 6 de puissance contre un adversaire à 20 ne change rien : il meurt toujours en 4 attaques. Et l'adversaire à 15 ou à 13 contre mes 5 de puissance, c'est pareil : 3 attaques.

**Modèle local, cas déterministe.** Avec $p$ dégâts par tour contre $L$ points de vie, $T = \lceil L/p \rceil$.

**Théorème 1 (le prix d'un point de vie dans une course déterministe).** Un point de vie de plus pour l'adversaire retarde ma victoire d'un tour si et seulement si $L$ est un multiple de $p$ :

$$\left\lceil \frac{L + 1}{p} \right\rceil - \left\lceil \frac{L}{p} \right\rceil = \mathbf{1}\big[\, p \text{ divise } L \,\big].$$

*Preuve.* Écrivons $L = mp + r$ avec $0 \le r < p$. Si $r = 0$, $\lceil L/p \rceil = m$ et $\lceil (L+1)/p \rceil = m + 1$. Si $r \ge 1$, les deux valent $m + 1$, car $r + 1 \le p$. $\square$

C'est la version déterministe du prix de la vie $P(D = L)$ de 11.3 : un point de vie ne vaut quelque chose que s'il tombe sur un seuil de létalité. De même, un point de puissance de plus ne raccourcit l'horloge que si $\lceil L/(p+1) \rceil < \lceil L/p \rceil$.

**Le dépassement.** Le dernier coup inflige souvent plus que nécessaire. On appelle **dépassement** (*overshoot* en théorie du renouvellement) la quantité $O = S_T - L \ge 0$ : les dégâts du tour fatal qui dépassent la vie restante. Ils ne servent à rien.

**Théorème 2 (l'horloge moyenne corrigée du dépassement).** Supposons que les dégâts par tour $X_k$ sont indépendants, de même loi, positifs, de moyenne $\mu > 0$. Alors :

$$\mathbb{E}[T] = \frac{L + \mathbb{E}[O]}{\mu}.$$

*Preuve.* $T$ est un temps d'arrêt (le savoir à l'instant $t$ ne demande que $X_1, \dots, X_t$) d'espérance finie. L'identité de Wald (Wald, 1944) donne $\mathbb{E}[S_T] = \mu\, \mathbb{E}[T]$. Comme $S_T = L + O$, on obtient le résultat. $\square$

Le calcul naïf « vie divisée par dégâts moyens » **sous-estime** donc toujours l'horloge, de $\mathbb{E}[O]/\mu$ tours. Pour borner ce terme, l'inégalité de Lorden (1970) donne, pour des pas positifs, une majoration uniforme en $L$ :

$$\mathbb{E}[O] \le \frac{\mathbb{E}[X^2]}{\mathbb{E}[X]}.$$

Le dépassement moyen grandit donc avec la **variance** des dégâts : un deck qui frappe par gros paquets (Fireblast, une créature 8/8) gaspille plus qu'un deck qui frappe un point à la fois. Ces deux formules sont des résultats classiques ; leur application à l'horloge est notre dérivation. Nous avons vérifié par Monte Carlo l'égalité du théorème 2 et la borne de Lorden sur deux lois de dégâts.

**Exemple : même moyenne, horloges différentes.** Trois créatures infligent en moyenne 3 dégâts par tour à un adversaire à 20 :

| Dégâts par tour | Tours pour tuer, en moyenne | Dépassement moyen $\mathbb{E}[O]$ |
|---|---|---|
| toujours 3 | 7 | 1 |
| 1 ou 5, à pile ou face | 7,23 | 1,70 |
| 0 ou 6, à pile ou face | 8 | 4 |

Le calcul naïf $20 / 3 = 6{,}67$ tours se trompe dans les trois cas, et d'autant plus que les dégâts sont irréguliers. La créature qui frappe 0 ou 6 met un tour de plus que la créature régulière : elle gaspille en moyenne 4 points au coup fatal. Ces valeurs sont exactes, et l'identité de Wald les retrouve.

**Conséquences de jeu.**

- **L'ordre des dégâts.** Quand la vie adverse est juste au-dessus d'un multiple de ma puissance, un seul point de dégâts direct (un fetchland adverse, une créature à 1 de puissance qui passe) fait gagner un tour entier.
- **Le burn de fin.** Un burn gardé en main ne sert qu'à franchir le dernier seuil : sa valeur est concentrée sur la loi de la vie adverse au moment du dernier tour.
- **Le piétinement** (*trample*) réduit le dépassement en combat, puisque les dégâts en trop sur le bloqueur passent au joueur (chapitre 13).

**Domaine de validité :** le théorème 2 suppose des dégâts indépendants de même loi. Dans une vraie partie, la loi des $X_k$ change avec le tour (le deck se développe) et avec les réponses adverses. L'identité de Wald se généralise à des pas non identiquement distribués sous des conditions de moments, mais la formule simple ne vaut plus.

**Prédiction testable :** à vie adverse égale, un deck dont les dégâts par tour ont une variance plus grande a une horloge moyenne plus longue que $L/\mu$, et l'écart suit la borne de Lorden.

**Protocole :** sur les horloges seules simulées (`Clock.lethal`), relever $T$ et $O$ partie par partie, vérifier $\mathbb{E}[T] = (L + \mathbb{E}[O])/\mu$ sur la phase où la loi des dégâts est stable, et comparer des decks de même $\mu$ et de variances différentes.

**Statut :** théorèmes démontrés ; l'écart au jeu réel est à mesurer.

**Dans le code :** `lethal.ceil_hits` calcule $\lceil L/p \rceil$ ; `mean_turn` renvoie l'horloge moyenne.

**Liens :** parents ← 11.3, 9.1 ; enfants → 13.6, 13 (le combat), 10 (les lignes de kill).

---

### 11.3 Le prix de la vie dans une course

**En bref.** Un point de vie vaut la probabilité qu'il soit décisif. Contre des dégâts par paquets de 3, seuls certains points de vie comptent.

**Nature :** théorème dans un modèle de course pure, puis une hypothèse pour le jeu réel.

**Énoncé (joueur) :** à 20 points de vie contre un adversaire qui fera au plus 8 dégâts, prendre un coup ne coûte presque rien. À 4 points de vie contre du burn, chaque point vaut une partie.

**Modèle local (course pure).** On suppose que l'adversaire gagne si et seulement si le total $D$ des dégâts qu'il m'infligera d'ici la fin de la partie atteint ma vie, et que $D$ ne dépend pas de ma vie actuelle. Alors $W(L) = P(D < L)$, et pour une vie entière :

$$\boxed{\ \Delta_L W = W(L + 1) - W(L) = P(D = L)\ }$$

*Preuve.* $P(D < L + 1) - P(D < L) = P(D = L)$ pour $D$ à valeurs entières. $\square$

**Lecture.** Un point de vie vaut **la probabilité qu'il soit décisif**, c'est-à-dire que les dégâts adverses tombent pile sur ma vie actuelle. Le prix de la vie se lit donc dans la loi des dégâts adverses :

- Loin de la masse de cette loi, le prix est presque nul : on peut payer en vie ou prendre des coups.
- Près de son mode, le prix est maximal : on bloque, on gagne de la vie.

**Exemple : contre un deck burn.** Je pioche, et je sais que je tuerai l'adversaire à mon tour 6. L'adversaire, qui commence, joue le deck de Bolts du chapitre 9 : il a six tours pour me tuer avant moi. Sur 200 000 mélanges, ma probabilité de gagner selon ma vie :

| Ma vie $L$ | 15 | 16 | 17 | 18 | 19 | 20 | 21 |
|---|---|---|---|---|---|---|---|
| $W(L)$ | 2,8 % | 7,0 % | 7,0 % | 7,0 % | 20,0 % | 20,0 % | 20,0 % |
| Prix du point suivant | 4,2 | 0 | 0 | 13,0 | 0 | 0 | 22,4 |

Les dégâts arrivent par 3, donc un point de vie ne compte que s'il me fait passer au-dessus d'un multiple de 3 : à 19, je survis à 18 dégâts ; à 18, non. Passer de 18 à 19 vaut 13 points de probabilité ; passer de 19 à 20 ne vaut rien. À 20, payer 1 point de vie pour un fetchland est gratuit ici ; à 19, le même point coûte 13 points de probabilité.

**Domaine de validité.** Le modèle suppose que $D$ ne dépend pas de $L$. C'est faux dès que l'adversaire **adapte** son plan à ma vie : il passe en mode burn quand je suis bas. La dépendance rend la loi de $D$ conditionnelle, mais l'intuition reste : la valeur marginale de la vie est concentrée là où l'adversaire peut finir la partie.

**Le modèle de référence : la ruine du joueur.** Une course est une **chaîne de Markov absorbante**, qui se calcule exactement par sa matrice fondamentale (Kemeny et Snell, 1960). Son cas le plus simple est la **ruine du joueur** : une marche aléatoire de pas ±1 entre deux murs (Feller, 1968). Dans la marche symétrique, la probabilité de survie est **linéaire** dans le capital, donc chaque unité a le même prix.

En Magic, les dégâts arrivent **par paquets** : une attaque de 3, un Lightning Bolt. Le prix de la vie n'est plus constant. Il se concentre aux **seuils de létalité**, les valeurs où un paquet devient mortel. Le théorème ci-dessus, prix $= P(D = L)$, généralise donc la ruine du joueur à des sauts de taille variable.

**Prédiction testable :** le prix d'un point de vie est presque **plat** quand les dégâts adverses arrivent un par un, et il a des **pics** aux seuils de létalité quand ils arrivent par paquets. Plus précisément, le prix mesuré $\hat\Delta_L W$ (5.2) suit la courbe de $P(D = L)$ estimée par la simulation de l'horloge adverse. Il est faible à vie haute contre un deck lent, et élevé à vie basse contre du burn.

**Protocole :** des parties appariées $L$ contre $L + 1$, à plusieurs niveaux de vie et contre plusieurs decks. On compare la courbe mesurée à $P(D = L)$ donné par le modèle d'horloge (`effect_graph/lethal.py`).

**Statut :** à mesurer.

**Liens :** parents ← 2.3, 5.2 ; enfants → 11.1 (les courses), 13.2 (bloquer ou prendre).

---

### 11.4 Le tempo est un taux, et un tour a un prix

**En bref.** Le tempo est une vitesse. Un tour gagné vaut la probabilité que la course se joue à un tour près.

**Nature :** définition, puis un théorème.

**Énoncé (joueur) :** le tempo, c'est faire plus que l'adversaire avec le même temps. Un Daze ou un Wasteland ne prennent pas de carte à l'adversaire : ils lui prennent un tour.

**Modèle local.** Les tours sont l'**axe** du temps, pas une ressource (2.1). Le tempo est donc un **taux** : la quantité de ressources primaires qu'un joueur convertit en avance vers sa fin de partie, **par tour**. Pour l'horloge de dégâts, le taux de $i$ au tour $t$ est $\mu^i_t = \mathbb{E}[X^i_t]$, l'avance moyenne de l'horloge. Une **action de tempo** est une action qui change le rapport des taux plutôt que les stocks : elle accélère ma conversion (un sort à coût réduit) ou ralentit celle de l'adversaire (renvoyer un permanent, contrer un sort à bas coût, détruire un terrain).

**Définition (le prix d'un tour).** Une action qui **retarde de $\delta$ tours** l'horloge adverse transforme $T^{-i}$ en $T^{-i} + \delta$. Son effet sur la valeur s'appelle le **prix de $\delta$ tours**.

**Théorème (le prix d'un tour est la probabilité d'une course serrée).** Dans une course pure où $i$ commence, avec la convention du théorème 1 de 11.1 ($i$ gagne si $T^i \le T^{-i}$), retarder l'horloge adverse de $\delta$ tours vaut :

$$\Delta W = P\big(T^{-i} < T^i \le T^{-i} + \delta\big).$$

*Preuve.* La valeur passe de $P(T^i \le T^{-i})$ à $P(T^i \le T^{-i} + \delta)$. La différence est la probabilité de l'événement où la première inégalité est fausse et la seconde vraie. $\square$

Le prix d'un tour est donc la probabilité que la course soit **perdue d'un tour ou moins**. C'est l'analogue temporel du prix d'un point de vie $P(D = L)$ (11.3) : il est grand quand les deux horloges sont proches, et presque nul quand l'une domine l'autre. Ce théorème est notre dérivation ; nous l'avons vérifié par Monte Carlo sur deux lois d'horloge arbitraires.

**Lecture.**

- **Contre un deck plus rapide**, un tour gagné peut valoir beaucoup : c'est le rôle des cartes de tempo pour un deck qui a l'initiative (12.3).
- **Contre un deck beaucoup plus lent**, un tour ne vaut presque rien, et dépenser une carte pour le gagner est un mauvais échange. Un même Daze n'a donc pas de valeur fixe : son prix dépend de l'écart entre les deux horloges.
- **Le taux de change carte contre tour** est le rapport des prix (5.4). Il n'est pas fixe, ce qui est la forme rigoureuse du constat des joueurs qu'il n'existe pas de taux de change fixe entre tempo et avantage de cartes (Wizards of the Coast, 2014 ; Feldman, comme précédent).

**Un moteur dans une course.** Poser un moteur (9.3), c'est **retarder sa propre horloge** maintenant pour l'accélérer plus tard. Dans une course, son horizon n'est plus fixé à l'avance : c'est l'horloge de l'adversaire $T^{-i}$, le tour où il me tue. Le théorème ci-dessus en donne le prix : le tour perdu coûte la probabilité que la course se joue à un tour près, et le moteur ne rapporte que dans les parties où $T^{-i}$ laisse le temps de le rembourser.

**Exemple : le miroir de Bolts, avec et sans moteurs.** On reprend les decks jouets de 9.3 : le joueur qui commence joue soit le deck de Bolts de base, soit la version avec 4 moteurs de pioche ; l'adversaire, qui pioche, joue toujours le deck de base. Sur 100 000 paires de mélanges (ce tirage donne 54,1 % au miroir de base, contre 53,9 % pour celui de 11.1 : l'écart est l'erreur de simulation) :

| Vie de départ des deux joueurs | deck de base | 4 moteurs à 2 mana | 4 moteurs à 3 mana |
|---|---|---|---|
| 20 | 54,1 % | 47,3 % | 42,7 % |
| 40 | 44,5 % | 77,2 % | 75,0 % |

À 20 points de vie, la course est courte : les moteurs à 3 mana coûtent plus de 11 points de victoire. À 40, la même carte en rapporte 30, et la version à 2 mana près de 33. Le moteur ne change pas ; c'est l'horizon que lui laisse l'adversaire qui change. Le tableau montre au passage un effet de 2.5 : à 40 points de vie, la partie dure assez pour que la carte de plus du joueur qui pioche compte davantage que le tour d'avance du joueur qui commence (44,5 % seulement pour ce dernier).

**Domaine de validité :** une course pure, et un retard qui décale toute l'horloge adverse. Un retard réel est souvent partiel (le permanent renvoyé revient au tour suivant, mais le mana dépensé pour le relancer manque ailleurs) et peut changer la **forme** de la loi, pas seulement la décaler.

**Prédiction testable :** la valeur mesurée d'une carte de tempo (5.2) croît avec la probabilité que la course se joue à un tour près, estimée à partir des deux horloges. Elle est maximale dans les miroirs de decks rapides et faible contre les decks de contrôle.

**Protocole :** mesurer par parties appariées la valeur d'un effet « retarder d'un tour » (un renvoi en main sur la première menace adverse) dans plusieurs matchups, et la comparer à $P(T^{-i} < T^i \le T^{-i} + 1)$ estimée par les horloges simulées.

**Statut :** théorème démontré dans la course pure ; la prédiction est à mesurer.

**Dans le code :** les nœuds `clock_pressure` et `clock_disruption` de `strategic_graph.py` sont les deux faces de ce taux, mais avec des poids fixes ; le théorème dit que leur poids devrait dépendre de l'écart entre les horloges.

**Liens :** parents ← 2.1, 5.4, 11.1 ; enfants → 12.2 (le tempo comme archétype), 20.3, 20.4 (le déni de ressources).

---

## Ce qui existe

- **Les chaînes de Markov absorbantes** (Kemeny et Snell, 1960) et la **ruine du joueur** (Feller, 1968) sont les modèles classiques des duels où l'on s'arrête quand l'un des deux est à zéro. **L'identité de Wald** (1944) et **l'inégalité de Lorden** (1970) sont des piliers de la théorie du renouvellement.
- **Chez les joueurs,** la course (« racing ») est analysée depuis longtemps sous la forme « qui a le plus de dégâts par tour », et la valeur d'un point de vie comme « ça dépend ». L'article de Wizards of the Coast (2014) sur le tempo et l'avantage de cartes, et l'idée de ressources nettes de Feldman, sont les précédents les plus proches.
- **Ce que ce chapitre ajoute :** la formule de victoire d'une course à horloges indépendantes, le prix exact d'un point de vie ($P(D = L)$) et d'un tour ($P(T^{-i} < T^i \le T^{-i} + \delta)$), et la correction de dépassement de l'horloge.

## Ce qui casse au niveau suivant

Dès qu'un joueur peut **bloquer**, ses créatures ne servent plus seulement à attaquer : elles changent l'horloge adverse. Les deux horloges ne sont plus indépendantes, et la chaîne doit contenir les créatures en jeu. Dès qu'il peut **contrer** ou **détruire**, il choisit quoi ralentir. C'est le niveau 3 : le combat (chapitre 13) et l'interaction (chapitre 15).

## À ta table

1. **Compare ta courbe à la sienne.** Ta vitesse ne vaut rien seule ; ce qui compte, c'est la probabilité que tu tues avant lui. Dans un miroir parfait, celui qui commence gagne environ 54 % des parties.
2. **Compte tes points de vie en paquets.** Contre un deck qui frappe par 3, seuls les multiples de 3 comptent. Paie tes points de vie avec ton fetchland quand tu restes dans le même paquet.
3. **Un tour gagné vaut beaucoup dans une course serrée, et presque rien sinon.** Dans le miroir de Bolts, gagner un tour vaut environ 19 points pour celui qui commence et 31 pour celui qui pioche ; contre un deck plus lent de deux tours, environ 8.

## Références du chapitre

Probabilités et processus stochastiques :
- Kemeny, J. G., & Snell, J. L. (1960). *Finite Markov Chains*. Van Nostrand.
- Feller, W. (1968). *An Introduction to Probability Theory and Its Applications*, Vol. 1 (3rd ed.). Wiley.
- Wald, A. (1944). *On cumulative sums of random variables*. The Annals of Mathematical Statistics 15(3), 283–296. DOI 10.1214/aoms/1177731235.
- Lorden, G. (1970). *On excess over the boundary*. The Annals of Mathematical Statistics 41(2), 520–527. DOI 10.1214/aoms/1177697092.
- Efron, B. (1979). *Bootstrap methods: Another look at the jackknife*. Annals of Statistics 7(1), 1–26.

Contrôle optimal et recherche opérationnelle :
- Dorfman, R. (1969). *An economic interpretation of optimal control theory*. American Economic Review 59(5), 817–831.
- Lanchester, F. W. (1916). *Aircraft in Warfare: The Dawn of the Fourth Arm*. Constable.

Littérature de joueurs (citée comme précédent) :
- Wizards of the Coast (2014). *Tempo & Card Advantage: A Delicate Balance*. magic.wizards.com.
- Feldman, R. *Why We Need To Kill Tempo (And How to Replace It)*. StarCityGames.
