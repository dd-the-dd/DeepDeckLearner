# 18. Ce que vaut une carte dans son deck

Ton ami a mis quatre Moonshadow dans son deck noir, et elles ne font rien : des 1/1 qui attendent. Dans le deck de son voisin, plein de fetchlands et d'artefacts qu'on sacrifie, la même carte devient une 4/4 avec la menace au deuxième tour. La carte n'a pas changé ; le deck, si. Le chapitre 5 a montré qu'une ressource n'a pas de prix fixe. Une carte non plus. Sa valeur dépend des autres cartes du deck, de la probabilité de la lancer tôt et de la probabilité de déclencher ses capacités. Ce chapitre définit la **valeur marginale** d'une carte dans un deck et la mesure par des parties appariées (18.1). Il l'illustre avec Moonshadow (18.2), qu'il compare à sa version vierge et à sa version vanilla, puis passe aux paires de cartes avec la **synergie** (18.3) et au partage de la valeur entre toutes les cartes avec la **valeur de Shapley** (18.4). Tous les exemples sont calculés sur un même petit deck jouet.

> **Hypothèses.** Celles du niveau 3 (chapitre 13) : les joueurs interagissent, et tout ce qui est en jeu est visible. Les exemples chiffrés de ce chapitre se placent même au niveau 1 (sans adversaire), pour isoler l'effet du deck ; les mesures prévues, elles, se font en parties complètes. On ajoute :
>
> - **H34.** La taille du deck est fixe : retirer une carte, c'est la remplacer. Par défaut, on la remplace par une **carte vierge**, qui occupe une pioche et ne fait rien (2.1).
> - **H35.** Les politiques des deux joueurs sont fixées pendant une comparaison, graines comprises. Toute valeur de carte est donc **relative à ces politiques**.
> - **H36.** La valeur se mesure contre un adversaire donné, ou contre un méta donné ; contre un méta, c'est la moyenne pondérée des valeurs contre chaque deck.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| La carte « sans texte » : vierge ou vanilla (2.6) | Choix du contrefactuel de référence | Inférence causale | Pearl (2009) |
| « Cette carte est bonne dans ce deck » | Valeur marginale ; effet causal d'une intervention | Économie ; inférence causale | Pearl (2009) |
| Comparer le deck avec et sans la carte | Contrefactuels appariés, nombres aléatoires communs, bootstrap | Simulation, statistiques | Glasserman (2004) ; Efron (1979) |
| Pouvoir lancer la carte à temps (6.3) | Loi hypergéométrique, exacte sans pioche supplémentaire (6.1) ; programmation dynamique sinon | Probabilités | Feller (1968) ; Bellman (1957) |
| La synergie | Effet d'interaction, différence seconde, supermodularité (complémentarité) | Plans factoriels ; économie | Milgrom et Roberts (1990) ; Kritz et Gaina (2025) |
| La synergie dans tout le deck | Indice d'interaction de Shapley | Jeux coopératifs | Grabisch et Roubens (1999) |
| La part d'une carte dans la force du deck | Valeur de Shapley | Jeux coopératifs | Shapley (1953) ; Castro, Gómez et Tejada (2009) |
| « Ces cartes sont jouées ensemble » (EDHREC) | *Lift* d'une règle d'association : une corrélation | Fouille de données | EDHREC (2026), cité comme précédent |
| La quatrième copie apporte moins que la première | Rendements marginaux décroissants | Économie, probabilités | notre dérivation (18.4) |

---

### 18.1 La valeur marginale d'une carte, mesurée par parties appariées

**En bref.** Une carte vaut ce que le deck perd quand on la remplace par une carte qui ne fait rien. On le mesure en jouant les mêmes parties, avec et sans elle : seules les parties où elle est vue comptent.

**Nature :** définition, un théorème sur la mesure, puis une hypothèse.

**Énoncé (joueur) :** pour savoir si une carte est bonne dans mon deck, je joue le deck avec elle et le deck sans elle, et je compare. Mais « sans elle », c'est avec quoi à la place ?

**Modèle local.** On définit la **valeur marginale** de la carte $c$ dans le deck $D$, contre un adversaire donné et sous les politiques en vigueur :

$$V(c \mid D) = W(D) - W\big(D[c \to c_\circ]\big),$$

où $D[c \to c_\circ]$ est le deck $D$ dans lequel une copie de $c$ est remplacée par une **carte vierge** $c_\circ$ : une carte sans type, sans coût et sans texte, comme dans le test de 2.1.

**Pourquoi une carte vierge.** Le format impose la taille du deck : on ne peut pas « retirer » une carte sans en mettre une autre. La carte vierge est la référence la plus neutre : elle occupe une pioche et ne fait rien. On mesure donc ce que la carte apporte **par rapport à une pioche morte**. Deux autres références sont utiles :

- **l'échange** $W(D) - W(D[c \to c'])$ contre une carte précise $c'$, qui répond à la question du joueur : « vaut-elle mieux que celle que je mettrais à la place ? » ;
- **toutes les copies** $W(D) - W(D[c^{\times k} \to c_\circ^{\times k}])$, qui mesure la place de la carte dans le plan du deck.

Contre une distribution d'adversaires $p$ (le méta), la valeur est la moyenne $\sum_j p_j V(c \mid D, D_j)$. Elle est linéaire en $p$, comme celle d'un hoser (16.3).

**La mesure.** On joue $n$ parties avec $D$ et $n$ parties avec $D[c \to c_\circ]$, **sur les mêmes mélanges** : la carte vierge prend la place exacte de la copie de $c$ dans l'ordre de la bibliothèque, et toutes les autres cartes restent où elles sont. Ce sont les nombres aléatoires communs de 5.2 (Glasserman, 2004). L'intervalle de confiance se calcule par bootstrap sur les paires (Efron, 1979). La valeur peut s'exprimer dans la monnaie du deck (17.3).

**Théorème (seules les parties où la carte est touchée comptent).** On suppose les politiques déterministes, sachant l'information de chaque joueur, et les mélanges communs. Disons que la copie est **touchée** dans une partie si un joueur la voit ou si un effet la lit : elle est piochée, révélée, cherchée, meulée, ou comptée par une capacité. Alors, dans toute partie où elle n'est pas touchée, les deux parties appariées sont identiques, et :

$$V(c \mid D) = P(\text{touchée}) \cdot E\big[Y(D) - Y(D[c \to c_\circ]) \ \big|\ \text{touchée}\big].$$

*Preuve.* Tant que la copie n'est pas touchée, aucun joueur ni aucun effet ne distingue $c$ de $c_\circ$ : les observations sont les mêmes, donc les actions aussi, et l'état évolue de la même façon. Si elle n'est jamais touchée, les deux parties ont la même issue et la différence est nulle. On conclut en conditionnant sur l'événement « touchée ». $\square$

**Conséquences.**

- **La réduction de variance est forte.** Toutes les parties où la carte reste au fond de la bibliothèque donnent une différence exactement nulle. Seules les autres contribuent à la variance.
- **On sépare la fréquence et l'effet.** $P(\text{touchée})$ dépend de la place de la carte (une copie de plus, une pioche de plus), et l'effet conditionnel dit ce qu'elle fait quand on l'a. Une carte forte mais rarement vue et une carte moyenne souvent vue peuvent avoir la même valeur.

**Exemple : ce que l'appariement fait gagner.** Une seule copie d'une carte, dans un deck de 60 : au tour 6, en commençant, j'ai vu 12 cartes, donc $P(\text{touchée}) = 12/60 = 20 \%$. Supposons (nombres illustratifs) que, quand elle est touchée, je gagne 60 % du temps avec elle et 50 % avec la carte vierge, et 50 % sinon. Sa valeur est $0{,}20 \times 10 = 2$ points. Pour l'estimer à $\pm 1$ point près (intervalle à 95 %) :

- avec deux séries **indépendantes**, il faut environ **19 200 parties par série** (variance de la différence 0,500) ;
- avec des parties **appariées**, environ **3 800 paires** (variance 0,100), même en supposant, au pire, que les issues des parties touchées sont indépendantes entre elles.

L'appariement divise ici le travail par 5, parce que 80 % des paires ont une différence exactement nulle. Sur le deck jouet de 18.2 (quatre copies de Moonshadow, 100 000 mélanges), 29 % des paires seulement diffèrent, et la variance est divisée par 2,0.

**Le contraste avec le taux de victoire « quand la carte est piochée ».** Une statistique répandue chez les joueurs compare le taux de victoire des parties où la carte a été piochée à celui des autres. C'est une **corrélation**. Les parties longues voient plus de cartes, donc une carte piochée est plus souvent associée aux parties longues, qu'elle y soit pour quelque chose ou non. La mesure appariée compare la même partie avec et sans la carte : elle mesure l'effet causal (Pearl, 2009).

*Exemple (nombres illustratifs).* Un deck agressif gagne 80 % des parties qui finissent au tour 4 (20 % des parties), 50 % de celles qui finissent au tour 6 (40 %) et 30 % de celles qui finissent au tour 8 (40 %), soit 48 % au total. On y met quatre copies d'une carte **qui ne fait rien**. Comme les parties longues voient plus de cartes, on la pioche dans 53 % des parties courtes et dans 67 % des parties longues. Résultat du calcul : le taux de victoire « quand la carte est piochée » vaut **46,5 %**, et « quand elle ne l'est pas » **50,4 %**. Une carte sans effet semble coûter 4 points. La mesure appariée, elle, donne exactement 0.

**Domaine de validité :** $V$ dépend du deck, de l'adversaire et des politiques. Le théorème suppose des politiques déterministes ; avec des politiques aléatoires, on partage aussi leurs graines entre les deux parties, et l'égalité redevient vraie tant que la carte n'est pas touchée.

**Prédiction testable :** pour toute carte, la part des paires de différence non nulle est au plus $P(\text{touchée})$, et la variance de l'estimateur apparié est nettement plus faible que celle de deux séries indépendantes de même taille.

**Protocole :** pour quelques cartes d'Izzet Delver, $n$ paires de parties avec la substitution en place, puis le même nombre de parties sans appariement ; on compare les intervalles de confiance par bootstrap.

**Statut :** à mesurer. L'outil est à construire avec ceux du chapitre 24.

**Liens :** parents ← 2.1 (la carte vierge), 2.6 (la version vanilla), 5.2, 17.3 ; enfants → 18.2, 18.3, 18.4, 7 (le mulligan).

---

### 18.2 L'exemple fondateur : Moonshadow dépend de son deck

**En bref.** Moonshadow grandit à chaque fois qu'une carte de permanent va au cimetière. Sa valeur est donc une fonction du deck : elle croît avec le nombre de cartes qui la nourrissent.

**Nature :** hypothèse, avec un modèle.

**Énoncé (joueur) :** Moonshadow est forte dans un deck plein de cartes bon marché qui mettent des permanents au cimetière : des fetchlands, des sorts de meule à un mana. Elle peut alors être une 4/4 avec la menace dès le tour 2. Sans ces cartes, elle reste une 2/2, moins bonne que Dragon's Rage Channeler, qui devient une 3/3 volante avec le delirium. La force d'une carte dépend du deck, de la capacité à la jouer tôt et de la capacité à déclencher ses capacités.

**Les cartes, lues dans l'IR.**

- **Moonshadow** coûte {B}. C'est une 7/7 avec la menace, qui arrive en jeu avec six compteurs -1/-1 : une 1/1 en entrant. Quand une ou plusieurs cartes de permanent vont dans le cimetière de son contrôleur, et tant qu'elle a un compteur -1/-1, elle en retire un. Le déclencheur est agrégé (`oneOrMore`) : un **événement** retire un compteur, quel que soit le nombre de cartes qu'il déplace.
- **Dragon's Rage Channeler** coûte {R}. C'est une 1/1. Chaque sort non créature lancé lui fait surveiller 1 (regarder la carte du dessus et la mettre au cimetière si on veut). Avec le delirium, elle devient une 3/3 volante, qui doit attaquer.

**Modèle local.** Soit $E_t$ le nombre d'événements « carte de permanent vers mon cimetière » produits depuis l'arrivée de Moonshadow jusqu'au tour $t$. Sa puissance est :

$$P_{\text{Moonshadow}}(t) = 1 + \min(6, E_t).$$

Moonshadow est une 2/2 après un événement, et une 4/4 après trois. Pour qu'elle soit une 4/4 au tour 2, il faut qu'elle arrive au tour 1 et que trois événements aient lieu d'ici l'attaque du tour 2 : par exemple une fetchland sacrifiée, un sort de meule à un mana qui touche un permanent, et un artefact qui se sacrifie.

Notons $\lambda(D)$ le **taux d'événements** que produit le deck, en événements par tour. C'est une ressource propre au deck (17.1), et ses pourvoyeurs sont lus dans l'IR. La valeur de Moonshadow se décompose alors en trois facteurs, ceux de l'énoncé du joueur :

$$V(\text{Moonshadow} \mid D) \approx \sum_t \underbrace{P(\text{lancée au tour } t)}_{\text{jouabilité (6.3)}} \cdot \underbrace{E\big[\text{gain d'horloge} \mid t,\ \lambda(D)\big]}_{\text{déclenchement et effet}}.$$

Le premier facteur dépend de la courbe de mana du deck. Le second dépend de $\lambda(D)$ : il est faible quand le deck produit peu d'événements, et grand quand il en produit plusieurs par tour. Le même raisonnement vaut pour Dragon's Rage Channeler, avec le delirium (8.3) au lieu de $E_t$.

**Exemple : la taille de Moonshadow selon le nombre de pourvoyeurs.** On suppose Moonshadow dans la main de départ, lancée au tour 1 en commençant, et $F$ pourvoyeurs à zéro mana dans le deck, chacun produisant un événement le tour où on le pioche (sans compter les fetchlands, qui ajoutent au plus un événement par tour à partir du tour 2). Le nombre d'événements à l'attaque du tour $t$ suit une loi hypergéométrique sur les $5 + t$ autres cartes vues parmi 59 :

| Pourvoyeurs $F$ | Force moyenne au tour 2 | au tour 3 | au tour 4 | $P(\text{au moins } 4/4)$ au tour 3 |
|---|---|---|---|---|
| 0 | 1,00 | 1,00 | 1,00 | 0 % |
| 4 | 1,47 | 1,54 | 1,61 | 0,6 % |
| 8 | 1,95 | 2,08 | 2,22 | 6,8 % |
| 12 | 2,42 | 2,63 | 2,83 | 19,8 % |

La force croît à peu près linéairement avec $F$ : chaque groupe de quatre pourvoyeurs ajoute environ une demi-unité de force au tour 3. La « 4/4 au tour 2 » de l'énoncé est un bon tirage, pas le cas moyen.

**Exemple : Moonshadow contre sa carte vierge et contre sa version vanilla.** Les jeux emboîtés de 2.6 donnent deux références pour mesurer une carte : la **carte vierge** (ce que vaut la carte par rapport à une pioche morte) et la **version vanilla**, de mêmes type, coût, force et endurance, sans texte (ce que vaut le texte). Pour Moonshadow, la version vanilla est une **7/7 pour {B}** : les six marqueurs $-1/-1$ font partie du texte.

On simule un deck jouet sans adversaire (niveau 1), en commençant : 20 terrains, 4 Moonshadow, 8 pourvoyeurs à zéro mana (joués dès qu'une Moonshadow est en jeu, un événement chacun), 16 créatures vanilla 2/2 pour deux mana, 12 cartes vierges. Chaque tour, on joue un terrain, les Moonshadow, puis les 2/2, puis les pourvoyeurs, et on attaque avec tout ce qui le peut. La valeur $W$ est la probabilité d'avoir infligé 20 dégâts au tour 6. On remplace les quatre Moonshadow en place, sur les mêmes 100 000 mélanges (graine fixe ; erreur type inférieure à 0,2 point) :

| Les 4 copies sont | $P(\text{tuer au tour } 5)$ | $P(\text{tuer au tour } 6)$ | tour de kill moyen |
|---|---|---|---|
| des cartes vierges | 0,0 % | 23,1 % | 7,88 |
| Moonshadow | 12,1 % | 51,6 % | 6,83 |
| des 7/7 vanilla pour {B} | 46,1 % | 66,4 % | 5,77 |

D'où, au tour 6 :

- la **valeur marginale** contre la carte vierge, $V(c \mid D) = 51{,}6 - 23{,}1 = +28{,}5$ points ;
- la **valeur du texte** contre la version vanilla, $V_{\text{texte}} = 51{,}6 - 66{,}4 = -14{,}8$ points.

La valeur du texte de Moonshadow est **négative** : son texte est surtout un **défaut** (six marqueurs), et la capacité qui retire les marqueurs ne rachète qu'une partie de ce défaut. C'est ce défaut qui « paie » son coût d'un mana : une 7/7 pour un mana sans texte n'existe pas, parce qu'elle serait trop forte. La référence vanilla mesure donc ce que le texte ajoute **ou retire** par rapport à la ligne de type ; pour les cartes dont le texte est un prix à payer, elle est négative.

**Ce que dit le modèle.** La valeur de Moonshadow n'est pas une propriété de la carte. C'est une fonction **croissante de $\lambda(D)$**. Celle de Dragon's Rage Channeler est une fonction croissante de la probabilité du delirium, qui dépend de la **diversité des types** du deck. Les deux courbes peuvent se croiser : il existe des decks où Moonshadow vaut plus, et d'autres où c'est Dragon's Rage Channeler.

**Domaine de validité :** le modèle ignore les blocages et les réponses adverses, qui touchent différemment une créature avec la menace et une créature volante. Il suppose que les pourvoyeurs sont joués dès que possible ; en réalité, un pourvoyeur coûte aussi du mana et une carte.

**Prédiction testable :**

1. $V(\text{Moonshadow} \mid D)$ croît avec le nombre de pourvoyeurs bon marché du deck ;
2. il existe un nombre de pourvoyeurs au-delà duquel l'échange de Dragon's Rage Channeler contre Moonshadow a une valeur positive, et en deçà duquel elle est négative.

**Protocole :** une famille de decks qui ne diffèrent que par le nombre de pourvoyeurs (0, 4, 8, 12), remplacés sinon par des cartes neutres de même coût ; pour chacun, la valeur d'échange de 18.1 entre les deux créatures, en parties appariées, avec bootstrap. On cherche le point de bascule.

**Statut :** calculé dans le deck jouet sans adversaire ; à mesurer en parties complètes.

**Dans le code :** `factors.stat_feeders` liste les pourvoyeurs de l'événement de Moonshadow, et `stat_measure` en tire un taux d'événements par tour (`eventsPerTurn`). `factors.measure_growth` compare l'horloge du deck avec Moonshadow nourrie et affamée, sur les mêmes ordres de bibliothèque.

**Liens :** parents ← 2.6, 6.3, 8.3, 13.5, 17.1, 18.1 ; enfants → 18.3, 11 (les horloges).

---

### 18.3 La synergie : un effet d'interaction

**En bref.** Deux cartes sont en synergie si elles valent plus ensemble que la somme de ce qu'elles valent séparément. On le mesure avec quatre versions du deck : avec les deux, avec l'une, avec l'autre, sans aucune.

**Nature :** définition, puis une hypothèse.

**Énoncé (joueur) :** Moonshadow et les fetchlands, c'est une synergie : ensemble elles valent plus que séparément. Murktide Regent et Dragon's Rage Channeler, c'est plus compliqué : ils se disputent le cimetière.

**Modèle local.** Pour deux cartes $A$ et $B$ d'un deck, on note $W(A, B)$ la valeur du deck avec les deux, $W(A)$ avec $A$ seule (toutes les copies de $B$ remplacées par des cartes vierges), $W(B)$ avec $B$ seule, et $W(\varnothing)$ sans aucune des deux. La **synergie** de $A$ et $B$ est l'effet d'interaction :

$$I(A, B) = W(A, B) - W(A) - W(B) + W(\varnothing).$$

C'est une **différence seconde** : l'effet de $B$ quand $A$ est là, moins l'effet de $B$ quand $A$ n'est pas là. On l'écrit aussi :

$$I(A, B) = \big[W(A, B) - W(A)\big] - \big[W(B) - W(\varnothing)\big].$$

- $I > 0$ : les cartes sont **complémentaires**. Chacune augmente la valeur de l'autre. En économie, c'est la **supermodularité** : des choix qui se renforcent et tendent à être adoptés ensemble (Milgrom et Roberts, 1990).
- $I < 0$ : les cartes sont **substituables** (elles font la même chose, et la seconde apporte moins) ou **en conflit** (8.6).
- $I = 0$ : leurs effets s'additionnent.

En statistique, c'est l'effet d'interaction d'un **plan factoriel** $2 \times 2$ : deux facteurs (la présence de $A$, la présence de $B$) à deux niveaux. On mesure les quatre bras sur les mêmes mélanges, avec la substitution en place de 18.1, et un bootstrap sur les quadruplets.

**Exemple : le plan $2 \times 2$ de Moonshadow et des pourvoyeurs.** Sur le deck jouet de 18.2 (les 16 créatures 2/2 toujours présentes), on remplace en place les 4 Moonshadow, les 8 pourvoyeurs, ou les deux, par des cartes vierges. Probabilité de tuer au tour 6 :

| | avec les pourvoyeurs | sans les pourvoyeurs |
|---|---|---|
| **avec Moonshadow** | 51,6 % | 32,6 % |
| **sans Moonshadow** | 23,1 % | 23,1 % |

Sans Moonshadow, les pourvoyeurs ne font rien (on ne les joue jamais) : leur effet est nul. Avec Moonshadow, ils ajoutent $51{,}57 - 32{,}63 = 18{,}94$ points. L'interaction vaut :

$$I = 51{,}57 - 32{,}63 - 23{,}11 + 23{,}11 = 18{,}94 \text{ points}.$$ Toute la valeur des pourvoyeurs est une valeur de **synergie**. C'est le cas extrême d'une paire « pourvoyeur, lecteur » : un chemin de longueur deux dans le graphe d'effets, prédiction 1 ci-dessous.

**Représentation.** Le plan $2 \times 2$ est un carré dont les coins sont les quatre decks. La synergie est l'écart entre les deux diagonales : $[W(A, B) + W(\varnothing)] - [W(A) + W(B)]$. Si les effets s'additionnaient, les deux diagonales seraient égales.

**Le précédent académique.** Kritz et Gaina (2025) proposent une définition stricte de la synergie dans les jeux : un ensemble d'éléments dont la valeur diffère de la somme des valeurs de ses éléments. Ils l'appliquent aux échecs, à League of Legends et à Magic. Pour Magic, faute de données de parties, ils prennent comme valeur le rapport des dégâts au mana dépensé. La différence seconde ci-dessus est la même idée, avec la probabilité de victoire comme valeur et une mesure causale par parties appariées.

**La synergie dans tout le deck : l'indice d'interaction de Shapley.** $I(A, B)$ mesure l'interaction dans **un** contexte, le deck complet. Mais $A$ et $B$ peuvent interagir différemment selon les autres cartes présentes. Grabisch et Roubens (1999) définissent un indice qui fait la moyenne de l'interaction sur tous les sous-ensembles $S$ des autres cartes. Avec $v(S)$ la valeur du deck où seules les cartes de $S$ sont présentes (les autres remplacées par des cartes vierges) et $n$ le nombre de cartes distinctes :

$$I^{\text{Sh}}_{AB} = \sum_{S \subseteq N \setminus \{A, B\}} \frac{|S|!\,(n - |S| - 2)!}{(n - 1)!} \big[v(S \cup \{A, B\}) - v(S \cup \{A\}) - v(S \cup \{B\}) + v(S)\big].$$

C'est l'extension de la valeur de Shapley (18.4) aux paires ; Grabisch et Roubens l'obtiennent à partir d'axiomes, dont la linéarité, le joueur nul et la symétrie.

*Exemple.* Dans le deck jouet, avec trois groupes de cartes (Moonshadow, pourvoyeurs, 2/2), l'interaction de Moonshadow et des pourvoyeurs vaut 18,9 points quand les 2/2 sont là, et 4,2 points quand ils sont remplacés par des cartes vierges : sans les 2/2, Moonshadow seule tue rarement au tour 6, même nourrie. L'indice de Grabisch et Roubens fait la moyenne des deux, avec des poids $1/2$ et $1/2$ : **11,6 points**. La synergie d'une paire dépend donc du reste du deck.

**Prédiction : une synergie suppose un chemin dans le graphe d'effets.** Le graphe d'effets (5.1) relie les cartes aux ressources qu'elles produisent et consomment. L'hypothèse est que $|I(A, B)|$ n'est nettement non nul que si l'une des conditions suivantes est vraie :

1. **un chemin** : $A$ produit une ressource que $B$ consomme ou lit (la fetchland produit l'événement que lit Moonshadow) ;
2. **une place partagée** : $A$ et $B$ consomment la même ressource (delve et delirium, 8.6), ce qui donne $I < 0$ ;
3. **un seuil commun** : $A$ et $B$ nourrissent le même seuil (deux types différents pour le delirium).

Sans aucune de ces relations, l'interaction est petite. Mais le troisième cas est plus fréquent qu'on ne le croit : dans le deck jouet, Moonshadow et les 2/2, qui ne partagent aucune ressource, ont (pourvoyeurs présents) une interaction de **+24,2 points**, parce qu'ils nourrissent le même seuil, les 20 dégâts à infliger avant le tour 6. Aucun des deux groupes ne tue seul assez vite. Elle n'est pas exactement nulle, parce que $W$ est bornée par 1 : deux cartes fortes sans lien saturent la probabilité de victoire, ce qui donne une petite interaction négative. On mesure donc aussi $I$ sur l'échelle logit, $\log\big(W / (1 - W)\big)$, qui atténue cet effet de saturation.

**Le contraste avec le *lift* d'EDHREC.** Le site EDHREC, une référence des joueurs de Commander, recommande des cartes par leur *lift* : la fréquence à laquelle deux cartes sont jouées ensemble, rapportée à ce que le hasard prédirait (EDHREC, 2026). C'est une mesure de **co-occurrence** dans les listes publiées, comme les règles d'association de la fouille de données. Elle est **corrélationnelle** : elle dit ce que les joueurs mettent ensemble, pas ce qui fait gagner ensemble. Deux cartes peuvent être souvent jouées ensemble parce qu'elles servent le même thème, sans interaction sur $W$ ; et une vraie synergie peut être rare si personne ne l'a encore trouvée. La différence seconde mesure l'effet causal de la paire. Le *lift* reste un bon **générateur d'hypothèses** : les paires à fort *lift* sont des candidates à mesurer.

**Domaine de validité :** $I(A, B)$ dépend du deck, du matchup et des politiques. Une politique qui ne sait pas exploiter une paire ne voit pas sa synergie : la synergie mesurée est **relative à la politique**, comme toute valeur (méthode, règle 2).

**Prédiction testable :** sur un échantillon de paires de cartes d'un deck, les paires reliées par un chemin, une place partagée ou un seuil commun ont des $|\hat I|$ significativement plus grands que les paires sans relation ; les paires en conflit sur une place ont $\hat I < 0$.

**Protocole :** tirer des paires des deux classes (reliées ou non, d'après le graphe d'effets), mesurer $\hat I$ par plan $2 \times 2$ apparié, comparer les distributions par bootstrap. Contrôle : comparer le classement des paires par $\hat I$ et par *lift*.

**Statut :** exemple calculé dans le deck jouet ; la prédiction est à mesurer.

**Dans le code :** `factors.deck_factors` relie chaque statistique à ses lecteurs (`payoffs`) et à ses pourvoyeurs (`feeders`) : chaque couple (pourvoyeur, lecteur) est un chemin de longueur deux, donc une paire candidate de synergie positive. `factors._from_graveyard_feeders` donne les cartes qui vident le cimetière, candidates à une synergie négative avec celles qui le lisent.

**Liens :** parents ← 5.1, 8.6, 18.1 ; enfants → 18.4, 12 (les archétypes comme ensembles de cartes complémentaires), 10 (les combos).

---

### 18.4 La valeur de Shapley d'une carte, et une copie de plus ou de moins

**En bref.** Pour partager la force d'un deck entre ses cartes, on fait arriver les cartes une à une dans tous les ordres possibles, et on donne à chacune la moyenne de ce qu'elle ajoute. C'est la valeur de Shapley.

**Nature :** définition, un théorème cité, un théorème (notre dérivation), puis une hypothèse.

**Énoncé (joueur) :** dans mon deck, quelle part de la victoire revient à chaque carte ? Et si je passe de trois à quatre copies, qu'est-ce que je gagne ?

**Modèle local : le deck comme jeu coopératif.** On voit les cartes distinctes d'un deck comme les **joueurs** d'un jeu coopératif. Pour un ensemble $S$ de cartes, la **fonction caractéristique** $v(S)$ est la valeur du deck où seules les cartes de $S$ sont présentes, les autres remplacées par des cartes vierges. La **valeur de Shapley** de la carte $c$ (Shapley, 1953) est la moyenne de sa contribution marginale sur tous les ordres d'arrivée des cartes :

$$\varphi_c = \sum_{S \subseteq N \setminus \{c\}} \frac{|S|!\,(n - |S| - 1)!}{n!} \big[v(S \cup \{c\}) - v(S)\big].$$

**Théorème (Shapley, 1953).** La valeur de Shapley est l'unique répartition qui vérifie quatre axiomes :

- **efficacité** : $\sum_c \varphi_c = v(N) - v(\varnothing)$, la valeur du deck moins celle d'un deck de cartes vierges ;
- **symétrie** : deux cartes qui jouent le même rôle reçoivent la même part ;
- **joueur nul** : une carte qui n'apporte jamais rien reçoit 0 ;
- **additivité** : la valeur pour la somme de deux jeux est la somme des valeurs. Avec la linéarité qui en découle, la valeur contre un méta est la moyenne pondérée des valeurs contre chaque deck.

**Exemple : la valeur de Shapley exacte du deck jouet.** On prend comme « joueurs » les trois groupes de cartes du deck jouet de 18.2 : M (les 4 Moonshadow), F (les 8 pourvoyeurs) et B (les 16 créatures 2/2). On mesure $v(S)$, la probabilité de tuer au tour 6, pour les $2^3 = 8$ coalitions, les groupes absents étant remplacés par des cartes vierges, sur les mêmes 100 000 mélanges :

| Coalition $S$ | aucun | M | F | B | M, F | M, B | F, B | M, F, B |
|---|---|---|---|---|---|---|---|---|
| $v(S)$ | 0,0 % | 0,0 % | 0,0 % | 23,1 % | 4,2 % | 32,6 % | 23,1 % | 51,6 % |

Il y a $3! = 6$ ordres d'arrivée. Pour M, par exemple, sa contribution vaut 0 s'il arrive premier, 4,2 après F, 9,5 après B, et 28,5 s'il arrive en dernier ; la formule pondère ces cas par $2/6$, $1/6$, $1/6$ et $2/6$. On obtient :

| Groupe | Valeur de Shapley $\varphi$ | Valeur marginale dans le deck complet |
|---|---|---|
| M (Moonshadow) | 11,8 points | 28,5 points |
| F (pourvoyeurs) | 7,0 points | 18,9 points |
| B (créatures 2/2) | 32,8 points | 47,3 points |
| **somme** | **51,6 points** $= v(N) - v(\varnothing)$ | 94,7 points |

Les valeurs de Shapley somment exactement à la force du deck (efficacité). Les valeurs marginales, elles, somment à presque deux fois plus : chaque synergie y est comptée une fois pour chacune des cartes qui y participent. C'est pourquoi on ne peut pas « expliquer » un deck par ses valeurs marginales.

Au tour 5, le même calcul donne $\varphi = 4{,}2$, $4{,}2$ et $3{,}8$ points, pour une force totale de 12,1 points : à cet horizon, aucun groupe ne tue sans les deux autres, la valeur est presque entièrement une interaction à trois, et Shapley la partage presque également.

**Valeur marginale ou valeur de Shapley.** $V(c \mid D)$ de 18.1 est la contribution de $c$ quand **toutes** les autres cartes sont là. $\varphi_c$ fait la moyenne sur toutes les coalitions. Les deux répondent à des questions différentes :

- **$V(c \mid D)$ sert à modifier le deck** : que perd-on en retirant la carte, toutes les autres restant en place ?
- **$\varphi_c$ sert à expliquer le deck** : quelle part de sa force revient à chaque carte ? Une synergie y est partagée : chaque carte d'une paire reçoit la moitié de leur interaction. Dans un deck à Moonshadow, une part de la force de Moonshadow est attribuée aux fetchlands qui la nourrissent.

La même idée sert à expliquer les prédictions des modèles appris (Lundberg et Lee, 2017), et à répartir la variance en analyse de sensibilité (Owen, 2014 ; 17.2).

**L'estimation.** Le calcul exact demande $2^n$ valeurs de $v$, hors de portée avec une vingtaine de cartes distinctes. Castro, Gómez et Tejada (2009) l'estiment par **échantillonnage de permutations** : on tire des ordres d'arrivée au hasard, et on fait la moyenne des contributions marginales de $c$ ; le coût est polynomial. Chaque permutation demande $n + 1$ valeurs de $v$, chacune mesurée par des parties sur des mélanges communs (5.2).

**Une copie de plus ou de moins.** Le format fixe la taille du deck, donc ajouter une copie de $c$ oblige à retirer une carte $x$. La valeur de cet ajustement est :

$$W(D + c - x) - W(D) = \big[W(D + c - x) - W(D - x)\big] + \big[W(D - x) - W(D)\big],$$

où $D - x$ remplace $x$ par une carte vierge. Le premier crochet est la valeur d'une copie de plus de $c$, le second la perte due au retrait de $x$. L'approximation qui somme ces deux valeurs, chacune mesurée sur $D$, fait une erreur égale à leur interaction (18.3).

**Théorème (les copies ont des rendements décroissants pour l'accès).** Dans un deck de $N$ cartes, soit $a_k$ la probabilité d'avoir au moins une copie de $c$ parmi $n$ cartes vues quand le deck en contient $k$. L'apport de la $(k+1)$-ième copie est :

$$a_{k+1} - a_k = \frac{\binom{N - k - 1}{n - 1}}{\binom{N}{n}},$$

qui décroît strictement avec $k$ (pour $n \ge 2$ et $N - k - 1 \ge n - 1$).

*Preuve.* $a_k = 1 - \binom{N - k}{n} / \binom{N}{n}$. Par la relation de Pascal, $\binom{N - k}{n} - \binom{N - k - 1}{n} = \binom{N - k - 1}{n - 1}$. Ce coefficient décroît quand $k$ augmente, puisque $\binom{M}{n - 1}$ est croissant en $M$. $\square$

C'est une formule élémentaire, que nous n'avons pas trouvée écrite sous cette forme ; nous l'avons vérifiée numériquement.

**Exemple.** Dans un deck de 60 cartes, au tour 4 en commençant (10 cartes vues), la probabilité d'avoir vu au moins une copie vaut 16,7 % avec une copie, 30,8 % avec deux, 42,7 % avec trois et 52,8 % avec quatre. Chaque copie apporte donc 16,7, puis 14,1, puis 11,9, puis 10,1 points d'accès : la quatrième vaut 60 % de la première. Elle donne la forme des rendements pour **l'accès** à la carte. Elle ne dit rien de la valeur d'une **deuxième** copie en main.

**Lecture (joueur).** Pour une carte dont on ne veut qu'**un** exemplaire en main (une pièce de combo, un permanent légendaire), la quatrième copie apporte moins que la première : sa valeur suit $a_{k+1} - a_k$. Pour une carte dont chaque copie agit (un sort de burn, une menace de plus), les copies en main s'additionnent et les rendements décroissent moins vite.

**Domaine de validité :** la valeur de Shapley dépend du choix des joueurs (les cartes distinctes, ou chaque copie) et de la référence $v(\varnothing)$ (le deck de cartes vierges). Les mesures de $v(S)$ pour des $S$ très petits portent sur des decks qui ne ressemblent à rien ; elles sont valides comme contrefactuels, mais une politique entraînée sur des decks réels peut y jouer mal.

**Prédiction testable :**

1. la somme des $\hat\varphi_c$ estimés retrouve $\hat v(N) - \hat v(\varnothing)$ dans les intervalles de confiance (un contrôle de la mesure) ;
2. la valeur mesurée de la $k$-ième copie décroît avec $k$ pour les cartes « à un exemplaire utile », et décroît moins vite pour les cartes dont chaque copie agit ;
3. dans un deck à Moonshadow, une part significative de la force du deck est attribuée par $\varphi$ aux pourvoyeurs du cimetière, plus que leur valeur marginale isolée ne le laisse croire.

**Protocole :** échantillonnage de permutations (Castro, Gómez et Tejada, 2009) avec mélanges communs et bootstrap ; pour les copies, des decks qui ne diffèrent que par le nombre de copies de $c$ (0 à 4), complétés par des cartes vierges, en parties appariées.

**Statut :** formule des rendements démontrée et vérifiée numériquement ; valeur de Shapley calculée sur le deck jouet ; les prédictions sont à mesurer en parties complètes.

**Liens :** parents ← 17.2, 18.1, 18.3 ; enfants → 12 (le plan du deck), 21 (l'explication d'une évaluation), 25 (hiérarchiser les arguments).

---

## Ce qui existe

- **La valeur de Shapley** (Shapley, 1953) est l'outil standard de partage de la valeur dans les jeux coopératifs ; elle sert aujourd'hui surtout à expliquer les modèles d'apprentissage (Lundberg et Lee, 2017). Son estimation par échantillonnage (Castro, Gómez et Tejada, 2009) la rend calculable pour des dizaines de joueurs.
- **La synergie comme différence seconde** est l'effet d'interaction des plans factoriels ; Kritz et Gaina (2025) en proposent une définition pour les jeux, appliquée à Magic avec une valeur simplifiée.
- **Chez les joueurs**, les sites de statistiques donnent des taux de victoire « quand la carte est piochée », et EDHREC un *lift* de co-occurrence. Ce sont des corrélations.
- **Ce que ce chapitre ajoute :** la mesure causale par substitution en place, le théorème qui réduit la variance aux parties où la carte est touchée, la distinction entre référence vierge et référence vanilla, et des exemples calculés de synergie et de valeur de Shapley sur un même deck jouet.

## Ce qui casse au niveau suivant

Les exemples de ce chapitre se jouent sans adversaire, et les mesures prévues avec un adversaire **visible**. Au niveau 4 (chapitre 19), une carte vaut aussi par ce qu'elle **cache** ou **révèle** : une carte en main vaut plus si l'adversaire ne sait pas qu'elle y est, et la valeur de Thoughtseize vient en partie de l'information. La valeur marginale doit alors se mesurer avec des politiques qui raisonnent sur des croyances. Au niveau 5 (chapitre 20), le méta change, et la valeur d'une carte, linéaire en la distribution des adversaires (H36), change avec lui.

## À ta table

1. **Ne juge pas une carte sur le taux de victoire « quand elle est piochée ».** Dans l'exemple, une carte qui ne fait rien y perd 4 points, seulement parce que les parties longues la voient plus souvent.
2. **Une carte vaut ce que ton deck lui donne.** Moonshadow passe d'une force moyenne de 1 à 2,6 au tour 3 quand on passe de 0 à 12 pourvoyeurs. Avant de la jouer, compte ce qui la nourrit.
3. **La quatrième copie vaut moins que la première, pour une carte dont une seule suffit.** Au tour 4, elle n'apporte plus que 60 % de l'accès de la première : pour une pièce de combo, une troisième copie et une carte qui la cherche valent souvent mieux.

## Références du chapitre

Jeux coopératifs et valeur :
- Shapley, L. S. (1953). *A value for n-person games*. In H. W. Kuhn & A. W. Tucker (dir.), *Contributions to the Theory of Games II*, Annals of Mathematics Studies 28, 307–317. Princeton University Press.
- Grabisch, M., & Roubens, M. (1999). *An axiomatic approach to the concept of interaction among players in cooperative games*. International Journal of Game Theory 28(4), 547–565. DOI 10.1007/s001820050125.
- Castro, J., Gómez, D., & Tejada, J. (2009). *Polynomial calculation of the Shapley value based on sampling*. Computers & Operations Research 36, 1726–1730. DOI 10.1016/j.cor.2008.04.004.
- Owen, A. B. (2014). *Sobol' indices and Shapley value*. SIAM/ASA Journal on Uncertainty Quantification 2(1), 245–251. DOI 10.1137/130936233.
- Lundberg, S. M., & Lee, S.-I. (2017). *A unified approach to interpreting model predictions*. NeurIPS 2017.

Synergie et complémentarité :
- Kritz, J., & Gaina, R. (2025). *When 1+1 does not equal 2: Synergy in games*. Prépublication, arXiv:2502.10304. Non évaluée par les pairs.
- Milgrom, P., & Roberts, J. (1990). *The economics of modern manufacturing: Technology, strategy, and organization*. American Economic Review 80(3), 511–528.

Probabilités, simulation et causalité (déjà dans `methode.md`) :
- Feller, W. (1968). *An Introduction to Probability Theory and Its Applications*, Vol. 1 (3rd ed.). Wiley.
- Bellman, R. (1957). *Dynamic Programming*. Princeton University Press.
- Glasserman, P. (2004). *Monte Carlo Methods in Financial Engineering*. Springer.
- Efron, B. (1979). *Bootstrap methods: Another look at the jackknife*. Annals of Statistics 7(1), 1–26.
- Pearl, J. (2009). *Causality* (2nd ed.). Cambridge University Press.

Littérature de joueurs (non académique, citée comme précédent) :
- EDHREC (2026). *Changelog: Replacing Synergy with Lift on EDHREC's Card Pages*. edhrec.com. Le *lift* y est défini comme la fréquence de jeu commun de deux cartes rapportée à celle qu'attendrait le hasard ; il remplace l'ancien « synergy score », une différence de taux d'inclusion.
