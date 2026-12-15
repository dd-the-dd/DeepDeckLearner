# 4. Le déroulement d'une partie : tour, priorité, pile et zones

Tout joueur connaît la phrase « en réponse ». Ce chapitre décrit la mécanique qu'elle suppose : qui a le droit d'agir, dans quel ordre les actions se résolvent, et qui voit quoi. C'est le vocabulaire du tour, de la priorité et de la pile, écrit avec les outils de l'informatique et de la théorie des jeux.

Les chapitres 2, 3 et 5 décrivent **ce qui bouge** : les ressources et leurs flux. Ce chapitre décrit **quand** et **pour qui** ça bouge. C'est la mécanique d'horloge du jeu : le tour, la priorité, la pile, la visibilité des zones, et l'ordre dans lequel les effets continus s'appliquent à une carte (les sept couches, 4.6). Les chapitres de stratégie, en particulier 15 (interaction) et 19 (timing et information), s'appuient sur ces définitions.

> **Ce que ce chapitre pose.** Comme les chapitres 2 et 3, il nomme les choses sans hypothèse de jeu, pour une partie à deux joueurs.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| le tour et ses étapes | les étapes d'un jeu stochastique en temps discret | théorie des jeux | Shapley (1953) |
| la priorité | un protocole à coups alternés ; la forme développée d'un jeu | théorie des jeux | Kuhn (1953) |
| la pile | une structure de données LIFO (dernier entré, premier sorti) | informatique | Knuth (1997) |
| répondre à un sort | l'avantage du suiveur dans un jeu séquentiel | théorie des jeux | von Stackelberg (1934) |
| une capacité déclenchée | une règle événement-condition-action | bases de données actives | Paton et Díaz (1999) |
| les actions basées sur l'état | une normalisation jusqu'à un point fixe | informatique, logique | — |
| les sept couches des effets continus | une composition de fonctions non commutative ; un ordre lexicographique ; un tri topologique | mathématiques, informatique | Kahn (1962) |
| les zones publiques et cachées | la fonction d'observation d'un POSG ; les perceptions de GDL-II | théorie des jeux, IA | Hansen et al. (2004) ; Thielscher (2010) |

---

### 4.1 Le tour : une horloge à étapes

**En bref.** Un tour a toujours la même forme. Le mana vit une étape, le droit de terrain vit un tour : ces deux horloges créent les rituels et le mana flottant.

**Nature :** axiome de règle.

**Énoncé (joueur) :** un tour se déroule toujours dans le même ordre : début (dégagement, entretien, pioche), première phase principale, combat, seconde phase principale, fin.

**Modèle local.** Le tour est une suite fixe d'**étapes** et de **phases** (CR 500). Pour le modèle, un tour $t$ est une suite d'étapes $e_1, \dots, e_m$, et l'état n'évolue qu'à l'intérieur de ces étapes. Le jeu est donc un **jeu stochastique en temps discret** (Shapley, 1953), dont l'horloge a deux niveaux :

- le **tour**, qui rythme les flux réglementaires du chapitre 2 : une pioche, un droit de terrain ;
- l'**étape**, qui rythme la péremption du bassin de mana (2.1) et les fenêtres d'action.

**Conséquence.** Les flux et les droits n'ont pas tous la même période. Le droit de terrain se renouvelle à chaque tour, et le bassin de mana se vide à chaque étape. C'est cette différence d'échelle de temps qui crée les rituels et le mana flottant.

**Liens :** parents ← 2.2 ; enfants → 4.2, 11 (les horloges).

---

### 4.2 La priorité : qui a le droit d'agir

**En bref.** Rien ne se résout sans que chaque joueur ait pu répondre. Celui qui répond joue en connaissant le coup de l'autre : c'est l'avantage du suiveur.

**Nature :** axiome de règle, et un théorème.

**Énoncé (joueur) :** on ne joue pas quand on veut. Il faut avoir la priorité, et les deux joueurs doivent passer de suite pour que quelque chose se résolve ou que l'étape se termine.

**Modèle local.** À chaque étape, la **priorité** passe d'un joueur à l'autre (CR 117). Le joueur actif la reçoit en premier. Celui qui a la priorité peut agir (lancer un sort à vitesse éphémère, activer une capacité) ou **passer**. Quand tous les joueurs passent de suite :

- si la pile est vide, l'étape se termine ;
- sinon, l'objet du dessus de la pile se résout, puis le joueur actif reçoit à nouveau la priorité.

En théorie des jeux, c'est un **protocole à coups alternés** : la forme développée de la partie (Kuhn, 1953) a un nœud de décision à chaque priorité, où « passer » est un coup comme un autre.

**Théorème (droit de réponse).** Un sort ou une capacité sur la pile ne se résout jamais sans que chaque joueur ait eu la possibilité d'y répondre.

*Preuve.* L'objet du dessus de la pile ne se résout que quand tous les joueurs passent de suite. Chacun a donc reçu la priorité au moins une fois depuis que cet objet est au sommet. $\square$

**Conséquence : l'avantage du suiveur.** Dans un jeu séquentiel, celui qui joue **après** observe le coup de l'autre avant de choisir. C'est la situation du **suiveur** dans un duopole de Stackelberg (von Stackelberg, 1934). En Magic :

- le joueur qui lance un sort pendant son tour s'**engage** : c'est le meneur ;
- le joueur qui garde un éphémère et du mana ouvert **répond** en connaissant l'engagement adverse : c'est le suiveur.

Le chapitre 19 développe ce point avec l'exemple du counterspell et d'Orcish Bowmasters dans la même fenêtre.

**Représentation : un petit arbre de jeu.** Je lance Lightning Bolt sur ta créature 2/2. L'échange de priorité se dessine comme un arbre :

- **toi, avec la priorité :** passer, ou répondre avec Giant Growth (+3/+3) ;
  - si tu **passes**, j'ai la priorité ; si je passe aussi, Bolt se résout et ta créature meurt ;
  - si tu **réponds**, Giant Growth s'empile sur Bolt ; j'ai la priorité et je peux à mon tour répondre, par exemple avec un second Bolt.

Chaque « passer » est un coup. Un arbre de jeu en forme développée (Kuhn, 1953) a exactement un nœud de décision par priorité reçue. C'est pourquoi un échange de sorts à vitesse éphémère se calcule comme un petit jeu séquentiel.

**Domaine de validité :** le jeu à deux. En multijoueur, la priorité fait le tour de la table dans l'ordre des tours.

**Liens :** parent ← 4.1 ; enfants → 4.3, 15 (interaction), 19 (timing et information).

---

### 4.3 La pile : dernier entré, premier résolu

**En bref.** La pile résout d'abord ce qui est arrivé en dernier. Les déclencheurs attendent leur tour, et les règles automatiques s'appliquent jusqu'à ce que plus rien ne change.

**Nature :** axiome de règle.

**Énoncé (joueur) :** si je réponds à ton sort, le mien se résout avant le tien.

**Modèle local.** La pile (CR 405) est une **structure LIFO** au sens de l'informatique (Knuth, 1997) : le dernier objet ajouté est le premier résolu. Un sort lancé ou une capacité activée s'y empile, et la résolution (CR 608) dépile un objet à la fois.

La pile est un **stock transitoire** (3.3). Elle n'a pas de valeur propre : c'est l'endroit où se jouent les fenêtres d'interaction. Trois propriétés en découlent :

- **les réponses s'emboîtent.** Une suite de réponses forme une pile de profondeur arbitraire, comme Force of Will sur un counterspell sur un sort ;
- **l'état au moment de la résolution compte, pas celui du lancement.** Un sort dont la cible a disparu entre-temps ne fait rien ;
- **la pile est publique** (4.5). Chaque joueur voit ce qui est en attente avant de décider.

**Exemple : l'ordre de résolution.** Je lance Brainstorm. Tu réponds avec Counterspell. Je réponds avec Force of Will sur ton Counterspell. La pile contient, de bas en haut : Brainstorm, Counterspell, Force of Will. Force of Will se résout d'abord et contre Counterspell. Brainstorm se résout ensuite. Le dernier sort lancé est le premier résolu.

**Les capacités déclenchées** sont des règles **événement-condition-action** (2.7) : *quand* un événement se produit, *si* la condition est vraie, *alors* la capacité va sur la pile (CR 603). Elles ne se résolvent pas immédiatement : elles attendent leur tour sur la pile, et on peut leur répondre.

**Les actions basées sur l'état** sont vérifiées chaque fois qu'un joueur recevrait la priorité (CR 704). Elles appliquent les conséquences automatiques, comme une créature d'endurance 0 qui meurt ou un joueur à 0 point de vie qui perd, et recommencent jusqu'à ce que plus rien ne change. C'est une **normalisation jusqu'à un point fixe** : l'état est ramené à une forme cohérente avant toute nouvelle décision. Par exemple, si un sort donne −2/−2 à toutes les créatures, les 2/2 meurent ensemble ; si l'une d'elles donnait +1/+1 aux autres, sa mort peut en faire mourir d'autres à la vérification suivante, et ainsi de suite jusqu'à ce que plus rien ne bouge. Les fins de partie du chapitre 2.3 sont appliquées par ce mécanisme.

**Liens :** parents ← 2.3, 3.3, 4.2 ; enfants → 13, 15, 10 (les lignes, où l'ordre de résolution compte).

---

### 4.4 Les zones : où se trouvent les cartes

**En bref.** Une carte est toujours dans une zone. Les zones sont les cases du plateau mathématique du chapitre 5.

**Nature :** définition.

**Énoncé (joueur) :** une carte est toujours quelque part : bibliothèque, main, champ de bataille, cimetière, pile, exil, ou zone de commandement.

**Modèle local.** Les zones sont les **places** du réseau de Petri du chapitre 5.1. On y ajoute deux places qu'on oublie souvent :

- **la zone de commandement** (CR 408), où se trouvent le commandant en Commander et les emblèmes ;
- **le hors-jeu** : la réserve et les cartes qu'un effet va chercher hors de la partie, comme le font les wishes (Burning Wish). C'est une place que seuls certains ludèmes relient au jeu (`sideboard` dans le graphe d'effets).

**L'ordre compte dans certaines zones.** L'ordre des objets dans la bibliothèque, le cimetière et la pile ne change que si une règle ou un effet le permet (CR 400). C'est ce qui rend significatifs les effets qui regardent ou réordonnent le dessus de la bibliothèque, comme Brainstorm ou Ponder.

**Dans le code :** les ressources `library`, `hand`, `graveyard`, `exile`, `stack`, `sideboard` et les zones du champ de bataille dans `effect_graph/graph.py`.

**Liens :** parents ← 2.1, 3.3, 5.1 ; enfant → 4.5.

---

### 4.5 La visibilité : qui voit quoi

**En bref.** Tu vois les zones publiques et ta main. Tout le reste est caché, et chaque action peut en révéler une partie.

**Nature :** définition, et une conséquence.

**Énoncé (joueur) :** je vois ton cimetière et ton champ de bataille, pas ta main ni l'ordre de ta bibliothèque. Je ne connais même pas l'ordre de la mienne.

**Modèle local.** Les règles distinguent deux sortes de zones :

- **les zones cachées** : la bibliothèque et la main (CR 400.1). Elles restent cachées même si toutes leurs cartes ont été révélées ;
- **les zones publiques** : le cimetière, le champ de bataille, la pile, l'exil et la zone de commandement (CR 400.2), sauf pour les cartes face cachée qu'une règle ou un effet autorise.

En théorie des jeux, c'est la **fonction d'observation** d'un jeu stochastique partiellement observable (Hansen, Bernstein et Zilberstein, 2004), ou les **perceptions** de chaque joueur en GDL-II (Thielscher, 2010). L'observation d'un joueur $i$ à l'instant $t$ comprend :

- toutes les zones publiques ;
- sa propre main ;
- la **liste** de son deck, mais pas l'ordre de sa bibliothèque ;
- ce qui a été révélé pendant la partie.

**Conséquence : l'information a une dynamique.** Chaque action peut **révéler** de l'information : lancer un sort montre une carte de la main, Thoughtseize montre toute la main adverse, et chercher dans sa bibliothèque montre ce qu'on a pris. La croyance $b^i$ de chaque joueur (2.1) évolue donc au fil de ces révélations. C'est l'objet du chapitre 19.

**Exemple : la taille de ce que tu ne vois pas.** Au début d'une partie, si tu connais la liste de 60 cartes de l'adversaire, il y a $\binom{60}{7} = 386\,206\,920$ mains de sept cartes possibles. Chaque carte qu'il révèle ou joue réduit cet ensemble. En théorie des jeux, l'ensemble des états que tu ne peux pas distinguer s'appelle un **ensemble d'information** (Kuhn, 1953). Toute ta lecture de la main adverse consiste à donner des probabilités aux éléments de cet ensemble (chapitre 19).

**Domaine de validité :** l'information **privée** est asymétrique, mais elle ne se limite pas aux zones cachées : la liste du deck adverse est inconnue au début d'une partie de tournoi, et se découvre au fil des parties du match.

**Liens :** parents ← 2.1, 4.4 ; enfants → 15.3 (Thoughtseize), 19 (timing et information).

---

### 4.6 Les effets continus et les sept couches : calculer une carte à chaque instant

**En bref.** Quand plusieurs effets changent la même carte, le résultat ne se calcule pas dans l'ordre où ils sont arrivés, mais dans un ordre fixe, en sept couches. C'est la source de la plupart des interactions « bizarres » de Magic : l'ordre des règles n'est pas l'ordre de l'histoire.

**Nature :** axiome de règle, une représentation et des exemples.

**Énoncé (joueur) :** ma créature 1/3 est inversée par un effet qui échange force et endurance, puis je lui donne +3/+1. Je m'attends à une 6/2. C'est une 4/4. Et Humility avec Opalescence, ça dépend de laquelle est arrivée en premier.

**Les règles.** Un **effet continu** change les caractéristiques d'un objet pendant un certain temps : « les créatures ont +1/+1 », « ce terrain est une Montagne », « cette créature n'a plus de capacités ». Pour connaître une carte à un instant donné, on part de ce qui est imprimé, puis on applique tous les effets continus actifs dans un ordre fixé par les règles (CR 613.1), en sept **couches** :

1. la copie ;
2. le contrôle ;
3. le texte ;
4. le type ;
5. la couleur ;
6. les capacités (ajout ou retrait) ;
7. la force et l'endurance, en quatre sous-couches (CR 613.4) : 7a les capacités qui définissent la force (Tarmogoyf), 7b les effets qui **fixent** une valeur, 7c ceux qui la **modifient**, marqueurs compris, et 7d ceux qui **échangent** force et endurance.

À l'intérieur d'une couche, on applique les effets dans l'ordre de leur **horodatage**, le moment où chacun a commencé (CR 613.7), sauf quand un effet **dépend** d'un autre : il passe alors après (CR 613.8). Et ce calcul est refait en permanence, chaque fois que l'état change (CR 613.5).

C'est ici que le temps intervient : l'horodatage est une notion de *timing*, mais il ne compte qu'en dernier, pour départager des effets de la même couche.

**Représentation : une composition de fonctions dans un ordre imposé.** Notons :

- $x_0$ : les caractéristiques imprimées de la carte (son nom, ses types, sa couleur, ses capacités, sa force et son endurance) ;
- $e_1, \dots, e_n$ : les effets continus actifs qui la touchent ;
- $f_e$ : la fonction qui dit ce que fait l'effet $e$ aux caractéristiques, par exemple $f(p, q) = (p + 3, q + 1)$ pour « +3/+1 », où $p$ est la force et $q$ l'endurance ;
- $\pi$ : l'ordre dans lequel on applique les effets.

Les caractéristiques de la carte sont alors

$$x = f_{e_{\pi(n)}} \circ \dots \circ f_{e_{\pi(1)}}(x_0),$$

où $\circ$ est la composition (appliquer une fonction au résultat de la précédente). Le problème est que **la composition n'est pas commutative** : appliquer $f$ puis $g$ ne donne pas, en général, le même résultat que $g$ puis $f$. Il faut donc fixer $\pi$. Les règles le font en triant les effets par une **clé** à quatre niveaux, comparée dans l'ordre : la couche, la sous-couche, la dépendance, puis l'horodatage. C'est un **ordre lexicographique**, celui du dictionnaire : on compare la première lettre, puis la deuxième si elles sont égales, et ainsi de suite.

La dépendance demande un outil de plus. On dessine un **graphe orienté** dont les sommets sont les effets d'une même couche, avec une flèche de $a$ vers $b$ quand $b$ dépend de $a$. Appliquer les effets dans un ordre qui respecte toutes les flèches, c'est faire un **tri topologique** du graphe (Kahn, 1962). Quand les flèches forment un cycle (chaque effet dépend de l'autre), aucun tri topologique n'existe, et les règles reviennent à l'horodatage (CR 613.8).

**Exemple 1 : l'échange, puis le bonus.** Une créature 1/3 subit d'abord un effet qui échange sa force et son endurance (7d), puis reçoit +3/+1 (7c). Notons $s(p, q) = (q, p)$ l'échange et $b(p, q) = (p + 3, q + 1)$ le bonus.

- **Dans l'ordre de l'histoire** (échange, puis bonus) : $b(s(1, 3)) = b(3, 1) = (6, 2)$, une 6/2.
- **Dans l'ordre des couches** (7c avant 7d, quel que soit l'horodatage) : $s(b(1, 3)) = s(4, 4) = (4, 4)$, une **4/4**.

C'est la règle qui s'applique. Le bonus « +3/+1 » est appliqué avant l'échange, donc il finit en +1/+3 du point de vue du joueur. La non-commutativité de $s$ et $b$ vient de ce que le bonus n'est pas symétrique : avec un bonus +3/+3, les deux ordres donneraient la même créature.

**Exemple 2 : Humility et Opalescence, l'horodatage décide.** Humility dit que toutes les créatures perdent toutes leurs capacités et ont une force et une endurance de base de 1/1. Opalescence dit que chaque **autre** enchantement non-Aura est une créature, avec une force et une endurance de base égales à sa valeur de mana. Humility est un enchantement de valeur de mana 4.

- Couche 4 : Opalescence fait d'Humility une créature.
- Couche 6 : Humility, devenue créature, perd ses propres capacités. Mais un effet qui a **déjà commencé** à s'appliquer dans une couche continue dans les couches suivantes, même si la capacité qui le crée a disparu (CR 613.6). L'effet d'Humility s'applique donc encore en 7b.
- Couche 7b : les deux effets fixent la force de base. Ils sont dans la même sous-couche, et c'est l'horodatage qui tranche : **le dernier arrivé l'emporte**. Si Opalescence est arrivée après Humility, Humility est une 4/4 ; si Humility est arrivée après, c'est une 1/1.

Le même plateau peut donc donner deux résultats, selon un fait historique invisible sur la table : laquelle des deux cartes est arrivée en premier. C'est le seul endroit où le calcul des couches garde une trace de l'histoire.

**Exemple 3 : une dépendance plus forte que l'horodatage.** Blood Moon et Urborg, Tomb of Yawgmoth agissent tous les deux en couche 4. Appliquer Blood Moon fait perdre à Urborg sa capacité, donc l'effet d'Urborg **dépend** de celui de Blood Moon et s'applique après, quel que soit l'ordre d'arrivée : Urborg est une Montagne, et aucun terrain ne devient un Marais. Le détail est en 16.4.

**Exemple 4 : la grenouille et la croissance.** Une créature transformée en grenouille 1/1 (7b) puis grandie par +3/+3 (7c) est une 4/4. Grandie d'abord, puis transformée, elle est **aussi** une 4/4 : 7b passe avant 7c. L'intuition « le dernier effet écrase le précédent » est fausse ici (16.4).

**Ce que ça change pour le modèle.** Les caractéristiques d'une carte ne sont pas une variable qu'on met à jour au fil de l'histoire : ce sont une **fonction** de l'ensemble des effets actifs et de leurs horodatages. Un moteur de jeu peut donc tout recalculer à partir de zéro à chaque changement. Pour le joueur, c'est la raison pour laquelle on ne peut pas raisonner « effet par effet dans l'ordre où ils sont arrivés » : il faut d'abord ranger les effets par couche.

**Domaine de validité :** les effets continus qui changent des caractéristiques. Les effets de remplacement (« si ceci devait arriver, cela arrive à la place », CR 614) et les actions basées sur l'état (4.3) suivent d'autres mécanismes.

**Dans le code :** le moteur de jeu applique les couches ; le graphe d'effets reçoit les caractéristiques déjà calculées.

**Liens :** parents ← 4.1, 4.3 ; enfants → 16.4 (le système de couches et les cartes qui réécrivent les règles), 13.5 (Moonshadow).

---

## Ce qui existe

- **Les jeux stochastiques** (Shapley, 1953) et **la forme développée** (Kuhn, 1953) sont les fondations de la théorie des jeux dynamiques. **Le duopole de Stackelberg** (1934) est le modèle de base de l'avantage du suiveur en économie.
- **La pile LIFO** (Knuth, 1997) et **les règles ECA** des bases de données actives (Paton et Díaz, 1999) sont des structures classiques de l'informatique.
- **Les jeux partiellement observables** (Hansen, Bernstein et Zilberstein, 2004) et le langage GDL-II (Thielscher, 2010) décrivent formellement qui voit quoi.
- **Les moteurs de règles de Magic,** comme Forge ou le moteur de ce projet, implémentent ces mécanismes ; leur description mathématique unifiée est ce que ce chapitre propose.

## Ce que ce vocabulaire permet

La priorité et la pile donnent la forme de toute interaction (niveau 3, chapitre 15) : qui s'engage, qui répond, dans quel ordre. La visibilité donne la forme de l'information cachée (niveau 4, chapitre 19) : ce que chacun sait, et ce qu'il peut apprendre.

## À ta table

1. **Celui qui répond a l'avantage de l'information.** Si tu peux attendre que l'adversaire s'engage, attends : c'est l'avantage du suiveur.
2. **Sur la pile, la dernière réponse se résout en premier.** Pense à l'état du jeu au moment où ton sort se résoudra, pas au moment où tu le lances.
3. **Devant plusieurs effets sur une carte, range-les par couche avant de calculer.** L'ordre d'arrivée ne compte qu'en dernier : un échange de force et d'endurance s'applique après tous les bonus.
4. **Chaque carte révélée réduit ce que l'adversaire peut avoir.** Garde une liste mentale de ce qu'il a montré : c'est ton ensemble d'information qui rétrécit.

## Références du chapitre

- Hansen, E. A., Bernstein, D. S., & Zilberstein, S. (2004). *Dynamic programming for partially observable stochastic games*. AAAI 2004.
- Kahn, A. B. (1962). *Topological sorting of large networks*. Communications of the ACM 5(11), 558–562.
- Knuth, D. E. (1997). *The Art of Computer Programming*, vol. 1 : *Fundamental Algorithms* (3e éd.), section 2.2.1 « Stacks, queues, and deques ». Addison-Wesley.
- Kuhn, H. W. (1953). *Extensive games and the problem of information*. Dans *Contributions to the Theory of Games II*, Annals of Mathematics Studies 28. Princeton University Press.
- Paton, N. W., & Díaz, O. (1999). *Active database systems*. ACM Computing Surveys 31(1), 63–103.
- Shapley, L. S. (1953). *Stochastic games*. PNAS 39(10), 1095–1100.
- Thielscher, M. (2010). *A general game description language for incomplete information games*. AAAI 2010.
- von Stackelberg, H. (1934). *Marktform und Gleichgewicht*. Springer.
- Wizards of the Coast. *Magic: The Gathering Comprehensive Rules* : 117 (timing et priorité), 400 (zones), 405 (pile), 408 (zone de commandement), 500 (structure du tour), 603 (capacités déclenchées), 608 (résolution), 613 (effets continus et couches), 614 (effets de remplacement), 704 (actions basées sur l'état).
