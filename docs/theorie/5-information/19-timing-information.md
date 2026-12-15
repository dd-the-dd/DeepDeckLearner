# 19. Le timing et l'information cachée

Vendredi soir, tour 3. L'adversaire, un joueur bleu, pose son terrain, regarde sa main, puis passe son tour **sans rien jouer**, deux îles dégagées. Tout le monde à la table pense la même chose : « Il a un contre. » Peut-être. Peut-être aussi qu'il bluffe, ou qu'il n'avait rien d'autre à faire. Ce chapitre apprend à chiffrer ce « peut-être ». Il montre comment la règle de Bayes transforme un comportement en probabilité, combien vaut le fait de **savoir** (un Thoughtseize, ou simplement attendre son coup), combien coûte le fait de **se dévoiler**, et pourquoi le bluff n'est pas un trait de caractère mais une stratégie calculable. Il explique enfin pourquoi les programmes qui « jouent comme s'ils voyaient la main » se trompent, et quels algorithmes font mieux.

> **Le niveau 4 : l'information cachée.** Au niveau 3 (chapitres 13 à 18), les joueurs bloquent, contrent et détruisent, mais l'analyse supposait le plus souvent qu'ils voient tout. Le chapitre 19 retire cette **information complète**. Ma main est cachée à l'adversaire, la sienne m'est cachée, et personne ne connaît l'ordre des bibliothèques. On garde les hypothèses précédentes (le mélange comme hasard, un but relatif, des plans, de l'interaction) et on ajoute :
>
> - **H37, une information cachée.** Chaque joueur voit sa main et les zones publiques, pas la main adverse ni l'ordre des bibliothèques. Les positions qu'il ne distingue pas forment un **ensemble d'information** (19.1).
> - **H38, une liste adverse connue.** Je connais la liste de l'adversaire. Sinon, la croyance porte aussi sur sa liste, à partir du méta : c'est le niveau 5 (chapitre 20).
> - **H39, des croyances bayésiennes.** Chacun connaît la loi du mélange, tient une **croyance** sur la main de l'autre et la met à jour par la règle de Bayes à chaque coup observé (Harsanyi, 1967–1968).
> - **H40, une partie isolée, à somme nulle.** Une seule partie, sans réputation ni méta : ce que je gagne, l'adversaire le perd.
>
> **Les outils** changent : ensembles d'information, croyances bayésiennes, valeur de l'information, jeux de signaux, stratégies mixtes ; et, pour calculer, la recherche sur ensembles d'information (ISMCTS) et la minimisation du regret contrefactuel (CFR). **Ce qui devient difficile :** on ne peut plus observer la politique adverse, seulement ses coups. Or le sens d'un coup dépend de cette politique : deux îles ouvertes ne disent rien chez un joueur qui les laisse toujours ouvertes. La statistique ne porte plus sur des états vrais, mais sur des **croyances** : on juge un modèle à la **calibration** de ses probabilités, pas à son taux de bonnes réponses.

Les règles du tour, de la priorité et de la pile sont posées au chapitre 4 (4.2 la priorité, 4.3 la pile, 4.5 la visibilité) ; ce chapitre en tire les conséquences pour la décision. Son exemple fil rouge est le suivant. J'ai en main un contresort et Orcish Bowmasters, deux cartes qu'on peut lancer pendant le tour adverse, et deux terrains ouverts.

- Si l'adversaire lance sa condition de victoire, je la contre.
- S'il lance Brainstorm, je lance Bowmasters en réponse : ses déclencheurs le punissent pour chaque carte piochée.
- S'il ne fait rien, je lance Bowmasters à la fin de son tour.
- Si, au contraire, je joue Bowmasters pendant mon propre tour, je perds tout cela, et l'adversaire **apprend** ce que j'ai.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| ne pas connaître la main adverse | ensemble d'information, forme développée | théorie des jeux | Kuhn (1953) |
| « il a sûrement un contre » | croyance bayésienne, jeu bayésien, types | théorie des jeux, statistiques | Harsanyi (1967–1968) |
| la probabilité qu'il ait une carte | loi hypergéométrique | probabilités | Feller (1968) |
| voir la main, attendre de voir son coup | valeur de l'information ; comparaison des expériences | théorie de la décision | Howard (1966) ; Blackwell (1953) |
| garder du mana ouvert | option réelle, valeur d'attente sous irréversibilité | finance, économie de l'investissement | Myers (1977) ; Dixit et Pindyck (1994) |
| jouer en rythme de rituel et se dévoiler | valeur de l'information donnée à l'adversaire | économie de l'information | Hirshleifer (1971) ; Blackwell (1953) |
| représenter une carte, bluffer | jeux de signaux, signal coûteux, *cheap talk* | théorie des jeux | Spence (1973) ; Crawford et Sobel (1982) |
| le bluff au poker | stratégie mixte optimale de bluff | théorie des jeux | Kuhn (1950) |
| simuler des mains adverses possibles | déterminisation, ISMCTS | intelligence artificielle | Cowling, Powley et Whitehouse (2012) ; Cowling, Ward et Powley (2012) |
| l'erreur « je joue comme si je voyais sa main » | fusion de stratégies, non-localité | intelligence artificielle | Frank et Basin (1998) ; Long et al. (2010) |
| apprendre à bluffer en rejouant la partie | minimisation du regret, CFR | théorie des jeux algorithmique | Hart et Mas-Colell (2000) ; Zinkevich et al. (2007) |
| compter ses chances comme si l'adversaire tirait au hasard | nœud de hasard contre nœud de choix ; expectiminimax | intelligence artificielle | Ballard (1983) |

---

### 19.1 Ensembles d'information et croyance sur la main adverse

**En bref.** Je ne vois pas sa main, mais je peux tenir le compte de toutes les mains qu'il peut avoir et de leur probabilité. Chaque coup qu'il joue (ou ne joue pas) déplace ces probabilités, selon la règle de Bayes.

**Nature :** définition, un calcul exact, et une hypothèse.

**Énoncé (joueur) :** il a gardé deux manas ouverts tout son tour sans rien jouer : il a probablement un contresort. Je ne le sais pas, mais je peux estimer à quel point c'est probable.

**Les ensembles d'information.** En forme développée, un joueur qui doit agir ne connaît pas toujours la position exacte : il connaît seulement un **ensemble d'information**, l'ensemble des positions qu'il ne peut pas distinguer (Kuhn, 1953 ; voir [notation](../notation.md), $I(s)$). En Magic, les positions d'un même ensemble diffèrent par la main adverse et l'ordre des bibliothèques. Une politique ne peut dépendre que de l'ensemble d'information, pas de la position : je dois jouer **le même coup** dans toutes les positions que je ne distingue pas.

**Représentation : l'ensemble d'information comme un sac de mondes.** Si l'adversaire a 7 cartes inconnues en main, tirées parmi 57 cartes que je n'ai pas vues, mon ensemble d'information contient $\binom{57}{7} = 264\,385\,836$ mains possibles, chacune avec la même probabilité a priori. Dans l'arbre de jeu, on dessine ces positions reliées par un pointillé : à mon tour de décider, je suis « quelque part » dans ce pointillé, et le coup que je choisis doit être le même partout. Ma **croyance** $b$ est la loi de probabilité sur ces mondes.

**Les types de Harsanyi.** Harsanyi (1967–1968) ramène un jeu à information incomplète à un jeu où la nature tire d'abord le **type** de chaque joueur selon une loi commune, puis où chacun raisonne par la règle de Bayes. En Magic, le type de l'adversaire est sa main (et sa liste, si on ne la connaît pas) ; la loi a priori vient de sa liste et du mélange.

**La loi a priori.** Si l'adversaire a $k$ copies d'une carte dans un deck de $N$ cartes, et qu'il a vu $n$ cartes, la probabilité qu'il en ait au moins une est hypergéométrique (Feller, 1968) :

$$P(\text{au moins une}) = 1 - \frac{\binom{N - k}{n}}{\binom{N}{n}}.$$

Pour 4 copies dans 60 cartes, le calcul exact donne 0,400 pour 7 cartes vues, 0,445 pour 8, 0,488 pour 9 et 0,528 pour 10. Il faut ensuite retirer les cartes déjà vues : celles qu'il a jouées, défaussées ou révélées.

**La mise à jour.** L'adversaire agit selon sa main. Une observation $o$, par exemple « il a gardé deux manas ouverts », se traite par la règle de Bayes :

$$P(h \mid o) = \frac{P(o \mid h, \pi^{-i})\, P(h)}{\sum_{h'} P(o \mid h', \pi^{-i})\, P(h')}.$$

Sous forme de cotes, c'est plus lisible : les cotes a posteriori sont les cotes a priori multipliées par le **rapport de vraisemblance**

$$\Lambda(o) = \frac{P(o \mid \text{il a la carte})}{P(o \mid \text{il ne l'a pas})}.$$

Le rapport dépend de la politique adverse $\pi^{-i}$. Un adversaire qui garde **toujours** son mana ouvert, qu'il ait la carte ou non, a $\Lambda = 1$ : son comportement ne m'apprend rien. C'est pourquoi le bluff (19.5) n'a de sens qu'avec une stratégie mixte.

**Exemple : deux îles ouvertes, calcul exact.** L'adversaire joue 4 Counterspell dans 60 cartes. Au début de son tour 3, en piochant, il a vu 10 cartes et en a posé 3, des terrains. Il lui reste 7 cartes en main, tirées parmi les 57 cartes que je n'ai pas vues, dont les 4 Counterspell.

- **A priori**, $P(\text{au moins un Counterspell}) = 1 - \binom{53}{7} / \binom{57}{7} = 0{,}417$. Les cotes valent $0{,}417 / 0{,}583 = 0{,}715$.
- **La vraisemblance** (nombres illustratifs, choisis pour l'exemple). On suppose que, avec un Counterspell, il passe son tour mana ouvert 9 fois sur 10 ; sans Counterspell, 3 fois sur 10 (il n'avait rien d'autre à jouer, ou il bluffe). Le rapport vaut $\Lambda = 0{,}9 / 0{,}3 = 3$.
- **A posteriori**, les cotes valent $0{,}715 \times 3 = 2{,}15$, soit $P = 0{,}682$.
- **S'il recommence au tour suivant**, avec le même comportement, la croyance passe à $0{,}866$.

Deux tours passifs font passer le contre de « moins d'une chance sur deux » à « presque sûr ». Mais si l'adversaire passait mana ouvert 6 fois sur 10 dans les deux cas, $\Lambda = 1$ et la croyance resterait à 0,417 : tout le calcul repose sur le modèle de sa politique.

**Domaine de validité :** la loi a priori suppose une liste adverse connue (H38) ; sinon, la croyance porte aussi sur sa liste, à partir du méta (chapitre 20). La vraisemblance $P(o \mid h, \pi^{-i})$ demande un modèle de la politique adverse : c'est la partie la plus fragile du calcul. L'a priori uniforme sur les 7 cartes restantes suppose aussi que ses choix passés (les terrains posés) ne disent rien du reste de sa main.

**Prédiction testable :** les croyances calculées sont **calibrées** : parmi les situations où le modèle donne 60 % de chances que l'adversaire tienne un contresort, il le tient dans environ 60 % des cas.

**Protocole :** sur des parties d'agents dont on connaît les mains, on compare les probabilités prédites aux mains réelles par la log-loss et le score de Brier, avec une courbe de calibration (Brier, 1950 ; Gneiting et Raftery, 2007 ; voir 24.3).

**Statut :** à mesurer.

**Liens :** parents ← 0.1 (le modèle formel), 4.5 (la visibilité des zones) ; enfants → 19.2, 19.5, 19.6.

---

### 19.2 La valeur de l'information et de la flexibilité

**En bref.** Décider après avoir vu vaut toujours au moins autant que décider avant. L'écart se calcule : c'est la valeur de l'information, et c'est une bonne partie de ce que paie un Thoughtseize.

**Nature :** définition, puis un théorème classique.

**Énoncé (joueur) :** mieux vaut décider après avoir vu son coup qu'avant. Et un Thoughtseize vaut plus que la carte qu'il retire, parce que je vois le reste de la main.

**Définition (valeur de l'information).** On note $\omega$ l'état inconnu (la main adverse, ou le coup qu'il va jouer), de loi $P$, et $u(a, \omega)$ l'utilité de l'action $a$ si l'état est $\omega$. Décider **sans** information rapporte $\max_a E_\omega[u(a, \omega)]$. Décider **après** avoir appris $\omega$ rapporte $E_\omega[\max_a u(a, \omega)]$. La **valeur de l'information parfaite** est l'écart (Howard, 1966) :

$$\mathrm{VOI} = E_\omega\Big[\max_a u(a, \omega)\Big] - \max_a E_\omega\big[u(a, \omega)\big].$$

**Théorème.** $\mathrm{VOI} \ge 0$.

*Preuve.* Pour toute action $a_0$, on a $u(a_0, \omega) \le \max_a u(a, \omega)$ pour chaque $\omega$. En prenant l'espérance, $E[u(a_0, \omega)] \le E[\max_a u(a, \omega)]$, et c'est vrai en particulier pour l'action $a_0$ qui maximise $E[u(a, \omega)]$. $\square$

Plus généralement, Blackwell (1953) montre qu'une expérience « plus informative » qu'une autre vaut au moins autant **dans tout problème de décision** pour un décideur seul. Nous avons aussi vérifié l'inégalité sur des milliers de problèmes tirés au hasard.

**Deux sources d'information en Magic.**

- **L'information achetée.** Thoughtseize ou une carte qui révèle la main adverse donnent $\omega$ directement (15.3). Leur valeur comprend la $\mathrm{VOI}$ de toutes mes décisions suivantes.
- **L'information attendue.** Jouer **après** l'adversaire, dans sa fenêtre de priorité, c'est décider après avoir vu son coup. La valeur de l'attente est la $\mathrm{VOI}$ sur le coup adverse. C'est le cœur de l'exemple du contresort et de Bowmasters (19.3).

**Exemple : ce que vaut un Thoughtseize.** Nombres illustratifs, en probabilité de victoire. La main adverse est dans l'un de trois états : un contresort (probabilité 0,35), un sort de destruction (0,25), rien de pertinent (0,40). J'ai trois lignes possibles :

| Ma ligne ↓ / sa main → | contresort | destruction | rien | Moyenne |
|---|---|---|---|---|
| lancer ma grosse menace maintenant | 0,35 | 0,45 | 0,80 | 0,555 |
| lancer d'abord un appât, la menace ensuite | 0,55 | 0,50 | 0,65 | **0,5775** |
| passer, avec mon propre contre ouvert | 0,50 | 0,60 | 0,55 | 0,545 |

- **Sans information**, je choisis la ligne de meilleure moyenne, l'appât : 0,5775.
- **En voyant sa main**, je choisis la meilleure ligne de chaque colonne (0,55 ; 0,60 ; 0,80) : en moyenne $0{,}6625$. La $\mathrm{VOI}$ vaut $0{,}085$, soit **8,5 points** de probabilité de victoire.
- **Une information partielle** vaut moins. Si j'apprenais seulement « il a un contresort, ou non », je jouerais l'appât dans le premier cas et la menace dans le second (0,665 en moyenne sur les deux autres états) : la valeur tombe à **4,75 points**. C'est l'ordre de Blackwell : une information plus grossière vaut moins, jamais plus.
- **Thoughtseize** fait plus que montrer : il retire la carte gênante. Si, après lui, l'état devient « rien » (0,80) et que la carte me coûte 4 points (deux points de vie, un mana, une carte), je passe de 0,5775 à 0,76 : **18,25 points**. On les décompose en $8{,}5$ points d'information, $13{,}75$ points de carte retirée (de 0,6625 à 0,80), moins les 4 points de coût.

**La flexibilité est une information.** Garder deux réponses différentes qui se jouent dans la même fenêtre, c'est se donner le droit de choisir après avoir vu. Avec la même carte en main, la valeur est plus grande quand l'éventail des réponses possibles couvre plus de coups adverses : c'est l'écart entre le maximum et la moyenne qui fait la valeur.

**Domaine de validité :** le théorème vaut pour **un décideur seul**, l'adversaire étant fixé. Dans un jeu, savoir peut changer ce que fait l'adversaire, et l'information qu'on **donne** a un coût (19.4).

**Liens :** parents ← 19.1 ; enfants → 15.3 (Thoughtseize), 19.3, 19.4, 19.6.

---

### 19.3 Garder du mana ouvert : une option réelle

**En bref.** Garder son mana pour le tour adverse, c'est acheter le droit de choisir plus tard. Quand la carte qu'on aurait jouée peut aussi se jouer à ce moment-là, attendre ne coûte rien.

**Nature :** définition, un théorème, puis une hypothèse.

**Énoncé (joueur) :** avec Counterspell et Bowmasters en main, je passe mon tour avec deux terrains ouverts. Je ne perds presque rien : s'il ne fait rien, je lance Bowmasters à la fin de son tour.

**Les règles qui le permettent.** Un joueur qui a la priorité peut lancer un éphémère à tout moment ; un sort non éphémère ne se lance que pendant sa phase principale, pile vide (CR 117.1a). Le flash permet de lancer une carte « à tout moment où l'on pourrait lancer un éphémère » (CR 702.8a). Quand tous les joueurs passent, l'objet du **dessus** de la pile se résout (CR 405.5) : un sort lancé en réponse se résout avant celui auquel il répond.

**Ce que dit l'IR des deux cartes.**

- Orcish Bowmasters a le flash. Son déclencheur s'active quand elle arrive, et chaque fois qu'un adversaire pioche une carte, **sauf la première de son étape de pioche** (`cardDrawn`, `exceptFirstInDrawStep`). Chaque déclenchement inflige 1 dégât à une cible et ajoute un marqueur à une armée d'Orcs (*amass*).
- Si l'adversaire lance Brainstorm (piocher trois cartes, en remettre deux), je lance Bowmasters en réponse. Bowmasters se résout d'abord (CR 405.5) ; puis Brainstorm fait piocher trois cartes, soit trois déclenchements de plus. Au total, quatre dégâts répartis et une armée qui reçoit quatre marqueurs.

**Le modèle : une option réelle.** En finance, une **option** est le droit, sans obligation, d'agir plus tard. Myers (1977) a proposé de voir les occasions d'investir d'une entreprise comme des options d'achat. Dixit et Pindyck (1994) en tirent la théorie de l'investissement : quand une décision est **irréversible**, que l'avenir est **incertain** et qu'on **peut attendre**, l'attente a une valeur, et la perte de cette valeur est un coût de l'investissement.

Les trois conditions sont réunies en Magic :

- **irréversible :** un sort lancé ne se reprend pas ;
- **incertain :** je ne sais pas ce que l'adversaire jouera (19.1) ;
- **attendre est possible :** un éphémère ou un sort à flash se lance dans sa fenêtre (CR 117.1a, 702.8a).

On note $a$ le coup adverse, de loi $P(a)$ donnée par ma croyance, $\mathcal{R}$ l'ensemble de mes réponses possibles dans sa fenêtre, y compris le **repli** (lancer Bowmasters à la fin de son tour) et l'abstention. La valeur de garder le mana ouvert est

$$U_{\text{garder}} = \sum_a P(a)\, \max_{r \in \mathcal{R}} u(r, a).$$

La valeur de jouer maintenant, pendant mon tour, est $U_{\text{jouer}}$ : celle du meilleur usage du même mana en rythme de rituel, suivi du tour adverse.

**Définition (coût d'option du mana).** Le **coût d'option** du mana gardé ouvert est ce qu'on perd quand l'adversaire ne fait rien qui mérite une réponse : la valeur du meilleur usage en rythme de rituel, moins celle du repli. Un repli à flash (Bowmasters en fin de tour) rend ce coût petit ; un contresort seul, sans repli, le rend égal à toute la valeur du mana.

**Théorème (la règle de l'option).** Garder le mana ouvert est optimal si et seulement si $U_{\text{garder}} \ge U_{\text{jouer}}$. Si la meilleure action de mon tour peut aussi se jouer dans la fenêtre adverse avec le même effet, alors $U_{\text{garder}} \ge U_{\text{jouer}}$ toujours.

*Preuve.* La première partie est la définition de l'optimum. Pour la seconde, l'action jouée maintenant est un élément $r_0$ de $\mathcal{R}$ ; donc $\max_r u(r, a) \ge u(r_0, a)$ pour tout $a$, et on conclut comme pour la valeur de l'information (19.2). $\square$

**Représentation : un arbre à deux étages.** Ma décision (garder ou jouer) est la racine. Sous « garder », un nœud de la nature tire le coup adverse ; sous chaque coup, un nœud de décision où je choisis ma réponse : c'est le $\max$ de la formule. Sous « jouer », le nœud de décision disparaît : je n'ai plus rien à choisir.

**Exemple : Counterspell et Bowmasters, nombres illustratifs.** Ma croyance sur le coup adverse : sa menace (0,35), Brainstorm (0,25), rien (0,40). Les valeurs de victoire sont choisies pour l'exemple.

| Mon plan ↓ / son coup → | menace | Brainstorm | rien | $U$ |
|---|---|---|---|---|
| garder : contrer, Bowmasters en réponse, Bowmasters en fin de tour | 0,62 | 0,64 | 0,58 | **0,609** |
| jouer Bowmasters pendant mon tour | 0,45 | 0,56 | 0,58 | 0,5295 |
| garder avec le contresort seul (sans Bowmasters) | 0,62 | 0,50 | 0,50 | 0,542 |

Avec Bowmasters comme repli, le coût d'option est nul (0,58 dans les deux cas quand il ne fait rien), et garder rapporte 8 points de plus que jouer. Avec le contresort seul, garder reste meilleur ici, mais le coût d'option apparaît : 8 points perdus chaque fois qu'il ne fait rien.

**Lecture.** Le théorème explique la force des cartes à flash et des éphémères : quand la menace elle-même se joue dans la fenêtre adverse, attendre est **gratuit**. Garder Bowmasters pour le tour adverse domine le fait de la jouer pendant le sien. On ne perd même pas d'attaque : une créature peut attaquer si on la contrôle depuis le début de son tour (CR 302.6), et Bowmasters lancée à la fin du tour adverse attaque à mon tour suivant, comme si je l'avais lancée pendant le mien. Les deux cartes **partagent le même mana** : c'est une seule option, avec deux manières de l'exercer selon ce que fait l'adversaire.

**Domaine de validité :** le modèle suppose que l'effet d'un sort est le même dans les deux fenêtres. C'est faux pour une créature à célérité, qui aurait pu attaquer tout de suite, ou pour un sort dont l'effet dépend de l'étape. Il ignore aussi le second ordre : l'adversaire, sachant que je garde mon mana, peut adapter son coup (19.5).

**Prédiction testable :** à main égale, un agent qui joue Bowmasters dans la fenêtre adverse gagne plus qu'un agent qui la joue en rythme de rituel, et l'écart croît avec la part des cartes de pioche dans le deck adverse.

**Protocole :** parties appariées depuis les mêmes positions, avec deux politiques qui ne diffèrent que par la fenêtre de lancement de Bowmasters ; plusieurs decks adverses, plus ou moins riches en pioches.

**Statut :** à mesurer.

**Dans le code :** le [modèle de force d'un deck](../../modele-force-deck.md) (niveau 3) écrit ce choix comme un petit jeu en forme développée, avec le repli dans le $\max$. Le walker lit le déclencheur de pioche adverse de Bowmasters (`exceptFirstInDrawStep`).

**Liens :** parents ← 19.2, 4.2 (la priorité et l'avantage du suiveur), 15.3 (Counterspell) ; enfants → 19.4, 19.5.

---

### 19.4 Ce qu'on révèle : l'exposition

**En bref.** Une carte jouée trop tôt renseigne l'adversaire. À somme nulle, tout ce qu'il apprend d'utile, je le perds : c'est le prix de l'exposition.

**Nature :** définition, un théorème, puis une hypothèse.

**Énoncé (joueur) :** si je joue Bowmasters pendant mon tour, il sait que je l'ai. Il ne lancera plus Brainstorm, il jouera Flow State à la place. Je lui ai donné de l'information gratuitement.

**Définition (exposition).** Une action $a$ jouée en rythme de rituel révèle une information $o$ à l'adversaire. Son **exposition** est la valeur que cette information a **pour l'adversaire** :

$$\mathrm{Exp}(a) = U^{-i}(\text{décider en connaissant } o) - U^{-i}(\text{décider sans } o).$$

**Théorème (l'information donnée ne m'aide pas, à politique fixée).** Si ma politique est fixée et que l'adversaire y répond au mieux, alors $\mathrm{Exp}(a) \ge 0$, et ma valeur $W^i = 1 - W^{-i}$ ne peut que baisser quand l'adversaire apprend $o$.

*Preuve.* Ma politique fixée, l'adversaire résout un problème de décision seul, et la valeur de l'information y est positive ou nulle (19.2 ; Blackwell, 1953). Le jeu est à somme nulle (H40). $\square$

Hirshleifer (1971) a montré dans un autre cadre que la valeur **privée** d'une information peut différer de sa valeur **sociale**. En Magic, à somme nulle, l'écart est extrême : toute information utile à l'adversaire est une perte pour moi, à politique fixée. Hors politique fixée, à l'équilibre, l'adversaire anticipe aussi ce que je ferais si je n'avais pas la carte. C'est l'objet du bluff (19.5).

**L'exemple de Brainstorm et Flow State.** Les deux cartes cherchent dans la bibliothèque, mais l'IR les distingue :

- Brainstorm **pioche** trois cartes (puis en remet deux) : contre un Bowmasters adverse, ce sont trois déclenchements ;
- Flow State **regarde** les trois cartes du dessus (`lookAtTopCards`) et en met une, ou deux sous condition, dans la main (`moveCards`), le reste sous la bibliothèque. Ce n'est **pas une pioche** : Bowmasters ne se déclenche pas. Mais c'est un rituel à deux manas.

Le joueur de Brainstorm choisit donc selon sa croyance $p_B$ que j'ai Bowmasters et le mana pour la lancer (19.1). En notant $C_3$ le coût de trois déclenchements (trois dégâts et une armée plus grosse) et $\delta$ l'avantage de Brainstorm sur Flow State sans Bowmasters (un mana de moins, le rythme d'un éphémère, trois cartes vues contre trois), Flow State est préférable quand

$$p_B \cdot C_3 > \delta.$$

C'est exactement ce que mon Bowmasters joué pendant mon tour lui apprend. Une fois Bowmasters en jeu, il sait que chaque pioche supplémentaire la déclenche : pour lui, $p_B$ passe à 1, et il choisit Flow State ou renonce à piocher. **Garder Bowmasters cachée maintient son incertitude, donc son risque de jouer Brainstorm.** Inversement, le joueur de Brainstorm a intérêt à jouer Flow State au bon moment : quand $p_B$ est élevé, ou quand le rythme d'éphémère de Brainstorm ne lui rapporte rien.

**Exemple : ce que coûte de se dévoiler.** De son point de vue, j'ai 6 cartes inconnues en main, tirées parmi 53 cartes qu'il n'a pas vues, dont 4 Bowmasters. Sa croyance a priori vaut $p_B = 1 - \binom{49}{6}/\binom{53}{6} = 0{,}391$ (en ignorant la condition de mana). Prenons, pour l'exemple, $C_3 = 8$ points et $\delta = 4$ points : il préfère Flow State dès que $p_B > 0{,}5$.

- **Bowmasters cachée :** $p_B = 0{,}391 < 0{,}5$, il joue Brainstorm. Dans les parties où je l'ai, il perd 8 points.
- **Bowmasters jouée pendant mon tour :** il le voit, joue Flow State et ne perd que 4 points. L'exposition vaut **4 points** dans ces parties-là, et, en moyenne sur mes mains possibles, $0{,}391 \times 4 = 1{,}56$ point.

**Domaine de validité :** $\delta$ et $C_3$ sont des prix fictifs qui dépendent de l'état. Le modèle ignore les autres effets de la révélation : l'adversaire peut aussi garder une réponse pour Bowmasters, ou jouer plus vite.

**Prédiction testable :** un agent qui modélise la croyance adverse joue Bowmasters plus souvent dans la fenêtre adverse que dans la sienne, et un agent adverse qui modélise sa croyance joue plus souvent Flow State que Brainstorm quand $p_B$ est élevé.

**Protocole :** parties appariées ; on mesure la fréquence de chaque choix et la valeur $W$ des deux politiques, contre des adversaires qui ont ou non accès à l'information révélée.

**Statut :** à mesurer.

**Dans le code :** le [modèle de force d'un deck](../../modele-force-deck.md) définit l'exposition comme l'écart de $U$ adverse avec et sans l'information ; l'implémentation est à faire.

**Liens :** parents ← 19.2, 19.3 ; enfants → 19.5, 19.6, 21 (l'évaluation).

---

### 19.5 Le bluff et la révélation : les jeux de signaux

**En bref.** Un bluff réussi n'est pas un coup de poker psychologique : c'est une fréquence calculée. Bluffer trop souvent ou jamais se punit ; à la bonne fréquence, l'adversaire ne peut plus rien déduire.

**Nature :** définition, un exemple résolu, puis des résultats classiques transposés.

**Énoncé (joueur) :** je garde deux manas ouverts même sans contresort, pour qu'il ait peur de lancer sa grosse menace. Mais si je le fais tout le temps, il ne me croira plus.

**Le précédent du poker.** Kuhn (1950) résout entièrement un poker simplifié à trois cartes. Son résultat le plus célèbre : la stratégie optimale **bluffe**, avec une probabilité précise. Le bluff n'est donc pas un trait psychologique ; c'est une conséquence de l'équilibre dans un jeu à information cachée. Le modèle du trick représenté (13.1) en est la version Magic : la fréquence de bluff $\beta^*$ rend l'adversaire indifférent.

**Représentation : le jeu du trick en forme développée.** La nature tire ma main (trick ou non). Je vois ma main et choisis d'attaquer ou non. L'adversaire voit l'attaque, pas ma main : ses deux positions « attaque avec trick » et « attaque sans trick » forment **un seul** ensemble d'information, où il choisit de bloquer ou non. Chaque joueur a donc un seul vrai choix : ma fréquence de bluff $\beta$ (attaquer sans trick) et sa fréquence de blocage $\gamma$. C'est un jeu matriciel $2 \times 2$ à somme nulle.

**Exemple : mon 2/2 dans son 3/3, résolu en stratégies mixtes.** Nombres illustratifs, en points de probabilité de victoire. J'attaque avec deux manas ouverts. J'ai un Giant Growth en main avec la probabilité $q = 0{,}3$, et l'adversaire le sait (sa croyance a priori). Sans blocage, je gagne $d = 5$ points (les dégâts). S'il bloque et que j'ai le trick, je gagne $G = 10$ points (sa créature meurt, la mienne survit). S'il bloque et que je bluffe, je perds $K = 15$ points (ma créature).

- Les formules de 13.1 donnent le seuil $\mu^* = (d + K)/(G + K) = 0{,}8$, la fréquence de bluff $\beta^* = q(1 - \mu^*) / ((1 - q)\mu^*) = 3/28 \approx 0{,}107$, et la fréquence de blocage $\gamma^* = d/(d + K) = 0{,}25$.
- **La valeur du jeu** pour moi vaut $1{,}875$ point. Une programmation linéaire sur la matrice $2 \times 2$ retrouve les mêmes fréquences et la même valeur.
- **Ne jamais bluffer** rapporte 1,5 point : l'adversaire, sachant que j'attaque seulement avec le trick, ne bloque jamais.
- **Toujours bluffer** rapporte $-7{,}5$ points : il bloque toujours.
- Après une attaque à l'équilibre, sa croyance que j'ai le trick vaut $0{,}3 / (0{,}3 + 0{,}7 \times 3/28) = 0{,}8 = \mu^*$ : il est exactement indifférent entre bloquer et laisser passer.

Le gain du bluff est petit ici (0,375 point par attaque), mais il est gratuit, et il est **impossible** à exploiter : quoi que fasse l'adversaire, je garde au moins 1,875 point.

**Les jeux de signaux.** Un **jeu de signaux** a un émetteur qui connaît son type, un signal qu'il choisit, et un récepteur qui agit après avoir vu le signal. Deux familles éclairent Magic.

- **Le signal coûteux** (Spence, 1973). Le signal est crédible quand il coûte **moins** aux types qu'il désigne qu'aux autres. En Magic, garder du mana ouvert coûte peu au joueur qui tient un contresort (il l'utilisera) et coûte tout le coût d'option (19.3) au joueur qui bluffe. Il existe alors des équilibres **séparants**, où le signal révèle le type, et des équilibres **mélangeants**, où les deux types envoient le même signal.
- **Le signal gratuit** (*cheap talk* ; Crawford et Sobel, 1982). Un message sans coût, comme une hésitation, une remarque, un regard sur ses cartes. Crawford et Sobel montrent qu'à l'équilibre, l'émetteur ne transmet qu'une information **grossière** (une partition de ses types), d'autant plus grossière que les intérêts divergent. *Notre lecture :* dans un jeu à somme nulle, les intérêts sont opposés, et l'on s'attend à ce qu'un message gratuit ne transmette rien d'exploitable à l'équilibre. Les règles de tournoi encadrent d'ailleurs ce que l'on peut dire.

**Ce que le cadre apporte au joueur.**

- **Un signal ne vaut que s'il coûte, ou s'il est mélangé.** Garder son mana ouvert à chaque tour est un équilibre mélangeant : l'adversaire ne peut rien en déduire ($\Lambda = 1$, 19.1).
- **La fréquence de bluff se calcule**, elle ne se devine pas : elle dépend de la probabilité réelle d'avoir la carte et des enjeux (13.1).
- **La révélation est un coup.** Jouer une carte en rythme de rituel, montrer une carte par un effet, sont des signaux que l'on choisit d'envoyer (19.4).

**Domaine de validité :** les résultats de Spence et de Crawford et Sobel portent sur des jeux à un signal et une décision ; Magic enchaîne des signaux sur toute la partie. Leur transposition est qualitative ; seuls les petits modèles comme 13.1 sont résolus exactement.

**Prédiction testable :** contre un agent qui modélise la croyance, un agent qui garde son mana ouvert **toujours** obtient le même comportement adverse qu'un agent qui ne le garde que lorsqu'il a le contresort, si et seulement si sa fréquence de bluff atteint le seuil d'équilibre.

**Protocole :** des positions appariées ; trois politiques de mana ouvert (jamais sans la carte, toujours, mélangée) ; mesure de la fréquence à laquelle l'adversaire lance sa menace et de $W$.

**Statut :** à mesurer.

**Liens :** parents ← 13.1, 19.1, 19.4 ; enfants → 19.6, 21 (l'évaluation).

---

### 19.6 Calculer avec l'information cachée : déterminisation, ISMCTS et CFR

**En bref.** Le raccourci « je tire des mains au hasard et je joue comme si je les voyais » surestime sa position et ne paie jamais pour savoir. Deux familles d'algorithmes font mieux : chercher sur les ensembles d'information (ISMCTS), ou apprendre l'équilibre en rejouant la partie et en regrettant ses choix (CFR).

**Nature :** définitions, un théorème simple, puis une hypothèse sur les agents.

**Énoncé (joueur) :** un mauvais joueur joue comme s'il voyait ma main ; un bon joueur joue un coup qui marche contre toutes les mains que je peux avoir.

**La déterminisation.** La méthode la plus simple pour jouer à information cachée consiste à **tirer** plusieurs états complets compatibles avec ma croyance (des « mondes »), à résoudre chacun comme un jeu à information parfaite, puis à choisir le coup qui gagne le plus souvent en moyenne. On l'appelle déterminisation, ou PIMC (*perfect information Monte Carlo*). Cowling, Ward et Powley (2012) l'appliquent à Magic avec un **ensemble** de déterminisations, et découpent la génération des coups en choix binaires plus fins.

**Ses deux erreurs connues.** Frank et Basin (1998), à propos du bridge, ont identifié deux défauts de la déterminisation, que Long, Sturtevant, Buro et Furtak (2010) ont étudiés en détail.

- **La fusion de stratégies.** Dans chaque monde, la recherche choisit le meilleur coup **pour ce monde**. Elle suppose donc qu'elle peut jouer un coup différent dans des positions que je ne distingue pas, ce que les ensembles d'information interdisent (19.1). En Magic : dans les mondes où l'adversaire n'a pas de contresort, la recherche lance la menace ; dans ceux où il en a un, elle attend. La moyenne promet une valeur qu'aucune politique réelle n'atteint.
- **La non-localité.** La valeur d'une position dépend de la façon dont on y est arrivé, parce que les coups passés ont révélé de l'information. La déterminisation l'ignore.

**Théorème (l'erreur de fusion est la valeur de l'information).** Pour une décision unique prise devant un état caché $\omega$, la déterminisation estime la valeur de la position à $E_\omega[\max_a u(a, \omega)]$ au lieu de $\max_a E_\omega[u(a, \omega)]$. Elle la surestime donc exactement de la $\mathrm{VOI}$ de 19.2.

*Preuve.* Dans chaque monde tiré, la recherche voit $\omega$ et prend $\max_a u(a, \omega)$ ; la moyenne sur les mondes donne le premier terme. La vraie valeur, avec un coup commun à tous les mondes, est le second. L'écart est la définition de la $\mathrm{VOI}$. $\square$

**Exemple : la déterminisation ne paie jamais un Thoughtseize.** Reprenons le tableau de 19.2. La déterminisation évalue la position à $0{,}6625$ au lieu de $0{,}5775$ : elle se croit 8,5 points plus forte qu'elle n'est. Surtout, comme elle « voit » déjà la main dans chaque monde, l'information de Thoughtseize ne lui rapporte rien : elle ne compte que la carte retirée et le coût. Une carte qui ne fait que **révéler** la main (sans rien retirer) lui paraît toujours un coup perdu, alors qu'elle vaut ici jusqu'à 8,5 points moins son coût.

**Une conséquence pour le timing.** Dans chaque monde tiré, les deux joueurs voient tout. Cacher une carte n'y vaut donc **rien**, et l'exposition (19.4) y est nulle. Un agent par déterminisation devrait donc **sous-évaluer** le fait de garder Bowmasters pour la fenêtre adverse. C'est notre dérivation, à tester.

**ISMCTS.** La recherche arborescente Monte Carlo sur ensembles d'information (Cowling, Powley et Whitehouse, 2012) construit **un seul arbre** dont les nœuds sont des ensembles d'information, et non des positions. À chaque itération, elle tire un monde, mais ne parcourt que les coups légaux dans ce monde, et les statistiques sont partagées entre les mondes indistinguables. Elle évite ainsi la fusion de stratégies. Les méthodes récentes vont plus loin en raisonnant sur des **croyances publiques** (Brown et al., 2020 ; Schmid et al., 2023).

**CFR : apprendre l'équilibre par le regret.** Le **regret** d'un choix est ce que j'aurais gagné de plus, en moyenne sur les parties passées, si j'avais toujours joué ce coup-là. L'**appariement des regrets** (*regret matching*, Hart et Mas-Colell, 2000) joue chaque coup avec une probabilité proportionnelle à son regret positif. La **minimisation du regret contrefactuel** (CFR ; Zinkevich et al., 2007) applique cette règle à chaque ensemble d'information, en pondérant les gains par la probabilité d'y arriver. Dans un jeu à deux joueurs à somme nulle, la **stratégie moyenne** de CFR converge vers un équilibre de Nash. C'est la famille d'algorithmes qui a résolu le poker (Neller et Lanctot, 2013, en donnent une introduction).

**Exemple : CFR retrouve le bluff de 19.5.** On fait tourner CFR sur le jeu du trick (deux ensembles d'information : le mien sans trick, le sien après une attaque), sans lui donner les formules.

| Itérations | Fréquence de bluff moyenne | Fréquence de blocage moyenne | Valeur pour l'attaquant |
|---|---|---|---|
| 100 | 0,049 | 0,290 | 1,908 point |
| 1 000 | 0,103 | 0,305 | 1,878 point |
| 10 000 | 0,102 | 0,249 | 1,875 point |
| 100 000 | 0,106 | 0,253 | 1,875 point |

Les fréquences approchent l'équilibre exact ($\beta^* \approx 0{,}107$, $\gamma^* = 0{,}25$) et la valeur se fixe à 1,875 point. Personne n'a dit à l'algorithme de bluffer : il a appris qu'un attaquant qui ne bluffe jamais se fait bloquer à coup sûr.

**Prédiction testable :** à budget de calcul égal, un agent ISMCTS lance plus souvent ses cartes à flash dans la fenêtre adverse qu'un agent par déterminisation, et gagne plus souvent contre des adversaires qui exploitent l'information révélée.

**Protocole :** deux agents qui ne diffèrent que par la recherche (déterminisation contre ISMCTS), même budget, mêmes graines ; mesure de la fréquence des lancements par fenêtre et du taux de victoire, avec intervalles de confiance par bootstrap (Efron, 1979 ; 24.2).

**Statut :** théorème de fusion démontré pour une décision unique ; prédiction à mesurer.

**Liens :** parents ← 19.1, 19.2, 19.4, 19.5 ; enfants → 19.7, 21 (lire et évaluer un état), 24 (les outils de mesure).

---

### 19.7 Ce qu'A\* ne sait pas faire : l'adversaire et l'information cachée

**En bref.** Les lignes du chapitre 10 se cherchent avec A\*, un algorithme de plus court chemin. Il marche contre un adversaire passif, mais il traite les réponses adverses comme des pièces qu'on tire à pile ou face, alors que l'adversaire les garde pour le moment qui compte.

**Nature :** théorème (un contre-exemple), puis des définitions.

**Énoncé (joueur) :** compter mes chances comme si l'adversaire tirait ses réponses au hasard, c'est oublier qu'il les garde pour le moment qui compte.

**Ce qu'A\* optimise bien.** A\* cherche un chemin dans un graphe **connu**, où un seul agent choisit et où le hasard est résumé par des probabilités d'échec **fixes** (10.1). Il convient donc :

- à la ligne d'un deck seul, « goldfish », contre un adversaire passif ;
- à la loi d'assemblage d'un combo (10.2) ;
- au combo déterministe une fois assemblé ;
- aux étapes où le hasard est le mélange, et seulement lui.

**Ce qu'il ne sait pas faire.**

1. **L'adversaire choisit.** *Contre-exemple.* Une ligne demande $k$ sorts, et chacun peut être contré. L'adversaire a un contre en main avec probabilité $\pi$. Si l'on donne à chaque sort une probabilité d'échec indépendante $q$, A\* estime
   $$P(\lambda) = (1 - q)^k,$$
   qui décroît avec $k$. Mais l'adversaire, s'il a le contre, contre le sort qui arrête la ligne, quel qu'il soit. La vraie probabilité est donc $1 - \pi$, **indépendante de $k$**. Le modèle indépendant pénalise trop les lignes longues et ne voit pas que la seule chose qui compte est d'avoir une réponse à **la** réponse. Il faut un nœud de **choix adverse** qui prend le minimum sur ses options, pas un nœud de hasard. $\square$

2. **L'information est cachée.** L'adversaire ne connaît pas ma main, et moi pas la sienne. La bonne décision dépend de la croyance $b$ (19.1), et un coup peut valoir pour ce qu'il **révèle** ou **cache** (19.4). Un plus court chemin dans le graphe des états vrais suppose qu'on les voit : c'est la fusion de stratégies de 19.6.

3. **La politique adverse dépend de la mienne.** Bluffer une réponse, ou jouer autour d'une réponse qu'il n'a peut-être pas, n'a de sens qu'à l'équilibre (19.5). Aucun coût fixe d'arc ne le représente.

**Exemple : une ligne de combo contre un contresort.** L'adversaire tient un contre avec la probabilité $\pi = 0{,}4$, et A\* prend $q = 0{,}4$ par sort, la valeur qui est juste pour une ligne d'un seul sort.

| Sorts dans la ligne $k$ | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| Estimation d'A\*, $(1 - q)^k$ | 0,60 | 0,36 | 0,216 | 0,130 | 0,078 |
| Vraie probabilité, $1 - \pi$ | 0,60 | 0,60 | 0,60 | 0,60 | 0,60 |

Pour une ligne de 3 sorts, A\* annonce 22 % là où la vérité est 60 %. Il préférera à tort une ligne courte et fragile à une ligne longue qui contient, par exemple, un sort de protection.

**Représentation : de l'arbre d'A\* à l'arbre d'expectiminimax.** A\* travaille sur un arbre à deux sortes de nœuds : mes choix ($\max$) et le hasard (une moyenne). L'expectiminimax en ajoute une troisième : les choix adverses ($\min$). Dans l'exemple, chaque sort de la ligne est suivi d'un nœud $\min$ « contrer ou non » ; l'adversaire qui a le contre le garde pour le sort critique, et le $\min$ donne $1 - \pi$. Avec l'information cachée, les nœuds $\min$ deviennent des ensembles d'information, et l'on passe aux outils de 19.6.

**Ce qui le remplace.**

| Situation | Outil | Idée | Référence |
|---|---|---|---|
| hasard et adversaire, information parfaite | **expectiminimax** | des nœuds max, min et d'espérance ; des coupures de type alpha-bêta | Ballard (1983) |
| arbre trop grand, information parfaite | **MCTS** (UCT) | des simulations guidées par un compromis exploration-exploitation | Kocsis et Szepesvári (2006) ; Browne et al. (2012) |
| information cachée, recherche en ligne | **ISMCTS**, déterminisation | chercher sur des mondes tirés de la croyance (19.6) | Cowling, Powley et Whitehouse (2012) ; Cowling, Ward et Powley (2012) |
| information cachée, équilibre | **CFR** | minimiser le regret contrefactuel à chaque ensemble d'information (19.6) | Zinkevich et al. (2007) |
| recherche et apprentissage combinés | ReBeL, Student of Games | une valeur apprise sur des états de croyance publics | Brown et al. (2020) ; Schmid et al. (2023) |

La déterminisation, déjà appliquée à Magic (19.6), a un défaut précis : dans chaque monde tiré, le joueur « voit » les cartes cachées. Il **surestime** donc la valeur de sa position, et il donne une valeur **nulle** au fait d'acquérir ou de cacher de l'information (19.6).

**Le rôle d'A\* dans le projet.** A\* reste l'outil de la **couche plan** : il trouve vite, et explique, les lignes d'un deck et leur probabilité contre un adversaire passif ou modélisé par une loi. Ces lignes servent ensuite de **coups candidats** et d'**heuristique** pour les recherches qui gèrent l'adversaire, comme le fait la politique apprise d'AlphaGo pour son MCTS (Silver et al., 2016).

**Domaine de validité :** le contre-exemple suppose un seul contre et un adversaire qui sait quel sort est critique. Avec plusieurs réponses, ou un adversaire qui ne voit pas la ligne, la vérité est entre les deux modèles.

**Liens :** parents ← 10.1, 15.6, 19.1, 19.6 ; enfants → 21 (l'évaluation), 22.1 (la complexité), 24 (les outils).

---

## Ce qui existe

- **La théorie** est ancienne et solide : forme développée et ensembles d'information (Kuhn, 1953), jeux bayésiens (Harsanyi, 1967–1968), valeur de l'information (Howard, 1966 ; Blackwell, 1953), jeux de signaux (Spence, 1973 ; Crawford et Sobel, 1982, avec le corrigendum de Kono et Kandori, 2021), options réelles (Dixit et Pindyck, 1994).
- **Les algorithmes** ont fait leurs preuves au poker et au bridge : déterminisation et ses limites (Frank et Basin, 1998 ; Long et al., 2010), ISMCTS (Cowling, Powley et Whitehouse, 2012), CFR (Zinkevich et al., 2007), puis la recherche sur croyances publiques (Brown et al., 2020 ; Schmid et al., 2023). Pour Magic, l'application publiée la plus proche est la déterminisation en ensemble de Cowling, Ward et Powley (2012).
- **Ce que ce chapitre ajoute :** le bluff du combat comme jeu résolu, la règle de l'option pour le mana ouvert, l'exposition comme valeur de l'information donnée, et l'identité « erreur de fusion = valeur de l'information » qui explique pourquoi un agent par déterminisation joue trop tôt et ne paie jamais pour voir.

## Ce qui casse au niveau suivant

Tout ce chapitre suppose que je connais la **liste** de l'adversaire (H38) et que la partie est isolée (H40). En tournoi, je ne connais au départ que le **méta** : la loi des decks qu'on peut rencontrer. Ma croyance a priori sur sa main devient un mélange sur les decks possibles, et le premier terrain qu'il pose est déjà une observation bayésienne sur son archétype. Au-dessus de la partie, le choix du deck lui-même devient un jeu entre tous les joueurs du tournoi, qui change de semaine en semaine. C'est le niveau 5 (chapitre 20).

## À ta table

1. **Compte ses cartes, puis lis son comportement, puis multiplie.** Avec 4 contresorts et 7 cartes inconnues en main, il en a un environ 4 fois sur 10. S'il passe mana ouvert trois fois plus souvent quand il l'a, monte à près de 7 sur 10. S'il passe toujours mana ouvert, reste à 4 sur 10.
2. **Avec un sort à flash en main, attends.** Lance Bowmasters, ou toute carte à flash, à la fin de son tour plutôt que pendant le tien : tu gardes le choix et tu ne lui apprends rien.
3. **Bluffe à la bonne fréquence, pas au feeling.** Dans l'exemple de 19.5 (un trick 3 fois sur 10, une créature perdue qui coûte trois fois les dégâts), on ne bluffe qu'environ une fois sur dix quand on n'a pas le trick : assez pour qu'il paie ses blocages, pas assez pour qu'il bloque toujours. Jamais de bluff, et il ne bloque plus ; toujours, et il bloque tout.

## Références du chapitre

Théorie des jeux :
- Crawford, V. P., & Sobel, J. (1982). *Strategic information transmission*. Econometrica 50(6), 1431–1451.
- Kono, H., & Kandori, M. (2021). *Corrigendum to Crawford and Sobel (1982) "Strategic information transmission"*. Econometrica 89(4), o1–o10. DOI 10.3982/ECTA17617.
- Harsanyi, J. C. (1967–1968). *Games with incomplete information played by "Bayesian" players*, parties I–III. Management Science 14(3), 159–182 ; 14(5), 320–334 ; 14(7), 486–502. DOI 10.1287/mnsc.14.3.159 (partie I).
- Hart, S., & Mas-Colell, A. (2000). *A simple adaptive procedure leading to correlated equilibrium*. Econometrica 68(5), 1127–1150. DOI 10.1111/1468-0262.00153.
- Kuhn, H. W. (1950). *A simplified two-person poker*. In H. W. Kuhn & A. W. Tucker (dir.), *Contributions to the Theory of Games I*, Annals of Mathematics Studies 24, 97–103. Princeton University Press.
- Kuhn, H. W. (1953). *Extensive games and the problem of information*. In *Contributions to the Theory of Games II*, Annals of Mathematics Studies 28, 193–216.
- Spence, M. (1973). *Job market signaling*. Quarterly Journal of Economics 87(3), 355–374. DOI 10.2307/1882010.
- Brown, N., Bakhtin, A., Lerer, A., & Gong, Q. (2020). *Combining deep reinforcement learning and search for imperfect-information games*. NeurIPS 2020.
- Schmid, M. et al. (2023). *Student of Games: A unified learning algorithm for both perfect and imperfect information games*. Science Advances 9(46).
- Zinkevich, M., Johanson, M., Bowling, M., & Piccione, C. (2007). *Regret minimization in games with incomplete information*. NeurIPS 2007.
- Neller, T. W., & Lanctot, M. (2013). *An introduction to counterfactual regret minimization*. Tutoriel, Gettysburg College, 9 juillet 2013.

Théorie de la décision et économie de l'information :
- Blackwell, D. (1953). *Equivalent comparisons of experiments*. Annals of Mathematical Statistics 24(2), 265–272. DOI 10.1214/aoms/1177729032.
- Hirshleifer, J. (1971). *The private and social value of information and the reward to inventive activity*. American Economic Review 61(4), 561–574.
- Howard, R. A. (1966). *Information value theory*. IEEE Transactions on Systems Science and Cybernetics 2(1), 22–26.

Options réelles :
- Dixit, A. K., & Pindyck, R. S. (1994). *Investment under Uncertainty*. Princeton University Press.
- Myers, S. C. (1977). *Determinants of corporate borrowing*. Journal of Financial Economics 5(2), 147–175.

Probabilités et statistiques :
- Brier, G. W. (1950). *Verification of forecasts expressed in terms of probability*. Monthly Weather Review 78(1), 1–3.
- Efron, B. (1979). *Bootstrap methods: Another look at the jackknife*. Annals of Statistics 7(1), 1–26.
- Feller, W. (1968). *An Introduction to Probability Theory and Its Applications*, vol. 1 (3e éd.). Wiley.
- Gneiting, T., & Raftery, A. E. (2007). *Strictly proper scoring rules, prediction, and estimation*. JASA 102(477), 359–378.

Recherche dans les arbres de jeu :
- Ballard, B. W. (1983). *The \*-minimax search procedure for trees containing chance nodes*. Artificial Intelligence 21(3), 327–350. DOI 10.1016/S0004-3702(83)80015-0.
- Browne, C. B., Powley, E., Whitehouse, D., Lucas, S. M., Cowling, P. I., Rohlfshagen, P., Tavener, S., Perez, D., Samothrakis, S., & Colton, S. (2012). *A survey of Monte Carlo tree search methods*. IEEE Transactions on Computational Intelligence and AI in Games 4(1), 1–43.
- Kocsis, L., & Szepesvári, C. (2006). *Bandit based Monte-Carlo planning*. ECML 2006, Lecture Notes in Computer Science 4212, 282–293. Springer.
- Silver, D., et al. (2016). *Mastering the game of Go with deep neural networks and tree search*. Nature 529, 484–489.

Recherche à information imparfaite :
- Cowling, P. I., Powley, E. J., & Whitehouse, D. (2012). *Information set Monte Carlo tree search*. IEEE Transactions on Computational Intelligence and AI in Games 4(2), 120–143.
- Cowling, P. I., Ward, C. D., & Powley, E. J. (2012). *Ensemble determinization in Monte Carlo tree search for the imperfect information card game Magic: The Gathering*. IEEE Transactions on Computational Intelligence and AI in Games 4(4), 241–257.
- Frank, I., & Basin, D. (1998). *Search in games with incomplete information: A case study using bridge card play*. Artificial Intelligence 100(1–2), 87–123.
- Long, J., Sturtevant, N. R., Buro, M., & Furtak, T. (2010). *Understanding the success of perfect information Monte Carlo sampling in game tree search*. AAAI 2010. DOI 10.1609/aaai.v24i1.7562.

Magic :
- Wizards of the Coast. *Magic: The Gathering Comprehensive Rules*, version du 19 juin 2026. Règles citées : 117.1a, 302.6, 405.5, 702.8a.
