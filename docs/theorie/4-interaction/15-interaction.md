# 15. L'interaction : réponses et échanges

Vendredi soir. L'adversaire pose un 3/3. Tu as Swords to Plowshares en main. Ton voisin dit : « Swords, c'est un pour un, toujours bon. » Mais Swords rend 3 points de vie à l'adversaire, et ces 3 points peuvent lui faire gagner un tour entier. Dans l'exemple de 15.1, la même Swords sur le même 3/3 rapporte 66 points de probabilité quand l'adversaire est à 9, et seulement 28 quand il est à 10. Une **menace** fait avancer mon horloge ; une **réponse** fait reculer celle de l'adversaire, ou lui retire une ressource. Les joueurs appellent « interaction » l'ensemble de ces réponses : la destruction, la défausse ciblée, les contresorts. Ce chapitre montre qu'une réponse est un **échange**, qu'on évalue par les ressources nettes (5.4), et que sa valeur n'existe pas hors du deck adverse : elle vaut le prix fictif de ce qu'elle retire. Il étudie quelques réponses classiques du Legacy, puis le rapport entre menaces et réponses, qui relève de la théorie des jeux, les hosers et la prison, et enfin la résilience d'une ligne face aux réponses.

> **Hypothèses.** Celles du niveau 3 (chapitre 13) : les joueurs bloquent, contrent et détruisent ; tout est visible (H19), le seul hasard est le mélange ; le but est de gagner avant l'autre. Les exemples chiffrés reprennent la course après interaction (H20) : l'adversaire joue le deck de Bolts du chapitre 9 et commence. On ajoute :
>
> - **H25, une réponse fait ce qu'elle dit, et rien d'autre.** Elle retire l'objet visé, avec les seuls flux de son bilan (vie rendue, cartes, mana). Pas de déclencheur caché, pas d'effet sur le reste de la partie.
> - **H26, la cible est visible.** Le joueur qui répond voit la cible et la main adverse (H19) : il joue sa réponse sur la meilleure cible. Le niveau 4 relâche cette hypothèse : une réponse gardée en main y devient une option (19.2, 19.3).
> - **H27, des menaces interchangeables dans les comptages.** Dans les modèles de comptage (15.4, 15.6), chaque menace a la même valeur, et chaque réponse en arrête au plus une.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| une réponse, un « un pour un » | échange de ressources, variation de valeur au premier ordre | économie, optimisation | 5.4 ; Feldman |
| la valeur d'une réponse | prix fictif de la ressource retirée | optimisation | 5.2 ; Luenberger et Ye (2008) |
| contrer ou développer son jeu | comparaison de deux usages du mana, coût d'opportunité | économie | 5.4 |
| une carte morte (aucune cible) | valeur nulle hors du support de la distribution adverse | probabilités | 16.3 |
| la probabilité d'avoir une cible, une carte bleue, une issue | loi hypergéométrique | probabilités | Feller (1968) |
| Thoughtseize : voir la main et choisir | valeur de l'information, valeur du choix | théorie de la décision | Howard (1966) ; Blackwell (1953) |
| un hoser, une prison | contrainte, multiplicateur de Lagrange ; verrou | optimisation sous contraintes | 16.3 ; Milgrom et Segal (2002) |
| choisir ses menaces et ses réponses | jeu matriciel à somme nulle, couverture | théorie des jeux | von Neumann et Morgenstern (1944) |
| « il n'y a pas de mauvaise menace » | asymétrie du jeu de couverture | théorie des jeux | Duke (2014, comme précédent) |
| répartir ses réponses sur ses menaces | Colonel Blotto | théorie des jeux | Roberson (2006) |
| une ligne qui a un plan B | coupe minimale, chemins disjoints | théorie des graphes | Menger (1927) |

---

### 15.1 Une réponse est un échange

**En bref.** Une réponse rapporte ce que vaut l'objet retiré, moins ce qu'elle coûte et ce qu'elle donne à l'adversaire. Deux « un pour un » ne se valent pas : chaque ressource échangée a son prix, qui dépend de l'état.

**Nature :** définition, puis un théorème.

**Énoncé (joueur) :** Swords to Plowshares échange une carte contre une carte, mais l'adversaire gagne de la vie. Force of Will coûte deux cartes pour une, mais pas de mana. Selon la partie, l'un ou l'autre est le meilleur échange.

**Définition (bilan d'une réponse).** Une réponse $r$ qui retire l'objet $c$ produit un vecteur de **ressources nettes** (5.4), $N(r, c) = (N_{\text{cartes}}, N_{\text{vie}}, N_{\text{mana}}, \dots)$. Chaque composante est l'écart entre ce que je perds et ce que perd l'adversaire, compté pour moi.

**Théorème (le rendement d'une réponse).** Au premier ordre, la réponse $r$ jouée sur $c$ change ma valeur de

$$\Delta W^i(r, c) \approx v^{-i}(c \mid s) + \sum_R \Delta_R W^i(s) \cdot N_R(r),$$

où $v^{-i}(c \mid s)$ est la valeur, pour l'adversaire, de l'objet retiré (13.4), et $N_R(r)$ les ressources nettes **propres à la réponse** : ce qu'elle me coûte et ce qu'elle donne à l'adversaire en plus du retrait de $c$.

*Preuve.* C'est l'approximation linéaire de 5.2 appliquée aux deux parties de l'échange : le retrait de $c$, de valeur $v^{-i}(c)$ pour moi dans un jeu à somme nulle, et les autres flux de la réponse. $\square$

**Les « un pour un » ne se valent pas.** Le compte de cartes ne dit qu'une composante. Le théorème montre qu'il faut peser chaque composante par son prix fictif, qui dépend de l'état (5.4). Le tableau suivant donne le bilan des réponses étudiées en 15.3, hors valeur de l'objet retiré. Le mana est compté au moment de l'échange ; c'est une ressource périssable (2.1), et il ne vaut que s'il avait un autre usage.

| Réponse | Cartes (moi) | Vie (moi) | Vie (adversaire) | Mana (moi) | Autre |
|---|---|---|---|---|---|
| Thoughtseize | $-1$ | $-2$ | 0 | $-1$ | je vois la main adverse |
| Swords to Plowshares | $-1$ | 0 | $+$ force de la créature | $-1$ | — |
| Counterspell | $-1$ | 0 | 0 | $-2$ | doit être gardé ouvert (19.3) |
| Force of Will, coût alternatif | $-2$ | $-1$ | 0 | 0 | — |
| Daze, coût alternatif | $-1$ | 0 | 0 | 0 | une Île revient en main : un terrain par tour à rejouer |

**Représentation : une réponse comme vecteur.** Chaque ligne du tableau est un vecteur de ressources nettes. Le prix fictif de chaque ressource (5.2) est un autre vecteur. La valeur de la réponse est leur **produit scalaire**, plus la valeur de l'objet retiré. Changer d'état, c'est changer le vecteur des prix, pas celui de la réponse.

**Exemple : Swords to Plowshares, et le prix de la vie rendue.** Je suis à 16 points de vie et j'attaque pour 4 à chaque tour. L'adversaire attaque avec un 3/3 à chacun de ses tours, et joue ses Bolts. Je lance Swords sur son 3/3 ; je compare à une destruction fictive identique, mais sans gain de vie. Sur 200 000 mélanges de son deck, rejoués à l'identique :

| Sa vie | 9 | 10 |
|---|---|---|
| mes attaques pour tuer, sans / avec les 3 points rendus | 3 / 3 | 3 / 4 |
| $W$ sans réponse | 4,6 % | 4,6 % |
| $W$ après une destruction sans gain de vie | 70,4 % | 70,4 % |
| $W$ après Swords to Plowshares | 70,4 % | 32,3 % |
| prix des 3 points rendus | **0** | **38,1 points** |
| gain de Swords | **+65,8 points** | **+27,7 points** |

À 9, Swords le met à 12 : 12 se tue en trois attaques de 4, comme 9. Les 3 points rendus ne valent rien. À 10, Swords le met à 13, et il faut une quatrième attaque : il reçoit un tour de Bolts de plus, et la vie rendue coûte 38 points. C'est le prix de la vie aux seuils de létalité (11.3), vu du côté de celui qui la donne.

**Exemple : contrer ou développer, deux usages des mêmes deux manas.** J'ai deux manas, Counterspell et un 2/2 en main ; j'attaque déjà pour 4 et je suis à 16. Deux options :

- **développer :** je lance mon 2/2 à mon tour (6 dégâts par attaque dès ma prochaine attaque) ; son 3/3 arrive et attaque à partir de son 2ᵉ tour ;
- **contrer :** je garde les deux manas, je contre son 3/3, et mon 2/2 n'attaque qu'un tour plus tard.

On suppose, pour simplifier, que son 3/3 ne prend pas le mana de ses Bolts. Sur 200 000 mélanges :

| Sa vie | 12 | 14 |
|---|---|---|
| $W$ si je développe | 100 % | 16,0 % |
| $W$ si je contre | 70,4 % | 70,4 % |
| valeur de son 3/3 pour moi, $v^{-i}$ | 0 | 54,4 points |
| prix du tour de retard de mon 2/2 | 29,6 points | 0 |
| meilleure option | développer | **contrer** |

Le contre est un échange : je donne une carte et le tour de mon 2/2 ; je retire son 3/3. À 12, mon 2/2 tout de suite me fait tuer en deux attaques, et son 3/3 n'a le temps de frapper qu'une fois : il ne vaut rien, le contre coûte 30 points. À 14, il me faut trois attaques de toute façon : mon 2/2 en retard ne coûte rien, et son 3/3 vaut 54 points. Le même contresort sur la même créature passe de mauvais à excellent quand l'adversaire a 2 points de vie de plus.

**Domaine de validité :** l'approximation linéaire échoue quand la réponse franchit un seuil : quand elle retire la dernière menace, ou quand la vie donnée par Swords to Plowshares sort l'adversaire de la zone létale. On évalue alors $W$ directement (5.2), comme dans les deux exemples.

**Prédiction testable :** à objet retiré égal, la valeur mesurée de Swords to Plowshares baisse quand le prix de la vie adverse augmente, donc quand l'adversaire est proche de la mort, alors que celle d'une destruction sans gain de vie ne baisse pas.

**Protocole :** des positions appariées où l'on remplace Swords to Plowshares par une réponse fictive identique sans gain de vie ; on mesure l'écart de $W$ à plusieurs niveaux de vie adverse.

**Statut :** à mesurer en partie réelle ; les exemples ci-dessus sont calculés dans le modèle de course.

**Dans le code :** `stack_threat.counter_cost` compte le coût d'un contresort en cartes et en vie ; `interaction.pitch_odds` calcule la probabilité de pouvoir payer un coût alternatif qui exile une carte de la main.

**Liens :** parents ← 5.4, 11.3, 13.4 ; enfants → 15.2, 15.3, 20.3 (le rendement des échanges dans un matchup).

---

### 15.2 La valeur d'une réponse est le prix fictif de ce qu'elle retire

**En bref.** Une réponse ne vaut que ce qu'elle a à frapper. Sans cible, elle vaut zéro ; contre un méta, elle vaut la moyenne de ce qu'elle vaut contre chaque deck.

**Nature :** définition, puis deux conséquences.

**Énoncé (joueur) :** Swords to Plowshares est excellente contre un deck de créatures et morte contre un combo sans créature. Une réponse ne vaut que par ce qu'elle a à frapper.

**Définition.** Soit $T(r, s)$ l'ensemble des cibles légales de $r$ dans l'état $s$. La valeur d'une réponse **jouée maintenant** est le meilleur échange qu'elle permet :

$$V(r \mid s) = \max_{c \in T(r, s)} \Delta W^i(r, c),$$

avec $V(r \mid s) = 0$ si $T(r, s)$ est vide et qu'on ne la joue pas.

**Conséquence 1 (la carte morte).** Si le deck adverse ne contient aucun objet que $r$ peut viser, $V(r \mid s) = 0$ dans tout état. La réponse coûte alors sa place dans le deck : c'est le coût d'opportunité de la meilleure carte qui aurait pu la remplacer (chapitre 18).

**Exemple : quand Swords a-t-elle une cible ?** L'adversaire commence, avec $k$ créatures dans un deck de 60 cartes. La probabilité qu'il ait vu au moins une créature à son tour $t$ (il a vu $6 + t$ cartes) est hypergéométrique (Feller, 1968) :

| Créatures dans son deck | tour 1 | tour 2 | tour 3 | tour 4 | tour 5 |
|---|---|---|---|---|---|
| 4 | 39,9 % | 44,5 % | 48,8 % | 52,8 % | 56,6 % |
| 8 | 65,4 % | 70,6 % | 75,1 % | 79,0 % | 82,4 % |
| 12 | 80,9 % | 85,3 % | 88,7 % | 91,3 % | 93,4 % |
| 16 | 90,1 % | 93,1 % | 95,2 % | 96,7 % | 97,8 % |

Ce sont des bornes supérieures : avoir vu une créature ne veut pas dire l'avoir jouée. Contre un deck à 4 créatures, Swords est une carte morte presque une fois sur deux au tour 5.

**Conséquence 2 (la valeur dans un méta).** Comme pour un hoser (16.3), la valeur d'une réponse contre un méta $p = (p_j)$ est linéaire :

$$V(r) = \sum_j p_j\, V(r \mid D_j).$$

Exemple, avec des nombres illustratifs : si Swords vaut 10 points contre les decks de créatures (50 % du méta), 5 contre les decks midrange (30 %) et 0 contre le combo (20 %), elle vaut $0{,}5 \times 10 + 0{,}3 \times 5 + 0{,}2 \times 0 = 6{,}5$ points dans ce méta.

**La réponse gardée en main.** Une réponse qu'on ne joue pas tout de suite garde une **valeur d'option** : on choisira sa cible plus tard, en voyant ce que fait l'adversaire. Sa valeur en main est l'espérance du meilleur échange futur, et non le meilleur échange présent. Le chapitre 19.2 montre que cette valeur d'attente est toujours au moins égale à celle d'un engagement immédiat, avant de compter le coût du mana gardé (19.3).

**Domaine de validité :** la définition suppose qu'on joue la réponse sur la meilleure cible (H26) ; contre un adversaire qui **cache** ses menaces ou les présente dans un ordre choisi pour épuiser les réponses, l'ordre des cibles devient un jeu (15.4).

**Prédiction testable :** la valeur marginale d'une réponse (chapitre 18) est proportionnelle, d'un matchup à l'autre, à la somme des prix fictifs des objets adverses qu'elle peut viser et qui apparaissent avant la fin de la partie.

**Protocole :** valeur marginale de la réponse, par parties appariées, dans plusieurs matchups ; régression de cette valeur sur la part des cartes adverses que ses filtres acceptent, lue dans l'IR.

**Statut :** à mesurer.

**Dans le code :** `effect_graph/interaction.py` évalue une réponse par **le plan adverse qu'elle casse** : il rejoue les lignes adverses sur les mêmes ordres de bibliothèque, avec et sans la réponse (destruction de terrain, taxe d'attaque, contresort). `factors.card_negations` dit quelles statistiques adverses une carte annule.

**Liens :** parents ← 16.3, 5.2 ; enfants → 15.4, 19.2.

---

### 15.3 Petite anatomie de cinq réponses

**En bref.** Chaque réponse frappe la menace dans une zone : la main, la pile ou le champ de bataille. Chacune a son coût caché : la vie rendue, le mana gardé ouvert, la carte en plus, le tour qui passe.

**Nature :** définitions, lues dans les ludèmes ; chaque carte est un exemple.

**Énoncé (joueur) :** chaque réponse classique du Legacy a son créneau : Thoughtseize avant que la menace n'arrive, Swords to Plowshares après, les contresorts pendant.

On classe les réponses par la **zone** où elles atteignent la menace : la main, la pile ou le champ de bataille. Ce classement est aussi un classement **temporel** : une menace passe par la main, puis la pile, puis le champ de bataille (chapitre 4).

**Thoughtseize : la main.** Ses ludèmes sont : un joueur ciblé révèle sa main, je choisis une carte non-terrain, il la défausse, je perds 2 points de vie. Elle fait deux choses distinctes.

- **Retirer la meilleure carte.** Comparée à une défausse au hasard, le choix vaut

$$E_h\Big[\max_{c \in h} v^{-i}(c)\Big] - E_h\Big[\frac{1}{|h|}\sum_{c \in h} v^{-i}(c)\Big] \ge 0,$$

où $h$ est la main adverse (cartes non-terrain) et l'espérance porte sur ma croyance à son sujet (19.1). C'est l'écart entre le maximum et la moyenne : il est grand quand la main contient une seule carte décisive. Exemple aux nombres illustratifs : une main de trois sorts qui valent 30, 5 et 5 points pour l'adversaire ; Thoughtseize retire 30, une défausse au hasard $40/3 \approx 13{,}3$ en moyenne. Le choix vaut donc environ 16,7 points.

- **Voir la main.** Je connais désormais la main adverse : ma croyance devient certaine. C'est une **information**, dont la valeur pour mes décisions suivantes est positive ou nulle (Howard, 1966 ; Blackwell, 1953 ; chapitre 19.2). Sous H19, cette seconde fonction ne vaut rien, puisque je voyais déjà tout : c'est au niveau 4 qu'elle prend son prix.

**Swords to Plowshares : le champ de bataille.** Ses ludèmes sont : exiler une créature ciblée ; son contrôleur gagne autant de points de vie que sa force. C'est un échange d'une carte contre une carte, à un mana, au rythme d'un éphémère. Son coût caché est la vie rendue, qui vaut $\Delta_L W^{-i} \cdot P$ pour une créature de force $P$. Par 11.3, ce coût est faible quand l'adversaire est loin de mes seuils de létalité, et grand quand je fais la course : 0 ou 38 points dans l'exemple de 15.1. L'exil, et non la destruction, ne laisse rien au cimetière adverse : c'est un avantage contre les decks pour qui le cimetière est une ressource (5.3).

**Counterspell : la pile.** Ses ludèmes : contrer un sort ciblé, pour $\{U\}\{U\}$. Contrer un sort, c'est l'annuler et le retirer de la pile ; il va au cimetière sans résoudre (CR 701.6a). Elle répond à **n'importe quel sort**, donc à presque toutes les menaces. Son coût n'est pas dans le tableau des cartes : il faut garder deux manas ouverts pendant le tour adverse, ce qui est une **option** dont le coût est l'usage perdu de ce mana (19.3). L'exemple de 15.1 chiffre ce coût : un tour de retard pour mon 2/2, qui vaut 0 ou 30 points selon la vie adverse.

**Force of Will : la pile, sans mana.** L'IR contient un coût alternatif : payer 1 point de vie et exiler une carte bleue de la main. Elle coûte donc **deux cartes** pour une, mais aucun mana. C'est un mauvais échange de cartes, mais le seul qui permet de répondre au tour 1, ou en ayant tout dépensé. Sa valeur est concentrée sur les objets dont le prix fictif est énorme : une victoire immédiate adverse. Elle dépend aussi de la probabilité d'avoir une autre carte bleue en main, une loi hypergéométrique (Feller, 1968).

**Exemple : Force of Will a-t-elle de quoi se payer ?** Force of Will est dans ma main de départ de 7 cartes. Les 6 autres cartes sont tirées parmi les 59 restantes, dont $b$ autres cartes bleues. Calcul exact :

| Autres cartes bleues dans le deck | 12 | 16 | 20 | 24 |
|---|---|---|---|---|
| $P(\text{au moins une parmi les 6 autres})$ | 76,2 % | 86,5 % | 92,8 % | 96,4 % |

Avec 12 autres cartes bleues, Force of Will est une carte morte au tour 1 près d'une fois sur quatre.

**Daze : la pile, contre le tempo.** L'IR contient un coût alternatif (renvoyer une Île en main) et un contre conditionnel : le sort est contré sauf si son contrôleur paie $\{1\}$. Sa valeur se lit directement :

$$V(\text{Daze}) \approx P(\text{l'adversaire ne peut pas payer } \{1\}) \cdot v^{-i}(c) - \text{coût de l'Île renvoyée}.$$

La probabilité que l'adversaire ne puisse pas payer baisse à chaque tour, à mesure qu'il a plus de terrains. Daze est donc une réponse **périssable** : sa valeur décroît avec le tour, et un adversaire informé la neutralise en gardant un mana libre. Le coût de l'Île renvoyée est surtout celui d'un terrain par tour (2.1) dépensé pour la rejouer.

**Exemple : Daze tour par tour.** L'adversaire commence, avec 20 terrains sur 60, et lance un sort de coût $c$ en engageant tout ce qu'il faut. Il ne peut pas payer $\{1\}$ s'il a exactement $c$ terrains. Sans pioche supplémentaire, ses terrains en jeu au tour $t$ valent $\min(t, V_t)$, où $V_t$ est hypergéométrique (6.1). La probabilité qu'il ait exactement $c$ terrains, sachant qu'il peut lancer le sort, vaut (calcul exact) :

| Coût du sort | tour 1 | tour 2 | tour 3 | tour 4 | tour 5 |
|---|---|---|---|---|---|
| 1 | 100 % | 15,0 % | 10,6 % | 7,3 % | 5,0 % |
| 2 | — | 100 % | 27,3 % | 21,2 % | 16,1 % |
| 3 | — | — | 100 % | 39,0 % | 32,3 % |

Au premier tour où il peut lancer le sort, Daze contre à coup sûr ; un tour plus tard, la probabilité tombe entre 15 % et 39 % selon le coût. Un sort à 1 mana lancé au tour 2 n'est contré que dans 15 % des cas, quand l'adversaire n'a qu'un terrain ; et s'il attend d'avoir un mana libre, jamais.

**Prédiction testable :** la valeur mesurée de Daze décroît avec le tour où on la lance, et elle est presque nulle contre un adversaire qui garde toujours un mana libre. La valeur de Force of Will est concentrée sur les sorts qui gagnent ou verrouillent la partie.

**Protocole :** valeur marginale de Daze par tour de lancement, par parties appariées ; distribution, sur des parties réelles, de la valeur $v^{-i}(c)$ des sorts contrés par Force of Will.

**Statut :** à mesurer.

**Dans le code :** `interaction.py` traite le contre conditionnel (« sauf s'il paie ») comme un retard d'un tour au plus, et le coût alternatif par `pitch_odds` ; `stack_threat.stack_impact` dit, depuis l'IR de l'objet sur la pile, s'il vaut un contresort.

**Liens :** parents ← 6.1, 15.1, 15.2 ; enfants → 19.3 (le mana ouvert), 19.2 (la valeur de l'information).

---

### 15.4 Menaces contre réponses : le pont avec la théorie des jeux

**En bref.** Le joueur qui menace gagne s'il a plus de menaces que l'autre n'a de réponses qui les couvrent. Varier ses menaces rend les réponses adverses moins efficaces : c'est un jeu matriciel, et on le résout exactement.

**Nature :** un théorème de comptage, un théorème de théorie des jeux classique, puis une hypothèse.

**Énoncé (joueur) :** un deck de contrôle perd quand il n'a plus de réponses ; un deck agressif perd quand il n'a plus de menaces. Et une menace n'est jamais tout à fait mauvaise, alors qu'une réponse peut l'être.

**Le comptage.** On suppose que chaque réponse retire exactement une menace, que chaque menace qui survit finit par gagner, et que l'ordre ne compte pas (H27). Je pioche $m$ cartes d'un deck de $N$ cartes qui contient $T$ menaces ; l'adversaire pioche $n$ cartes d'un deck de $N$ cartes qui contient $A$ réponses.

**Théorème (la menace en trop).** Dans ce modèle, au moins une menace survit si et seulement si $\tau > \alpha$, où $\tau$ et $\alpha$ sont les nombres de menaces et de réponses piochées. Avec des pioches indépendantes et hypergéométriques :

$$P(\text{une menace survit}) = \sum_{k > j} P(\tau = k)\, P(\alpha = j).$$

*Preuve.* Chaque réponse retire une menace ; il en reste $\tau - \alpha$ si cette quantité est positive, aucune sinon. Les deux pioches sont indépendantes. $\square$

Par exemple, avec $N = 60$, 16 menaces chez moi, 12 réponses chez l'adversaire et 10 cartes vues chacun, le calcul exact donne une probabilité de 0,539 environ. Une simulation Monte Carlo retrouve cette valeur. Ce modèle est le noyau de la « surcharge de menaces » du [modèle de force d'un deck](../../modele-force-deck.md), qui l'étend en chaîne de Markov avec l'ordre des tours ; la section 20.2 en donne la version avec Force of Will.

**La couverture : pourquoi les réponses peuvent être mauvaises.** Une réponse ne retire pas **toute** menace. Swords to Plowshares ne touche que les créatures ; un contresort ne touche que les sorts, et seulement si son mana est ouvert. On note $c_{kl}$ la probabilité que la réponse de type $l$ arrête la menace de type $k$. Le choix des types devient un **jeu matriciel à somme nulle** : l'attaquant choisit ses types de menaces, le défenseur ses types de réponses, et le défenseur gagne $c_{kl}$ (von Neumann et Morgenstern, 1944).

**Théorème (le jeu de couverture 2×2).** Avec deux types de menaces et deux types de réponses, on écrit la matrice de couverture ainsi :

| | réponse de type 1 | réponse de type 2 |
|---|---|---|
| **menace de type 1** | $a$ | $b$ |
| **menace de type 2** | $c$ | $d$ |

Si cette matrice n'a pas de point selle, l'équilibre est mixte. L'attaquant joue la menace de type 1 avec la probabilité

$$x^* = \frac{d - c}{a - b - c + d},$$

le défenseur joue la réponse de type 1 avec la probabilité

$$y^* = \frac{d - b}{a - b - c + d},$$

et la probabilité qu'une menace soit arrêtée vaut

$$v = \frac{ad - bc}{a - b - c + d}.$$

C'est la solution classique d'un jeu 2×2 par indifférence : chaque joueur choisit sa probabilité pour que l'autre n'ait plus de raison de préférer l'une de ses deux actions.

**Exemple : créatures ou planeswalkers, Swords ou Counterspell.** Nombres de couverture illustratifs. Les menaces sont des créatures (type 1) ou des planeswalkers (type 2) ; les réponses sont Swords (type 1) ou Counterspell (type 2).

| | Swords | Counterspell |
|---|---|---|
| **créature** | 0,9 | 0,5 |
| **planeswalker** | 0 | 0,7 |

Pas de point selle : le défenseur se garantit au mieux 0,5 en stratégie pure (Counterspell), l'attaquant concède au moins 0,7 (que des planeswalkers). Le calcul exact donne :

- l'attaquant joue des créatures avec la probabilité $x^* = 0{,}7/1{,}1 = 7/11 \approx 64$ % ;
- le défenseur joue Swords avec la probabilité $y^* = 0{,}2/1{,}1 = 2/11 \approx 18$ % ;
- une menace est arrêtée avec la probabilité $v = 0{,}63/1{,}1 \approx 0{,}573$.

On vérifie l'indifférence : contre $x^*$, Swords arrête $\tfrac{7}{11} \times 0{,}9 = 0{,}573$ et Counterspell $\tfrac{7}{11} \times 0{,}5 + \tfrac{4}{11} \times 0{,}7 = 0{,}573$. En mélangeant ses deux types, l'attaquant fait tomber la couverture adverse de 0,7 à 0,573.

**Lecture : l'asymétrie entre menaces et réponses.** Le joueur qui choisit les menaces gagne dès qu'une case de la matrice est mal couverte ; le défenseur doit couvrir toutes les lignes. Diversifier ses types de menaces fait baisser $v$. C'est la forme mathématique du constat de Duke (2014, comme précédent), qui rapporte cette phrase de Dave Price : « While there are wrong answers, there are no wrong threats. » Une menace vaut toujours quelque chose si elle n'est pas arrêtée ; une réponse vaut zéro sur la mauvaise cible (15.2).

**Une remarque sur l'information.** Ce jeu est en forme normale : les deux joueurs choisissent leurs types **en construisant leur deck**, sans voir le deck de l'autre. C'est pourquoi l'équilibre est mixte, même au niveau 3. Pendant la partie, sous H19, le défenseur voit la menace et choisit sa réponse en conséquence (13.7) ; mais il ne peut répondre qu'avec ce qu'il a mis dans son deck.

**La répartition dans le temps.** Quand plusieurs menaces arrivent sur plusieurs tours, et que l'adversaire a un budget de réponses, le jeu ressemble à un Colonel Blotto : chacun répartit des ressources limitées sur plusieurs « champs » (Roberson, 2006). La différence avec Blotto est l'ordre : en Magic, les menaces arrivent une à une, et le défenseur peut attendre de voir la suivante. C'est la valeur d'option du chapitre 19.

**Le rôle.** La question des joueurs « qui est le *beatdown* ? » (Flores, 1999, comme précédent) revient à savoir qui manquera le premier de sa ressource dans ce comptage : le deck qui gagne la course de longue durée peut se permettre de répondre, l'autre doit menacer.

**Domaine de validité :** une réponse par menace, et des menaces de même valeur (H27). Les réponses qui retirent plusieurs menaces (un sort de destruction de masse) et les menaces qui génèrent plusieurs objets (des jetons) changent le comptage : le bilan de cartes d'une réponse n'est plus 1 pour 1.

**Prédiction testable :** dans un matchup contrôle contre agressif, la probabilité de victoire mesurée du deck agressif croît avec $P(\tau > \alpha)$ calculée sur les listes, et plus encore quand ses menaces sont de types variés.

**Protocole :** des variantes de listes où l'on change le nombre et le type des menaces ; mesure de $W$ par parties appariées ; comparaison avec la probabilité de survie calculée et avec $v$ du jeu de couverture.

**Statut :** théorèmes démontrés dans les modèles ; la prédiction est à mesurer.

**Dans le code :** `interaction.py` ne compte une ligne adverse comme arrêtée par un contresort que si **toutes** ses variantes passent par un sort qu'il peut viser : une ligne qui a une route par un terrain ou une capacité garde ses chances. C'est la couverture, lue dans l'IR.

**Liens :** parents ← 15.2, 5.2 ; enfants → 12 (les archétypes), 20.2 (la saturation de menaces), 20.5 (le méta comme jeu matriciel), 19.3.

---

### 15.5 Les hosers et la prison

**En bref.** Un hoser ne retire pas une carte, il resserre une règle de l'adversaire. Une prison ferme toutes ses façons de gagner ; elle vaut presque tout s'il n'a pas d'issue, et presque rien s'il en a une.

**Nature :** définition, puis une hypothèse.

**Énoncé (joueur) :** Blood Moon ne retire aucune carte, mais contre un deck à terrains non basiques elle vaut plus qu'une destruction. Une prison gagne la partie sans attaquer : elle empêche l'adversaire de jouer.

**Le hoser comme réponse globale.** Une réponse ciblée retire **un objet**. Un hoser (16.3) resserre une **règle** de l'adversaire, $\theta^{-i}$ : il agit sur tous les objets qui passent par le flux contraint, présents et à venir. Sa valeur est celle de 16.3 :

$$V_{\text{hoser}} = W^{-i}(s;\ \theta^{-i}) - W^{-i}(s;\ \theta^{-i}_{\text{contraint}}),$$

bornée par l'effet direct, moins le gain d'adaptation de l'adversaire (16.3). La différence avec une réponse ciblée est donc de **portée** : la réponse ciblée vaut le prix d'un objet (15.2), le hoser vaut le prix d'un **flux**.

**Définition (prison).** Une **prison**, ou verrou, est un ensemble de hosers qui ferme **toutes** les lignes de victoire de l'adversaire à un horizon donné. Dans le langage du réseau de Petri (5.1), aucun marquage gagnant de l'adversaire n'est plus accessible. Ses seules **issues** sont :

- une ligne qui passe malgré le verrou ;
- une réponse qui retire une pièce du verrou et reste jouable sous le verrou.

Si aucune issue n'existe, l'état est, pour l'adversaire, un état perdant à terme, pourvu que le joueur qui verrouille ait encore un moyen de gagner. On le compte alors comme une victoire au tour où le verrou est assemblé.

**Pourquoi les prisons sont fragiles.** La valeur d'une prison est presque binaire : elle vaut beaucoup si l'adversaire n'a pas d'issue, presque rien s'il en a une. Elle est donc très sensible à la **réserve** adverse (les cartes de sideboard qui sont des issues) et au gain d'adaptation, qui est grand pour une grande contrainte (16.3).

**Exemple : combien d'issues après le sideboard ?** L'adversaire a $k$ issues dans son deck de 60 cartes. La probabilité qu'il en ait vu au moins une parmi ses $n$ premières cartes (calcul exact, hypergéométrique) :

| Issues dans son deck | 8 cartes vues | 10 | 12 | 15 |
|---|---|---|---|---|
| 2 (avant sideboard) | 25,1 % | 30,8 % | 36,3 % | 44,1 % |
| 4 | 44,5 % | 52,8 % | 60,1 % | 69,4 % |
| 7 (après sideboard) | 65,4 % | 74,1 % | 80,9 % | 88,2 % |

Passer de 2 à 7 issues fait passer la probabilité qu'il ait une issue au tour où il a vu 10 cartes de 31 % à 74 % : si chaque issue vue suffit à la briser, la prison qui tenait dans environ 69 % des parties ne tient plus que dans 26 %.

**Prédiction testable :** la valeur d'un verrou est fortement bimodale d'un matchup à l'autre : grande contre les decks sans issue lue dans l'IR, faible contre ceux qui en ont une. Elle chute après le sideboard adverse.

**Protocole :** pour chaque matchup, recherche des issues par la recherche de lignes (chapitre 10) sous le verrou ; mesure de $W$ avant et après sideboard, par parties appariées.

**Statut :** à mesurer.

**Dans le code :** `effect_graph/locks.py` lit les pièces de verrou dans l'IR (interdiction d'activer, changement de type de terrain, taxes), applique le verrou au deck adverse (`locked_view`), cherche ses issues par la même recherche A\* que les lignes, et compte un verrou sans issue comme une victoire au tour où il est assemblé.

**Liens :** parents ← 16.3, 5.1 ; enfants → 20 (les matchups), 10 (les lignes).

---

### 15.6 La résilience d'une ligne face à l'interaction

**En bref.** Une ligne résiste aux réponses si elle a plusieurs chemins indépendants vers la victoire. Le nombre de réponses nécessaires pour l'arrêter est égal au nombre de ces chemins.

**Nature :** définition, puis une hypothèse.

**Énoncé (joueur) :** une ligne fragile meurt au premier Force of Will ; une ligne résiliente a un plan B quand une pièce est contrée ou détruite.

**Modèle local.** On voit une ligne, avec ses alternatives, comme un **graphe ET-OU** :
- un nœud **ET** demande toutes ses étapes : lancer le sort, **et** le résoudre, **et** payer le mana ;
- un nœud **OU** offre des alternatives : réanimer avec Reanimate **ou** avec Animate Dead.

L'adversaire peut couper une étape par une interaction (un contre, un retrait, une défausse ; 15.3).

**Définition (résilience combinatoire).** La **résilience** $\rho(\lambda)$ d'un plan est le nombre minimal d'interactions adverses qui empêchent tout chemin d'atteindre le but. C'est la taille d'une **coupe minimale**. Pour un graphe simple, le théorème de Menger (1927) dit que ce minimum est égal au nombre maximal de chemins **disjoints** entre le départ et le but. On a donc deux lectures d'un même nombre :
- combien de réponses l'adversaire doit avoir ;
- combien de routes indépendantes le deck prépare.

**Représentation : une ligne de réanimation.** Départ → (mettre la créature au cimetière) → nœud OU {Reanimate, Animate Dead} → but. Si je n'ai qu'un des deux sorts en main, le graphe a un seul chemin : $\rho = 1$, une défausse ou un contre suffit. Si j'ai les deux, la seconde étape a deux routes ; mais la première étape (la créature au cimetière) reste commune, et une exile du cimetière la coupe encore. $\rho$ vaut 2 contre la défausse ou le contre, et 1 contre l'exil du cimetière : la résilience dépend du type de réponse.

**Définition (résilience probabiliste).** Face à une loi d'interaction donnée $o$ (un deck adverse et sa main probable), on définit le **taux de survie** de la ligne :

$$r(\lambda \mid o) = \frac{P(\lambda \text{ réussit} \mid o)}{P(\lambda \text{ réussit} \mid \text{adversaire passif})}.$$

Il vaut 1 pour une ligne que rien ne touche, et 0 pour une ligne qu'une réponse sûre arrête.

**Exemple : une route ou deux contre la défausse.** L'adversaire joue $D$ sorts de défausse dans 60 cartes, et on suppose qu'il les lance tous avant que je joue ma ligne, chacun prenant une pièce. Une ligne de résilience $\rho = 1$ survit s'il n'en a aucun dans ses 7 premières cartes ; une ligne de résilience $\rho = 2$, s'il en a au plus un. Calcul exact :

| Sorts de défausse adverses | $r$ pour $\rho = 1$ | $r$ pour $\rho = 2$ |
|---|---|---|
| 4 | 60,1 % | 93,7 % |
| 8 | 34,6 % | 76,8 % |

Doubler les routes fait passer le taux de survie de 60 % à 94 % contre 4 défausses : un seul chemin de plus vaut plus que la plupart des cartes de protection.

**Autres exemples.**
- Un combo qui demande deux sorts successifs offre deux fenêtres de contre ; la même victoire en un seul sort n'en offre qu'une. Contre un adversaire qui n'a qu'un contre, les deux lignes ont $\rho = 1$, mais la première lui laisse choisir la fenêtre où son contre est le plus facile à payer.
- Cavern of Souls rend un sort de créature impossible à contrer. Mettre Cavern dans une ligne supprime un nœud de coupe : c'est un terrain qui protège un sort (10.3).
- Une ligne de réanimation a deux étapes attaquables qui demandent des réponses différentes : la mise au cimetière (une exile du cimetière) et le sort de réanimation (un contre).

**Prédiction testable :** à probabilité d'assemblage égale, le taux de victoire contre un deck interactif croît avec la résilience combinatoire $\rho$ de la ligne principale, et l'écart entre deux lignes se lit dans $r(\lambda \mid o)$ plus que dans $P(\lambda \mid \text{passif})$.

**Protocole :** pour deux decks combo de même vitesse passive, mesurer $r(\lambda \mid o)$ par parties appariées (5.2) contre un deck sans interaction et contre un deck à contres, avec les mêmes graines ; comparer le classement des $r$ au classement des $\rho$.

**Statut :** à mesurer.

**Domaine de validité.** La coupe minimale suppose que chaque réponse adverse coupe une étape. Une réponse qui coupe **plusieurs** étapes à la fois, comme une défausse qui prend la seule pièce commune à deux routes, ou un hoser comme Rest in Peace qui ferme un axe entier (16.3), doit être modélisée comme une coupe d'un sommet partagé, pas d'une arête.

**Dans le code :** `effect_graph/lethal.py` (`Defense`) applique aux lignes les réponses adverses tirées des cartes de l'adversaire : un retrait tue le plus gros corps qu'il peut viser, un contre empêche un déploiement. C'est une approximation déclarée, et la courbe sans adversaire reste la borne supérieure.

**Liens :** parents ← 15.1, 10.1 ; enfants → 10.3, 19.7, 20 (les matchups).

---

### 15.7 Le moteur face au removal

**En bref.** Un moteur ne rapporte que tant qu'il survit. S'il survit à chaque tour avec une probabilité $p$, il rapporte en moyenne $p/(1-p)$ fois son rendement : un moteur fragile se rembourse rarement.

**Nature :** théorème, puis des exemples calculés.

**Énoncé (joueur) :** Phyrexian Arena reste presque toujours en jeu, alors que Dark Confidant meurt au premier Lightning Bolt. À rendement égal, le moteur qui survit vaut bien plus.

**Modèle local.** On reprend le moteur de 9.3 : coût $C$, rendement $r$ à chacun de mes tours à partir du tour suivant. On ajoute l'adversaire, qui peut le détruire. On note :

- $p$ : la probabilité que le moteur survive à un tour de l'adversaire, supposée la même à chaque tour et indépendante des autres tours ;
- $H$ : le nombre de mes tours, après celui où je le pose, avant la fin de la partie ;
- $N$ : le nombre de fois où le moteur produit avant d'être détruit ou avant la fin de la partie (une variable aléatoire).

Entre le tour où je le pose et chacune de ses productions, il y a un tour adverse : pour produire une $k$-ième fois, le moteur doit survivre à $k$ tours adverses.

**Théorème (le rendement espéré d'un moteur fragile).** Sous ces hypothèses, $P(N \ge k) = p^k$ pour $k \le H$, et

$$\mathbb{E}[N] = \sum_{k=1}^{H} p^k = \frac{p\,(1 - p^H)}{1 - p}, \qquad \text{qui tend vers } \frac{p}{1-p} \text{ quand } H \text{ grandit.}$$

Le gain net espéré du moteur est $r\,\mathbb{E}[N] - C$.

*Preuve.* La $k$-ième production a lieu si et seulement si le moteur survit aux $k$ premiers tours adverses, ce qui arrive avec probabilité $p^k$ par indépendance. Pour une variable à valeurs entières positives, $\mathbb{E}[N] = \sum_{k \ge 1} P(N \ge k)$, et la somme s'arrête à $H$. C'est une somme géométrique. $\square$

**Exemple : le nombre de productions espéré.**

| Survie par tour $p$ | horizon 3 tours | horizon 5 tours | horizon 10 tours | horizon illimité |
|---|---|---|---|---|
| 0,9 (un enchantement que peu de decks retirent) | 2,44 | 3,69 | 5,86 | 9 |
| 0,7 | 1,53 | 1,94 | 2,27 | 2,33 |
| 0,5 (une créature à 1 d'endurance contre un deck plein de removal) | 0,88 | 0,97 | 1,00 | 1 |

Deux leçons. D'abord, la fragilité **plafonne** le rendement : avec $p = 0{,}5$, même une partie infinie ne donne en moyenne qu'une production. Ensuite, la fragilité **raccourcit l'horizon utile** : avec $p = 0{,}7$, le moteur a déjà rendu l'essentiel de ce qu'il rendra au bout de 5 tours. Le délai de récupération de 9.3 doit donc se comparer à $\mathbb{E}[N]$, pas au nombre de tours restants.

**Lecture en cartes.** Si mon moteur coûte une carte et pioche une carte par tour ($r = 1$), et que l'adversaire le détruit avec une carte, le bilan en cartes de l'échange est $N$ : je dépense une carte, j'en pioche $N$, il en dépense une. Même détruit tout de suite ($N = 0$), l'échange est un pour un. Ce que je perds vraiment, c'est le **mana et le tour** investis (9.3) : c'est pourquoi un moteur fragile se joue quand l'adversaire n'a pas de mana ouvert, ou quand il a d'autres cibles plus urgentes.

**Du côté de celui qui répond.** Détruire un moteur qui a encore $H'$ tours devant lui retire en moyenne $r \sum_{k=1}^{H'} p^k$ ressources à son propriétaire, où $p$ est cette fois la probabilité que **je** ne le détruise pas plus tard. La valeur d'une réponse sur un moteur (15.2) baisse donc avec le temps : un removal sur Dark Confidant vaut plus au tour 2 qu'au tour 8.

**Domaine de validité :** une survie de même probabilité à chaque tour, indépendante d'un tour à l'autre. En réalité, $p$ dépend des réponses en main adverse (niveau 4) et baisse quand l'adversaire pioche ; et un adversaire qui garde son removal pour le moteur ne l'utilise pas ailleurs, ce que le bilan des prix fictifs (15.1) compte.

**Prédiction testable :** à rendement égal, le gain apporté par un moteur croît avec sa probabilité de survie, et suit $\mathbb{E}[N]$ quand on fait varier le nombre de réponses dans le deck adverse.

**Protocole :** parties appariées avec et sans le moteur, contre des versions du deck adverse contenant 0, 4 ou 8 réponses qui le visent ; comparer le gain mesuré à $r\,\mathbb{E}[N] - C$ calculé avec la survie observée.

**Statut :** théorème démontré dans le modèle ; à mesurer en partie réelle.

**Liens :** parents ← 9.3 (le moteur), 15.1, 15.2 ; enfants → 18.1 (la valeur d'une carte), 19 (une survie qui dépend de l'information cachée).

---

### 15.8 Régler son plan sur les réponses adverses : une-pour-une, balayage, carte morte

**En bref.** Une réponse retire un nombre de cartes qui dépend de ce que **je** mets en jeu. Contre des réponses une-pour-une, j'ai intérêt à engager beaucoup de menaces ; contre un balayage, à n'engager que ce qu'il faut pour gagner. Le meilleur cas est une réponse adverse qui n'a rien à frapper : une carte morte, qui joue contre son propre propriétaire.

**Nature :** définition, une proposition, puis un calcul exact dans un modèle jouet.

**Énoncé (joueur) :** « Contre quatre Swords to Plowshares, je pose mes créatures : chaque Swords n'en prend qu'une, et je finirai par passer. Contre un balayage, je ne pose pas tout : une seule carte m'en prendrait cinq. Et le mieux, c'est que ses réponses n'aient rien à viser. »

**Définition (le taux d'échange d'une réponse).** Le **taux d'échange** $e(r, s)$ d'une réponse $r$ dans l'état $s$ est le nombre de cartes adverses qu'elle retire, pour la carte qu'elle coûte. Il dépend de la réponse **et** de l'état :

- une réponse ciblée (Swords to Plowshares) a $e = 1$ s'il y a une cible, $e = 0$ sinon ;
- un balayage du board (un sort qui détruit toutes les créatures) a $e$ égal au nombre de créatures que l'adversaire a engagées ;
- une carte morte a $e = 0$ dans tout état (15.2).

La valeur d'une réponse est le prix fictif de ce qu'elle retire (15.2). Pour un balayage, ce prix croît avec mon engagement : c'est **moi** qui fixe la valeur de sa carte.

**Proposition (le coût d'une créature de trop).** Supposons que l'adversaire ait un balayage avec la probabilité $q$, et que je puisse gagner avec $k$ créatures en jeu. Une créature engagée au-delà de $k$ ne me fait gagner que le temps qu'elle raccourcit, et elle me coûte, avec la probabilité $q$, une carte que j'aurais pu rejouer après le balayage. Je l'engage seulement si

$$\text{gain de temps qu'elle apporte} > q \times \text{prix d'une créature gardée en main},$$

où :

- le gain de temps est mesuré sur l'horloge sous blocage (14.9) ;
- $q$ est la probabilité que l'adversaire ait le balayage ;
- le prix d'une créature gardée en main est sa valeur fictive au moment où je la rejouerais (5.2).

*Justification.* C'est la comparaison des deux variations de valeur : engager la créature, ou la garder. Si l'adversaire n'a pas le balayage, l'engager rapporte le gain de temps ; s'il l'a, elle est perdue, alors que gardée elle aurait servi après. $\square$

**Exemple : combien engager avant un balayage.** Un modèle jouet, calculé exactement :

- j'ai 6 créatures 2/2 à un mana en main ; au tour $t$, je peux en poser au plus $t$ ;
- une créature posée attaque à partir du tour suivant, et l'adversaire, à 20, ne bloque pas ;
- s'il a le balayage (probabilité $q$), il le lance à la fin de son tour 3 ;
- il me tue à son tour $T_{\text{adv}}$ si je ne l'ai pas tué avant.

Je choisis un **plafond** : le nombre maximal de créatures que je garde en jeu.

| Plafond | Je gagne au tour, sans balayage | Je gagne au tour, avec balayage | $P(\text{victoire})$, $T_{\text{adv}} = 6$, $q = 0{,}3$ | idem, $q = 0{,}6$ | $T_{\text{adv}} = 5$, $q = 0{,}3$ |
|---|---|---|---|---|---|
| 3 | 5 | 6 | **100 %** | **100 %** | 70 % |
| 4 | 5 | 7 | 70 % | 40 % | 70 % |
| 5 | 5 | jamais | 70 % | 40 % | 70 % |
| 6 (tout poser) | 4 | jamais | 70 % | 40 % | 70 % |

Contre un adversaire qui me tue au tour 6, garder trois créatures en main gagne toujours : le balayage n'en prend que trois, et les trois autres finissent le travail au tour 6. Tout poser ne gagne un tour (le 4 au lieu du 5) que si l'adversaire n'a rien, et ce tour ne sert à rien puisqu'il ne me tue qu'au tour 6. Contre un adversaire plus rapide ($T_{\text{adv}} = 5$), le plafond ne change plus rien : je dois gagner au tour 5, et un balayage me perd dans tous les cas.

**Lecture : le plan se règle sur la couverture adverse.**

- **Contre des réponses une-pour-une**, chaque réponse n'enlève qu'une unité d'une armée redondante, et la saturation joue pour moi (14.8, 20.2). J'engage, et je joue plus de menaces semblables.
- **Contre un balayage**, la valeur de sa carte est celle de mon engagement. J'engage juste assez pour gagner à temps, et je garde de quoi rejouer. Les joueurs disent : ne pas « surétendre » son board dans un balayage.
- **Contre une réponse qui n'a rien à viser**, l'adversaire joue avec une carte de moins : c'est ce que la couverture (15.4) cherche à obtenir. Une carte morte est très punitive, car elle coûte une place dans le deck et une carte en main, sans rien rapporter (15.2, conséquence 1). Le plan idéal est celui dont les menaces tombent **hors** de ce que les réponses adverses couvrent : des menaces qui ne sont pas des créatures contre Swords to Plowshares, des créatures à vitesse d'éphémère contre un balayage de rituel, des menaces variées contre un seul type de réponse.

**Domaine de validité :** un modèle jouet sans bloqueur, avec un balayage à un tour connu et des créatures identiques. En réalité, le tour du balayage est inconnu (niveau 4), et l'adversaire choisit lui-même quand le lancer : le joueur qui engage et le joueur qui balaie jouent un jeu d'attente l'un contre l'autre, dont la valeur d'option est étudiée en 19.3.

**Prédiction testable :** contre des decks qui jouent des balayages, les agents qui plafonnent leur engagement gagnent plus que ceux qui posent tout ; contre des decks qui n'ont que des réponses ciblées, c'est l'inverse.

**Protocole :** deux politiques d'engagement (tout poser ; plafonner au nombre de créatures qui gagnent à temps), parties appariées contre des versions du deck adverse avec et sans balayage, taux de victoire et intervalles par bootstrap.

**Statut :** proposition démontrée dans le modèle ; exemple exact ; la prédiction est à mesurer.

**Liens :** parents ← 14.8, 14.9, 15.2, 15.4 ; enfants → 19.3 (garder une carte comme une option), 20.2 (la saturation), 20.5 (le méta).

---

## Ce qui existe

- **Les jeux matriciels à somme nulle** et leur solution par stratégies mixtes viennent de von Neumann et Morgenstern (1944) ; le **Colonel Blotto** (Roberson, 2006) est le modèle classique de la répartition de forces. **Le théorème de Menger** (1927) relie coupes minimales et chemins disjoints. **La valeur de l'information** (Howard, 1966 ; Blackwell, 1953) donne le prix de « voir la main ».
- **Chez les joueurs,** l'interaction est pensée en « un pour un », « deux pour un » et « avantage de cartes » ; Duke (2014) résume l'asymétrie entre menaces et réponses, Flores (1999) le rôle de chacun, Feldman les ressources nettes.
- **Ce que ce chapitre ajoute :** le bilan d'une réponse comme vecteur de ressources pesé par les prix fictifs ; deux réponses chiffrées dans une course (Swords et sa vie rendue, contrer ou développer) ; les probabilités exactes d'avoir une cible, de payer Force of Will, que Daze contre, de trouver une issue ; un jeu de couverture résolu ; le taux d'échange d'une réponse, qui dépend de l'engagement adverse, et le plafond d'engagement face à un balayage.

## Ce qui casse au niveau suivant

Tout ce chapitre suppose que le joueur qui répond voit la cible et la main adverse (H26). Au niveau 4, il ne voit plus la main : une réponse gardée en main devient une **option**, dont le prix dépend de ce que l'adversaire pourrait jouer (19.2, 19.3) ; Thoughtseize prend sa seconde valeur, celle de l'information ; le mana ouvert devient un signal que l'adversaire peut lire ou ignorer (19.5) ; et l'adversaire peut jouer « autour » d'une réponse qu'il soupçonne, ce qui change la valeur de Daze et de Counterspell.

## À ta table

1. **Avant de lancer Swords, compte ses attaques.** Si les points de vie rendus lui font gagner un tour, ils coûtent cher : dans l'exemple de 15.1, la même Swords vaut 66 points à 9 de vie adverse, et 28 à 10.
2. **Contrer n'est pas gratuit : c'est un usage de ton mana.** Si ta propre menace te fait gagner la course plus vite, joue-la ; si elle ne change pas ton tour de kill, garde le contre (15.1).
3. **Varie tes menaces, et compte tes routes.** Deux types de menaces font baisser la couverture adverse (15.4), et une deuxième route vers ta combo vaut souvent plus qu'une carte de protection (15.6).
4. **Un moteur fragile se rembourse rarement.** Si l'adversaire a de quoi le tuer, ton Dark Confidant ne piochera en moyenne qu'une fois ou deux : pose-le quand il n'a pas de mana ouvert, ou préfère un moteur plus difficile à retirer.
5. **Règle ton engagement sur ses réponses.** Contre des Swords, pose tes créatures : il ne peut en prendre qu'une à la fois. Contre un balayage, n'engage que ce qu'il faut pour gagner à temps et garde de quoi rejouer (15.8). Et cherche les menaces que ses réponses ne couvrent pas : une carte morte dans sa main est la meilleure carte de ton deck.

## Références du chapitre

Théorie de la décision et de l'information :
- Blackwell, D. (1953). *Equivalent comparisons of experiments*. Annals of Mathematical Statistics 24(2), 265–272. DOI 10.1214/aoms/1177729032.
- Howard, R. A. (1966). *Information value theory*. IEEE Transactions on Systems Science and Cybernetics 2(1), 22–26.

Théorie des jeux :
- Roberson, B. (2006). *The Colonel Blotto game*. Economic Theory 29, 1–24. DOI 10.1007/s00199-005-0071-5.
- von Neumann, J., & Morgenstern, O. (1944). *Theory of Games and Economic Behavior*. Princeton University Press.

Optimisation et graphes :
- Luenberger, D. G., & Ye, Y. (2008). *Linear and Nonlinear Programming* (3e éd.). Springer.
- Menger, K. (1927). *Zur allgemeinen Kurventheorie*. Fundamenta Mathematicae 10, 96–115.
- Milgrom, P., & Segal, I. (2002). *Envelope theorems for arbitrary choice sets*. Econometrica 70(2), 583–601.

Probabilités :
- Feller, W. (1968). *An Introduction to Probability Theory and Its Applications*, vol. 1 (3e éd.). Wiley.

Magic :
- Wizards of the Coast. *Magic: The Gathering Comprehensive Rules*, version du 19 juin 2026. Règle citée : 701.6a.

Littérature de joueurs (citée comme précédent) :
- Duke, R. (2014). *Threats and Answers*. magic.wizards.com, 8 septembre 2014. https://magic.wizards.com/en/news/feature/threats-and-answers-2014-09-08
- Flores, M. (1999). *Who's the Beatdown?* The Dojo.
- Feldman, R. *Why We Need To Kill Tempo (And How to Replace It)*. StarCityGames.
