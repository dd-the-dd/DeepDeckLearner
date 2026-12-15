# 3. Les ressources dérivées et les compteurs

Une partie de Magic fait bouger bien plus que des points de vie et des cartes : du poison, des marqueurs, le nombre de sorts lancés ce tour, le nombre de types au cimetière. Ce chapitre explique comment nommer ces quantités, lesquelles suivre dans un match donné, et ce que leur forme dit sur la façon de jouer.

> **Ce que ce chapitre pose.** Comme le chapitre 2, il nomme les choses sans hypothèse de jeu. Il s'appuie sur le test des cartes vierges (2.1) et les règles par défaut (2.6).

## Pourquoi ce chapitre

Le chapitre 2 a posé un socle minimal : la vie, les cartes en main, la bibliothèque, le droit de jouer un terrain, le temps. Ce sont les ressources que les règles fournissent à tout le monde. Mais une partie réelle de Magic fait bouger bien d'autres quantités : des marqueurs +1/+1, du poison, le nombre de sorts lancés ce tour, les types de cartes au cimetière, la dévotion, le monarque. Les cartes les créent, les remplissent et les lisent. Ce sont les **ressources dérivées**. Elles comptent pour trois raisons.

**1. Elles évitent de tout suivre.** Magic compte des dizaines de sortes de marqueurs, des centaines de mots-clés et une infinité de conditions possibles. Un modèle qui suivrait tout serait énorme, et presque toujours inutile : dans un match donné, la plupart de ces quantités restent à zéro du début à la fin. Le principe d'importation (2.7) dit que chaque carte apporte ses propres variables. Ce chapitre en tire la conséquence : **la portée du modèle est fixée par les cartes en jeu**, pas par Magic tout entier. Un deck delirium oblige à suivre les types de cartes au cimetière ; un deck burn n'en a pas besoin. Bien définir une ressource dérivée, c'est savoir exactement quand l'ajouter au modèle, et quand l'en retirer (3.1).

**2. Elles révèlent les synergies, et même les combos.** Une ressource dérivée a des **écrivains**, les cartes qui la font bouger, et des **lecteurs**, les cartes dont l'effet en dépend. Quand une carte écrit ce qu'une autre lit, les deux sont reliées : c'est une synergie potentielle. Quand une chaîne d'écritures et de lectures se referme sur elle-même avec un gain net, c'est une boucle, et peut-être un combo infini. Bien nommer les variables, c'est donc construire le graphe où l'on **lit** les synergies au lieu de les deviner (3.6).

**3. Elles n'ont pas toutes la même forme.** Le mana s'évapore à la fin de chaque étape. Le storm repart de zéro à chaque tour. Un marqueur +1/+1 reste tant que la créature reste en jeu. Le poison s'accumule jusqu'à la fin de la partie. Le delirium n'est stocké nulle part : il se **calcule** à partir du cimetière. Le monarque est un drapeau qui passe d'un joueur à l'autre. Chaque forme a son modèle mathématique, et ce modèle dit comment jouer : on **dépense** ce qui périme, on **accumule** ce qui dure, on **concentre** ou on **étale** selon la façon dont la carte lit le compteur (3.2).

**Le fil conducteur.** Pour chaque ressource dérivée, on pose les trois mêmes questions :

1. **Qui l'écrit ?** Quelles cartes, ou quelles règles par défaut (2.6), la font monter ou descendre.
2. **Combien de temps vit-elle ?** Une étape, un tour, la vie d'un objet, la partie entière ; ou bien elle n'est pas stockée du tout et se calcule.
3. **Comment est-elle lue ?** Par sa valeur (le storm), par un seuil qui active quelque chose (le delirium), ou par un seuil qui termine la partie (le poison).

Les réponses suffisent à placer la ressource dans le modèle. Les sections 3.3 à 3.5 appliquent ce fil aux zones, aux compteurs et aux coûts. Le mana, ses couleurs et les compteurs éphémères sont traités au niveau 1 (chapitres 6 et 9), où l'on peut tout calculer exactement.

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| ne suivre que les variables utiles au match | abstraction d'état ; variables pertinentes d'un MDP factorisé ; problème du cadre | IA, décision | Li, Walsh et Littman (2006) ; Boutilier, Dearden et Goldszmidt (2000) ; McCarthy et Hayes (1969) |
| les familles de ressources | équation de bilan d'un stock ; processus de comptage remis à zéro ; statistique d'une zone | dynamique des systèmes, probabilités | Sterman (2000) ; Ross (1996) |
| le champ de bataille | stock de conversion (capital) | économie | — |
| le mana disponible au tour $t$ | minimum sur des chemins ; loi hypergéométrique, exacte sans pioche supplémentaire | probabilités | Feller (1968) |
| payer un coût coloré | couplage biparti ; théorème de Hall | théorie des graphes | Hall (1935) |
| les coûts alternatifs | coefficients techniques ; minimisation du coût | économie | Leontief (1936) |
| les seuils (delirium, poison) | probabilité d'un événement par inclusion-exclusion ; collectionneur de coupons | combinatoire | Feller (1968) |
| storm, « le second sort du tour » | processus de comptage remis à zéro ; temps d'atteinte ; majoration (Schur-convexité) | probabilités, inégalités | Ross (1996) ; Marshall, Olkin et Arnold (2011) |
| synergies et combos | chaînes définition-utilisation ; invariants d'un réseau de Petri | compilation, informatique théorique | Aho, Lam, Sethi et Ullman (2006) ; Murata (1989) |

---

### 3.1 Une ressource dérivée : des écrivains, des lecteurs, une portée

**En bref.** Une quantité ne mérite d'être suivie que si une carte du match peut la faire bouger **et** si quelque chose en dépend. Sinon, on l'oublie sans rien perdre.

**Nature :** définition et proposition.

**Énoncé (joueur) :** contre un deck burn, je ne compte pas les types de cartes dans mon cimetière. Si je joue Dragon's Rage Channeler, je les compte à chaque tour.

**Modèle local.** Une ressource est **dérivée** si elle ne bouge jamais dans une partie jouée avec des cartes vierges (2.1) : tous ses mouvements viennent de cartes, ou des règles par défaut attachées aux types (2.6). Pour une ressource dérivée $v$ et un match entre les decks $D$ et $D'$, on note :

- $\mathrm{Écr}(v)$, ses **écrivains** : les cartes de $D \cup D'$ dont un ludème fait varier $v$ ;
- $\mathrm{Lec}(v)$, ses **lecteurs** : les cartes de $D \cup D'$ dont un ludème dépend de $v$, par une condition, un seuil, une quantité ou un déclencheur, et les règles qui en dépendent, comme les 10 poisons.

Les deux ensembles se lisent dans l'IR des cartes, comme les observables de 2.7. Une ressource peut aussi être lue **indirectement** : le nombre de types au cimetière ne fait rien seul, mais il active Dragon's Rage Channeler, qui attaque, ce qui fait baisser la vie adverse. On dit que $v$ est **pertinente** s'il existe une chaîne de lectures qui va de $v$ jusqu'à une fin de partie (2.3).

**Proposition (portée).** Dans un match donné, on peut retirer du modèle toute ressource dérivée $v$ qui n'a aucun écrivain ou qui n'est pas pertinente, sans changer la valeur d'aucun état ni la meilleure décision.

*Justification.* Sans écrivain, $v$ garde sa valeur initiale pendant toute la partie : c'est une constante. Si $v$ n'est pas pertinente, aucune transition qui compte pour l'issue de la partie n'en dépend. Dans les deux cas, deux états qui ne diffèrent que par $v$ ont les mêmes transitions utiles et les mêmes gains. Les regrouper est une **abstraction d'état** qui préserve le modèle : c'est le cas le plus strict, dit *model-irrelevance*, de la classification de Li, Walsh et Littman (2006), et cette abstraction conserve la politique optimale. $\square$

**Le pont.**

- **Les MDP factorisés** (Boutilier, Dearden et Goldszmidt, 2000) calculent exactement cet ensemble : en remontant depuis la récompense, on ne garde que les variables dont elle dépend, directement ou par une chaîne de dépendances. Pour Magic, la récompense est la victoire, et les dépendances sont lues dans l'IR.
- **Le problème du cadre** (McCarthy et Hayes, 1969) est la difficulté de décrire ce qu'une action **ne change pas**. Magic le résout par construction : une carte ne touche que les variables que son texte nomme, et tout le reste suit les règles par défaut (2.6). La portée d'une carte est donc lisible dans son texte.
- **La statistique exhaustive** (Fisher, 1922). Souvent, un lecteur n'a pas besoin de toute une zone. Le delirium ne lit que **l'ensemble des types** présents au cimetière, pas les cartes elles-mêmes. Si aucune autre carte ne lit le cimetière, cet ensemble suffit : c'est une statistique exhaustive du cimetière pour les cartes du match.

**Conséquence.** La taille du modèle dépend du match, pas du jeu. Un match burn contre burn n'a presque pas de ressources dérivées ; un match de decks graveyard en a une dizaine. Le chapitre 17 en tire les ressources propres à chaque deck.

**Prédiction testable :** retirer du modèle d'évaluation les ressources sans écrivain ou non pertinentes ne change pas les décisions des agents, et diminue le temps de calcul.

**Protocole :** comparer les choix d'un agent avec le modèle complet et avec le modèle réduit, sur les mêmes positions.

**Statut :** à mesurer.

**Dans le code :** `effect_graph/factors.py` produit déjà les observables lues par chaque carte (les lecteurs). Les écrivains sont les arêtes de production du graphe d'effets (`effect_graph/graph.py`). Le filtrage par pertinence n'est pas encore fait.

**Liens :** parents ← 2.1, 2.7, 2.6 ; enfants → 3.2, 3.6, 17 (ressources propres au deck).

---

### 3.2 Les familles de ressources dérivées

**En bref.** La durée de vie d'une ressource, et le fait qu'on la consomme ou qu'on la lit seulement, disent comment la jouer : ce qui périme et se consomme se dépense, ce qui périme sans se consommer se fait monter puis s'exploite au sommet, ce qui dure s'accumule, ce qui se calcule se nourrit.

**Nature :** classification.

**Énoncé (joueur) :** je dépense mon mana avant la fin de l'étape, je garde mes marqueurs +1/+1, et je remplis mon cimetière pour atteindre le delirium.

**Modèle local.** On range les ressources dérivées selon trois axes : leur **durée de vie**, qui fixe leur modèle mathématique, leur **mode de lecture**, qui fixe ce qu'elles rapportent, et le fait que s'en servir les **consomme** ou non.

**Premier axe : la durée de vie.**

| Famille | Durée de vie | Modèle mathématique | Exemples | Section |
|---|---|---|---|---|
| **zone** (stock de cartes) | la partie | stock avec équation de bilan : $s_{t+1} = s_t + \text{entrées} - \text{sorties}$ | champ de bataille, cimetière, exil | 3.3 |
| **bassin d'étape** | une étape ou une phase | stock vidé à chaque fin d'étape (CR 500.4) | le mana | 6.1, 6.2, 3.5 |
| **compteur éphémère** | un tour | processus de comptage remis à zéro à chaque tour | storm, cartes piochées ce tour, morbid | 9.2 |
| **compteur d'objet** | la vie de l'objet | stock attaché à un objet, qui disparaît quand l'objet change de zone (CR 122.2) | marqueurs +1/+1 et −1/−1, loyauté, marqueurs de temps | 3.4 |
| **compteur de joueur** | la partie | stock qui ne fait souvent que monter | poison, énergie, expérience | 3.4 |
| **agrégat** | aucune : il se calcule | fonction de l'état des zones, $a = f(\text{zones})$ | types au cimetière (delirium), dévotion, nombre de cartes au cimetière | 3.4 |
| **désignation** | jusqu'à ce qu'elle passe ou se perde | variable booléenne, souvent transférable | monarque (CR 724), initiative, bénédiction de la cité (CR 702.131) | 3.4 |

**Second axe : le mode de lecture.** Une même ressource peut être lue de plusieurs façons, et c'est la lecture qui fixe la forme du gain :

| Mode de lecture | Gain en fonction de la ressource $x$ | Exemples |
|---|---|---|
| **par la valeur** | croissant en $x$, souvent linéaire ou convexe | storm, force d'une créature avec des marqueurs |
| **seuil d'activation** | $\mathbb{1}[x \ge \tau]$ : rien, puis tout | delirium, métalcraft, « le second sort du tour » |
| **seuil terminal** | fin de partie quand $x \ge \tau$ | 10 poisons |
| **franchissement** | un événement, au moment où $x$ passe le seuil | Faerie Mastermind, « la deuxième carte piochée » |

**Troisième axe : consommée ou seulement lue.** Se servir d'une ressource ne la fait pas toujours baisser.

- Une ressource **consommée** baisse quand on s'en sert : payer un sort vide le bassin de mana, delve exile les cartes du cimetière, retirer un marqueur de loyauté fait baisser la loyauté.
- Une ressource **seulement lue** ne baisse pas quand une carte s'en sert : un sort de storm lit le nombre de sorts déjà lancés ce tour, mais ce nombre ne diminue pas ; il **augmente** même d'un, puisque le sort de storm est lui-même un sort lancé. Deux sorts de storm lancés l'un après l'autre profitent tous les deux du compteur. Le delirium, la dévotion et la force d'une créature avec des marqueurs sont aussi lus sans être consommés.

En économie, c'est la différence entre un bien **rival**, que l'usage détruit, et un bien **non rival**, que plusieurs usages peuvent partager sans le diminuer (Samuelson, 1954).

**Pourquoi c'est important pour le modèle.**

- **Ce qui périme et se consomme se dépense.** Le bassin d'étape est un **stock périssable**, au sens de la gestion des stocks (Nahmias, 1982) : une unité non utilisée avant l'échéance est perdue. Son prix fictif tombe à zéro à la fin de la fenêtre. C'est pourquoi on dit « utiliser son mana » et pas « garder son mana ».
- **Ce qui périme sans se consommer se fait monter, puis s'exploite au sommet.** Un compteur éphémère comme le storm périme aussi, mais on ne le « dépense » pas : le lire ne le fait pas baisser. La bonne politique est donc de le faire monter le plus haut possible dans la fenêtre, puis de le lire au moment où il est le plus haut, avec autant de lecteurs qu'on en a. C'est pourquoi un deck storm cumule ses sorts dans un seul tour et garde son sort de storm pour la fin (9.2).
- **Ce qui dure s'accumule.** Un compteur de joueur ou d'objet est un **capital** : il agit à chaque tour tant qu'il existe. Mais un compteur d'objet est **fragile** : il disparaît avec l'objet. Sa valeur doit donc être pondérée par la probabilité que l'objet survive, ce qui relie les marqueurs aux réponses adverses (chapitre 15).
- **Ce qui se calcule se nourrit.** Un agrégat n'a pas d'écrivain direct : il bouge quand les zones bougent. Pour atteindre le delirium, on ne « gagne » pas de delirium, on **met des cartes au cimetière**. Ses écrivains sont donc les écrivains de la zone : fetchlands, défausse, meule. C'est ce qui fait d'un agrégat une source de synergies discrètes (3.6).
- **Une désignation se dispute.** Le monarque passe à celui qui inflige des blessures de combat au monarque. C'est une ressource à **somme nulle** entre les joueurs, qui crée une incitation à attaquer.
- **La forme de lecture fixe le plan.** Un gain convexe pousse à concentrer, un seuil par tour pousse à étaler (9.2), un seuil d'activation pousse à atteindre le seuil vite puis à s'arrêter (chapitre 8).

**Le pont.** La dynamique des systèmes (Sterman, 2000) distingue les **stocks**, qui s'accumulent, des **flux**, qui les remplissent ou les vident, et des **variables auxiliaires**, qui se calculent à partir des stocks. Nos zones et nos compteurs sont des stocks, les effets des cartes sont des flux, et les agrégats sont des variables auxiliaires. Les compteurs éphémères sont des **processus de comptage** (Ross, 1996) observés sur une fenêtre d'un tour.

**Dans le code :** l'IR distingue déjà les compteurs d'objet et de joueur (`counters`, avec `counter=poison`, `loyalty`…), les compteurs du tour (`countEventsThisTurn`, `spellsCastThisTurn`) et les seuils sur des zones. La famille n'est pas encore un attribut explicite des ressources du graphe d'effets.

**Liens :** parents ← 2.1, 3.1 ; enfants → 3.3, 3.4, 3.5, 6 (le mana), 9.2 (les compteurs éphémères), 8 (objectifs secondaires).

---

### 3.3 Les zones : le champ de bataille, l'exil et la pile

**En bref.** Le champ de bataille, l'exil et la pile sont des stocks de cartes. Ils ne se remplissent qu'en dépensant des ressources primaires, et c'est pour ça qu'ils valent quelque chose.

**Nature :** définition.

**Énoncé (joueur) :** mes permanents et ce qui est en exil n'existent que parce que j'ai dépensé des cartes de ma main ou mon droit de jouer un terrain.

**Modèle local.** Les zones sont la première famille de 3.2 : des stocks de cartes, qui vivent toute la partie. Tous leurs flux entrants viennent de cartes ou des règles par défaut (2.6), et consomment des ressources primaires ou d'autres ressources dérivées.

- **Le champ de bataille $B$.** Il reçoit des cartes par deux chemins seulement : jouer un terrain, qui consomme $d_t$ et une carte de la main ; ou lancer un permanent, qui consomme une carte de la main et du mana. Les mises en jeu « gratuites » (réanimation, Hidden lands) consomment d'autres stocks, comme le cimetière ou la bibliothèque.
- **L'exil**, coupé en deux places, parce qu'il recouvre deux réalités opposées (CR 406) :
  - **l'exil définitif $X$** (Swords to Plowshares, delve) : un second cimetière, sans retour ;
  - **l'exil jouable $X^{\text{j}}$** (aventures, Hidden lands, foretell, impulsions, l'exil d'Oblivion Ring) : une **extension de la main**. Ce qui distingue une carte exilée jouable, c'est un **ludème de permission** qui lui est attaché, souvent par une autre carte, avec parfois une durée. Sans ce ludème, la carte est en exil définitif.
- **La pile.** Un **stock transitoire** où un sort attend sa résolution. Elle n'a pas de valeur propre ; c'est le lieu des fenêtres d'interaction (chapitre 19).
- **La production de mana $M_t$.** C'est le flux qui remplit le bassin de mana $p$ (primaire, 2.1), produit par des permanents (6.1) ou par des sorts (rituels).

**Le champ de bataille par fonction, à partir des ludèmes.** Une carte est un paquet de ludèmes (2.7), et seuls certains sont **actifs** selon la zone où elle se trouve. On range donc les permanents par **fonction** plutôt que par type, et la fonction d'un permanent est **la composition des fonctions de ses ludèmes actifs**. On la note comme un vecteur $\nu(c) = (\nu_{\text{mana}}, \nu_{\text{menace}}, \nu_{\text{moteur}}, \nu_{\text{réponse}})$ plutôt que comme une étiquette unique. Un manland a deux ludèmes actifs, « produire du mana » et « devenir une créature », donc deux composantes non nulles.

Chaque ludème a une fonction, lue dans ses arêtes du graphe d'effets :

| Fonction d'un ludème | Ce qu'il fait | Lien |
|---|---|---|
| source de mana | remplit le bassin de mana | 6.1 |
| menace | fait avancer l'horloge | 8 |
| moteur | crée un flux récurrent : pioche, jetons, recursion | 5 |
| réponse ou verrou | contraint l'adversaire, c'est-à-dire change son $\theta$ | 16.3, 13 |

**Les flux par défaut.** Le champ de bataille n'a aucun flux avec des cartes vierges, mais il en a dès que les cartes ont un type : un sort de permanent y entre, une créature y combat et en sort quand elle meurt. Ces règles par défaut sont décrites en 2.6.

**Conséquence.** Le champ de bataille est un **stock de conversion** : il garde la trace de ressources primaires déjà dépensées, sous une forme qui agit à chaque tour (attaquer, produire du mana, déclencher). C'est pour ça qu'il compte autant dans l'évaluation, sans être primaire.

**Dans le code :** les ressources `lands`, `creatures`, `permanents`, `artifacts`, `exile`, `mana` et `stack` (`effect_graph/graph.py`). Deux écarts restent à combler : le walker range les permanents par type et non par fonction, et il ne sépare pas encore l'exil jouable de l'exil définitif, sauf pour les retours d'Oblivion Ring.

**Liens :** parents ← 2.1, 2.6, 3.2 ; enfants → 6.1, 5.1, 3.6.

---

### 3.4 Compteurs persistants, agrégats et seuils : le poison n'est pas une ressource primaire

**En bref.** Un compteur est un stock, une condition de victoire est un seuil sur un stock, et un agrégat comme le delirium se calcule exactement.

**Nature :** définition et axiome de règle.

**Énoncé (joueur) :** le poison n'existe que si des cartes en donnent. Ce qui termine la partie, c'est la règle attachée au compteur.

**Modèle local.** Un **compteur** de type $k$ est un stock entier $c_k \ge 0$, sur un joueur ou un objet. Il peut porter un **seuil** $\tau_k$ :

- **un seuil terminal**, qui met fin à la partie : 10 poisons (CR 704.5c) ;
- **un seuil d'activation**, qui active une capacité. Par exemple, une créature avec des compteurs -1/-1 qui grandit à mesure qu'ils disparaissent : sa puissance est une fonction du compteur.

Le poison remplit le critère (b) de 2.1, car une règle de fin de partie lui est attachée. Il échoue au critère (a) : sans carte qui en donne, $c_{\text{poison}} = 0$ pour toujours. **C'est une ressource dérivée qui porte un seuil terminal**, pas une ressource primaire.

**Généralisation.** Une condition de victoire ou de défaite est un **seuil sur un stock** :

| Stock | Seuil | Source du seuil |
|---|---|---|
| vie $L$ | $\le 0$ | règle (CR 704.5a) |
| bibliothèque $\ell$ | pioche à 0 | règle (CR 704.5b) |
| poison | $\ge 10$ | règle attachée au compteur (CR 704.5c) |
| bibliothèque $\ell$ | $\le$ dévotion | carte (Thassa's Oracle) : chapitre 16.2 |

Les objectifs secondaires du chapitre 8 (Delver, delirium, second sort) sont des **seuils d'activation** de la même forme. Un seuil est lui-même un ludème : la condition d'une capacité, que la carte apporte avec elle (2.7).

**Un exemple chiffré** de ces calculs, avec et sans artefacts dans le deck, est au chapitre 8.3.

**Les agrégats.** Beaucoup de seuils ne portent pas sur un compteur mais sur un **agrégat** (3.2) : le nombre de types au cimetière (delirium), le nombre de cartes au cimetière (threshold), la dévotion, le nombre d'artefacts (métalcraft). Personne n'ajoute d'unité à un agrégat : il bouge quand une zone bouge. Sa probabilité d'atteindre un seuil se calcule donc à partir des tirages qui remplissent la zone.

**Un exemple de calcul exact : le delirium.** Le delirium demande au moins 4 types de cartes au cimetière. Si l'on y met $n$ cartes tirées sans remise d'un deck de $N$ cartes, la probabilité que **tous** les types d'un ensemble $T$ soient présents se calcule par inclusion-exclusion sur les types manquants :

$$P(T \subseteq \text{types}) = \sum_{S \subseteq T} (-1)^{|S|}\, \frac{\binom{N - N_S}{n}}{\binom{N}{n}},$$

où $N_S$ est le nombre de cartes du deck qui portent **au moins un** type de $S$. La formule reste juste pour les cartes à plusieurs types, comme une créature-artefact. « Au moins 4 types parmi tous » s'obtient en sommant sur les ensembles de types, toujours par inclusion-exclusion. Nous n'avons pas trouvé cette formule publiée pour le tirage sans remise. Les travaux voisins portent sur le collectionneur de coupons généralisé (Feller, 1968 ; Ferrante et Frigo, 2012). C'est donc **notre dérivation**. Elle a été vérifiée par énumération exacte et par Monte Carlo, et le chapitre 8.3 la développe.

**Dans le code :** les compteurs sont la ressource `counters` (avec `counter=poison`, `loyalty`…). Les seuils sont extraits par `effect_graph/factors.py` (`_threshold`, `goal`).

**Liens :** parents ← 2.3, 3.2, 3.3 ; enfants → 16.2, 8 (les objectifs secondaires).

---

### 3.5 Les coûts sont des taux de conversion

**En bref.** Un coût alternatif fixe un taux de change entre deux ressources. Le bon choix dépend de ce que chaque ressource vaut dans l'état.

**Nature :** définition, et une proposition.

**Énoncé (joueur) :** Force of Will se paie avec une carte bleue et 1 point de vie au lieu de 5 mana. Gitaxian Probe se paie avec 2 points de vie. Delve paie avec le cimetière. Choisir comment payer, c'est déjà jouer.

**Modèle local.** Un coût est un vecteur de ressources consommées. Une carte peut proposer plusieurs coûts : le coût normal, et des **coûts alternatifs** ou des **réductions**. Par exemple :

| Carte ou mécanique | Coût normal | Autre façon de payer |
|---|---|---|
| Force of Will | 5 mana | une carte bleue de la main et 1 point de vie |
| mana phyrexian (Gitaxian Probe) | 1 mana par symbole | 2 points de vie par symbole |
| delve (Treasure Cruise) | mana générique | une carte exilée du cimetière par mana générique |
| convoke | mana | engager une créature par mana |
| Daze | 2 mana | renvoyer une Île en main |

Chaque coût alternatif fixe un **taux de conversion** entre deux ressources, inscrit dans la carte. C'est l'analogue des **coefficients techniques** du modèle de Leontief (2.1) : combien d'unités de chaque input une « production » consomme.

**Proposition (payer au moindre prix).** Au premier ordre, un joueur qui maximise sa valeur paie avec l'option $k$ qui minimise le coût en prix fictifs :

$$k^* = \arg\min_k \sum_R \Delta_R W(s) \cdot c_{k,R},$$

où $c_{k,R}$ est la quantité de ressource $R$ consommée par l'option $k$.

*Justification.* C'est l'approximation linéaire de 5.4 : payer $c_k$ fait perdre environ $\sum_R \Delta_R W \cdot c_{k,R}$. On retrouve la minimisation du coût de la théorie du producteur. $\square$

**Exemple (prix illustratifs).** Supposons qu'un état donne une carte en main à un prix fictif de 8 points de probabilité de victoire, un point de vie à 0,3 point, et un mana à 2 points (ces nombres sont choisis pour l'exemple). Force of Will coûte alors $5 \times 2 = 10$ points en mana, ou $8 + 0{,}3 = 8{,}3$ points en payant une carte bleue et 1 point de vie : on paie avec la carte. Si le mana n'est pas disponible, la question ne se pose pas ; si l'adversaire est un deck burn où un point de vie vaut 2 points, l'option alternative coûte $8 + 2 = 10$ points, à égalité avec le mana. Le chapitre 5 dit comment mesurer ces prix au lieu de les choisir.

**Conséquence.** Les mêmes taux fixés par les cartes ont des **valeurs différentes selon l'état**. Payer Force of Will avec une carte coûte cher dans un duel de contrôle, où les cartes valent beaucoup. Ça coûte peu contre un combo qui gagne ce tour-ci. Le chapitre 15 en fait une analyse détaillée.

**Prédiction testable :** les agents qui choisissent le mode de paiement par la règle du moindre prix gagnent plus que ceux qui paient toujours de la même façon. L'écart est plus grand dans les matchups où les prix de la vie et des cartes sont très différents.

**Statut :** à mesurer.

**Dans le code :** les coûts alternatifs et les coûts de l'IR (`chosenObjectsCost`, défausse, vie) sont lus par `effect_graph/walker.py`.

**Liens :** parents ← 2.1, 5.4 ; enfants → 6.4 (delve, convoke et mana phyrexian dans le calcul du mana), 15 (interaction), 10 (lignes).

---

### 3.6 Des variables partagées aux synergies et aux combos

**En bref.** Deux cartes qui partagent une ressource dérivée, l'une qui l'écrit et l'autre qui la lit, sont candidates à une synergie. Une boucle d'écritures et de lectures qui rapporte plus qu'elle ne coûte est un combo.

**Nature :** définition, une proposition et une hypothèse.

**Énoncé (joueur) :** les fetchlands vont bien avec Dragon's Rage Channeler, parce qu'elles mettent un type de plus au cimetière. Pestermite et Splinter Twin gagnent la partie, parce que chaque copie dégage la créature qui en crée une autre.

**Modèle local.** On construit un **graphe biparti** entre les cartes du deck et les ressources : une arête $c \to v$ quand $c$ écrit $v$, une arête $v \to c$ quand $c$ lit $v$. Ce sont les ensembles $\mathrm{Écr}(v)$ et $\mathrm{Lec}(v)$ de 3.1.

- Une **chaîne** $a \to v \to b$ dit que $a$ prépare ce que $b$ utilise. C'est une **synergie candidate**. Pour un agrégat, la chaîne passe par une zone : la fetchland écrit le cimetière, le cimetière détermine l'ensemble des types, Dragon's Rage Channeler lit cet ensemble.
- Une **anti-synergie candidate** est une chaîne où $a$ **consomme** ce que $b$ lit, par exemple un delve qui vide le cimetière dont un delirium a besoin.
- Un **cycle** $a \to v \to b \to w \to a$ est une boucle. Si la boucle ne consomme aucune ressource limitée, ou en produit plus qu'elle n'en consomme, elle peut se répéter : c'est un combo, peut-être infini.

**Le pont.**

- **Les chaînes définition-utilisation** de la compilation (Aho, Lam, Sethi et Ullman, 2006). Dans un programme, une variable est **définie** à certains endroits et **utilisée** à d'autres ; l'analyse de flot de données relie chaque définition aux utilisations qu'elle peut atteindre. Notre graphe est exactement ce graphe, avec les cartes comme instructions et les ressources dérivées comme variables. Une variable bien définie, avec ses écrivains et ses lecteurs, est donc la condition pour faire cette analyse.
- **Les invariants de transition** des réseaux de Petri (Murata, 1989). Une boucle du graphe est un candidat ; elle devient un combo infini quand elle forme un T-invariant à bilan positif. Le chapitre 5.1 en donne le calcul.
- **L'effet d'interaction** des plans factoriels et l'indice d'interaction de Shapley (Grabisch et Roubens, 1999). Le graphe ne fait que **proposer** des paires ; c'est la mesure de 18.3 qui dit si la synergie est réelle et quelle est sa taille.

**Proposition (où chercher les synergies).** Si deux cartes $a$ et $b$ ne partagent aucune ressource, directement ou par une chaîne du graphe, et si aucune des deux ne change les règles $\theta$ (chapitre 16), alors leurs effets sur l'état sont **séparables** : $a$ ne change aucune quantité que $b$ lit, et réciproquement. Leur interaction ne peut venir que d'effets globaux, comme la saturation de la probabilité de victoire, ou le fait qu'elles se disputent le même mana et les mêmes cartes en main.

*Justification.* Sans chaîne entre elles, le résultat de chaque ludème de $b$ est le même que $a$ soit présente ou non, à état primaire égal. Il ne reste que les interactions qui passent par les ressources primaires, comme le mana, les cartes ou le temps, et par la fonction de valeur elle-même. $\square$

**Conséquence.** Les ressources primaires relient toutes les cartes entre elles, par le mana et les cartes en main. Les ressources dérivées, elles, relient **peu** de cartes, et c'est ce qui les rend informatives : elles désignent les quelques paires à mesurer parmi les centaines possibles.

**Prédiction testable :** les paires de cartes reliées par une ressource dérivée ont un effet d'interaction mesuré (18.3) nettement plus grand, en valeur absolue, que les paires qui ne le sont pas.

**Protocole :** pour quelques decks du méta, lister les paires reliées par le graphe et un échantillon de paires non reliées, mesurer l'interaction des deux groupes avec des parties appariées, puis comparer les distributions.

**Statut :** à mesurer.

**Dans le code :** le graphe d'effets (`effect_graph/graph.py`) relie déjà les cartes aux ressources par des arêtes de production et de consommation, et `effect_graph/loops.py` y cherche les boucles à bilan positif. La liste des paires candidates à une synergie n'est pas encore produite.

**Liens :** parents ← 3.1, 3.2, 5.1 ; enfants → 18.3 (la synergie), 12 (les archétypes), 10 (lignes et combos).

---

## Le fil conducteur, en résumé

| Ressource | Qui l'écrit ? | Combien de temps vit-elle ? | Comment est-elle lue ? | Ce que le modèle en tire |
|---|---|---|---|---|
| champ de bataille | terrains, sorts de permanent (règles par défaut) | la partie | par la valeur, par fonction | un capital qui agit à chaque tour (3.3) |
| mana | terrains, rituels | une étape | par la valeur, en vecteur de couleurs | un stock périssable ; le calcul hypergéométrique exact de 6.1 et la condition de Hall (6.2) |
| coûts alternatifs | la carte elle-même | — | comme un taux de conversion | payer au moindre prix fictif (3.5) |
| poison, énergie | quelques cartes | la partie | seuil terminal, ou par la valeur | un stock qui ne fait que monter (3.4) |
| marqueurs d'objet | quelques cartes | la vie de l'objet | par la valeur | un capital fragile (3.4) |
| delirium, dévotion | les écrivains des zones | aucune : il se calcule | seuil d'activation | une probabilité exacte par inclusion-exclusion (3.4) |
| storm, second sort | les sorts du tour | un tour | par la valeur, ou par franchissement | concentrer ou étaler (9.2) |
| monarque | le combat | jusqu'à ce qu'il passe | par la valeur, à chaque fin de tour | une ressource disputée (3.2) |

Les trois questions du début suffisent à placer une ressource dans le modèle. Les écrivains et les lecteurs fixent la **portée** et les **synergies**. La durée de vie fixe le **modèle mathématique**. Le mode de lecture fixe la **forme du gain**, et donc le plan de jeu. Le chapitre 16 passe ensuite aux cartes qui ne déplacent pas des ressources, mais qui changent les règles elles-mêmes.

## Ce qui existe

- **Les stocks, les flux et les variables auxiliaires** sont le vocabulaire de la dynamique des systèmes (Sterman, 2000). Les **processus de comptage** et leurs remises à zéro viennent des probabilités (Ross, 1996).
- **L'abstraction d'état** et les MDP factorisés (Li, Walsh et Littman, 2006 ; Boutilier, Dearden et Goldszmidt, 2000) donnent la théorie de « ne suivre que ce qui compte ».
- **Les chaînes définition-utilisation** (Aho, Lam, Sethi et Ullman, 2006) sont l'outil de base des compilateurs pour savoir qui écrit et qui lit une variable.
- **Chez les joueurs,** les notions de « synergie », de « moteur » et de « payoff » sont courantes, mais décrites au cas par cas. La classification des ressources par durée de vie et par mode de lecture est notre proposition.

## Ce que ce vocabulaire permet

Au niveau 1, les familles de ressources disent quoi calculer : le mana et ses couleurs (chapitre 6), les seuils des objectifs secondaires (chapitre 8), les compteurs éphémères du storm (chapitre 9). Au niveau 3, le graphe des écrivains et des lecteurs devient l'outil pour chercher les synergies à mesurer (chapitre 18).

## À ta table

1. **Avant un match, liste ce que les cartes en jeu te demandent de compter.** Contre un deck sans cimetière, n'y pense pas ; contre Murktide ou Dragon's Rage Channeler, compte les éphémères et les types.
2. **Dépense le mana avant qu'il expire, et fais monter le storm avant de le lire.** Le mana se consomme : un mana non utilisé est perdu. Le storm ne se consomme pas : il ne sert à rien de le « dépenser », il faut le faire monter le plus haut possible dans le tour et lancer le sort de storm en dernier. Un marqueur de poison, lui, dure toute la partie.
3. **Une synergie, c'est une carte qui écrit ce qu'une autre lit.** Cherche ces paires dans ton deck : ce sont elles qui font la différence entre une pile de bonnes cartes et un deck.

## Références du chapitre

- Aho, A. V., Lam, M. S., Sethi, R., & Ullman, J. D. (2006). *Compilers: Principles, Techniques, and Tools* (2e éd.). Addison-Wesley.
- Bellman, R. (1957). *Dynamic Programming*. Princeton University Press.
- Boutilier, C., Dearden, R., & Goldszmidt, M. (2000). *Stochastic dynamic programming with factored representations*. Artificial Intelligence 121(1–2), 49–107.
- Feller, W. (1968). *An Introduction to Probability Theory and Its Applications*, Vol. 1 (3e éd.). Wiley.
- Ferrante, M., & Frigo, N. (2012). *A note on the coupon-collector's problem with multiple arrivals and the random sampling*. arXiv:1209.2667.
- Fisher, R. A. (1922). *On the mathematical foundations of theoretical statistics*. Philosophical Transactions of the Royal Society A 222, 309–368.
- Grabisch, M., & Roubens, M. (1999). *An axiomatic approach to the concept of interaction among players in cooperative games*. International Journal of Game Theory 28(4), 547–565. DOI 10.1007/s001820050125.
- Hall, P. (1935). *On representatives of subsets*. Journal of the London Mathematical Society 10(1), 26–30.
- Karamata, J. (1932). *Sur une inégalité relative aux fonctions convexes*. Publications mathématiques de l'Université de Belgrade 1, 145–148.
- Leontief, W. (1936). *Quantitative input and output relations in the economic systems of the United States*. The Review of Economic Statistics 18(3), 105–125.
- Li, L., Walsh, T. J., & Littman, M. L. (2006). *Towards a unified theory of state abstraction for MDPs*. International Symposium on Artificial Intelligence and Mathematics (ISAIM 2006).
- Marshall, A. W., Olkin, I., & Arnold, B. C. (2011). *Inequalities: Theory of Majorization and Its Applications* (2e éd.). Springer.
- McCarthy, J., & Hayes, P. J. (1969). *Some philosophical problems from the standpoint of artificial intelligence*. In B. Meltzer & D. Michie (éd.), Machine Intelligence 4, 463–502. Edinburgh University Press.
- Murata, T. (1989). *Petri nets: Properties, analysis and applications*. Proceedings of the IEEE 77(4), 541–580.
- Nahmias, S. (1982). *Perishable inventory theory: A review*. Operations Research 30(4), 680–708.
- Ross, S. M. (1996). *Stochastic Processes* (2e éd.). Wiley.
- Samuelson, P. A. (1954). *The pure theory of public expenditure*. Review of Economics and Statistics 36(4), 387–389.
- Sterman, J. D. (2000). *Business Dynamics: Systems Thinking and Modeling for a Complex World*. McGraw-Hill.
- Wizards of the Coast. *Magic: The Gathering Comprehensive Rules*, règles 122, 305, 406, 500, 702, 704 et 724.
