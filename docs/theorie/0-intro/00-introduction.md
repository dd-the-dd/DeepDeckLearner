# 0. Introduction : pourquoi Magic est si complexe

Les grands succès de l'intelligence artificielle portent sur des jeux aux règles fixes. Les échecs et le go sont à information parfaite (Silver et al., 2016 ; 2018). Le poker cache de l'information, mais ses règles et son paquet ne changent jamais (Brown et Sandholm, 2018 ; 2019). Magic cumule toutes les difficultés de ces jeux et en ajoute de propres. Ce chapitre les présente, puis en tire la démarche du guide : une **échelle de modèles**, du plus simple au plus complet.

Ce guide s'adresse au joueur du vendredi soir autant qu'au curieux de sciences. On y apporte le vrai vocabulaire des mathématiques, des statistiques, de l'optimisation et de la théorie des jeux, cité et sourcé, mais toujours expliqué sur des exemples de parties. Le but est double : **comprendre** pourquoi un coup est bon, et **décider** un peu mieux. Parfois, il ne s'agit même pas de gagner plus, mais seulement de voir comment une situation de jeu s'écrit en mathématiques.

---

### 0.1 Ce que Magic cumule

| Difficulté | Échecs, go | Poker | Magic |
|---|---|---|---|
| Information cachée | non | oui : les cartes adverses | oui : la main adverse, les deux bibliothèques |
| Hasard | non | oui : la donne | oui : le mélange |
| Règles fixes | oui | oui | **non** : chaque carte apporte ses règles |
| Pièces différentes | 6 types | 52 cartes | **plus de 25 000 cartes distinctes** |
| Choix avant la partie | non | non | **oui** : la construction du deck |
| Fin garantie | oui (règles de nulle) | oui | **non** (0.3) |
| But fixe | oui | oui : les jetons | **défini mais variable** en compétition (0.4), **libre** en partie informelle (0.5) |

**Le modèle formel.** Une partie de Magic est un **jeu stochastique partiellement observable** (POSG) : plusieurs joueurs, des transitions aléatoires, et pour chacun une observation partielle de l'état. Sa forme développée a des **ensembles d'information** : des positions que le joueur ne peut pas distinguer (Kuhn, 1953).

---

### 0.2 Les règles arrivent avec les cartes

Quand le texte d'une carte contredit les règles, la carte l'emporte (CR 101.1). Chaque carte est donc un **paquet de ludèmes**, des unités de règle (2.7), et le jeu n'est jamais deux fois le même.

Le jeu Nomic (Suber, 1982), où changer les règles est un coup, pousse cette idée à l'extrême. Magic est un **Nomic borné** : les changements de règles restent dans un cadre fixe, les règles d'or (CR 101) et le système de couches (CR 613) (chapitre 16).

**Conséquence.** Aucune analyse ne peut se faire une fois pour toutes. Elle doit se refaire pour chaque deck et chaque matchup, à partir des ludèmes des cartes présentes.

---

### 0.3 Une partie peut ne jamais finir, et la question « qui gagne » est indécidable

**Les fins de partie peuvent devenir inatteignables.** Les deux fins de partie de base sont la vie à 0 et la pioche dans une bibliothèque vide (2.3). Des cartes peuvent rendre les deux inatteignables. Prenons deux decks dont les cartes remélangent le cimetière dans la bibliothèque quand elles y arrivent, comme les titans Eldrazi, et dont aucune carte n'inflige de dégâts :

- la bibliothèque reçoit un flux qui compense la pioche, donc elle ne se vide jamais ;
- la vie ne baisse jamais.

Ce n'est pas une boucle **obligatoire**, puisque les joueurs font des choix à chaque tour. La règle de la partie nulle (CR 104.4b) ne s'applique donc pas, et la partie continue sans fin. En tournoi, c'est la limite de temps qui l'arrête.

**Les boucles.** Une boucle d'actions obligatoires, sans moyen de l'arrêter, rend la partie nulle (CR 104.4b). Une boucle qui contient une action optionnelle doit, elle, s'arrêter. Au chapitre 5.1, un combo infini est défini comme un invariant de transition à bilan positif.

**L'indécidabilité.** Churchill, Biderman et Herrick (2019) construisent une position de Magic qui simule une machine de Turing universelle. Savoir qui gagne depuis cette position revient à résoudre le problème de l'arrêt, qui est indécidable. Magic est donc **Turing-complet**, et aucune théorie, ni aucun programme, ne peut prédire l'issue de toutes les positions.

---

### 0.4 En compétition : un but défini, mais variable

Suits (1978) définit jouer comme « la tentative volontaire de surmonter des obstacles inutiles ». Le but d'un jeu est donc **accepté** par le joueur. En tournoi, il est fixé par les règles de l'événement, mais il **n'est pas toujours de gagner la partie en cours** :

- **le match plutôt que la partie.** Un match se joue en deux parties gagnantes. Ce qui compte est la probabilité de gagner le match, pas chaque partie isolée ;
- **les points plutôt que le match.** En ronde suisse, une victoire vaut 3 points, une nulle 1 point, une défaite 0. Deux joueurs peuvent **convenir d'une nulle** avant ou pendant le match. Par exemple, deux joueurs à 12 points, quand tous les autres en ont 9 ou moins, s'assurent tous les deux le top 8 avec une nulle à 13 points ;
- **le temps.** La limite de temps de la ronde change la valeur d'un plan lent.

**En théorie des jeux,** chaque joueur maximise une **fonction d'utilité** $u^i$, et le but « gagner la partie » n'en est qu'un cas particulier. En compétition, $u^i$ est l'espérance de **ce que l'événement récompense** : des points de match, une place au top 8, un prix. Elle dépend donc du classement, du format et du temps restant.

**Hypothèse déclarée du guide.** Sauf mention contraire, le guide modélise un joueur qui maximise sa probabilité de gagner **la partie** :

$$u^i = P(\text{le joueur } i \text{ gagne la partie}).$$

C'est la brique de base. Les utilités de match et de tournoi se construisent à partir d'elle. Le cadre ne dépend pas de ce choix : une autre utilité change la **valeur** des coups et des cartes (chapitre 5), pas les outils qui la calculent.

---

### 0.5 En partie informelle : des objectifs parallèles

Hors compétition, et surtout en Commander, le plaisir ne passe pas toujours par la victoire. Magic est un univers créatif, et une part de sa beauté est que le but du jeu peut ne pas être respecté. Des joueurs construisent par exemple :

- des decks **group hug**, qui aident toute la table : pioches et mana pour tous ;
- des decks de **chaos**, qui rendent la partie imprévisible ;
- des decks dont le but est la **partie sans fin** ou la nulle, comme l'exemple de 0.3 ;
- des decks à **thème** ou des decks qui cherchent un effet spectaculaire plutôt que l'efficacité.

Les concepteurs du jeu décrivent ces motivations par trois profils (Rosewater, 2002). **Timmy** cherche une expérience spectaculaire, **Johnny** veut s'exprimer et gagner *avec* son idée, et **Spike** cherche à gagner. La plupart des joueurs mêlent les trois.

**L'objectif négocié.** En Commander, la table convient de son objectif avant la partie : c'est la discussion de la « règle zéro ». Depuis 2025, Wizards of the Coast propose un système de **brackets** pour l'aider. Ce sont des niveaux de puissance, de l'exhibition jusqu'au Commander compétitif, avec une liste de cartes qui changent les parties, réservées aux niveaux élevés. Le système n'est pas obligatoire : c'est un outil de conversation.

**En théorie des jeux,** ces parties relèvent des **préférences sociales** : l'utilité d'un joueur dépend aussi de celle des autres, comme le plaisir de la table ou l'équité (Fehr et Schmidt, 1999). Un deck group hug maximise une utilité **collective**, pas sa propre victoire.

**Ce que le guide en dit.** Le cadre s'applique à toute utilité déclarée. Les ressources, les ludèmes et les flux ne changent pas ; seuls les **prix** changent. Les parties informelles ne sont pas le sujet principal du guide. On les garde comme un rappel : « bien jouer » n'a de sens que par rapport à un objectif.

---

### 0.6 La partie avant la partie : le deck et le méta

Avant de jouer, chaque joueur **construit son deck**. C'est à la fois un acte créatif et un problème d'optimisation dans un espace immense. Puis le choix du deck dépend des decks que les autres jouent, le **méta**. C'est un jeu matriciel entre decks, dont on peut chercher l'équilibre de Nash (16.3 ; chapitre 20).

---

### 0.7 Ce que le guide en tire

Puisque Magic ne se résout pas, le guide le **décompose**, et chacune des difficultés ci-dessus dicte un choix de méthode :

| Difficulté | Réponse du guide |
|---|---|
| Les règles changent avec les cartes | on lit les ludèmes de chaque carte dans sa traduction par le moteur de jeu (la « représentation intermédiaire », 2.7), jamais dans le texte ou le nom |
| L'issue est indécidable | on ne cherche pas une solution exacte, mais des **modèles locaux** valides dans un domaine déclaré (méthode) |
| L'information est cachée et le hasard présent | on raisonne sur des croyances et des probabilités, et on mesure par simulation (chapitres 5.2, 19) |
| Aucune valeur n'est fixe | les valeurs sont des **prix fictifs** qui dépendent de l'état (5.2, 5.4) |
| Le but est variable ou libre | on déclare l'utilité modélisée (0.4, 0.5) |
| Le méta change | les mesures sont versionnées et refaites par matchup (méthode) |

**L'échelle de modèles.** Le guide ne s'attaque pas au jeu complet d'un coup. Il commence avec des hypothèses très fortes, sous lesquelles tout se calcule exactement, puis il en retire une à chaque niveau :

| Niveau | Ce qu'on suppose | Ce qu'on peut faire | Chapitres |
|---|---|---|---|
| **Le langage** | rien encore : on nomme les choses | définir les ressources, les flux, les règles par défaut, les prix | 2 à 5 |
| **1. Le solitaire** | pas d'adversaire ; seul le mélange est aléatoire | **tout calculer** : combinatoire exacte, programmation dynamique, simulation | 6 à 10 |
| **2. La course** | deux joueurs qui ne se touchent pas | comparer deux horloges ; chaînes de Markov ; prix de la vie | 11, 12 |
| **3. L'interaction visible** | les joueurs interagissent, tout est visible | théorie des jeux à information complète ; parties appariées | 13 à 18 |
| **4. L'information cachée** | la main adverse et les bibliothèques sont cachées | croyances, valeur de l'information, bluff | 19 |
| **5. Le méta** | une population de decks qui change | jeux matriciels, équilibre de Nash, dynamique du réplicateur | 20 |
| **6. Le jeu complet** | aucune hypothèse | évaluer sans résoudre ; apprendre ; savoir où les statistiques classiques cessent de suffire | 21, 22 |

Chaque chapitre déclare ses hypothèses au début, donne des exemples chiffrés, résume « ce qui existe » dans la littérature, dit « ce qui casse » au niveau suivant, et finit par ce que ça change « à ta table ».

**Liens :** enfants → 2 (les ressources), 16 (les cartes qui réécrivent les règles), 5.1 (les boucles), 19 (l'information), 20 (le méta).

---
