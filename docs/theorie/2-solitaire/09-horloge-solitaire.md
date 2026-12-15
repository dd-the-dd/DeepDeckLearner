# 9. L'horloge du solitaire : tuer vite, concentrer ou étaler

« Mon deck tue au tour 4. » Tout le monde a entendu cette phrase, et elle est presque toujours fausse, ou plutôt incomplète. Un deck tue parfois au tour 3, souvent au tour 5, et parfois pas avant le tour 8. Ce chapitre remplace ce nombre par une **loi de probabilité**, la **courbe** des tours où l'on tue, et montre ce qu'elle permet de dire : combien de terrains jouer pour tuer le plus vite, et pourquoi un deck storm doit tout lancer dans le même tour alors qu'un deck Delver doit étaler ses sorts. On reste seul face à un adversaire qui ne fait rien : c'est l'horloge du **solitaire**.

> **Hypothèses.** Celles du niveau 1 (chapitre 6) : pas d'adversaire, un seul hasard (le mélange), un but simple : tuer un adversaire passif le plus tôt possible. On ajoute :
>
> - **H12.** Les dégâts infligés ne dépendent que de mes cartes : pas de bloqueur, pas de gain de vie adverse.
> - **H13.** Je joue chaque tour au mieux pour tuer vite, sans me soucier de la suite si je tue.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| « mon deck tue au tour 4 » | la loi d'un temps de premier passage ; une fonction de répartition | probabilités | Feller (1968) |
| le nombre de terrains d'un deck burn | une optimisation d'une espérance par simulation | optimisation stochastique | Glasserman (2004) |
| un moteur (Phyrexian Arena, une pierre de mana) | un investissement en capital ; délai de récupération ; commande bang-bang | finance, contrôle optimal | Brealey, Myers et Allen (2020) ; Dorfman (1969) |
| storm, « le second sort du tour » | un processus de comptage remis à zéro ; la majoration (Schur-convexité) | probabilités, inégalités | Ross (1996) ; Marshall, Olkin et Arnold (2011) |

---

### 9.1 L'horloge est une loi, pas un nombre

**En bref.** Un deck ne « tue pas au tour 4 » : le deck de Bolts de ce chapitre tue au tour 4 dans 40 % des parties, et plus tard dans les autres. Ce qui compte, c'est la courbe entière.

**Nature :** définition.

**Énoncé (joueur) :** « mon deck tue au tour 4 » ne veut rien dire tout seul. Il tue parfois au tour 3, souvent au tour 5, et parfois jamais. Ce qui compte est la courbe entière.

**Modèle local.** Le **temps de kill** $T^i$ (voir [notation](../notation.md)) est le premier tour de $i$ à la fin duquel l'adversaire a perdu. On le compte en tours **du joueur $i$** : $T^i = 4$ veut dire « pendant mon quatrième tour ». C'est une variable aléatoire, à valeurs dans $\{1, 2, \dots\} \cup \{\infty\}$, qui dépend :

- du mélange des deux bibliothèques ;
- des politiques $\pi^1$ et $\pi^2$, donc de ce que l'adversaire oppose ;
- des règles $\theta$ en vigueur (chapitre 16).

On appelle **horloge** de $i$ la loi de $T^i$. On la décrit par sa **fonction de répartition** $F^i(t) = P(T^i \le t)$, la probabilité d'avoir tué au plus tard au tour $t$. On distingue deux horloges :

- **l'horloge seule** (*goldfish*) : $T^i$ contre un adversaire qui ne fait rien. C'est une borne : on ne tue jamais plus vite contre un vrai adversaire, sauf si ses propres cartes nous aident ;
- **l'horloge en matchup** : $T^i$ sous les deux politiques, contre un deck donné.

**Le cas déterministe.** Si l'adversaire est à $L$ points de vie et qu'on lui inflige exactement $p$ dégâts par tour, sans réponse, alors :

$$T = \left\lceil \frac{L}{p} \right\rceil.$$

L'arrondi supérieur $\lceil \cdot \rceil$ est la source de l'effet de seuil étudié en 11.2.

**Le cas aléatoire.** Notons $X_k \ge 0$ les dégâts infligés au tour $k$ et $S_t = X_1 + \dots + X_t$ leur cumul. Alors $T = \min\{t : S_t \ge L\}$. C'est un **temps de premier passage** : le premier instant où une marche aléatoire croissante franchit une barrière (Feller, 1968). Le même cadre s'applique aux autres fins de partie de 2.3 et 3.4, en changeant le compteur : poison contre 10, cartes de la bibliothèque contre 0.

**Pourquoi une loi et pas une moyenne.** Deux decks qui tuent « en moyenne au tour 5 » ne se valent pas. Celui dont l'horloge est concentrée sur le tour 5 gagne contre un adversaire qui tue toujours au tour 6. Celui dont l'horloge est étalée entre le tour 3 et le tour 9 en perd une partie. En course, c'est la comparaison de deux lois qui décide (11.1), et une moyenne ne la résume pas.

**Exemple : un deck de Lightning Bolt.** Prenons un deck jouet de 60 cartes : 20 terrains et 40 sorts qui infligent chacun 3 dégâts pour un mana. Il faut 7 sorts pour tuer un adversaire à 20 points de vie. En simulant 200 000 parties en commençant, on obtient la courbe suivante :

| Tour $t$ | 4 | 5 | 6 | 7 | 8 | 9 et plus |
|---|---|---|---|---|---|---|
| $P(T = t)$ | 39,9 % | 23,8 % | 16,2 % | 10,5 % | 4,9 % | 4,7 % |
| $F(t) = P(T \le t)$ | 39,9 % | 63,7 % | 79,9 % | 90,4 % | 95,3 % | 100 % |

Le temps de kill moyen est de 5,35 tours, avec un écart-type de 1,58 tour. « Ce deck tue au tour 4 » est vrai quatre fois sur dix seulement. Il ne peut d'ailleurs pas tuer avant le tour 4 : il lui faut 7 sorts et au plus un mana de plus par tour.

**Exemple : combien de terrains ?** On refait la simulation en changeant le nombre de terrains :

| Terrains | 16 | 18 | 20 | 22 | 24 |
|---|---|---|---|---|---|
| Temps de kill moyen | 5,22 | 5,21 | 5,35 | 5,61 | 6,01 |
| Tuer au tour 5 au plus tard | 68,6 % | 67,7 % | 63,3 % | 57,4 % | 49,3 % |

Le meilleur nombre se situe vers 16 à 18 terrains : assez pour lancer un sort par tour, pas trop pour ne pas piocher de terrains inutiles. C'est un problème d'**optimisation stochastique** : on cherche le paramètre qui minimise une espérance qu'on ne sait calculer que par simulation (Glasserman, 2004). Il faut comparer les variantes sur les **mêmes mélanges**, ce qui réduit fortement le bruit (chapitre 24).

**Domaine de validité :** la définition vaut pour toute fin de partie. Elle cesse d'être utile seule quand la partie ne se décide pas par une course, par exemple contre un verrou (15.5) : $T^i = \infty$ avec une probabilité qui devient la vraie question.

**Dans le code :** `effect_graph/lethal.py`. `Threat.offset()` donne l'horloge seule d'une ligne ; `Clock.lethal` construit par Monte Carlo l'horloge cumulée du deck, puis `Defense` l'approche en matchup. `lethal_curve` renvoie la fonction de répartition $F(t)$ jusqu'au tour 10, et `ceil_hits` l'arrondi $\lceil L/p \rceil$.

**Liens :** parents ← 2.3, 3.4, 11.3 ; enfants → 11.1, 11.2, 12 (les archétypes), 21.

---

### 9.2 Les compteurs éphémères : ce qui se remet à zéro à chaque tour

**En bref.** Le storm et « le second sort du tour » repartent de zéro à chaque tour. Selon la forme du gain, il faut concentrer ses sorts ou les étaler.

**Nature :** définition, deux théorèmes et une hypothèse.

**Énoncé (joueur) :** le storm compte les sorts lancés **ce tour-ci**. Faerie Mastermind se déclenche quand l'adversaire pioche **sa deuxième carte** du tour. Delver d'Izzet veut lancer **un second sort** dans le tour. Ces nombres repartent de zéro à chaque tour.

**Modèle local.** Un **compteur éphémère** compte les événements d'un type donné depuis le début du tour en cours :

$$n_t^E(\tau) = \#\{\text{événements de type } E \text{ entre le début du tour } t \text{ et l'instant } \tau\}.$$

Exemples de types d'événements : les sorts lancés (storm, prowess), les cartes piochées, les créatures mortes (morbid), les permanents qui ont quitté le champ de bataille (revolt), une perte de vie adverse (spectacle).

Un compteur éphémère est **mixte** au sens de 2.1 :

- ses **incréments** sont endogènes : seules des cartes le font monter ;
- sa **remise à zéro** est exogène : ce sont les règles qui le vident à la fin du tour.

C'est une ressource dérivée qui **périme** comme un droit primaire, à la manière du bassin de mana. Mais, contrairement au mana, elle **ne se consomme pas** (3.2) : une carte qui lit le compteur ne le fait pas baisser. Le storm ne se dépense donc pas ; on cherche à le faire monter le plus haut possible dans le tour, puis à en profiter quand il est haut. En probabilités, c'est un **processus de comptage** (Ross, 1996) observé sur une fenêtre d'un tour.

Les cartes lisent ce compteur de deux façons très différentes :

- **par sa valeur** : le storm crée une copie par sort lancé avant lui ce tour-ci ;
- **par un franchissement de seuil** : « la deuxième carte piochée ce tour », « le second sort du tour ». Le déclencheur réagit à l'instant où $n_t^E$ passe de $k-1$ à $k$, et une seule fois par tour. En probabilités, c'est un **temps d'atteinte** du niveau $k$.

**Théorème 1 (concentrer quand le gain est convexe).** On répartit $n$ actions sur $T$ tours, avec $n_t$ actions au tour $t$, et le gain total est $\sum_t f(n_t)$. Si $f$ est convexe et $f(0) = 0$, alors le gain total est maximal quand toutes les actions sont faites **dans le même tour**.

*Preuve.* La fonction $(n_1, \dots, n_T) \mapsto \sum_t f(n_t)$ est Schur-convexe quand $f$ est convexe. Elle respecte donc l'ordre de **majoration** (Marshall, Olkin et Arnold, 2011 ; inégalité de Karamata, 1932). Parmi les vecteurs de somme $n$, le vecteur $(n, 0, \dots, 0)$ majore tous les autres, donc il maximise la somme. $\square$

Le storm en est le cas type. Un sort de storm lancé en $k$-ième position crée $k - 1$ copies : son gain croît avec le nombre de sorts **du même tour**, et un sort lancé au tour précédent ne compte pas. Le deck storm a donc intérêt à **tout concentrer** sur un tour, ce qui explique son plan : accumuler sans rien lancer, puis tout jouer d'un coup.

**Théorème 2 (étaler quand le gain est un seuil par tour).** Si le gain d'un tour est $f(n_t) = \mathbb{1}[n_t \ge k]$, c'est-à-dire un déclencheur « au $k$-ième événement de chaque tour », alors le gain total maximal sur $T$ tours avec $n$ actions est $\min\big(T, \lfloor n/k \rfloor\big)$. On l'atteint en faisant **exactement $k$ actions** dans autant de tours que possible.

*Preuve.* Chaque tour rapporte au plus 1, et chaque tour qui rapporte consomme au moins $k$ actions. Le gain est donc au plus $\min(T, \lfloor n/k \rfloor)$, et la répartition décrite l'atteint. $\square$

C'est l'inverse du storm. Un deck qui veut « un second sort à chaque tour », comme Izzet Delver, doit **étaler** ses sorts bon marché pour franchir le seuil à chaque tour plutôt que de les jouer tous d'un coup.

**Les compteurs qui visent l'adversaire.** Certaines cartes lisent le compteur **de l'adversaire**. C'est le principe d'importation (2.7) appliqué à la table entière :

- Faerie Mastermind se déclenche quand un adversaire pioche sa deuxième carte du tour. C'est un seuil par tour : l'adversaire paie au plus une fois par tour, quel que soit le nombre de cartes piochées au-delà ;
- Orcish Bowmasters se déclenche à chaque pioche adverse, sauf la première de chacune de ses étapes de pioche. C'est un gain **linéaire** pour son contrôleur, et chaque pioche en plus coûte à l'adversaire.

L'adversaire ajuste donc ses pioches selon la forme du compteur qu'on lui impose. Face à un seuil, il a intérêt à regrouper ses pioches supplémentaires dans un même tour ; face à un gain linéaire, à les réduire. C'est un exemple de gain d'adaptation (16.3).

**Domaine de validité :** des gains qui ne dépendent que du compteur du tour. Quand les actions d'un tour changent aussi les tours suivants, par exemple un storm qui gagne la partie, il faut raisonner sur la valeur complète $W$ et non sur la somme des gains.

**Prédiction testable :** les agents qui respectent ces deux règles, concentrer pour le storm et étaler pour les seuils par tour, gagnent plus que ceux qui jouent leurs sorts dès que possible.

**Protocole :** des parties appariées entre deux politiques de séquencement, pour un deck storm et pour un deck Izzet Delver.

**Statut :** à mesurer.

**Dans le code :** l'IR expose ces compteurs, sous la forme de `countEventsThisTurn` et `spellsCastThisTurn`, ainsi que le mot-clé `storm`. `effect_graph/factors.py` les lit pour les statistiques de storm.

**Liens :** parents ← 2.1, 2.7, 3.4 ; enfants → 8 (objectifs secondaires), 19 (timing), 10 (lignes).

---

### 9.3 Les moteurs : un capital qui rapporte à chaque tour

**En bref.** Un moteur coûte cher le tour où on le pose et rapporte un peu à chaque tour suivant. Il ne vaut que si la partie dure assez longtemps pour le rentabiliser, et il vaut beaucoup quand elle dure.

**Nature :** définition, deux théorèmes et des exemples calculés.

**Énoncé (joueur) :** Phyrexian Arena me fait piocher une carte de plus à chaque tour, Dark Confidant aussi, une pierre de mana me donne un mana de plus à chaque tour. Mais le tour où je les pose, je ne fais rien d'autre. Ça vaut la peine dans une partie longue, pas quand l'adversaire me tue au tour 5.

**Modèle local.** Un **moteur** est un permanent qui, tant qu'il reste en jeu, produit une ressource à chaque tour, sans qu'on dépense de carte de plus. Dans le vocabulaire de 3.2, c'est un **capital** : un stock qui dure et qui agit à chaque tour. En économie, poser un moteur est un **investissement** : on paie un coût maintenant pour un rendement plus tard. La finance d'entreprise en a fait l'outil de base du choix des investissements (Brealey, Myers et Allen, 2020).

On note :

- $C$ : le coût du moteur, mesuré dans la ressource qu'on renonce à utiliser le tour où on le pose (par exemple 3 mana) ;
- $r$ : son **rendement**, la quantité de cette même ressource qu'il produit à chaque tour à partir du tour suivant ;
- $t_0$ : le tour où on le pose ;
- $H$ : l'**horizon**, le dernier tour où la ressource produite sert encore (le tour où la partie se termine).

**Théorème 1 (le délai de récupération).** Le gain net du moteur, après $k$ tours de production, vaut $G(k) = k\,r - C$. Il devient positif ou nul au bout de

$$k^* = \left\lceil \frac{C}{r} \right\rceil$$

tours, où $\lceil x \rceil$ est l'arrondi de $x$ à l'entier supérieur. Le moteur produit pendant $H - t_0$ tours avant la fin de la partie. Il est donc rentable si et seulement si $H - t_0 \ge k^*$, c'est-à-dire s'il reste au moins $k^*$ tours après celui où on le pose.

*Preuve.* Le moteur produit $r$ à chacun des tours $t_0 + 1, \dots, H$, soit $H - t_0$ fois. Le gain total est $(H - t_0)\,r - C$, positif ou nul si et seulement si $H - t_0 \ge C/r$, donc si et seulement si $H - t_0 \ge \lceil C/r \rceil$ puisque $H - t_0$ est entier. $\square$

$k^*$ s'appelle le **délai de récupération** (*payback period* en finance). C'est un critère grossier : il compte une ressource d'aujourd'hui comme une ressource de demain, alors qu'en Magic un mana au tour 2 vaut souvent bien plus qu'un mana au tour 9. Il donne pourtant déjà la règle principale : **un moteur se juge contre l'horizon.**

**Exemple : quatre moteurs dans le deck de Bolts.** On reprend le deck jouet de 9.1 (20 terrains, 40 sorts à 3 dégâts pour un mana) et on remplace 4 sorts par 4 moteurs. Chaque moteur coûte 3 mana ($C = 3$, comme Phyrexian Arena) ou 2 mana ($C = 2$, comme Dark Confidant) et fait piocher une carte de plus à chaque tour ($r = 1$ carte). La politique : si les sorts en main suffisent à tuer ce tour, on tue ; sinon on pose d'abord les moteurs, puis on lance tous les sorts possibles. Sur 100 000 mélanges, en commençant :

| Deck | Adversaire à 20 : tour de kill moyen | $P(\text{kill} \le \text{tour } 5)$ | Adversaire à 40 : tour de kill moyen | $P(\text{kill} \le \text{tour } 8)$ |
|---|---|---|---|---|
| 40 sorts, aucun moteur | 5,34 | 63,8 % | 14,9 | 0 % |
| 36 sorts + 4 moteurs à 3 mana | 5,52 | 58,9 % | 12,1 | 4,6 % |
| 36 sorts + 4 moteurs à 2 mana | 5,43 | 62,9 % | 11,6 | 15,1 % |
| 32 sorts + 8 moteurs à 2 mana | 5,60 | 57,3 % | 9,9 | 33,1 % |
| 36 sorts + 4 moteurs **jamais posés** | 6,19 | 44,4 % | 17,1 | 0 % |

Contre un adversaire à 20, la partie est trop courte : les moteurs ralentissent le deck. Contre un adversaire à 40, ils raccourcissent l'horloge de 3 à 5 tours. C'est le théorème 1 : avec un horizon de 5 ou 6 tours, un moteur posé au tour 3 n'a que 2 ou 3 tours pour se rembourser ; avec un horizon de 15 tours, il en a plus de 10. La dernière ligne rappelle qu'un moteur qu'on ne pose jamais est une carte morte : il fait pire que tout.

**Le moteur qui se nourrit lui-même : la croissance composée.** Certains moteurs produisent la ressource qui permet d'en acheter d'autres : des pierres de mana qui paient d'autres pierres, un moteur de pioche qui trouve d'autres moteurs. C'est la **boucle de rétroaction positive** du chapitre 5. Le rendement n'est plus fixe : il croît avec le nombre de moteurs, et la production croît comme une suite géométrique, comme un capital placé à intérêts composés.

**Exemple : des pierres de mana jouets.** Une pierre coûte 2 mana et produit 1 mana à chaque tour suivant ($C = 2$, $r = 1$, donc $k^* = 2$). On joue un terrain par tour et on suppose qu'on a toujours des pierres en main. On note $M_t$ le mana disponible au tour $t$.

| Tour $t$ | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|
| $M_t$ sans pierres | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
| $M_t$ en réinvestissant tout dans des pierres | 1 | 2 | 4 | 7 | 11 | 17 | 26 | 40 |

La production en réinvestissant tout croît d'environ 50 % par tour. Mais tant qu'on réinvestit, on ne fait rien d'autre. D'où la vraie question : **quand arrêter d'investir ?**

**Théorème 2 (investir, puis récolter).** Avec un horizon $H$, une pierre achetée au tour $t$ rapporte $H - t$ mana pour un coût de $C$. Elle est rentable si $H - t > C/r$, indifférente si $H - t = C/r$, et à perte sinon. La meilleure politique **investit tout tant qu'il reste plus de $C/r$ tours, puis dépense tout**.

*Preuve.* Chaque pierre est un investissement indépendant de rendement total $(H - t)\,r - C$ (théorème 1). Le signe de ce rendement ne dépend que de $t$ : positif avant le tour $H - C/r$, négatif après. Acheter toutes les pierres rentables et aucune autre maximise donc le mana total dépensé en menaces. $\square$

Cette forme « tout ou rien, puis basculer » s'appelle une commande **bang-bang** en contrôle optimal. Le basculement arrive quand la valeur d'un capital de plus tombe sous son coût, ce qui est la lecture économique de Dorfman (1969) : un capital ne vaut que ce qu'il rapportera d'ici la fin de l'horizon.

**Exemple : le tour du basculement.** Avec les pierres ci-dessus ($C/r = 2$), on compte le mana total dépensé en menaces d'ici l'horizon $H$, selon le dernier tour $s$ où l'on investit :

| Horizon $H$ | jamais investir | meilleur $s$ | mana dépensé en menaces avec le meilleur $s$ |
|---|---|---|---|
| 5 | 15 | 2 ou 3 | 16 |
| 6 | 21 | 3 ou 4 | 25 |
| 8 | 36 | 5 ou 6 | 57 |
| 10 | 55 | 7 ou 8 | 127 |

Le meilleur tour pour arrêter d'investir est toujours $H - 3$ ou $H - 2$, comme le prédit le théorème 2. Sur un horizon de 5 tours, les pierres ne rapportent presque rien (16 contre 15) ; sur 10 tours, elles font plus que doubler le mana utile.

**Domaine de validité :** un joueur seul, un horizon connu, et une ressource produite toujours utile. Trois choses manquent, que la suite du guide ajoute : l'horizon dépend de l'adversaire (la course, 11.4), le moteur peut être détruit (15.7), et la ressource produite n'est utile que si on a de quoi la dépenser (des cartes en trop sans mana, ou du mana sans cartes, ne servent à rien : c'est la raison pour laquelle le deck de Bolts, limité par son mana, profite peu de ses moteurs à 20 points de vie).

**Prédiction testable :** dans des parties réelles, le gain apporté par un moteur croît avec la durée de la partie, et il est négatif dans les parties qui finissent avant $t_0 + k^*$.

**Protocole :** des parties appariées avec et sans le moteur (le moteur remplacé par une carte vierge, 18.1), en classant les parties selon leur durée.

**Statut :** théorèmes démontrés dans le modèle ; exemples calculés ; l'effet en partie réelle est à mesurer.

**Liens :** parents ← 3.2 (le capital), 5.1 (les boucles), 9.1 ; enfants → 11.4 (le moteur dans une course), 15.7 (le moteur face au removal), 18.1.

---

## Ce qui existe

- **Le temps de premier passage** d'une marche aléatoire est un objet classique des probabilités (Feller, 1968). Le relier à « tuer au tour $t$ » est immédiat, mais peu de textes de joueurs donnent la courbe entière plutôt qu'une moyenne.
- **Chez les joueurs,** le « goldfish », jouer contre un adversaire passif pour mesurer la vitesse d'un deck, est une pratique ancienne. Les simulateurs de goldfish en ligne estiment souvent le tour moyen de kill.
- **Le choix des investissements** (délai de récupération, valeur actuelle) est la base de la finance d'entreprise (Brealey, Myers et Allen, 2020), et la commande bang-bang un résultat classique du contrôle optimal. Les joueurs parlent de « moteurs » et de « value engines », mais sans calcul du délai de récupération contre l'horizon.
- **La majoration et l'inégalité de Karamata** (Marshall, Olkin et Arnold, 2011) donnent la règle « concentrer ou étaler » de 9.2. À notre connaissance, leur application au storm et aux déclencheurs par tour n'est pas publiée.

## Ce qui casse au niveau suivant

Contre un vrai adversaire, il ne suffit pas de tuer vite : il faut tuer **avant lui**. On passe alors d'une loi à la comparaison de deux lois, la **course**, et les points de vie deviennent une ressource qu'on peut dépenser (niveau 2, chapitre 11). Et dès que l'adversaire bloque ou détruit mes créatures, les dégâts d'un tour dépendent de ses choix (niveau 3).

## À ta table

1. **Pense en courbe, pas en tour moyen.** « Mon deck tue au tour 5 » cache souvent un deck qui tue au tour 4 quatre fois sur dix et au tour 7 une fois sur dix.
2. **Teste le nombre de terrains sur les mêmes mélanges.** La différence entre 18 et 20 terrains est petite, et seule une comparaison appariée la voit.
3. **Un moteur se paie avec le temps.** Pose-le si la partie va durer assez pour qu'il se rembourse ; contre un deck qui te tue au tour 5, une Phyrexian Arena au tour 3 est souvent une carte de trop.
4. **Storm : tout dans un tour. Déclencheur « second sort du tour » : deux sorts chaque tour.** La forme du gain décide, et c'est un théorème (9.2).

## Références du chapitre

- Brealey, R. A., Myers, S. C., & Allen, F. (2020). *Principles of Corporate Finance* (13e éd.). McGraw-Hill.
- Dorfman, R. (1969). *An economic interpretation of optimal control theory*. American Economic Review 59(5), 817–831.
- Feller, W. (1968). *An Introduction to Probability Theory and Its Applications*, Vol. 1 (3e éd.). Wiley.
- Glasserman, P. (2004). *Monte Carlo Methods in Financial Engineering*. Springer.
- Karamata, J. (1932). *Sur une inégalité relative aux fonctions convexes*. Publications mathématiques de l'Université de Belgrade 1, 145–148.
- Marshall, A. W., Olkin, I., & Arnold, B. C. (2011). *Inequalities: Theory of Majorization and Its Applications* (2e éd.). Springer.
- Ross, S. M. (1996). *Stochastic Processes* (2e éd.). Wiley.
