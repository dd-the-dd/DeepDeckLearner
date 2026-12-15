# 5. La partie comme réseau de flux, et le prix des ressources

Une carte, un point de vie ou un mana ne valent pas toujours la même chose. Payer 3 points de vie est gratuit quand on est à 20 contre un deck lent, et fatal à 4 contre un deck burn. Ce chapitre réunit toutes les ressources dans un seul objet mathématique, un **réseau de Petri**, puis définit ce que vaut une unité de chacune dans un état donné : son **prix fictif**, une notion venue de l'économie et de l'optimisation.

> **Ce que ce chapitre pose.** Le réseau ne fait que décrire ce qui est possible. Pour parler de valeur, on a besoin d'une fonction $W(s)$, la probabilité de gagner depuis l'état $s$ avec des politiques données. Ce chapitre la suppose connue ; les niveaux suivants disent comment la calculer, puis comment l'estimer quand on ne peut plus la calculer.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| la partie comme circulation de ressources | réseau de Petri coloré ; économie interne d'un jeu | informatique, conception de jeux | Murata (1989) ; Jensen (1997) ; Adams et Dormans (2012) |
| un combo infini | invariant de transition à bilan positif | réseaux de Petri | Murata (1989) |
| ce que vaut une carte ou un point de vie | prix fictif ; variable adjointe | optimisation, contrôle optimal | Dorfman (1969) |
| mesurer cette valeur | différence finie avec nombres aléatoires communs | statistique, simulation | Fu (2006) ; Glasserman (2004) |
| le prix de la vie dans une course | chaîne de Markov absorbante ; ruine du joueur | probabilités | Kemeny et Snell (1960) ; Feller (1968) |
| tempo contre avantage de cartes | ressources nettes ; taux de change = rapport de prix | économie | Feldman (joueurs) ; Wizards (2014) |

---

### 5.1 Le réseau de Petri de la partie

**En bref.** On dessine la partie comme un réseau : des cases (les zones et les compteurs), des jetons (les cartes, les points de vie) et des transitions (les règles et les capacités). Un combo infini est une boucle de ce réseau qui rapporte.

**Nature :** définition.

**Énoncé (joueur) :** une partie, c'est des cartes et des points de vie qui passent d'une zone à l'autre, et chaque carte jouée ouvre de nouveaux passages.

**Modèle local.** On représente la partie par un **réseau de Petri coloré** (Petri, 1962 ; Murata, 1989 ; Jensen, 1997) :

- **Places :** les stocks du chapitre 2 et du chapitre 3, pour chaque joueur : la vie (écrite comme vie perdue et vie gagnée, voir l'exemple de Lightning Bolt ci-dessous), la bibliothèque, la main, le cimetière, le champ de bataille (par type), l'exil et les compteurs.
- **Jetons :** les cartes, les points de vie et les compteurs. Ils sont **colorés** : un jeton-carte porte ses attributs (types, coût, puissance), et ce sont eux que lisent les filtres de l'IR.
- **Transitions :** les règles (2.2) et les capacités des cartes.
  - Les places d'entrée d'une transition sont ses coûts : du mana, une carte défaussée, une créature sacrifiée.
  - Ses places de sortie sont ses effets.
  - Une **garde** décrit ses conditions : une cible légale, un seuil (3.4), une fenêtre de timing (15).
- **Marquage :** l'état $s$, c'est-à-dire le nombre et les couleurs des jetons dans chaque place.

Le **graphe d'effets** du code est la structure de ce réseau, sans le marquage. Les nœuds `res:` y sont les places, et les arêtes `consumes`, `produces` et `moves` en sont les arcs.

**Exemple : Lightning Bolt comme transitions.** Dans un réseau de Petri, un arc d'**entrée** retire des jetons d'une place, et un arc de **sortie** en ajoute. Une transition ne peut tirer que si chaque place d'entrée contient assez de jetons. Ces deux règles obligent à bien choisir comment écrire Lightning Bolt (« Lightning Bolt inflige 3 blessures à n'importe quelle cible »).

*Première tentative, fausse.* « Sortie : retirer trois jetons de la place *vie adverse* ». C'est doublement faux. Retirer des jetons est le rôle d'un arc d'**entrée**, pas de sortie. Et si l'on en fait un arc d'entrée de poids 3, la transition ne peut tirer que si l'adversaire a au moins 3 points de vie : on ne pourrait pas lancer Bolt sur un adversaire à 2. Or en Magic, la vie peut devenir négative, et Bolt sur un adversaire à 2 le met à −1.

*La bonne écriture.* On ne représente pas la vie par une place qu'on vide, mais par ce qui lui arrive : une place *blessures reçues par l'adversaire* (ou, plus généralement, *vie perdue*), qui ne fait que **recevoir** des jetons. La vie se lit alors comme une quantité dérivée : vie = 20 + vie gagnée − vie perdue. La défaite à 0 point de vie est une transition séparée, une action basée sur l'état (4.3), qui tire quand la vie perdue atteint 20 plus la vie gagnée. Et Bolt se lance en deux temps, puisque l'adversaire peut répondre entre les deux (4.3) :

- **Lancer Bolt.** Entrées : un jeton-carte « Lightning Bolt » dans la place *main*, un jeton rouge dans la place *mana*. Sortie : le jeton-carte dans la place *pile*, avec sa **cible** attachée, un adversaire par exemple. Garde : j'ai la priorité (4.2), et il existe une cible légale au moment de lancer.
- **Résoudre Bolt.** Entrée : le jeton-carte dans la place *pile*. Sorties : le jeton-carte dans la place *cimetière*, et **trois jetons ajoutés** dans la place *blessures reçues* de la cible. Garde : la cible est **encore** légale à la résolution ; sinon le sort ne fait rien et va quand même au cimetière (CR 608.2b).

La cible est une **variable** de la transition : dans un réseau de Petri coloré, une même transition peut tirer avec plusieurs **liaisons** différentes, une par cible possible (un joueur, une créature, un planeswalker). C'est ce qui fait qu'un seul Bolt ouvre plusieurs coups.

Toute la partie est une suite de tirs de ce genre. Le réseau dit **ce qui est possible** depuis un état ; il ne dit pas encore **ce qui est bon**.

**Le vocabulaire de l'économie interne.** En conception de jeux, le cadre Machinations (Dormans, 2011 ; Adams et Dormans, 2012) décrit l'économie d'un jeu avec des nœuds proches des réseaux de Petri. On en reprend les termes :

| Terme | Sens | En Magic |
|---|---|---|
| **réservoir** (*pool*) | une place qui garde des jetons | la main, le cimetière, la bibliothèque |
| **source** | crée des jetons à partir de rien | créer des jetons, gagner de la vie |
| **puits** (*drain*) | détruit des jetons | perdre de la vie, une carte en exil définitif |
| **convertisseur** | transforme des jetons d'un type en un autre | lancer un sort : carte + mana → permanent ou effet |
| **porte** (*gate*) | répartit ou conditionne un flux | une garde, un seuil, un choix |
| **boucle de rétroaction** | un cycle où un flux renforce (positive) ou freine (négative) sa propre source | un moteur de pioche (positive) ; un hoser coupe une boucle adverse |

La différence avec un réseau de Petri pur est que, dans Machinations, **la répartition des jetons peut changer les flux eux-mêmes**. C'est exactement ce que font les cartes qui changent les règles (chapitre 16). Selon Dormans, la dynamique d'un jeu vient de ses boucles de rétroaction : ce sont elles que le guide cherche à identifier dans chaque deck.

**Ce que le formalisme apporte.**

- **L'accessibilité.** On peut se demander si un marquage, par exemple « Oracle en main avec $\ell \le 2$ », est accessible depuis l'état courant. C'est le problème que résolvent les lignes A\* (chapitre 10).
- **Les invariants.** Ce sont des combinaisons de jetons que les transitions conservent. Sans effet d'exil ni de jeton créé, le nombre total de cartes d'un joueur est invariant, et cet invariant sert à vérifier une simulation.
- **Le non-déterminisme et l'information cachée** restent en dehors du réseau. On les ajoute par la politique et par la croyance (chapitres 19 et 21).

**Domaine de validité :** le réseau décrit **ce qui est possible**, pas ce qu'il vaut. La valeur vient en 5.2.

**Les boucles : invariants de transition.** Dans un réseau de Petri, un **invariant de transition** (T-invariant) est un ensemble de tirs qui ramène le réseau au même marquage (Murata, 1989). On note $C$ la matrice d'incidence, où $C_{p,t}$ est l'effet net du tir de $t$ sur la place $p$. Un vecteur de tirs $x \ge 0$ est un T-invariant si $C\,x = 0$.

**Définition (combo infini).** Un combo infini est une suite de tirs répétable $x$ telle que :

- elle ramène toutes les places qui la **conditionnent** (les permanents, les droits) à leur marquage de départ ;
- elle a un **bilan strictement positif** sur au moins une autre place : du mana, des dégâts, des jetons, des pioches.

C'est un T-invariant sur la partie du réseau qui conditionne la boucle, avec un surplus sur le reste. Le combo se répète donc autant de fois qu'on veut, et son surplus est **non borné**.

Une boucle sans surplus et **sans action optionnelle** est l'autre cas, celui des boucles obligatoires : la partie est alors nulle (CR 104.4b).

**Dans le code :** `effect_graph/graph.py` (les places et les arcs) et `effect_graph/walker.py` (de l'IR vers les transitions). `effect_graph/loops.py` cherche les combos infinis, c'est-à-dire des T-invariants à bilan positif.

**Liens :** parents ← 2.2, 2.8, 3.3 ; enfants → 5.2, 10.

---

### 5.2 Le prix fictif d'une ressource

**En bref.** Le prix d'une ressource, c'est ce que gagne ta probabilité de victoire avec une unité de plus. Il change avec l'état.

**Nature :** définition.

**Énoncé (joueur) :** combien vaut une carte de plus en main, un point de vie de plus, un terrain de plus ? Ça dépend.

**Modèle local.** Pour une ressource $R$ et un état $s$, le **prix fictif** est le gain de valeur d'une unité de plus :

$$\Delta_R W(s) = W(s + e_R) - W(s),$$

où $s + e_R$ est l'état $s$ avec une unité de $R$ en plus, toutes choses égales par ailleurs, et $W$ la probabilité de victoire sous les politiques en vigueur (voir [notation](../notation.md)).

On emprunte le terme à l'optimisation linéaire. Là-bas, la variable duale d'une contrainte mesure ce que rapporte une unité de ressource en plus (Luenberger et Ye, 2008). Ici, la valeur n'est pas linéaire : on l'estime par **différence finie**, et non par dualité.

**Propriétés qui découlent de la définition.**

- **Il dépend de l'état.** Une carte de plus en main n'a pas la même valeur au tour 1 et au tour 12.
- **Il dépend des politiques et des decks**, car $W$ en dépend.
- **Il dépend des règles $\theta$.** Sous une limite de main, la huitième carte ne survit pas au nettoyage.
- **Il n'a pas de signe imposé.** Rien n'oblige une ressource à valoir quelque chose de positif (5.3).

**Approximation linéaire d'un coup.** Un coup $a$ change les ressources de $\Delta R(a)$. Pour un petit changement :

$$W(s') - W(s) \approx \sum_R \Delta_R W(s) \cdot \Delta R(a).$$

C'est la base des **arguments** du chapitre 21 : un argument comme « je perds 3 points de vie mais je gagne une carte » est l'évaluation de cette somme, avec des prix qui dépendent du contexte.

**Exemple : trois prix dans un deck de Lightning Bolt.** On reprend le deck jouet du chapitre 9 : 20 terrains et 40 sorts à 3 dégâts pour un mana, en commençant. On prend pour $W$ la probabilité de tuer un adversaire passif au tour 5 au plus tard. Sur 200 000 mélanges, rejoués à l'identique avec et sans l'unité en plus :

| État modifié | $W$ | Prix fictif $\Delta_R W$ |
|---|---|---|
| état de départ | 63,5 % | — |
| un Bolt de plus en main | 81,0 % | +17,4 points |
| un terrain de plus en jeu au tour 1 | 71,5 % | +7,9 points |
| l'adversaire à 19 au lieu de 20 | 63,5 % | **0 point** |
| l'adversaire à 17 au lieu de 20 | 83,3 % | +19,8 points |

Le premier point de vie adverse ne vaut **rien** : 19 points demandent autant de Bolts que 20. Le troisième vaut presque 20 points de probabilité, parce qu'il fait passer de 7 Bolts à 6. Le prix d'une unité dépend de l'état, et il n'est pas linéaire : c'est l'effet d'arrondi $\lceil L/3 \rceil$ (9.1). L'erreur type de chaque prix est inférieure à 0,1 point, grâce aux mélanges communs.

**Protocole (estimation) :**
1. On joue $n$ parties appariées depuis $s$ et depuis $s + e_R$, avec les mêmes graines (nombres aléatoires communs ; Glasserman, 2004).
2. On calcule l'estimateur, c'est-à-dire la moyenne des écarts entre les parties appariées :

$$\hat\Delta_R = \frac{1}{n} \sum_{j=1}^{n} \Big( Y_j(s + e_R) - Y_j(s) \Big)$$

   où :
   - $\hat\Delta_R$ (« delta chapeau ») est l'estimation du prix de la ressource $R$ ; le chapeau signale qu'il s'agit d'une estimation tirée de parties, et non de la vraie valeur ;
   - $n$ est le nombre de paires de parties jouées ;
   - $j$ numérote les paires, de 1 à $n$ ;
   - $s$ est l'état de départ, et $s + e_R$ le même état avec une unité de plus de la ressource $R$ ($e_R$ ajoute 1 à $R$ et ne touche à rien d'autre) ;
   - $Y_j(s)$ vaut 1 si la partie $j$ jouée depuis $s$ est gagnée, et 0 sinon ; $Y_j(s + e_R)$ de même depuis $s + e_R$, sur le même mélange.
3. L'intervalle de confiance se calcule par bootstrap (Efron, 1979).

**Les hypothèses de la technique.** Ce protocole ne mesure le bon prix que si cinq conditions tiennent. Chacune est une vraie contrainte en Magic.

1. **Les deux politiques sont fixées.** $W$ n'est pas une propriété de l'état seul : c'est la probabilité de gagner **quand les deux joueurs jouent d'une certaine façon** à partir de cet état. Les parties de l'estimateur sont jouées par des agents, et le prix mesuré est celui de **ces** agents. Un agent faible qui gaspille ses cartes donne à une carte de plus un prix différent de celui qu'elle a pour un bon joueur.
2. **L'adversaire est fixé.** Le prix est mesuré contre un deck adverse et une politique adverse précis, donc **pour un matchup**. Contre un autre deck, il faut tout recommencer. Pour un prix « en général », il faut faire la moyenne sur les matchups, pondérée par leur fréquence dans le méta (chapitre 20), ce qui multiplie le travail par le nombre de matchups.
3. **L'état modifié $s + e_R$ existe et a un sens.** On doit pouvoir ajouter exactement une unité de $R$ sans rien toucher d'autre. C'est facile pour un point de vie ou une carte en main ; c'est plus délicat pour une créature en jeu (avec quels marqueurs ? arrivée ce tour-ci ou non ?).
4. **Les mélanges communs restent alignés.** Les nombres aléatoires communs ne réduisent la variance que tant que les deux parties restent semblables. Dès qu'elles divergent (un joueur pioche une autre carte parce qu'il a pioché une carte de plus avant), le même mélange ne produit plus les mêmes événements, et le gain de précision baisse.
5. **Les paires sont indépendantes entre elles.** Chaque paire utilise un nouveau mélange. C'est ce qui permet le bootstrap de l'étape 3.

**Le coût : combien de parties ?** L'écart d'une paire, $D_j = Y_j(s + e_R) - Y_j(s)$, vaut $-1$, $0$ ou $+1$. On note $q$ la proportion de paires **discordantes** (une gagnée, l'autre perdue) et $\Delta_R$ le vrai prix. La variance de $D_j$ vaut $q - \Delta_R^2$, et l'erreur type de l'estimateur vaut $\sqrt{(q - \Delta_R^2)/n}$. Pour une erreur type d'**un point** de probabilité, il faut donc $n = (q - \Delta_R^2) / 0{,}0001$ paires. Avec $q = 20\ \%$ et $\Delta_R = 10$ points : 1 900 paires, soit 3 800 parties. Sans mélanges communs, la variance serait proche de 0,5 et il en faudrait 5 000 paires, soit 10 000 parties.

Et ce n'est que **pour une ressource, un état et un matchup**. Pour 6 ressources et 10 matchups, il faut environ 228 000 parties pour une seule position. Si une partie complète prend une seconde à simuler (nombre illustratif), c'est plus de 60 heures de calcul pour une position. **On ne peut donc pas estimer $W$ ni ses prix de cette façon dans chaque position d'une vraie partie.**

**Comment on s'en sert quand même.** La technique reste l'outil de référence, utilisé là où elle est abordable :

- **Au niveau 1**, où une partie est un « goldfish » rapide. L'exemple du deck de Bolts ci-dessus calcule 200 000 mélanges en quelques secondes. Tous les exemples chiffrés des chapitres 6 à 10 sont de cette forme.
- **Comme vérité de contrôle** sur quelques positions choisies, pour vérifier qu'une méthode plus rapide donne les bons prix (chapitre 22.7).
- **Pour entraîner une évaluation** qui, elle, se calcule en un instant dans n'importe quelle position : une fonction $\hat W(s)$ apprise sur beaucoup de parties, dont on lit ensuite les prix comme $\hat W(s + e_R) - \hat W(s)$ (chapitre 21). On paie le coût une fois, à l'entraînement, plutôt qu'à chaque position. C'est ce qu'on appelle **amortir** le calcul.
- **En arrêtant tôt**, avec un test séquentiel qui s'arrête dès que la réponse est claire (chapitre 24), ce qui divise souvent par deux le nombre de parties.

Le chapitre 22 dit précisément où ces techniques cessent de suffire.

**Statut :** définition. L'outil de mesure est décrit au chapitre 24.1.

**Ce qu'on mesure exactement.** Le pas naturel de Magic est **une unité** : une carte, un point de vie. On ne mesure donc pas une dérivée, mais un **prix discret**, sans pas à choisir. La différence finie avec nombres aléatoires communs est la méthode standard d'estimation d'une sensibilité par simulation (Fu, 2006 ; Glasserman, 2004). Les deux mêmes parties, rejouées sur les mêmes mélanges avec et sans l'unité, ne diffèrent que par l'effet de cette unité, ce qui réduit fortement la variance. Si elle reste trop forte, il existe d'autres estimateurs, comme le rapport de vraisemblance ou l'analyse de perturbation (Fu, 2006).

**Liens :** parent ← 5.1 ; enfants → 5.3, 11.3, 21 (l'évaluation).

---

### 5.3 Le prix d'une ressource peut être négatif

**En bref.** Une ressource peut avoir un prix négatif : avec Thassa's Oracle, une carte de moins dans la bibliothèque est une bonne nouvelle.

**Nature :** théorème.

**Énoncé (joueur) :** avec Thassa's Oracle, chaque carte de moins dans ma bibliothèque me rapproche de la victoire.

**Énoncé formel.** On se place sous les règles $\theta$ qui contiennent le seuil de victoire « $\ell \le \mathrm{dév}$ à la résolution du déclencheur de l'Oracle » (16.2). Soit un état $s$ où :

- l'Oracle peut être lancé et résolu à coup sûr, depuis $s$ comme depuis $s + e_\ell$ ;
- $\ell(s) = \mathrm{dév}$.

Alors $\Delta_\ell W(s) < 0$ : une carte de plus dans la bibliothèque fait baisser la valeur.

*Preuve.* Dans $s$, on a $\ell = \mathrm{dév}$ : l'Oracle résolu donne une victoire, donc $W(s) = 1$. Dans $s + e_\ell$, on a $\ell = \mathrm{dév} + 1$ : l'Oracle ne gagne pas, et $W(s + e_\ell) < 1$ dès qu'il existe une suite de la partie que l'on perd. Donc $\Delta_\ell W(s) = W(s + e_\ell) - W(s) < 0$. $\square$

**Portée.** La « valeur des cartes » n'est pas une constante du jeu ; c'est une propriété de **l'état, des règles et du deck**. Le même raisonnement vaut ailleurs :

- un cimetière plein est un atout pour delve ou Moonshadow, mais un risque contre Leyline of the Void ;
- la vie sert de monnaie pour un deck qui paie en points de vie.

**Liens :** parents ← 16.2, 5.2 ; enfant → 17 (les ressources propres au deck).

---

### 5.4 Ressources nettes, et pourquoi aucun taux de change n'est fixe

**En bref.** Il n'y a pas de taux de change fixe entre cartes, vie et mana : le taux est un rapport de prix, et les prix changent.

**Nature :** définition, un théorème, et une hypothèse.

**Énoncé (joueur) :** une carte, un point de vie ou un mana n'ont pas de valeur fixe. Tout dépend de la partie, du matchup et du moment.

**Le constat des joueurs.** La théorie des joueurs de Magic le dit depuis longtemps, sans pouvoir l'écrire :

- il n'existe pas de taux de change fixe entre tempo et avantage de cartes (Wizards of the Coast, 2014) ;
- Feldman propose de remplacer le mot « tempo » par les **ressources nettes** : l'écart de ressources gagnées entre les deux joueurs sur une période (Net Cards, Net Life, Net Available Mana).

**Définition (ressources nettes).** Pour une ressource $R$ et une période $[t_1, t_2]$ :

$$N_R(t_1, t_2) = \big[R^i(t_2) - R^i(t_1)\big] - \big[R^{-i}(t_2) - R^{-i}(t_1)\big].$$

**Théorème (le taux de change est le rapport des prix fictifs).** Au premier ordre, un échange qui modifie les ressources nettes change la valeur de

$$\Delta W \approx \sum_R \Delta_R W(s) \cdot N_R.$$

Deux échanges se valent donc quand leurs sommes pondérées sont égales. Le taux de change entre deux ressources $R$ et $R'$ est le rapport $\Delta_R W(s) / \Delta_{R'} W(s)$.

*Preuve.* C'est l'approximation linéaire de 5.2, appliquée à l'écart entre les deux joueurs. $\square$

**Conséquence.** Le taux de change **est un rapport de prix fictifs, et ces prix dépendent de l'état** (5.2), donc il ne peut pas être fixe. C'est la raison formelle du constat des joueurs. Les ressources nettes de Feldman ne se somment pas sans ces prix, et c'est ce qui manquait à son modèle.

**Exemple.** Dans l'exemple de 5.2, une carte vaut 17,4 points et un terrain en jeu 7,9 points. Dans cet état, une carte vaut donc environ $17{,}4 / 7{,}9 \approx 2{,}2$ terrains. Dans un deck de contrôle au tour 10, le même rapport serait tout autre. Le taux de change n'est pas une constante du jeu : c'est une mesure faite dans un état.

**L'évolution des prix dans le temps.** En contrôle optimal, le prix fictif d'un stock le long d'une trajectoire est la **variable adjointe** du principe de Pontryagin. Dorfman (1969) en a donné l'interprétation économique : le prix d'un capital évolue selon ce qu'il rapportera encore d'ici la fin de l'horizon. En Magic, on obtient par exemple :

- un terrain vaut cher au tour 2 et presque rien au tour 10 ;
- une carte en main vaut plus dans une partie longue que dans une course qui finit au prochain tour.

**Prédiction testable :** les prix mesurés $\hat\Delta_R W$ (5.2) varient fortement selon l'état, le matchup et le tour. Leur rapport, le taux de change carte contre mana, n'est pas constant d'un matchup à l'autre.

**Protocole :** mesurer $\hat\Delta_{\text{carte}}$ et $\hat\Delta_{\text{mana}}$ à plusieurs tours et dans plusieurs matchups, par des parties appariées (5.2), et tester l'égalité des rapports.

**Statut :** à mesurer.

**Liens :** parents ← 5.2 ; enfants → 20.3 (le rendement des échanges), 21 (l'évaluation).

---

## Ce qui existe

- **Les réseaux de Petri** (Petri, 1962 ; Murata, 1989 ; Jensen, 1997) modélisent depuis soixante ans les systèmes où des ressources circulent et se transforment. **Machinations** (Adams et Dormans, 2012) en a tiré un langage pour l'économie interne des jeux vidéo.
- **Les prix fictifs** viennent de la dualité en optimisation linéaire (Luenberger et Ye, 2008), et leur évolution dans le temps du contrôle optimal (Dorfman, 1969). **L'estimation d'une sensibilité par simulation** avec des nombres aléatoires communs est une méthode standard (Glasserman, 2004 ; Fu, 2006).
- **Chez les joueurs,** l'idée qu'une carte ou un point de vie « vaut » plus ou moins selon la partie est ancienne ; les « ressources nettes » de Feldman en sont la meilleure formulation. Ce qui manquait, c'est le prix qui permet de les additionner.

## Ce que ce vocabulaire permet

Le prix fictif est l'outil central du guide. Au niveau 1, on peut le calculer exactement, comme dans l'exemple du deck de Bolts. Au niveau 2, le prix de la vie sort d'une chaîne de Markov (11.3). Au niveau 3, les échanges se jugent en prix (chapitre 15). Au niveau 6, on ne peut plus calculer $W$, et il faut l'estimer (chapitre 21).

## À ta table

1. **Demande-toi ce que vaut une unité ici, pas en général.** Le premier point de vie de l'adversaire peut ne rien valoir, le troisième peut valoir une partie.
2. **Un échange se juge en prix, pas en nombre de cartes.** Deux cartes contre une peut être un mauvais échange si les deux tiennes valaient peu et la sienne beaucoup.
3. **Cherche les boucles.** Un moteur de pioche ou de mana qui se nourrit lui-même est une boucle de rétroaction ; c'est souvent elle qui décide la partie (9.3).

## Références du chapitre

- Adams, E., & Dormans, J. (2012). *Game Mechanics: Advanced Game Design*. New Riders.
- Dorfman, R. (1969). *An economic interpretation of optimal control theory*. American Economic Review 59(5), 817–831.
- Dormans, J. (2011). *Simulating mechanics to study emergence in games*. AIIDE 2011 Workshop.
- Efron, B. (1979). *Bootstrap methods: Another look at the jackknife*. Annals of Statistics 7(1), 1–26.
- Fu, M. C. (2006). *Gradient estimation*. In S. G. Henderson & B. L. Nelson (éd.), Handbooks in Operations Research and Management Science 13 : Simulation. Elsevier.
- Glasserman, P. (2004). *Monte Carlo Methods in Financial Engineering*. Springer.
- Jensen, K. (1997). *Coloured Petri Nets: Basic Concepts, Analysis Methods and Practical Use*. Springer.
- Luenberger, D. G., & Ye, Y. (2008). *Linear and Nonlinear Programming* (3e éd.). Springer.
- Murata, T. (1989). *Petri nets: Properties, analysis and applications*. Proceedings of the IEEE 77(4), 541–580.
- Petri, C. A. (1962). *Kommunikation mit Automaten*. Thèse, Université de Bonn.
- Wizards of the Coast. *Magic: The Gathering Comprehensive Rules*, règle 104.4b (boucles obligatoires).
