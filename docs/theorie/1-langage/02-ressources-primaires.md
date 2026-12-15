# 2. Les ressources primaires et les règles par défaut

Avant de parler de stratégie, il faut savoir de quoi on parle. Quand tu t'assois pour jouer, avant que la moindre carte ne fasse quoi que ce soit, tu as déjà des choses : 20 points de vie, une main de sept cartes, une bibliothèque, le droit de jouer un terrain par tour. Les économistes appellent ça des **inputs primaires**, et ce chapitre emprunte leur vocabulaire pour dire précisément ce que **les règles seules** donnent à chaque joueur. Il décrit aussi les **règles par défaut**, comme « une créature lancée va sur le champ de bataille », que presque toutes les cartes suivent.

Le chapitre avance du plus pauvre au plus riche. On joue d'abord une partie imaginaire avec des **cartes vierges**, sans type ni texte, pour isoler ce que les règles donnent à tous (2.1 à 2.3). On ajoute le hasard du mélange et l'asymétrie de celui qui commence (2.4, 2.5). On donne ensuite un type aux cartes, ce qui fait apparaître les **règles par défaut** (2.6). On ajoute enfin le texte des cartes, qui apporte ses propres règles (2.7). Tout le reste en est dérivé (chapitre 3) ou en modifie les règles (chapitre 16).

> **Ce que ce chapitre pose.** Le langage n'a pas encore d'hypothèses de jeu : il nomme les choses. On se place dans une partie à deux joueurs, avec les règles complètes de Magic (*Comprehensive Rules*, notées CR) et des decks de 60 cartes.

## Le pont


| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| ressource primaire / dérivée | input primaire / bien intermédiaire ; variable exogène / endogène | économie | Leontief (1936) ; Miller et Blair (2009) |
| vie, bibliothèque, main, cimetière | stocks d'un système dynamique | dynamique des systèmes | Sterman (2000) |
| droit de terrain, bassin de mana | stock périssable à durée de vie fixe | recherche opérationnelle | Nahmias (1982) |
| perdre à 0 vie, piocher dans une bibliothèque vide | état absorbant d'une chaîne de Markov | probabilités | Kemeny et Snell (1960) |
| une carte et ses capacités | un paquet de ludèmes | systèmes généraux de jeu | Piette et al. (2020) |
| « chaque carte apporte ce qu'il faut surveiller » | représentation factorisée ; règles ECA ; appariement incrémental | IA, bases de données | Boutilier et al. (2000) ; Forgy (1982) |
| le mélange du deck | coup de la nature ; permutation aléatoire | théorie des jeux, probabilités | Kuhn (1953) ; Feller (1968) |
| commencer ou piocher | avantage du premier joueur | théorie des jeux, économie | Allis (1988) ; Lieberman et Montgomery (1988) |
| les règles par défaut des types (une créature va en jeu, un éphémère au cimetière) | logique des défauts, raisonnement non monotone ; héritage | logique, informatique | Reiter (1980) ; Cardelli et Wegner (1985) |

---

### 2.1 Les inputs primaires : ce que les règles fournissent

**En bref.** Les règles seules donnent à chaque joueur quatre stocks (vie, bibliothèque, main, cimetière) et deux droits qui expirent (jouer un terrain, garder du mana). Tout le reste vient des cartes.

**Nature :** définition.

**Énoncé (joueur) :** ce que les règles me donnent sans qu'aucune carte agisse : de la vie, une bibliothèque, une main, un cimetière, le droit de jouer un terrain par tour et un bassin de mana. Le reste se construit à partir de ça.

**Modèle local : exogène et endogène.** En modélisation, une variable est **exogène** quand sa valeur ou son évolution est fixée **hors du système** étudié, et **endogène** quand le système la détermine lui-même. Le modèle entrées-sorties de Leontief applique ce partage à une économie (Miller et Blair, 2009) :

- les **inputs primaires**, comme la terre et le travail, ne sont produits par aucun secteur ; ils viennent de l'extérieur ;
- les **biens intermédiaires** sont produits par un secteur et consommés par un autre.

En Magic, on prend pour **système** l'ensemble des cartes, et pour **extérieur** les règles du jeu. Les règles jouent le rôle de la nature qui fournit les inputs primaires, et les cartes celui des secteurs qui les transforment.

On écrit chaque flux d'une ressource $R$ comme la somme d'une part exogène, donnée par les règles, et d'une part endogène, donnée par les cartes :

$$\Delta R = \underbrace{\Delta R^{\text{règles}}}_{\text{exogène}} + \underbrace{\Delta R^{\text{cartes}}}_{\text{endogène}}$$

où :

- $R$ est une ressource quelconque, par exemple le nombre de cartes en main ;
- $\Delta R$ est sa variation pendant une étape de jeu (positive si elle monte, négative si elle baisse) ;
- $\Delta R^{\text{règles}}$ est la part de cette variation que les règles imposent d'elles-mêmes (la pioche du tour, par exemple) ;
- $\Delta R^{\text{cartes}}$ est la part due aux effets des cartes (Brainstorm, par exemple).

- $R$ est un **input primaire** si sa part exogène n'est pas nulle, ou si les règles y attachent une fin de partie.
- $R$ est **dérivée** si tous ses flux sont endogènes : seules des cartes la font vivre (chapitre 3).

Une ressource primaire peut **aussi** recevoir des flux endogènes. Brainstorm fait bouger la bibliothèque et la main. Ce qui la rend primaire, c'est que les règles la font bouger **même sans** carte.

**Le test des cartes vierges** est notre procédure **opérationnelle** pour faire ce partage. Imaginons une partie jouée avec des cartes **vierges**, sans type, sans coût et sans texte. Toute part endogène y est nulle, donc ce qui bouge encore n'a que des flux exogènes. Une ressource est primaire si elle existe dans cette partie et que les règles seules la déplacent, la renouvellent, la font expirer ou y attachent une fin de partie.

Le test sépare trois classes. Elles reprennent des catégories établies :

| Classe | Ressource | Ce que font les règles avec des cartes vierges |
|---|---|---|
| **Stock primaire** : une accumulation qui décrit l'état du système (Sterman, 2000) | vie $L$ | 20 au départ (CR 103) ; fin de partie à $L \le 0$ (CR 704.5a) |
| | bibliothèque $\ell$ | le deck mélangé (CR 103) ; une pioche par tour (CR 504.1) ; fin de partie si on pioche avec $\ell = 0$ (CR 704.5b) |
| | main $h$ | la main de départ (CR 103) ; reçoit la pioche ; limite de main au nettoyage (CR 402.2, 514.1) |
| | cimetière $g$ | reçoit la défausse du nettoyage, la seule entrée possible avec des cartes vierges |
| **Droit primaire, périssable** : un stock périssable à durée de vie fixe (Nahmias, 1982) | terrain par tour $d_t$ | 1 droit par tour (CR 305.2), qui se renouvelle et se perd à la fin du tour |
| | bassin de mana $p$ | existe pour chaque joueur (CR 106.4) et se vide à la fin de chaque étape et de chaque phase (CR 500.4) |
| **Dérivé** : un bien intermédiaire, entièrement endogène (chapitre 3) | champ de bataille, exil, compteurs, production de mana | rien n'y entre jamais avec des cartes vierges |

L'état primaire d'un joueur est donc :

$$\sigma^i = (\underbrace{L^i,\ \ell^i,\ h^i,\ g^i}_{\text{stocks}},\ \underbrace{d^i_t,\ p^i}_{\text{droits périssables}})$$

où l'exposant $i$ désigne le joueur (1 ou 2), et :

- $L^i$ est sa vie, en points de vie ;
- $\ell^i$ est le nombre de cartes dans sa bibliothèque ;
- $h^i$ est le nombre de cartes dans sa main ;
- $g^i$ est le nombre de cartes dans son cimetière ;
- $d^i_t$ vaut 1 s'il peut encore jouer un terrain pendant le tour $t$, et 0 sinon ;
- $p^i$ est le mana dans son bassin.

La lettre grecque $\sigma$ (sigma) désigne tout le vecteur : l'état primaire du joueur.

**Pourquoi distinguer stocks et droits.** Un stock dure : une carte en main reste en main. Un **droit** est donné par les règles mais ne se remplit que par des cartes, et il **expire**. Le droit de jouer un terrain se perd à la fin du tour, et le mana du bassin à la fin de chaque étape ou phase. Cette péremption crée des concepts propres :

- faire flotter du mana ;
- les rituels, qui ne valent que dans la même étape ;
- le mana gardé, qui n'est utile que si un coup à vitesse instant peut le dépenser (chapitre 19) ;
- le terrain non joué, qui est une perte définitive (chapitre 20.4).

**Pourquoi le champ de bataille n'est pas primaire, alors que les règles le font bouger.** Les règles font mourir une créature d'endurance 0 et dégagent les permanents. Mais avec des cartes vierges, rien n'y entre jamais : le champ de bataille n'existe que comme **conversion** de ressources primaires, une carte de la main plus du mana ou un droit de terrain. L'exil et les compteurs, poison compris, sont dans le même cas. La défaite à 10 poisons (CR 704.5c) est une règle attachée **au type de compteur** (3.4). Le champ de bataille a pourtant des **flux par défaut**, qui existent dès que les cartes ont un type : c'est l'objet de 2.6.

**Ce qui n'est pas une ressource.**

- **Le temps (les tours)** est **l'axe** sur lequel les flux se mesurent, pas une quantité qu'on dépense. Le tempo devient un **taux** : des ressources converties par tour. L'horloge en fait le modèle (chapitre 11).
- **L'information** est un **second axe de l'état**. C'est la croyance de chaque joueur sur ce qui est caché : sa propre bibliothèque, la main adverse. Avec des cartes vierges elle ne compte pas, puisque toutes les cartes sont identiques. Le langage de description GDL-II (Thielscher, 2010) la formalise par les **perceptions** de chaque joueur : deux historiques perçus de la même façon sont indiscernables pour lui. Elle a sa mesure propre, en entropie et en valeur de l'information (chapitre 19).

L'état complet d'un joueur est donc le couple (ressources $\sigma^i$ et dérivées, croyance $b^i$), indexé par le temps $t$.

**Domaine de validité :** les formats à deux joueurs. En Commander, la vie de départ change, et la zone de commandement est un stock primaire de plus : elle existe et les règles y renvoient le commandant. Le test reste le même.

**Dans le code :** les nœuds `res:<joueur>:life`, `library`, `hand` et `graveyard` du graphe d'effets (`effect_graph/graph.py`, `RESOURCES`). Le droit de jouer un terrain correspond au nœud `landDrops`, et le bassin de mana au nœud `mana`.

**Liens :** enfants → 2.2, 2.3, 3.3.

---

### 2.2 Les flux réglementaires

**En bref.** Sans aucun effet de carte, une partie est une horloge très simple : une pioche par tour, le droit de jouer un terrain par tour, une défausse au-delà de sept cartes.

**Nature :** axiome de règle.

**Énoncé (joueur) :** sans aucun effet de carte, à chaque tour, je pioche une carte, j'ai le droit de jouer un terrain, et je défausse au nettoyage ce qui dépasse sept cartes.

**Attention : avec des cartes vierges, il n'y a pas de terrain.** Une carte vierge n'a aucun type, donc elle n'est pas un terrain et ne se lance pas non plus. Le droit de jouer un terrain existe, puisque ce sont les règles qui le donnent, mais il ne peut jamais servir. Le modèle ci-dessous est écrit pour le cas général (des cartes avec un type, mais sans effet) ; dans la partie à cartes vierges, on a simplement $u_t = 0$, $k_t = 0$ et $r_t = 0$ à chaque tour.

**Modèle local.** On suit le joueur actif pendant son tour numéro $t$ ($t = 1$ pour son premier tour), sans effet de carte. Les variables sont :

- $\ell_t$ : le nombre de cartes dans sa bibliothèque au début du tour $t$ ;
- $h_t$ : le nombre de cartes dans sa main au début du tour $t$, avant la pioche ;
- $g_t$ : le nombre de cartes dans son cimetière au début du tour $t$ ;
- $\delta_t$ (delta) : le nombre de cartes piochées à l'étape de pioche du tour $t$, 0 ou 1 ;
- $u_t$ : vaut 1 s'il a joué un terrain pendant le tour $t$, et 0 sinon ;
- $k_t$ : le nombre de cartes, autres que des terrains, qu'il a jouées de sa main pendant le tour $t$ ;
- $r_t$ : le nombre de ses sorts qui se sont résolus pendant le tour $t$ et sont allés au cimetière (éphémères et rituels) ;
- $d_t$ : son droit de terrain pendant le tour $t$, qui vaut 1 tant qu'il n'a pas joué de terrain, et 0 ensuite ;
- $h_t^{\text{fin}}$ : le nombre de cartes dans sa main à la fin du tour $t$, après le nettoyage.

Les flux sont alors :

- **Bibliothèque** (pioche, CR 504.1) :

$$\ell_{t+1} = \ell_t - \delta_t$$

  avec $\delta_t = 1$, sauf $\delta_t = 0$ au premier tour du joueur qui commence (CR 103.8).

- **Main en fin de tour** (défausse au nettoyage, CR 402.2 et 514.1) :

$$h_t^{\text{fin}} = \min\left(7,\ h_t + \delta_t - u_t - k_t\right)$$

- **Cimetière** (les cartes défaussées et les sorts résolus) :

$$g_{t+1} = g_t + \max\left(0,\ h_t + \delta_t - u_t - k_t - 7\right) + r_t$$

  Le terme $\max(0, \dots)$ est le nombre de cartes défaussées au nettoyage : ce qui dépasse sept cartes, ou zéro si la main en a sept ou moins.

- **Droit de terrain** (CR 305.2) : $d_t = 1$ au début du tour, puis $d_t \leftarrow d_t - u_t$ quand on joue un terrain.

**Conséquence.** Sans effet de carte, la main ne peut que transformer un flux constant d'une carte par tour, et le seul flux libre vers le champ de bataille est le terrain. **Tout avantage de ressources passe donc par des cartes qui ajoutent des flux** (pioches, recursion, mise en jeu gratuite) **ou qui changent les règles** (chapitre 16).

**Exemple : une partie avec des cartes vierges.** Deux joueurs jouent avec 60 cartes vierges. Pour le joueur qui commence, l'état primaire évolue ainsi :

| Tour | Vie $L$ | Bibliothèque $\ell$ | Main en fin de tour $h$ | Cimetière $g$ | Droit de terrain $d$ |
|---|---|---|---|---|---|
| départ | 20 | 53 | 7 | 0 | — |
| 1 | 20 | 53 (pas de pioche) | 7 | 0 | 1, perdu |
| 2 | 20 | 52 | 7 | 1 (défausse) | 1, perdu |
| 3 | 20 | 51 | 7 | 2 | 1, perdu |

Rien ne se joue : aucune carte vierge n'est un terrain, donc le droit de terrain expire à chaque tour sans servir, et chaque pioche finit au cimetière. C'est une **chaîne de Markov dégénérée** : un seul chemin possible, qui finit à la pioche dans une bibliothèque vide (2.3).

**Domaine de validité :** une partie à deux joueurs, sans effet de carte. Le joueur qui commence ne pioche pas à son premier tour (CR 103.8).

**Dans le code :** le calendrier de pioches et de terrains des simulateurs (`cast_report.Simulator`, `line_odds`).

**Liens :** parent ← 2.1 ; enfants → 6.1 (le mana), 5.1 (le réseau de flux).

---

### 2.3 Les fins de partie sont des états absorbants

**En bref.** Perdre, c'est entrer dans un état dont on ne sort plus. Les points de vie valent par leur distance à ce mur.

**Nature :** axiome de règle, et un théorème qui en découle.

**Énoncé (joueur) :** on perd à 0 point de vie, ou en piochant dans une bibliothèque vide. Ce sont les deux murs du jeu.

**Modèle local.** Vue comme une chaîne de Markov sur les états, la partie a des **états absorbants** :

$$\mathcal{A} = \{s : L^i(s) \le 0\} \ \cup\ \{s : i \text{ doit piocher et } \ell^i(s) = 0\} \qquad (\text{CR } 704.5a,\ 704.5b)$$

où $s$ désigne un état de la partie (tout ce qui décrit la table à un instant), $L^i(s)$ la vie du joueur $i$ dans cet état, $\ell^i(s)$ le nombre de cartes de sa bibliothèque, et $\mathcal{A}$ l'ensemble des états absorbants, ceux où la partie est finie. Le symbole $\cup$ veut dire « ou » : un état est absorbant s'il est dans l'un ou l'autre des deux ensembles.

**Théorème (horizon borné sans effet de carte).** Sans effet qui pioche plus, remet des cartes dans la bibliothèque ou empêche de perdre, un joueur dont la bibliothèque contient $\ell_0$ cartes après la main de départ perd au plus tard à la pioche du tour $\ell_0 + 1$. S'il commence la partie, c'est au tour $\ell_0 + 2$, puisqu'il ne pioche pas au premier tour.

*Preuve.* Chaque tour du joueur retire exactement une carte de la bibliothèque (2.2). Après $\ell_0$ pioches, $\ell = 0$, et la pioche suivante déclenche CR 704.5b. $\square$

**Pourquoi la vie est primaire alors qu'aucune règle ne la consomme.** Les règles ne font jamais baisser la vie d'elles-mêmes ; seules des cartes le font. Mais la vie **porte une condition de fin de partie**. Sa valeur ne vient donc pas de ce qu'elle produit : elle vient de la **distance au mur**. Le chapitre 11.3 en fait un modèle chiffré.

**Exemple.** Avec un deck de 60 cartes, il reste 53 cartes après la main de départ. Sans effet de carte, le joueur qui pioche perd à la pioche de son tour 54, et celui qui commence à la pioche de son tour 55. Personne n'y arrive dans une vraie partie, mais le théorème montre que **chaque partie sans boucle de cartes finit** : c'est la garantie que la chaîne de Markov du jeu de base est **absorbante**.

**Domaine de validité :** une partie à deux joueurs. Les cartes qui changent ces conditions (Platinum Angel, Laboratory Maniac, Thassa's Oracle) relèvent du chapitre 16.

**Liens :** parent ← 2.1 ; enfants → 16.2 (les règles qui changent les fins de partie), 11.3 (le prix de la vie), 11 (horloges).

---

### 2.4 L'état initial : une permutation aléatoire

**En bref.** Tout le hasard de Magic est dans le mélange : une permutation uniforme des cartes, que personne ne voit.

**Nature :** axiome de règle, et une définition.

**Énoncé (joueur) :** je connais mon deck, mais pas l'ordre de ma bibliothèque. Ma main de départ est un tirage de 7 cartes.

**Modèle local.** Avant la partie, chaque joueur mélange son deck (CR 103). On modélise le mélange comme une **permutation aléatoire uniforme** : pour un deck de $N$ cartes, les $N!$ ordres possibles ($N! = N \times (N-1) \times \dots \times 1$, « factorielle $N$ ») ont tous la même probabilité. Tout le hasard d'une partie de Magic vient de là, à l'exception des effets explicitement aléatoires (lancer une pièce, un dé).

Deux conséquences :

- **la main de départ suit une loi hypergéométrique.** Le nombre de cartes d'un type présent en $K$ exemplaires parmi les 7 cartes du dessus suit la loi hypergéométrique $\mathrm{Hyp}(N, K, 7)$, où $N$ est le nombre de cartes du deck, $K$ le nombre d'exemplaires du type de carte qui nous intéresse, et 7 le nombre de cartes tirées (Feller, 1968) ;
- **toute la partie est une fonction de deux permutations et des décisions.** Une fois les deux ordres fixés, le jeu est déterministe, sauf effets aléatoires. C'est ce qui rend possible la mesure par **nombres aléatoires communs** (24.1) : on rejoue la même paire de permutations avec et sans la modification étudiée.

**En théorie des jeux,** ce mélange est un **coup de la nature** (Kuhn, 1953) joué au début de la partie, dont aucun joueur n'observe le résultat. Chaque joueur ne connaît que la liste de son deck (4.5).

**Exemple : la main de départ.** Avec 24 terrains sur 60 cartes, la loi hypergéométrique donne le nombre de terrains dans la main de sept cartes :

| Terrains en main | 0 | 1 | 2 | 3 | 4 | 5 | 6 ou 7 |
|---|---|---|---|---|---|---|---|
| Probabilité | 2,2 % | 12,1 % | 26,9 % | 30,9 % | 19,6 % | 6,9 % | 1,4 % |

Il y a $60! \approx 8{,}3 \times 10^{81}$ ordres possibles pour un deck de 60 cartes, plus que le nombre d'atomes estimé dans l'univers observable. On ne les énumère jamais : on calcule des lois comme celle-ci, ou on en tire au hasard.

**Domaine de validité :** un mélange réellement aléatoire, ce qu'exigent les règles de tournoi. Le mulligan, qui change la main de départ, relève du chapitre 7.

**Liens :** parents ← 2.1 ; enfants → 6.1 (le mana), 24.1 (les parties appariées), 7 (le mulligan).

---

### 2.5 Commencer ou piocher : l'asymétrie du premier joueur

**En bref.** Commencer, c'est échanger une carte contre un tour d'avance. Ce que vaut cet échange dépend du matchup.

**Nature :** axiome de règle, puis une hypothèse.

**Énoncé (joueur) :** commencer donne un tour d'avance ; piocher donne une carte de plus. Contre un deck rapide, je veux commencer.

**Modèle local.** Le joueur qui commence ne pioche pas à son premier tour (CR 103.8). On compare les deux joueurs à un même tour $t$ de la partie :

- **le premier joueur** a joué un tour de plus : il a un droit de terrain de plus, donc jusqu'à un mana de plus (6.1) ;
- **le second joueur** a pioché une carte de plus.

L'asymétrie est donc un **échange imposé** de ressources : un tour de tempo contre une carte. Sa valeur est

$$\Delta_{\text{commencer}} = W(\text{commencer}) - W(\text{piocher}),$$

où $W(\text{commencer})$ est la probabilité de gagner la partie quand on commence, et $W(\text{piocher})$ celle de la gagner quand on joue second, avec les mêmes deux decks. $\Delta_{\text{commencer}}$ est donc ce que rapporte, en probabilité de victoire, le fait de commencer. Elle dépend des prix fictifs (5.4) : le prix du tempo contre celui d'une carte.

**Le pont.** En théorie des jeux, c'est l'**avantage du premier joueur**. Certains jeux à information parfaite sont gagnés par le premier joueur avec un jeu parfait, comme le Puissance 4 (Allis, 1988). Aux échecs, les blancs gagnent un peu plus souvent. Le go compense l'avantage par le **komi**, des points donnés au second joueur. En économie, l'avantage du pionnier sur un marché est un sujet classique (Lieberman et Montgomery, 1988).

**Ce que disent les données de joueurs** (citées comme précédent). Sur MTG Arena, les données de 17Lands montrent un écart typique d'environ 3 points de pourcentage en faveur du joueur qui commence. L'écart est plus grand dans les formats les plus rapides, et dans quelques formats très lents, le joueur qui pioche gagne plus souvent.

**Prédiction testable :** $\Delta_{\text{commencer}}$ croît avec la vitesse de l'horloge du matchup (chapitre 11). Il est grand entre deux decks aggro, et faible, voire négatif, entre deux decks de contrôle.

**Protocole :** des parties appariées où l'on échange seulement qui commence, sur les mêmes paires de mélanges, pour chaque matchup. On mesure $\Delta_{\text{commencer}}$ et on le compare à l'horloge.

**Statut :** à mesurer.

**Exemple : ce que vaut la carte de plus, sur un seul critère.** Prenons un deck de 60 cartes avec 24 terrains, et posons une seule question : « ai-je pu jouer un terrain à chacun de mes trois premiers tours ? » Avec une pioche par tour, c'est le cas exactement quand on a vu au moins 3 terrains parmi les cartes vues au tour 3 (6.1, théorème 2).

- **Celui qui commence** a vu 9 cartes à son tour 3 : sa main de 7, plus 2 pioches (il ne pioche pas au tour 1). La probabilité d'au moins 3 terrains parmi 9 cartes est de **78,9 %**.
- **Celui qui pioche** a vu 10 cartes à son tour 3 : sa main de 7, plus 3 pioches. La probabilité monte à **85,6 %**.

Ces deux nombres sont des calculs exacts de la loi hypergéométrique, vérifiés par simulation au chapitre 6. La différence, 6,7 points, est ce que la carte de plus rapporte **sur ce seul critère** : 7 parties sur 100 où celui qui pioche a ses trois terrains à temps, alors qu'il ne les aurait pas eus en commençant.

Ce n'est qu'un côté de la balance. Celui qui commence a joué son troisième tour **avant** celui qui pioche, et ce tour d'avance se mesure en dégâts infligés et en menaces posées plus tôt. Lequel des deux compte le plus, la carte ou le tour, c'est la course (chapitre 11) qui le dit.

**Liens :** parents ← 2.2, 5.4 ; enfants → 11 (les horloges), 20 (les matchups), 7 (le mulligan).

---

### 2.6 Les règles par défaut : le test des cartes vanilla

**En bref.** Presque toutes les cartes suivent les mêmes règles selon leur type. Le texte de la carte ne fait que les compléter ou les contredire.

**Nature :** définition, et un exemple de calcul.

**Énoncé (joueur) :** une créature lancée va sur le champ de bataille, peut attaquer au tour suivant et meurt si elle reçoit assez de blessures. Un éphémère va au cimetière après sa résolution. Presque toutes les cartes suivent ces règles, sans que leur texte le dise.

**Modèle local.** Le test des cartes vierges (2.1) retire tout aux cartes, même leur type. Il isole ce que les règles donnent **sans condition**. Or une grande partie des règles est **conditionnée par les attributs** d'une carte : son type, son coût, sa force et son endurance. On définit donc une suite de jeux emboîtés, du plus pauvre au plus riche :

| Jeu | Les cartes ont | Ce que les règles y font bouger |
|---|---|---|
| $G_{\text{vierge}}$ | rien | vie, bibliothèque, main, cimetière, droits (2.1) |
| $G_{\text{vanilla}}$ | type, coût, force et endurance, sans texte | en plus : le champ de bataille, le combat, le mana des terrains |
| $G_{\text{french}}$ | en plus, des mots-clés (vol, piétinement, lien de vie…) | en plus : les variantes de combat et de dégâts définies une fois pour toutes |
| $G_{\text{réel}}$ | le texte complet | en plus : tous les ludèmes propres à la carte (2.7) |

« Vanilla » et « French vanilla » sont des termes de joueurs. Une créature vanilla n'a aucun texte de règles ; une French vanilla n'a que des mots-clés.

**Les flux par défaut de $G_{\text{vanilla}}$.** Dès qu'une carte a un type, les règles lui attachent un comportement :

- un **sort de permanent** qui se résout devient un permanent sur le champ de bataille (CR 608.3) ;
- un **éphémère ou un rituel** qui se résout va au cimetière de son propriétaire (CR 608.2) ;
- un **terrain** se joue en consommant le droit de terrain (2.1), puis produit du mana : c'est le flux de 6.1 ;
- une **créature** subit le mal d'invocation (CR 302.6), peut attaquer et bloquer (CR 508, 509), inflige et reçoit des blessures de combat (CR 510), et meurt quand ses blessures atteignent son endurance (CR 704.5g).

**Les mots-clés de $G_{\text{french}}$** sont des ludèmes **standardisés** : chacun est défini une fois dans les règles (CR 702) et réutilisé par des centaines de cartes. Ce sont des ludèmes partagés, à mi-chemin entre la règle générale et le texte propre.

**La décomposition à trois niveaux.** On affine la décomposition exogène-endogène de 2.1. Le flux d'une ressource $R$ dû à une carte $c$ se décompose en :

$$\Delta R = \underbrace{\Delta R^{\text{règles}}}_{\text{sans condition}} + \underbrace{\Delta R^{\text{défaut}}(\text{attributs de } c)}_{\text{conditionné par le type}} + \underbrace{\Delta R^{\text{texte}}(c)}_{\text{propre à la carte}}.$$

Ici, $c$ est la carte, $R$ une ressource et $\Delta R$ sa variation. Le premier terme est ce que les règles font pour toutes les cartes (même vierges), le deuxième ce qu'elles font selon le type, le coût, la force et l'endurance de $c$, et le troisième ce qu'ajoute le texte propre de $c$.

Les deux premiers termes sont exogènes : ce sont les règles qui les fixent. Le troisième est endogène. Le champ de bataille est donc **dérivé** au sens de 2.1, puisqu'il n'a aucun flux dans $G_{\text{vierge}}$. Mais il a des **flux par défaut** dans $G_{\text{vanilla}}$, et ce sont eux qui fondent la théorie du combat (chapitre 13) et du mana (6.1).

**Le pont : le raisonnement par défaut et l'héritage.**

- **La logique des défauts** (Reiter, 1980) formalise des règles qui s'appliquent **sauf indication contraire** : « une créature lancée va sur le champ de bataille, sauf si un effet dit autre chose ». Ce raisonnement est **non monotone** : un nouveau fait, ici le texte d'une carte, peut annuler une conclusion par défaut. C'est exactement la règle d'or de Magic, selon laquelle la carte l'emporte sur les règles (CR 101.1).
- **L'héritage** de la programmation orientée objet (Cardelli et Wegner, 1985) en donne une image concrète. Un type est une **classe** qui fournit des méthodes par défaut ; une carte en est une instance, et son texte **redéfinit** ou ajoute des méthodes.
- **Le cadre Machinations** (5.1) s'applique au niveau vanilla : les types fixent les convertisseurs par défaut, par exemple « une carte et du mana deviennent une créature ».

**Exemple : l'horloge d'une créature vanilla.** Dans $G_{\text{vanilla}}$, une créature ne fait que ce que disent les règles par défaut, et on peut déjà calculer quelque chose : en combien de tours elle tue seule. On pose des hypothèses très fortes : l'adversaire, à 20 points de vie, ne bloque jamais, ne retire jamais la créature et ne gagne pas de vie, et rien d'autre ne lui inflige de dégâts.

- Une **1/1 lancée au tour 1** a le mal d'invocation et attaque à partir du tour 2. Il lui faut 20 attaques : l'adversaire meurt à **mon tour 21**.
- **Grizzly Bears, une 2/2 lancée au tour 2,** attaque à partir du tour 3. Il lui faut 10 attaques : l'adversaire meurt à **mon tour 12**.
- En général, une créature de force $f$ lancée à mon tour $t_0$ tue à mon tour $t_0 + \lceil 20 / f \rceil$, où $\lceil x \rceil$ est l'arrondi de $x$ à l'entier supérieur (il faut une attaque entière de plus pour finir le travail).

Ce calcul ne dit **pas** ce que vaut la carte. Il dit seulement ce que les règles par défaut lui permettent de faire quand rien d'autre n'intervient. La valeur d'une carte dépend de bien d'autres choses, qu'on ne sait pas encore écrire à ce stade du guide : le deck dans lequel elle est jouée, la probabilité de la piocher à temps (chapitre 6), celle de pouvoir la lancer, son effet sur la partie, la difficulté à la bloquer (chapitre 13), sa vulnérabilité aux sorts de destruction (chapitre 15). C'est l'objet du chapitre 18, au niveau 3, quand l'adversaire peut enfin répondre.

**Dans le code :** le moteur applique ces règles par défaut ; le graphe d'effets (`effect_graph/walker.py`) ne lit que le texte des cartes, traduit par le moteur (2.7), c'est-à-dire le terme $\Delta R^{\text{texte}}$. Les flux par défaut y sont implicites.

**Exemple : un ours vanilla.** Grizzly Bears est une créature 2/2 à deux mana, sans texte. Elle ne fait **que** ce que disent les règles par défaut : elle entre sur le champ de bataille, ne peut pas attaquer le tour où elle arrive, attaque et bloque ensuite, et meurt quand elle reçoit deux blessures. Elle est le point de référence de $G_{\text{vanilla}}$ : une carte comme Dragon's Rage Channeler a le même type et presque le même coût, et tout ce qui la distingue de l'ours est son texte. Seule, sans blocage ni réponse, l'ours tue un adversaire à 20 au tour 12 (exemple ci-dessus).

**Liens :** parents ← 2.1, 2.7 ; enfants → 3.3 (le champ de bataille), 6.1 (le mana), 18.1 (la valeur d'une carte), 13 (le combat).

---

### 2.7 Le principe d'importation : chaque carte apporte ses variables

**En bref.** Une carte est un petit paquet de règles. Chaque carte en jeu dit ce qu'il faut surveiller de plus, et rien d'autre ne compte.

**Nature :** définition, un théorème et une hypothèse.

**Énoncé (joueur) :** je ne surveille pas tout, tout le temps. Je suis mes ressources primaires, et chaque carte, là où elle agit, me dit quoi surveiller de plus. Moonshadow en jeu me fait compter les permanents qui vont au cimetière. Archive Trap en main me fait guetter les recherches adverses. Un Bowmasters adverse me fait compter mes pioches supplémentaires.

**Modèle local.** Quand le texte d'une carte contredit les règles, la carte l'emporte (CR 101.1). Les cartes sont donc **porteuses de règles**. Dans le vocabulaire des systèmes généraux de jeu, une carte est un **paquet de ludèmes**, des unités de règle compréhensibles (Piette et al., 2020). On y distingue la **forme**, les règles écrites, de la **fonction**, le comportement qui en émerge.

**La représentation intermédiaire.** Un ordinateur ne lit pas le texte anglais d'une carte. Le moteur de jeu du projet traduit chaque carte en une structure de données : la liste de ses capacités, et pour chacune son déclencheur, ses conditions, ses coûts et ses effets, écrits avec un petit vocabulaire fixe d'opérations (piocher, infliger des dégâts, mettre un marqueur…). Les informaticiens appellent ce genre de traduction une **représentation intermédiaire**, en anglais *intermediate representation*, abrégée **IR** : c'est le format qui se trouve entre le texte d'origine et l'exécution, comme dans un compilateur (Aho, Lam, Sethi et Ullman, 2006). Dans la suite du guide, « l'IR d'une carte » désigne cette traduction. Toutes les valeurs du guide sont lues dans l'IR, jamais dans le nom ou le texte des cartes.

Chez nous, l'IR est la forme, et le graphe d'effets, qui en déduit ce que la carte fait aux ressources, est la fonction. Chaque ludème lit certaines quantités. Pour une carte $c$ dans une zone $z$ (la main, le champ de bataille, le cimetière…), son IR donne $O(c, z)$, l'ensemble des **observables** que lisent ses capacités actives dans cette zone :

- les quantités qui ont un seuil : un compte, une dévotion, des types au cimetière (3.4) ;
- les événements que guettent ses déclencheurs, comme « un permanent va à mon cimetière » ou « un adversaire cherche dans sa bibliothèque » ;
- les conditions de ses coûts alternatifs, comme celle d'Archive Trap.

La zone où une capacité est active est donnée par l'IR : en jeu pour une capacité statique, en main pour le cycling ou un coût alternatif, au cimetière pour flashback ou dredge.

L'ensemble des variables suivies dans l'état $s$ est alors :

$$O(s) = \underbrace{O_{\text{règles}}}_{\sigma^1,\ \sigma^2,\ \theta} \ \cup \bigcup_{\substack{c \text{ dans une zone } z \\ \text{où elle est active}}} O(c, z)$$

où :

- $O(s)$ est l'ensemble des variables qu'il faut suivre dans l'état $s$ ;
- $O_{\text{règles}}$ est ce que les règles imposent de suivre pour tout le monde : les états primaires $\sigma^1$ et $\sigma^2$ des deux joueurs (2.1), et $\theta$ (thêta), les règles en vigueur dans la partie, que certaines cartes modifient (chapitre 16) ;
- le grand symbole $\bigcup$ fait la réunion, sur toutes les cartes $c$ qui se trouvent dans une zone $z$ où leurs capacités agissent, des observables $O(c, z)$ de chacune.

En mots : on suit ce que les règles imposent, plus ce que chaque carte active demande, et rien d'autre.

On distingue deux niveaux :

- **Les variables actives** : celles des cartes déjà dans une zone où elles agissent, des deux côtés de la table. Un Bowmasters adverse importe une variable de **mon** état : mes pioches supplémentaires.
- **Les variables potentielles** : celles des cartes encore dans ma bibliothèque, pondérées par la probabilité de les piocher à temps. Elles orientent le plan : on nourrit le cimetière avant même d'avoir pioché Moonshadow. C'est le niveau des statistiques de deck (chapitre 17).

**Théorème (suffisance).** Supposons que chaque capacité ne lise que ses observables $O(c, z)$, les ressources primaires et $\theta$. Alors le triplet $\big(\sigma,\ \theta,\ O(s)\big)$ suffit pour évaluer toutes les capacités de l'état $s$. Le reste de l'historique de la partie n'apporte rien de plus à cette évaluation.

*Preuve.* Par hypothèse, l'évaluation de chaque capacité est une fonction de ces variables. Toute autre information est hors de son domaine. $\square$

C'est l'analogue d'une **statistique exhaustive** : on résume l'historique sans rien perdre pour la décision. Le théorème ne dit rien de ce que la **politique** voudrait savoir en plus, comme les habitudes de l'adversaire ou ce que sa main contient probablement. Cette information relève de la croyance (chapitre 19).

**Les termes scientifiques.** Ce modèle réunit trois notions établies :

- **Une représentation factorisée et orientée objet de l'état.** L'état est un ensemble de variables, regroupées par objet : la carte et ses attributs. Chaque transition ne dépend que de quelques variables. C'est le cadre des MDP factorisés (Boutilier, Dearden et Goldszmidt, 2000) et des MDP orientés objet (Diuk, Cohen et Littman, 2008). Ici, chaque carte apporte **ses propres** variables et **sa propre** dynamique.
- **Des règles événement-condition-action (ECA).** Un déclencheur de Magic est littéralement une règle ECA : *quand* un événement arrive, *si* une condition est vraie, *alors* une action se produit. C'est le modèle des bases de données actives (Paton et Díaz, 1999).
- **Un appariement incrémental.** Pour ne pas tout revérifier à chaque instant, on ne réévalue que les règles dont une variable lue a changé. C'est le principe de l'algorithme Rete des systèmes de règles (Forgy, 1982). Le principe d'importation (n'abonner que les cartes actives à leurs variables) en est la version Magic.

Le théorème de suffisance ci-dessus est l'analogue d'une **statistique exhaustive** (Fisher, 1922).

**Représentation : une capacité comme règle ECA.** Le texte de Moonshadow s'écrit :

- **Événement :** un permanent va dans ton cimetière depuis n'importe où ;
- **Condition :** Moonshadow porte des marqueurs −1/−1 ;
- **Action :** retire un marqueur −1/−1 de Moonshadow.

Tant que Moonshadow est en jeu, la variable « permanents mis au cimetière » est **importée** : il faut la suivre. Si Moonshadow quitte le jeu, la variable cesse de compter. C'est exactement ce que fait un moteur de règles comme Rete : il n'abonne une règle qu'aux variables qu'elle lit.

**Domaine de validité :** l'IR doit être complète (2.8). Une capacité dont une primitive n'est pas lue importe une variable qu'on ne voit pas.

**Prédiction testable :** le nombre de variables importées par un deck est **petit**, de l'ordre de quelques dizaines, et non de l'ordre du nombre d'états du jeu. C'est ce qui rend une évaluation en millisecondes possible.

**Protocole :** compter les clés de statistiques distinctes que produit `factors.deck_factors` pour chaque deck du méta, et les variables actives par position dans des parties.

**Statut :** à mesurer.

**Dans le code :** `effect_graph/factors.py`, avec `card_factors` (les observables d'une carte, sous forme de clés génériques lues dans l'IR) et `deck_factors` (les statistiques d'un deck). Les **playbooks** compilés par deck sont la forme exécutable de $O(s)$ pour les agents.

**Liens :** parents ← 2.1, 2.8 ; enfants → 16.1 (les cartes changent $\theta$), 17 (ressources propres au deck), 8 (objectifs secondaires), 21 (évaluation).

---

### 2.8 Hypothèse de complétude : toute carte est une transformation des ressources

**En bref.** Hypothèse de travail : toute capacité se décrit comme un déplacement de ressources ou un changement de règle. Ce qui résiste enrichit la théorie.

**Nature :** hypothèse, sur le modèle lui-même.

**Énoncé (joueur) :** n'importe quelle carte ne fait que deux choses. Elle déplace des ressources d'une zone à une autre (pioche, défausse, mise en jeu, dégâts…), ou elle change les règles du jeu (chapitre 16).

**Modèle local.** Pour chaque capacité $a$ compilée par le moteur, on cherche à l'écrire comme deux listes :

- les **déplacements de ressources** qu'elle produit : sur les états primaires $\sigma^1$ et $\sigma^2$ des deux joueurs (2.1), et sur les ressources dérivées (le champ de bataille, l'exil, les marqueurs : chapitre 3) ;
- les **changements de règles** qu'elle produit, c'est-à-dire de $\theta$ (chapitre 16).

On mesure la **complétude** $\kappa$ (kappa) : la part des capacités des decks du méta dont **chaque** opération de l'IR (2.7) reçoit une telle écriture. $\kappa = 1$ veut dire que tout est décrit ; $\kappa = 0{,}9$, qu'une capacité sur dix contient au moins une opération qu'on ne sait pas encore écrire.

**Prédiction testable :** $\kappa$ tend vers 1 à mesure que les primitives sont ajoutées. Ce qui résiste doit être soit un **nouveau type de ressource**, soit une **nouvelle règle**. Ce sont les cas qui enrichissent la théorie.

**Protocole :** `scripts/ir_primitive_coverage.py` sur les cartes du méta compilées par le moteur (voir la skill `deepdeck-ir-primitives`).

**Statut :** à mesurer. L'outil existe ; il reste à publier son résultat dans `mesures/`.

**Dans le code :** `effect_graph/walker.py`, dont chaque primitive est une transition ; les primitives non mappées (`unmapped`) sont les contre-exemples.

**Liens :** parent ← 2.1 ; enfants → 16.1, 5.1.

---

## Ce qui existe

- **Le partage exogène-endogène** et les inputs primaires viennent de l'économie, en particulier du modèle entrées-sorties de Leontief (1936 ; Miller et Blair, 2009). La dynamique des systèmes (Sterman, 2000) donne le vocabulaire des stocks et des flux.
- **Les ludèmes** viennent des systèmes généraux de jeu : le projet Ludii décrit plus de mille jeux comme des assemblages de ludèmes (Piette et al., 2020). Le langage GDL-II (Thielscher, 2010) décrit les jeux à information imparfaite par les perceptions des joueurs.
- **La logique des défauts** (Reiter, 1980) et l'héritage (Cardelli et Wegner, 1985) sont des classiques de l'intelligence artificielle et des langages de programmation.
- **Ce que ce chapitre ajoute :** le test des cartes vierges et la suite de jeux vierge, vanilla, French vanilla, réel, qui donnent une procédure pour décider ce qui est primaire, ce qui est un défaut et ce qui vient du texte.

## Ce que ce vocabulaire permet

Ce chapitre ne dit encore rien de la stratégie. Il donne les mots dont les niveaux suivants ont besoin : les stocks qu'on compte au niveau 1 (le mana, la main de départ), le mur qu'on vise dans la course du niveau 2 (la vie), et les règles par défaut sur lesquelles repose le combat du niveau 3.

## À ta table

1. **Le droit de terrain et le mana expirent.** Un terrain non joué ou un mana non utilisé est perdu pour toujours : c'est la différence entre un stock et un droit.
2. **Les points de vie valent par leur distance à zéro.** Ils ne produisent rien ; perdre 3 points de vie à 20 ou à 4 n'a pas le même prix.
3. **Une créature sans texte est une horloge lente.** Une 1/1 au tour 1 met 20 tours à tuer, une 2/2 au tour 2 en met 10 de plus. Ce que vaut vraiment une carte dépend de ton deck et de ce que l'adversaire peut faire contre elle : on y viendra au niveau 3.

## Références du chapitre

- Aho, A. V., Lam, M. S., Sethi, R., & Ullman, J. D. (2006). *Compilers: Principles, Techniques, and Tools* (2e éd.). Addison-Wesley.
- Allis, L. V. (1988). *A knowledge-based approach of Connect-Four*. Mémoire de master, Vrije Universiteit Amsterdam.
- Boutilier, C., Dearden, R., & Goldszmidt, M. (2000). *Stochastic dynamic programming with factored representations*. Artificial Intelligence 121(1–2), 49–107.
- Cardelli, L., & Wegner, P. (1985). *On understanding types, data abstraction, and polymorphism*. ACM Computing Surveys 17(4), 471–522.
- Diuk, C., Cohen, A., & Littman, M. L. (2008). *An object-oriented representation for efficient reinforcement learning*. ICML 2008.
- Feller, W. (1968). *An Introduction to Probability Theory and Its Applications*, Vol. 1 (3e éd.). Wiley.
- Fisher, R. A. (1922). *On the mathematical foundations of theoretical statistics*. Philosophical Transactions of the Royal Society A 222, 309–368.
- Forgy, C. L. (1982). *Rete: A fast algorithm for the many pattern/many object pattern match problem*. Artificial Intelligence 19(1), 17–37.
- Kemeny, J. G., & Snell, J. L. (1960). *Finite Markov Chains*. Van Nostrand.
- Kuhn, H. W. (1953). *Extensive games and the problem of information*. In Contributions to the Theory of Games II, 193–216. Princeton University Press.
- Leontief, W. (1936). *Quantitative input and output relations in the economic systems of the United States*. The Review of Economic Statistics 18(3), 105–125.
- Lieberman, M. B., & Montgomery, D. B. (1988). *First-mover advantages*. Strategic Management Journal 9(S1), 41–58.
- Miller, R. E., & Blair, P. D. (2009). *Input-Output Analysis: Foundations and Extensions* (2e éd.). Cambridge University Press.
- Nahmias, S. (1982). *Perishable inventory theory: A review*. Operations Research 30(4), 680–708.
- Paton, N. W., & Díaz, O. (1999). *Active database systems*. ACM Computing Surveys 31(1), 63–103.
- Piette, É., Soemers, D. J. N. J., Stephenson, M., Sironi, C. F., Winands, M. H. M., & Browne, C. (2020). *Ludii – The ludemic general game system*. ECAI 2020. arXiv:1905.05013.
- Reiter, R. (1980). *A logic for default reasoning*. Artificial Intelligence 13(1–2), 81–132.
- Sterman, J. D. (2000). *Business Dynamics: Systems Thinking and Modeling for a Complex World*. McGraw-Hill.
- Thielscher, M. (2010). *A general game description language for incomplete information games*. AAAI 2010.
- Wizards of the Coast. *Magic: The Gathering Comprehensive Rules*, règles 101, 103, 106, 302, 305, 402, 500, 504, 508 à 510, 514, 608, 702 et 704.
