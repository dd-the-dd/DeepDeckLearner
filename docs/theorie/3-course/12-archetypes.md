# 12. Archétypes et rôles

« Je joue aggro. » « Lui, c'est du contrôle. » Ces mots sont partout, et ils sont utiles, mais ils mélangent deux choses : ce que le deck **contient** et la façon de le **jouer**. Or le même deck peut devoir attaquer contre un adversaire et défendre contre un autre. Ce chapitre sépare ces deux choses avec le vocabulaire de la décision séquentielle, puis donne une forme mathématique à l'idée la plus célèbre de la théorie des joueurs : « qui est le beatdown ? ». Il montre enfin comment retrouver les archétypes automatiquement, sans les étiqueter à la main.

> **Hypothèses.** Celles du niveau 2 (chapitre 11) : deux joueurs, un seul hasard (le mélange), un but relatif (gagner la course). On ajoute :
>
> - **H18.** Chaque joueur choisit un **plan**, une façon de jouer son deck, parmi plusieurs possibles. Le plan peut viser une partie courte ou une partie longue.
>
> Les sections 12.4 et 12.5 regardent déjà au-delà de la course pure : elles mesurent ce qui se passe dans des parties complètes.

Les joueurs rangent les decks en archétypes : aggro, tempo, midrange, contrôle, combo. Ces mots mélangent deux choses : **ce que contient** le deck (des créatures à bas coût, des contresorts) et **la façon de le jouer** (attaquer, attendre). Ce chapitre les sépare. Un plan y est une **politique**, au sens de la décision séquentielle, et un archétype est une famille de politiques avec le **profil de ressources** qui les rend possibles. On en tire le rôle relatif de Flores, les métriques de succès de chaque plan, et une façon de retrouver les archétypes par classification automatique.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| un plan de jeu | une politique $\pi$ dans un processus de décision | optimisation, apprentissage par renforcement | Bellman (1957) ; Sutton et Barto (2018) |
| le contenu du deck qui rend le plan possible | un profil (vecteur de caractéristiques) lu dans les ludèmes | statistique descriptive | 2.7, 3.3 |
| « qui est le beatdown ? » | la meilleure réponse à la politique adverse | théorie des jeux | Nash (1950) ; Flores (1999, comme précédent) |
| l'inévitabilité | la valeur d'une partie longue, à horizon infini | processus stochastiques | 9.1 |
| les métriques de succès d'un archétype | des objectifs intermédiaires, une récompense façonnée (*reward shaping*) | apprentissage par renforcement | Ng, Harada et Russell (1999) |
| retrouver les archétypes à partir des decks | la classification non supervisée : K-means, multi-ensembles flous | statistique, apprentissage | MacQueen (1967) ; Dockhorn et al. (2019) |

---

### 12.1 Un plan est une politique, un archétype un profil

**En bref.** Un plan, c'est une façon de jouer ; un archétype, c'est un type de deck qui rend certains plans bons. Les deux se séparent.

**Nature :** définition.

**Énoncé (joueur) :** le même deck midrange peut jouer l'attaque ou la défense. Ce qui fait le plan, ce n'est pas seulement les cartes, c'est ce qu'on choisit d'en faire.

**Modèle local.** On sépare deux objets.

- **Le plan** est une **politique** $\pi^i$ : une loi sur les actions sachant l'information (voir [notation](../notation.md)). Deux politiques différentes avec le même deck sont deux plans différents.
- **Le profil** du deck $D$ est un vecteur $\psi(D)$ de quantités **lues dans les ludèmes** de ses cartes (2.7), par exemple :
  - la courbe de mana : la loi du coût des sorts ;
  - la densité de chaque fonction de 3.3 : menaces, sources de mana, moteurs, réponses ;
  - l'horloge seule $F^i(t)$ (9.1) ;
  - pour un combo, la probabilité d'atteindre un marquage gagnant du réseau de Petri au tour $t$ (5.1).

Un **archétype** est un couple (famille de politiques, région de l'espace des profils) tel que les politiques de la famille sont **bonnes** pour les decks de la région. Le profil dit ce qu'un deck **peut** faire ; la politique dit ce qu'il **fait**.

**Pourquoi séparer.** Les deux varient indépendamment :

- un deck de contrôle qui pioche une main de menaces peut jouer une politique agressive pour une partie ;
- le chapitre 12.3 montre que la meilleure politique d'un même deck change avec l'adversaire.

Mélanger profil et politique empêche de poser la question centrale du chapitre : **quelle politique choisir avec ce profil, contre cet adversaire ?**

**Domaine de validité :** la définition suppose qu'on peut lire les fonctions des cartes dans l'IR (3.3). Une carte polyvalente (un manland, une créature avec un effet d'entrée) a plusieurs composantes non nulles, et le profil est un vecteur, pas une étiquette.

**Dans le code :** `strategic_graph.py` définit les cinq archétypes (`ARCHETYPES`) comme des **poids** sur des nœuds stratégiques (`ARCHETYPE_WEIGHTS`), c'est-à-dire comme des politiques paramétrées ; un deck reçoit un mélange d'archétypes (`archetype_mix`). Le profil lu dans l'IR vient du graphe d'effets (`effect_graph/`).

**Liens :** parents ← 2.7, 3.3, 9.1 ; enfants → 12.2, 12.5.

---

### 12.2 Les cinq archétypes comme politiques

**En bref.** Les cinq archétypes diffèrent par ce qu'ils cherchent à maximiser : la vitesse, l'écart de vitesse, le rendement des échanges, la survie, ou l'accès à un état gagnant.

**Nature :** définition.

**Énoncé (joueur) :** l'aggro tue vite, le tempo gêne l'adversaire en tapant, le midrange échange carte pour carte avec de meilleures cartes, le contrôle survit puis gagne, le combo assemble ses pièces et gagne d'un coup.

**Modèle local.** Chaque archétype se définit par **ce qu'il cherche à maximiser** (sa politique) et par **le profil** qui le rend possible. On note $h$ un horizon de tours.

| Archétype | Ce que la politique maximise | Profil typique (lu dans l'IR) | Fin de partie visée |
|---|---|---|---|
| **Aggro** | $P(T^i \le h)$ pour $h$ petit : finir la course avant que l'adversaire ne se développe | courbe basse, forte densité de menaces, peu de réponses | vie, par paquets réguliers |
| **Tempo** | le rapport des taux $\mu^i / \mu^{-i}$ (11.4) : convertir plus vite que l'adversaire et ralentir sa conversion | menaces à bas coût, réponses à bas coût ou gratuites, déni de mana | vie, avec une horloge modeste mais protégée |
| **Midrange** | le rendement de chaque échange (20.3) : des cartes qui valent plus que celles qu'elles échangent | courbe moyenne, cartes à double fonction, réponses ciblées | vie, sur une partie moyenne |
| **Contrôle** | la survie : $P(T^{-i} > h)$, puis gagner la partie longue | forte densité de réponses et de pioche, peu de menaces mais puissantes | n'importe laquelle, une fois la partie stabilisée |
| **Combo** | l'accessibilité d'un marquage gagnant (5.1) au plus tôt, en ignorant la plupart des ressources adverses | moteurs, recherche de cartes, protection | souvent une condition de victoire ajoutée à $\Lambda$ (16.2), ou une boucle infinie (5.1) |

**Deux axes résument le tableau.**

- **L'horizon visé** : court pour l'aggro et le combo, long pour le contrôle.
- **La cible des ressources** : les points de vie adverses (aggro, tempo), les ressources adverses (contrôle, une part du tempo), ou un marquage du réseau qui ne dépend presque pas de l'adversaire (combo).

Le combo se distingue des quatre autres : sa fin de partie n'est pas une course de dégâts mais l'atteinte d'un état. Contre lui, l'horloge de dégâts (9.1) est une mauvaise mesure, et la bonne est la probabilité d'atteindre le marquage gagnant en dépit des réponses (chapitre 10).

**Un continuum, pas des cases.** Ces archétypes sont des points d'un espace de politiques. Un deck réel en mélange plusieurs, et la classification de 12.5 le traite avec des appartenances floues.

**Domaine de validité :** la classification est celle des formats en un contre un (Legacy, Modern). En Commander à plusieurs, l'horizon et le rôle dépendent aussi des autres joueurs, et les politiques prennent en compte la diplomatie.

**Dans le code :** `ARCHETYPE_WEIGHTS` (`strategic_graph.py`) traduit chaque ligne du tableau en poids : par exemple, l'aggro donne un poids élevé à `clock_pressure` et `combat_pressure`, faible à `card_advantage`. Ces poids sont fixés à la main ; la fiche 12.4 dit comment les remplacer par des mesures.

**Liens :** parents ← 5.1, 9.1, 11.4, 12.1 ; enfants → 12.3, 12.4, 20.

---

### 12.3 Qui est le beatdown ? Le rôle est relatif à l'adversaire

**En bref.** Le joueur qui perd la partie longue doit attaquer ; celui qui la gagne doit faire durer. Le rôle dépend de la paire de decks, pas du deck seul.

**Nature :** définition, un théorème, puis une hypothèse.

**Énoncé (joueur) :** un deck midrange est l'attaquant contre le contrôle et le défenseur contre l'aggro. Se tromper de rôle, c'est perdre.

**Le précédent des joueurs.** Dans son article de 1999, Mike Flores ramène les archétypes à **deux rôles**, l'attaquant (*beatdown*) et le contrôleur, et montre qu'un même deck change de rôle selon l'adversaire (Flores, 1999, comme précédent). Sa maxime la plus citée est « Misassignment of Role = Game Loss ». Zvi Mowshowitz a prolongé l'article et y attache la notion d'**inévitabilité** : le joueur qui gagne si la partie dure (selon mtg.wiki, comme précédent).

**Modèle local.** Fixons un horizon $h$ et décomposons la probabilité de victoire de $i$ selon que la partie est finie ou non au tour $h$ :

$$W^i = P\big(i \text{ gagne avant } h\big) + P\big(\text{partie non finie en } h\big)\, \iota^i(h),$$

où $\iota^i(h)$ est la probabilité que $i$ gagne **sachant** que la partie dure au-delà de $h$. On appelle **inévitabilité** de $i$ cette quantité pour $h$ grand : la valeur de la partie longue.

**Définition (le rôle).** Le joueur $i$ est le **beatdown** dans le matchup si sa meilleure réponse à la politique adverse est une politique qui raccourcit la partie ; il est le **contrôleur** si c'est une politique qui l'allonge. Le rôle est donc une propriété de la **paire** de decks et de politiques, pas du deck seul.

**Théorème (borne de l'inévitabilité).** Pour tout horizon $h$ :

$$W^i \le P\big(i \text{ gagne avant } h\big) + \iota^i(h).$$

En particulier, si $\iota^i(h)$ est proche de 0, presque toute la valeur de $i$ est dans la partie courte, et toute politique qui allonge la partie lui coûte.

*Preuve.* Dans la décomposition, $P(\text{partie non finie en } h) \le 1$. $\square$

Cette décomposition et sa borne sont notre formalisation de l'article de Flores.

**Lecture.** Le joueur qui **perd la partie longue** (inévitabilité faible) doit être le beatdown : il n'a de valeur que dans la partie courte. Le joueur qui la gagne doit être le contrôleur : chaque tour de plus le rapproche de son terrain favorable. Les deux joueurs ne peuvent pas avoir tous les deux une inévitabilité supérieure à $1/2$ (sans nulle, $\iota^i + \iota^{-i} = 1$), donc au plus un des deux a intérêt à faire durer la partie. C'est la forme rigoureuse de l'intuition de Flores.

**Exemple (nombres illustratifs).** Un deck aggro affronte un deck de contrôle, avec un horizon de 6 tours. Supposons que, s'il attaque à fond, l'aggro gagne 55 % des parties avant le tour 6, en perd 5 %, et que 40 % des parties durent au-delà ; dans ces parties longues, son inévitabilité n'est que de 15 %. Sa valeur est $W = 0{,}55 + 0{,}40 \times 0{,}15 = 61 \%$. S'il joue prudemment, en gardant des créatures pour bloquer, il gagne peut-être 35 % avant le tour 6, mais 60 % des parties durent : $W = 0{,}35 + 0{,}60 \times 0{,}15 = 44 \%$. La perte de rôle vaut 17 points. Pour le contrôle, c'est l'inverse : chaque partie qui dure est une partie qu'il gagne à 85 %.

**La mauvaise attribution de rôle.** Jouer le mauvais rôle, c'est jouer une politique qui maximise le mauvais terme de la décomposition. Sa perte se mesure comme un écart de valeur :

$$\text{perte de rôle} = W^i(\pi_{\text{bon rôle}}) - W^i(\pi_{\text{mauvais rôle}}).$$

**Domaine de validité :** la décomposition est exacte. L'idée d'un rôle unique suppose que l'inévitabilité est nettement d'un côté ; quand elle est proche de $1/2$ (les miroirs), le rôle peut changer en cours de partie, par exemple après un gros échange de cartes ou un terrain manqué (20.4).

**Prédiction testable :** pour un deck midrange, la politique agressive gagne plus contre un deck de contrôle, et la politique défensive gagne plus contre un deck aggro. L'écart (la perte de rôle) est grand quand les inévitabilités sont très inégales et faible dans les miroirs.

**Protocole :** jouer le même deck avec deux mélanges d'archétypes de l'agent (`archetype_mix` dominé par `aggro` ou par `control`), contre plusieurs adversaires, sur les mêmes mélanges (nombres aléatoires communs, 5.2). Estimer en parallèle $\iota^i(h)$ en prolongeant les parties non finies au tour $h$. Tester la corrélation entre l'écart d'inévitabilité et le signe de la perte de rôle.

**Statut :** à mesurer.

**Dans le code :** `archetype_mix` (`strategic_graph.py`) permet de jouer un même deck sous deux politiques ; aucun module ne choisit encore le rôle selon l'adversaire.

**Liens :** parents ← 9.1, 11.1, 12.2 ; enfants → 20 (les matchups), 21.

---

### 12.4 Chaque plan a ses métriques de succès

**En bref.** Chaque plan suit un chiffre qui dit s'il avance. Ce chiffre n'est qu'un moyen : optimisé pour lui-même, il peut éloigner de la victoire.

**Nature :** définition, puis une hypothèse.

**Énoncé (joueur) :** un joueur aggro compte les dégâts, un joueur de contrôle compte les cartes, un joueur combo compte les pièces. Chacun regarde le chiffre qui dit si son plan avance.

**Modèle local.** Une **métrique de succès** $m$ est une fonction de l'état qu'un plan cherche à faire monter, parce qu'elle prédit sa victoire. Pour chaque archétype de 12.2 :

| Archétype | Métrique | Définition |
|---|---|---|
| Aggro | la vitesse de kill | $F^i(t) = P(T^i \le t)$ pour $t$ petit (9.1) |
| Aggro | les dégâts par mana | dégâts infligés divisés par le mana dépensé |
| Tempo | le mana net | $N_{\text{mana}}$ sur les premiers tours (5.4) : le mana utilisé par moi moins celui utilisé par l'adversaire |
| Tempo | les tours gagnés | le retard $\delta$ imposé à l'horloge adverse (11.4) |
| Midrange | le rendement des échanges | la valeur moyenne d'un échange de cartes (20.3) |
| Contrôle | l'avantage de cartes | $N_{\text{cartes}}$ (5.4) |
| Contrôle | le tour de stabilisation | le premier tour où le taux adverse $\mu^{-i}_t$ devient nul |
| Combo | la vitesse d'assemblage | $P(\text{marquage gagnant accessible au tour } t)$ (5.1, 15) |
| Combo | la résilience | la même probabilité sachant que l'adversaire a $k$ réponses |

**Les métriques sont des objectifs intermédiaires.** Le seul objectif déclaré est $u = P(\text{victoire})$ (0.4). Une métrique est un **objectif secondaire** (chapitre 8) : une approximation de $W$ qu'on optimise parce qu'elle est plus facile à suivre. En apprentissage par renforcement, ajouter une telle récompense intermédiaire s'appelle le façonnage de la récompense (*reward shaping*). Ng, Harada et Russell (1999) montrent qu'un façonnage **à base de potentiel**, de la forme $\gamma \Phi(s') - \Phi(s)$, ne change pas la politique optimale, et qu'un façonnage quelconque peut la changer. Une métrique de succès optimisée pour elle-même peut donc détourner le joueur du vrai but.

**Conséquence.** La qualité d'une métrique se juge **causalement** (méthode, règle 3) : intervenir sur $m$, toutes choses égales par ailleurs, doit faire monter $W$. Ce n'est pas la même chose que la corrélation de $m$ avec la victoire. L'avantage de cartes est corrélé à la victoire dans la plupart des parties, mais une carte de plus ne vaut rien quand l'adversaire tue au prochain tour (5.4, 13.6).

**Hypothèse.** Le prix fictif d'une métrique, $\Delta_m W$, dépend du **matchup** autant que de l'archétype qui l'utilise : la meilleure métrique d'un deck change selon l'adversaire (chapitre 20).

**Domaine de validité :** une métrique n'est utile que si elle se calcule à partir de l'état observable. La vitesse d'assemblage d'un combo, par exemple, demande une croyance sur la bibliothèque (chapitre 19).

**Prédiction testable :** pour un même deck, le classement des métriques par effet causal sur $W$ change d'un matchup à l'autre. Par exemple, pour un deck midrange, $N_{\text{cartes}}$ a un prix élevé contre le contrôle et faible contre l'aggro, où le tour de stabilisation domine.

**Protocole :** pour chaque métrique, des parties appariées qui ajoutent une unité de la ressource sous-jacente (une carte en main, un mana, un tour de retard adverse) depuis des positions tirées de parties réelles ; on estime $\hat\Delta_m W$ (5.2) par matchup, avec intervalles par bootstrap.

**Statut :** à mesurer.

**Dans le code :** les nœuds de `STRATEGY_NODES` (`strategic_graph.py`) sont ces métriques (`clock_pressure`, `card_advantage`, `mana_efficiency`, `combo_progress`…). Leurs poids par archétype sont fixés à la main ; la prédiction dit qu'ils devraient dépendre aussi du matchup.

**Liens :** parents ← 0.4, 5.4, 7, 12.2 ; enfants → 20.3, 20.4, 18, 25 (hiérarchiser les arguments).

---

### 12.5 Retrouver les archétypes par classification automatique

**En bref.** Si l'on range des milliers de decks selon ce qu'ils font, les archétypes doivent réapparaître d'eux-mêmes. C'est un test de la théorie.

**Nature :** hypothèse.

**Énoncé (joueur) :** les archétypes ne sont pas une convention de joueurs : si on range des milliers de decks selon ce qu'ils font, les mêmes familles doivent réapparaître.

**Le précédent académique.** La classification non supervisée (*clustering*) regroupe des objets sans étiquette. Deux lignes de travail l'appliquent déjà aux decks de jeux de cartes :

- **les multi-ensembles flous.** Un deck est un **multi-ensemble** de cartes, un ensemble où chaque élément a une multiplicité. Dockhorn, Schwensfeier et Kruse (2019) représentent les decks de Hearthstone par des multi-ensembles flous et définissent un **centroïde** de groupe adapté. Ils rapportent que leur méthode reproduit des groupes de qualité comparable à un étiquetage d'experts. Dockhorn et Kruse (2020) s'en servent pour prédire les cartes que l'adversaire n'a pas encore jouées ;
- **K-means et ses variantes.** L'algorithme K-means (MacQueen, 1967 ; Lloyd, 1982) partitionne des vecteurs en $k$ groupes en minimisant la somme des distances au centre du groupe. García-Sánchez, Fernández-Ares et Mora (2020) appliquent notamment K-means et la classification hiérarchique à des decks de Hearthstone pour en détecter les archétypes ; Mora et al. (2022) en donnent une version de revue.

**Ce que le guide propose de différent.** Ces travaux classent les decks par **les cartes qu'ils contiennent**. Une telle classification ne se transpose pas d'un format à l'autre, ni à une carte nouvelle. On propose de classer par le **profil** $\psi(D)$ de 12.1, lu dans les ludèmes : courbe, densités de fonctions, horloge seule, vitesse d'assemblage d'un combo. Deux decks sans aucune carte commune peuvent alors tomber dans le même groupe s'ils font la même chose.

**Modèle local.** On calcule $\psi(D)$ pour un ensemble de decks, on normalise chaque composante, puis on applique un K-means flou, où chaque deck reçoit un degré d'appartenance à chaque groupe. Ce degré est l'analogue mesuré de `archetype_mix`.

**Prédiction testable :**

1. Avec $k = 5$, les groupes trouvés sur les profils correspondent aux archétypes des joueurs : l'accord avec un étiquetage humain, mesuré par l'indice de Rand ajusté (Hubert et Arabie, 1985), est nettement supérieur au hasard.
2. Le deck le plus central de chaque groupe a l'horloge seule et la densité de réponses que le tableau de 12.2 attribue à son archétype.
3. Classer par profil donne des groupes plus stables d'un format à l'autre que classer par liste de cartes.

**Protocole :** une base de decks de tournoi étiquetés par archétype (Legacy, Modern) ; calcul des profils par le graphe d'effets ; K-means flou pour plusieurs $k$ ; indice de Rand ajusté avec l'étiquetage humain, comparé à une classification sur les listes de cartes ; stabilité par rééchantillonnage bootstrap des decks.

**Statut :** à mesurer.

**Dans le code :** le graphe d'effets (`effect_graph/`) fournit les composantes du profil ; `archetype_mix` (`strategic_graph.py`) est aujourd'hui fixé à la main et pourrait recevoir les appartenances mesurées.

**Liens :** parents ← 2.7, 3.3, 12.1, 12.2 ; enfants → 20.5 (le méta comme jeu matriciel), 24 (outils de mesure).

---

## Ce qui existe

- **La politique** d'un processus de décision (Bellman, 1957 ; Sutton et Barto, 2018) et **la meilleure réponse** de la théorie des jeux (Nash, 1950) sont les deux notions qui séparent le plan du deck.
- **Chez les joueurs,** « Who's the Beatdown? » de Mike Flores (1999) est sans doute l'article de stratégie le plus cité de l'histoire du jeu, et l'inévitabilité est une notion courante. Elles étaient formulées en mots, sans décomposition chiffrée.
- **La classification des decks** a été étudiée pour Hearthstone (Dockhorn, Schwensfeier et Kruse, 2019 ; García-Sánchez, Fernández-Ares et Mora, 2020), sur les listes de cartes. La classification par profil de ludèmes est notre proposition.

## Ce qui casse au niveau suivant

Dans une course pure, le rôle se décide par les deux horloges. Dès que les joueurs bloquent, contrent et détruisent, le contrôle peut **ralentir** l'aggro, et l'aggro peut **forcer** le contrôle à répondre : les échanges de cartes deviennent le cœur du jeu (niveau 3, chapitres 13 à 15). Et le choix de l'archétype face à une population d'adversaires devient un jeu en soi (niveau 5, chapitre 20).

## À ta table

1. **Avant chaque partie, demande-toi qui gagne si la partie dure.** Si ce n'est pas toi, tu es le beatdown : attaque, même avec un deck « midrange ».
2. **Ton rôle peut changer en cours de partie.** Un gros échange de cartes ou un terrain manqué peut inverser l'inévitabilité.
3. **Ne poursuis pas ta métrique pour elle-même.** L'avantage de cartes ne vaut rien si l'adversaire te tue au prochain tour.

## Références du chapitre

Décision séquentielle et apprentissage :
- Bellman, R. (1957). *Dynamic Programming*. Princeton University Press.
- Sutton, R. S., & Barto, A. G. (2018). *Reinforcement Learning: An Introduction* (2nd ed.). MIT Press.
- Ng, A. Y., Harada, D., & Russell, S. (1999). *Policy invariance under reward transformations: Theory and application to reward shaping*. ICML 1999, 278–287.

Théorie des jeux :
- Nash, J. F. (1950). *Equilibrium points in n-person games*. PNAS 36(1), 48–49.

Classification non supervisée :
- MacQueen, J. (1967). *Some methods for classification and analysis of multivariate observations*. Proceedings of the Fifth Berkeley Symposium on Mathematical Statistics and Probability, Vol. 1, 281–297.
- Lloyd, S. P. (1982). *Least squares quantization in PCM*. IEEE Transactions on Information Theory 28(2), 129–137.
- Hubert, L., & Arabie, P. (1985). *Comparing partitions*. Journal of Classification 2(1), 193–218.
- Dockhorn, A., Schwensfeier, T., & Kruse, R. (2019). *Fuzzy multiset clustering for metagame analysis*. Proceedings of the 11th Conference of the European Society for Fuzzy Logic and Technology (EUSFLAT 2019). Atlantis Press. https://www.atlantis-press.com/proceedings/eusflat-19/125914844
- Dockhorn, A., & Kruse, R. (2020). *Predicting cards using a fuzzy multiset clustering of decks*. International Journal of Computational Intelligence Systems 13(1). https://www.atlantis-press.com/journals/ijcis/125943384
- García-Sánchez, P., Fernández-Ares, A., & Mora, A. M. (2020). *Data mining of deck archetypes in Hearthstone*. VI Congreso de la Sociedad Española para las Ciencias del Videojuego (CoSECiVi 2020), CEUR Workshop Proceedings Vol. 2719, 132–144. https://ceur-ws.org/Vol-2719/paper14.pdf
- Mora, A. M., et al. (2022). *Looking for archetypes: Applying game data mining to Hearthstone decks*. Entertainment Computing 43, 100498. DOI 10.1016/j.entcom.2022.100498.

Littérature de joueurs (citée comme précédent) :
- Flores, M. (1999). *Who's the Beatdown?* The Dojo. Repris et commenté sur StarCityGames (*Eight Core Principles of "Who's the Beatdown?"*).
- Mowshowitz, Z. *Who's the Beatdown II: Multitasking*. Suite de l'article de Flores, qui y attache la notion d'inévitabilité (d'après mtg.wiki, page « Mike Flores »).
