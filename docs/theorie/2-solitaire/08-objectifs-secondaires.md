# 8. Les objectifs secondaires

Un joueur d'Izzet Delver passe sa partie à poursuivre des buts qui ne font pas gagner directement : retourner Delver of Secrets, lancer deux sorts dans le même tour, mettre un quatrième type de carte au cimetière. Ce n'est pas de la superstition. Chacun de ces buts **déclenche** quelque chose : une créature plus grosse, une capacité, un coût réduit. Le but déclaré reste de gagner la partie (0.4), mais un joueur se fixe des **objectifs secondaires**, plus proches et plus faciles à lire. Ce chapitre les définit comme des **seuils d'activation** (3.4), calcule exactement la probabilité de les atteindre, mesure ce qu'ils valent, et montre à quelle condition on peut les **récompenser** dans un agent sans fausser son jeu. Il montre aussi que deux objectifs peuvent se gêner, et comment le voir sur le papier.

> **Hypothèses.** Celles du niveau 1 (chapitre 6) : pas d'adversaire, un seul hasard (le mélange), un but simple. On ajoute :
>
> - **H10.** Un objectif secondaire est un seuil sur une ressource dérivée (3.2) : il est atteint ou non, sans demi-mesure.
> - **H11.** Tant qu'on ne dit pas le contraire, la ressource ne fait que monter : personne ne retire de cartes de mon cimetière. La section 8.6 relâche cette hypothèse pour les conflits entre mes propres cartes ; l'adversaire qui exile mon cimetière relève du niveau 3.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| Un objectif secondaire (flip, delirium, second sort) | Seuil d'activation ; sous-but | Règles de jeu ; apprentissage par renforcement | chapitre 3.4 ; Sutton, Precup et Singh (1999) |
| Le plan pour atteindre l'objectif | Option : une politique temporellement étendue | Apprentissage par renforcement | Sutton, Precup et Singh (1999) |
| « Avoir le delirium avant le tour t » | Temps d'atteinte ; chaîne de Markov absorbante | Probabilités | Kemeny et Snell (1960) |
| Compter les types au cimetière | Inclusion-exclusion, inversion de Möbius, « au moins $k$ événements » | Combinatoire | Feller (1968) ; Rota (1964) |
| Ce que vaut un objectif | Prix fictif d'une indicatrice | Optimisation | chapitre 5.2 |
| Récompenser un objectif sans tricher | Façonnage de récompense par potentiel | Apprentissage par renforcement | Ng, Harada et Russell (1999) ; Devlin et Kudenko (2011) |
| Deux objectifs qui se gênent (delve contre delirium) | Conflit structurel dans un réseau de Petri | Théorie des réseaux de Petri | Murata (1989) |

---

### 8.1 Un objectif secondaire est un seuil d'activation

**En bref.** Un objectif secondaire, c'est un compteur qui doit franchir un seuil : quatre types au cimetière, un Delver retourné. C'est une carte qui l'apporte.

**Nature :** définition.

**Énoncé (joueur) :** avec Izzet Delver, je veux retourner Delver of Secrets, lancer un second sort dans le tour pour Cori-Steel Cutter, et avoir quatre types de cartes au cimetière pour que Dragon's Rage Channeler devienne une 3/3 volante. Aucun de ces objectifs ne gagne la partie, mais chacun me rapproche de la victoire.

**Modèle local.** Un **objectif secondaire** $g$ est un couple (quantité, seuil) $g = (x_g, \tau_g)$, où $x_g$ est une ressource propre au deck (17.1). Il est **atteint** dans l'état $s$ quand $x_g(s) \ge \tau_g$. On note son indicatrice et son **temps d'atteinte** :

$$\mathbb{1}_g(s) = \mathbb{1}\big[x_g(s) \ge \tau_g\big], \qquad H_g = \min\{t : x_g(s_t) \ge \tau_g\}.$$

C'est exactement un seuil d'activation au sens de 3.4. Et comme un seuil est la condition d'une capacité, **l'objectif est apporté par une carte** : c'est un ludème (2.7). Le deck n'invente pas ses objectifs ; il les lit dans l'IR de ses cartes.

Les trois objectifs d'Izzet Delver, lus dans l'IR :

| Objectif | Carte | Quantité $x_g$ | Seuil | Forme dans l'IR |
|---|---|---|---|---|
| retourner Delver | Delver of Secrets | la carte du dessus est un éphémère ou un rituel, à l'entretien | 1 | un déclencheur d'entretien, puis `conditional` sur `countObjects(... Instant or Sorcery) >= 1` et `transformPermanent` |
| second sort du tour | Cori-Steel Cutter | sorts lancés ce tour | 2 | un déclencheur `spellCast` avec `spellCastOrdinal: 2`, qui crée un Monk 1/1 avec prouesse |
| delirium | Dragon's Rage Channeler | types de cartes distincts dans mon cimetière | 4 | `compare(countDistinctCardTypes(graveyard), >=, 4)` |

**Trois sortes d'objectifs.** La quantité $x_g$ n'a pas toujours la même nature, et cela change la façon de calculer sa probabilité (8.2) :

- **un stock monotone** : les types au cimetière ne baissent que si une carte quitte le cimetière ;
- **un compteur périssable** : les sorts du tour reviennent à zéro à chaque tour (comme les droits de 2.1) ;
- **un tirage** : le retournement de Delver dépend de la carte du dessus à un instant donné.

**Un objectif peut être un état ou un événement.** Le delirium est un **état** : il dure tant que le seuil reste franchi. Le second sort est un **événement** : il déclenche une fois, puis le compteur repart à zéro. Le retournement de Delver est un événement dont l'effet est un **état permanent** (la créature reste retournée).

**Domaine de validité :** les objectifs qui s'écrivent comme un seuil sur une quantité lisible dans l'état. Un objectif qui porte sur une suite d'actions (« lancer trois sorts de couleurs différentes dans l'ordre ») demande une quantité auxiliaire, que l'on ajoute à l'état.

**Dans le code :** `effect_graph/factors.py`. `_threshold` lit les comparaisons de l'IR (`compare` avec un compte et un entier) et en fait une statistique avec un seuil ; les statistiques `distinctCardTypes`, `spellsCast` et les conditions sur la carte du dessus (`top`) correspondent aux trois objectifs ci-dessus. Le champ `goal` marque les seuils qui atteignent un axe de victoire (16.2).

**Liens :** parents ← 2.7, 3.4, 17.1 ; enfants → 8.2, 8.3, 8.4, 8.5.

---

### 8.2 La probabilité d'atteindre un seuil avant le tour t

**En bref.** Si le compteur ne fait que monter, la probabilité de l'avoir atteint au tour t est simplement celle d'être au-dessus du seuil au tour t.

**Nature :** théorème, puis un calcul exact dans un modèle simple.

**Énoncé (joueur) :** quelles sont mes chances d'avoir le delirium au tour 3 ? Si Delver est en jeu dès le tour 1, quelles sont mes chances qu'il soit retourné avant le tour 4 ?

**Modèle local.** On cherche $P(H_g \le t)$, la probabilité d'avoir atteint l'objectif **au moins une fois** avant la fin du tour $t$.

**Théorème (stock monotone).** Si $x_g$ ne peut que croître le long de la partie, alors

$$P(H_g \le t) = P\big(x_g(s_t) \ge \tau_g\big).$$

Si $x_g$ peut baisser, on a seulement $P(H_g \le t) \ge P\big(x_g(s_t) \ge \tau_g\big)$.

*Preuve.* L'événement $\{x_g(s_t) \ge \tau_g\}$ implique toujours $\{H_g \le t\}$. Si $x_g$ est croissante, la réciproque est vraie : une fois le seuil franchi, il le reste jusqu'en $t$. $\square$

**Lecture (joueur).** Pour un objectif qui ne se perd pas, « l'avoir eu » et « l'avoir encore » sont la même chose. Pour un objectif qui peut se perdre, comme le delirium face à delve (8.6) ou à l'exil adverse du cimetière, l'écart entre les deux probabilités mesure **le risque de perdre l'objectif**. On calcule alors $P(H_g \le t)$ par une **chaîne de Markov absorbante** dont l'état « seuil franchi » est absorbant (Kemeny et Snell, 1960), comme les fins de partie de 2.3.

**Un calcul exact : retourner Delver.** On suppose que Delver est en jeu au début de l'entretien suivant, que la bibliothèque contient $\ell$ cartes dont $I$ éphémères ou rituels, et qu'aucune carte ne manipule le dessus de la bibliothèque. Chaque entretien révèle la carte du dessus. Si elle ne retourne pas Delver, on la pioche juste après : l'entretien suivant révèle donc une **nouvelle** carte. Les $r$ premiers entretiens révèlent les $r$ premières cartes de la bibliothèque, et :

$$P(\text{Delver retourné en au plus } r \text{ entretiens}) = 1 - \frac{\binom{\ell - I}{r}}{\binom{\ell}{r}}.$$

C'est la loi hypergéométrique (Feller, 1968) appliquée à « au moins un succès en $r$ tirages ». La formule est élémentaire ; nous l'avons vérifiée par Monte Carlo.

**Domaine de validité.** La formule suppose qu'aucune carte ne regarde ni ne change le dessus de la bibliothèque. Brainstorm, Ponder et Preordain changent la loi : ils permettent de **choisir** la carte du dessus parmi plusieurs, ce qui augmente la probabilité de retourner Delver. Une fetchland remélange la bibliothèque, ce qui rend une nouvelle chance quand le dessus connu est mauvais. Ces cartes sont donc aussi des **pourvoyeurs** de l'objectif « retourner Delver », et c'est ce que la mesure doit capter.

**Prédiction testable :** dans un deck sans manipulation du dessus, la fréquence de retournement observée en simulation suit la formule. Dans Izzet Delver, avec ses cantrips, elle est plus élevée, et l'écart mesure la valeur des cantrips pour cet objectif.

**Protocole :** simuler des parties d'Izzet Delver et d'une variante où les cantrips sont remplacés par des cartes vierges (18.1) ; comparer la fréquence de retournement à la formule, avec intervalles par bootstrap.

**Statut :** à mesurer.

**Dans le code :** `factors.stat_measure` calcule la probabilité qu'une carte du dessus satisfasse le filtre (`pTrue`), avec l'approximation d'un tirage avec remise. La formule ci-dessus en est la version sans remise et sur plusieurs entretiens.

**Liens :** parents ← 2.3, 6.1, 8.1 ; enfants → 8.3, 8.6, 6.3.

---

### 8.3 Le delirium : au moins k types parmi tous

**En bref.** La probabilité d'avoir le delirium se calcule exactement. Une créature-artefact, qui compte pour deux types, l'accélère nettement.

**Nature :** théorème (calcul exact), notre dérivation.

**Énoncé (joueur) :** si je mets $n$ cartes de mon deck au cimetière, quelle est la probabilité d'y avoir au moins quatre types différents ? Et que change une créature-artefact, qui compte pour deux types ?

**Modèle local.** Le chapitre 3.4 a donné la formule pour « **tous** les types d'un ensemble sont présents ». On la généralise ici à « **au moins $k$** types parmi tous », avec des cartes à plusieurs types.

*Notations.*

- $T$ est l'ensemble des types de cartes possibles. Les types qui comptent sont artefact, bataille, créature, enchantement, éphémère, tribal (*kindred*), terrain, planeswalker et rituel ; les supertypes et les sous-types ne comptent pas.
- Chaque carte $c$ du deck porte un ensemble de types $\tau(c) \subseteq T$. Une créature-artefact a $\tau(c) = \{\text{artefact}, \text{créature}\}$.
- On met au cimetière $n$ cartes tirées **sans remise** parmi les $N$ cartes du deck. On note $P_n$ l'ensemble des types présents.
- Pour un ensemble de types $V \subseteq T$, on note $N(V)$ le nombre de cartes du deck **dont tous les types sont dans** $V$ :

$$N(V) = \#\{c \in D : \tau(c) \subseteq V\}.$$

*Étape 1 : les types présents sont inclus dans $V$.* Cela arrive si et seulement si chaque carte tirée a tous ses types dans $V$. Les cartes tirées sont donc toutes parmi les $N(V)$ :

$$P(P_n \subseteq V) = \frac{\binom{N(V)}{n}}{\binom{N}{n}}.$$

*Étape 2 : les types présents sont exactement $U$.* On inverse la relation précédente sur le treillis des parties de $U$ (inversion de Möbius ; Rota, 1964) :

$$P(P_n = U) = \sum_{V \subseteq U} (-1)^{|U| - |V|} \, \frac{\binom{N(V)}{n}}{\binom{N}{n}}.$$

*Étape 3 : au moins $k$ types.* On somme sur les ensembles assez grands :

$$P(|P_n| \ge k) = \sum_{U \subseteq T,\ |U| \ge k} \ \sum_{V \subseteq U} (-1)^{|U| - |V|} \, \frac{\binom{N(V)}{n}}{\binom{N}{n}}.$$

**Une écriture équivalente : « au moins $k$ événements parmi $m$ ».** Notons $E_t$ l'événement « le type $t$ est présent ». La formule classique de la probabilité qu'au moins $k$ événements parmi $m$ se produisent (Feller, 1968, chapitre IV) donne :

$$P(|P_n| \ge k) = \sum_{j = k}^{m} (-1)^{j - k} \binom{j - 1}{k - 1} S_j,$$

où $S_j$ est la somme, sur les ensembles $J$ de $j$ types, de $P(J \subseteq P_n)$. Chacun de ces termes est la formule de 3.4 :

$$P(J \subseteq P_n) = \sum_{S \subseteq J} (-1)^{|S|} \, \frac{\binom{N - N_S}{n}}{\binom{N}{n}},$$

où $N_S$ compte les cartes qui portent **au moins un** type de $S$.

**Pourquoi les cartes à plusieurs types ne posent pas de problème.** Les deux écritures ne comptent jamais les cartes « par type » : elles comptent les cartes dont **l'ensemble** des types est inclus dans $V$ (première écriture) ou touche $S$ (seconde). Une créature-artefact est une seule carte, qui fait apparaître deux types d'un coup. C'est ce qui rend ces cartes précieuses pour le delirium.

**Les types déjà assurés.** Le cimetière n'est pas un tirage au hasard : une fetchland sacrifiée y met un terrain **à coup sûr**. Si un ensemble de types $G_0$ est déjà présent, on applique la même formule avec $k' = k - |G_0|$ types à trouver parmi $T \setminus G_0$, et en comptant dans $N(V)$ les cartes dont les types sont dans $V \cup G_0$ : une carte qui n'apporte que des types déjà présents compte comme un tirage « sans nouveau type ».

**Le coût de calcul.** Les sommes portent sur les parties de $T$. Seuls les types **présents dans le deck** comptent, soit en pratique 5 à 7 types : quelques centaines de termes au plus.

**Statut de la formule.** Nous n'avons pas trouvé cette formule publiée pour le tirage sans remise de cartes à plusieurs types ; c'est **notre dérivation**, assemblée à partir de résultats classiques (l'inversion de Möbius et la formule de Feller). Nous l'avons vérifiée de trois façons sur un deck de 60 cartes à sept classes de types, dont des cartes à deux types : les deux écritures donnent la même valeur, une énumération exacte de toutes les compositions de main la retrouve, et une simulation de Monte Carlo concorde dans sa marge d'erreur.

**Exemple chiffré.** Un deck de 60 cartes contient 18 terrains, 10 créatures, 22 éphémères et 10 rituels, chaque carte d'un seul type. On met $n$ cartes au hasard au cimetière. La seconde colonne remplace deux éphémères par deux artefacts :

| Cartes au cimetière $n$ | Delirium (4 types) | Avec 2 artefacts |
|---|---|---|
| 5 | 20,3 % | 27,8 % |
| 6 | 33,2 % | 43,0 % |
| 7 | 45,2 % | 56,1 % |
| 8 | 55,6 % | 66,5 % |
| 10 | 71,5 % | 81,0 % |

Deux leçons. D'abord, le delirium est **lent** à obtenir au hasard : avec quatre types possibles, il faut les quatre, et le plus rare (ici les rituels ou les créatures) fait la loi. Ensuite, **deux cartes d'un cinquième type** valent environ dix points de probabilité, parce qu'elles donnent une seconde façon d'atteindre quatre types. C'est la logique d'une **inclusion-exclusion** : on gagne beaucoup à ajouter des chemins vers le seuil.

**Domaine de validité :** un tirage uniforme sans remise de $n$ cartes, par exemple une meule. Dans une vraie partie, le cimetière se remplit par des choix (la fetchland, le cantrip résolu, la carte défaussée), et $n$ est lui-même aléatoire. On compose alors : $P(\text{delirium au tour } t) = \sum_n P(n_t = n) \cdot P(|P_n| \ge 4 \mid \text{types assurés})$, en séparant les cartes choisies (types assurés) des cartes tirées au hasard. Ce calcul ne vaut que si $x_g$ est monotone (8.2) : delve le casse (8.6).

**Prédiction testable :** dans un deck qui remplit son cimetière par meule, la fréquence simulée du delirium après $n$ cartes meulées suit la formule. Dans Izzet Delver, la probabilité du delirium au tour 3 est plus élevée que la formule appliquée au nombre moyen de cartes au cimetière, parce que les cartes choisies (fetchlands, Mishra's Bauble, cantrips) assurent des types.

**Protocole :** simulation de meules sur des listes réelles et comparaison à la formule ; puis parties d'Izzet Delver, avec la fréquence du delirium par tour et un bootstrap.

**Statut :** formule vérifiée par énumération et Monte Carlo ; les prédictions sur les parties sont à mesurer.

**Dans le code :** `factors.py` lit la statistique `distinctCardTypes` dans l'IR et ses pourvoyeurs par `stat_feeders` ; la formule exacte est à brancher dans `stat_measure`.

**Liens :** parents ← 3.4, 8.1, 8.2 ; enfants → 8.6, 18.2.

---

### 8.4 La valeur d'un objectif : le gain de W quand on l'atteint

**En bref.** Un objectif vaut ce qu'il rapporte en probabilité de victoire, et cette valeur baisse vite avec le tour où on l'atteint. Elle peut aussi être presque nulle : quand le deck n'a pas de carte pour lire l'objectif, ou quand l'effet ne change pas le tour où la partie se finit.

**Nature :** définition, un théorème (une borne, notre dérivation), puis une hypothèse.

**Énoncé (joueur) :** avoir le delirium au tour 2, c'est énorme ; l'avoir au tour 9, ça change peu. Un Delver retourné au tour 2 gagne des parties ; retourné quand l'adversaire a stabilisé, beaucoup moins.

**Modèle local.** La valeur d'un objectif $g$ dans l'état $s$ est le prix fictif (5.2) de son indicatrice : ce que rapporte le fait de l'atteindre, toutes choses égales par ailleurs.

$$V_g(s) = W\big(s \mid \mathbb{1}_g = 1\big) - W\big(s \mid \mathbb{1}_g = 0\big).$$

L'état « avec » et l'état « sans » ne diffèrent que par ce qui fait l'objectif : une carte de plus au cimetière d'un nouveau type, un Delver retourné ou non. C'est une **intervention**, au sens de 17.2, et non une comparaison entre les parties où l'objectif a été atteint et celles où il ne l'a pas été. Cette dernière comparaison mélange l'effet de l'objectif avec tout ce qui permet de l'atteindre (une bonne main, un adversaire lent) : elle est corrélationnelle.

**La valeur dépend du moment.** Notons $V_g(t)$ la valeur moyenne d'atteindre $g$ au tour $t$. La contribution d'un objectif à la valeur d'un deck est alors :

$$\sum_t P(H_g = t) \cdot V_g(t).$$

Elle combine la probabilité d'atteindre l'objectif **à temps** (8.2, 8.3) et ce qu'il vaut **à ce moment-là**. C'est l'analogue, pour un objectif, de l'évolution des prix dans le temps de 5.4 (Dorfman, 1969).

**Tous les objectifs ne valent pas d'être poursuivis.** Atteindre un objectif ne rapporte rien en soi : il rapporte ce que font les cartes qui le **lisent**. Cette valeur peut être presque nulle, pour deux raisons :

- **le deck ou la partie n'a personne pour le lire** : le delirium ne sert à rien si aucune Dragon's Rage Channeler n'est en jeu ni en main ;
- **l'effet ne change pas l'issue** : l'objectif fait quelque chose, mais la partie se finit au même tour avec ou sans lui.

On appelle **lecteur** d'un objectif $g$ une carte dont une capacité vérifie le seuil de $g$ : Dragon's Rage Channeler pour le delirium, Cori-Steel Cutter pour le second sort.

**Théorème (une borne par les lecteurs).** On fixe une politique $\pi$, la même façon de jouer depuis les deux états de la définition. Notons $R$ l'événement « une capacité d'un lecteur de $g$ vérifie le seuil avant la fin de la partie ». Alors

$$\big|V_g(s)\big| \le P^{\pi}(R \mid s),$$

où :

- $V_g(s)$ est la valeur de l'objectif $g$ dans l'état $s$, définie plus haut ;
- $\pi$ est la politique, la règle qui choisit les coups dans les deux parties ;
- $R$ est l'événement défini ci-dessus ;
- $P^{\pi}(R \mid s)$ est la probabilité de $R$ quand on joue $\pi$ depuis l'état $s$.

*Preuve.* On joue les deux parties, avec et sans l'objectif, avec les mêmes mélanges et la même politique (les nombres aléatoires communs de 5.2). Tant qu'aucun lecteur ne vérifie le seuil, rien dans les règles ne distingue les deux états : les deux parties sont identiques coup pour coup. Si $R$ n'arrive pas, elles finissent donc de la même façon. La différence de $W$ ne peut venir que des parties où $R$ arrive, et elle y vaut au plus 1. $\square$

**Exemple : la raison du deck.** Le delirium n'a de valeur que si une Dragon's Rage Channeler est là pour le lire. Probabilité d'en avoir vu au moins une parmi les $n$ premières cartes d'un deck de 60 (hypergéométrique, 6.1) :

| Copies de la carte | 7 cartes (main de départ) | 8 cartes | 9 cartes | 10 cartes |
|---|---|---|---|---|
| 1 | 11,7 % | 13,3 % | 15,0 % | 16,7 % |
| 2 | 22,1 % | 25,1 % | 28,0 % | 30,8 % |
| 4 | 39,9 % | 44,5 % | 48,8 % | 52,8 % |

Avec une seule copie, l'objectif ne sert à rien dans plus de 83 % des parties à la dixième carte vue. Le poursuivre à ce moment, en choisissant une fetch plutôt qu'un autre terrain par exemple, a alors un coût certain pour un gain rare. Le calcul se refait pour chaque deck : le même objectif vaut beaucoup dans une liste à quatre lecteurs, et presque rien dans une liste à un seul.

**Exemple : la raison du contexte.** Delver est en jeu et attaque à chaque tour ; aucun bloqueur (niveau 1). Le reste du deck inflige $f$ dégâts par tour, et il reste $L$ points de vie à l'adversaire. Retourné, Delver fait 3 dégâts au lieu de 1. Avec l'horloge de 2.6, on compte les attaques nécessaires, $\lceil L/(f+1) \rceil$ sans le retournement et $\lceil L/(f+3) \rceil$ avec :

| Autres dégâts par tour $f$ | $L = 4$ | $L = 8$ | $L = 12$ | $L = 20$ |
|---|---|---|---|---|
| 0 | 4 → 2 | 8 → 3 | 12 → 4 | 20 → 7 |
| 2 | 2 → 1 | 3 → 2 | 4 → 3 | 7 → 4 |
| 6 | 1 → 1 | 2 → 1 | 2 → 2 | 3 → 3 |

Quand Delver porte seul la partie ($f = 0$), le retournement fait gagner jusqu'à 13 tours. Dans un deck qui fait déjà 6 dégâts par tour, il ne fait gagner aucun tour dans trois cas sur quatre. L'effet est réel, mais il n'est pas **déterminant** : la partie se finit au même tour. C'est le **dépassement de dégâts** qu'étudiera 11.2 : les points en trop sont perdus.

**Lecture (joueur).** Avant de payer pour un objectif (une carte gardée, un ordre de jeu moins bon, un tour plus lent), il faut se demander qui va le lire et si cela changera le tour où la partie se finit. Les deux questions se calculent.

**Domaine de validité :** la définition suppose qu'on peut construire les deux états appariés. C'est facile pour un stock (ajouter ou retirer une carte au cimetière) et pour un état de permanent (Delver retourné ou non). C'est plus délicat pour un événement comme le second sort, dont on compare alors deux tours qui ne diffèrent que par ce sort.

**Prédiction testable :** $V_g(t)$ décroît avec $t$ pour les objectifs d'un deck agressif (Delver retourné, delirium de Dragon's Rage Channeler), parce que leur effet passe par l'horloge (chapitre 11), qui compte d'autant plus qu'il reste de tours.

**Protocole :** parties appariées depuis des états échantillonnés à chaque tour $t$, avec et sans l'objectif, nombres aléatoires communs (5.2) et bootstrap ; on trace $\hat V_g(t)$.

**Statut :** à mesurer.

**Liens :** parents ← 5.2, 8.1 ; enfants → 8.5 (le potentiel), 18.2, 21.

---

### 8.5 Récompenser un objectif sans fausser le jeu : sous-buts, options et potentiel

**En bref.** Récompenser un sous-but peut détourner un joueur (ou un agent) du vrai but. Une seule forme de récompense est sans danger : celle qui dérive d'un potentiel.

**Nature :** théorème cité, avec sa preuve courte, et une conséquence pour les agents.

**Énoncé (joueur) :** je joue pour retourner Delver parce que ça m'aide à gagner, pas pour le plaisir de le retourner. Si un jour retourner Delver me faisait perdre, je ne le ferais pas.

**Le cadre scientifique : les sous-buts et les options.** En apprentissage par renforcement, une **option** est une politique temporellement étendue : un sous-plan avec ses conditions de départ, sa politique et sa condition d'arrêt (Sutton, Precup et Singh, 1999). Un objectif secondaire définit naturellement une option : « jouer pour atteindre $g$ », qui s'arrête quand $\mathbb{1}_g = 1$. Planifier avec des options, c'est raisonner sur des **sauts** d'un objectif à l'autre plutôt que coup par coup, ce que fait un joueur qui pense « d'abord le delirium, puis l'attaque ».

**Le danger : une récompense de sous-but peut détourner l'agent.** Si l'on donne une récompense à un agent chaque fois qu'il atteint un objectif, il peut apprendre à poursuivre l'objectif pour lui-même. Ng, Harada et Russell (1999) montrent qu'une récompense ajoutée mal construite change la politique optimale, par exemple en créant des cycles qui rapportent sans avancer vers le but. En Magic, récompenser « chaque sort lancé » pousserait à lancer des sorts inutiles ; récompenser « atteindre le delirium » sans pénaliser sa perte pousserait à le perdre pour le regagner.

**Le théorème du façonnage par potentiel (Ng, Harada et Russell, 1999).** Soit $\Phi$ une fonction des états, appelée **potentiel**. On ajoute à la récompense de chaque transition $s \to s'$ le terme

$$F(s, s') = \gamma\,\Phi(s') - \Phi(s),$$

où $\gamma$ est le facteur d'actualisation. Alors la politique optimale est la même avec et sans $F$. Ng, Harada et Russell montrent aussi la réciproque : pour un terme ajouté qui n'a pas cette forme, il existe des problèmes où il change la politique optimale.

*Preuve dans notre cas.* Une partie de Magic est épisodique et l'utilité est la victoire (0.4), donc $\gamma = 1$ et la récompense n'arrive qu'à la fin. On pose $\Phi = 0$ sur les états terminaux. Le long d'une partie $s_0, s_1, \dots, s_T$, la somme des termes ajoutés est télescopique :

$$\sum_{t=0}^{T-1} \big(\Phi(s_{t+1}) - \Phi(s_t)\big) = \Phi(s_T) - \Phi(s_0) = -\Phi(s_0).$$

Elle ne dépend que de l'état de départ, pas des coups joués. Toutes les politiques voient leur valeur décalée de la même constante, donc leur classement ne change pas. $\square$

**Le cas à deux joueurs.** Devlin et Kudenko (2011) étendent le résultat aux systèmes multi-agents : un façonnage par potentiel ne change pas les **équilibres de Nash** du jeu stochastique sous-jacent. Ils notent aussi qu'il change la dynamique de l'apprentissage, et donc l'équilibre vers lequel l'apprentissage converge quand il y en a plusieurs.

**Le potentiel naturel : la valeur des objectifs.** On construit le potentiel à partir des valeurs de 8.4 :

$$\Phi(s) = \sum_g \hat V_g \cdot \mathbb{1}_g(s).$$

Atteindre le delirium rapporte $\hat V_{\text{delirium}}$ ; le **perdre**, par delve ou par un exil du cimetière, coûte la même somme. Il n'y a donc rien à gagner à le perdre puis le regagner. Ng, Harada et Russell suggèrent comme choix naturel de potentiel la valeur optimale elle-même. Chez nous, ce serait $W$ : le potentiel par objectifs en est une approximation **linéaire et lisible**, qui dit à l'agent ce qui compte et pourquoi.

**Conséquence pour les agents.** On peut donner à un agent des récompenses d'objectifs secondaires, qui accélèrent l'apprentissage et rendent ses choix explicables, **sans changer ce qui est optimal**, à condition que ces récompenses dérivent d'un potentiel. C'est la justification formelle des statistiques suivies et des poids des playbooks.

**Domaine de validité :** l'invariance porte sur la politique **optimale**. Un agent qui n'apprend pas jusqu'au bout, ou qui cherche dans un arbre tronqué, est influencé par le potentiel : c'est l'intérêt (il guide la recherche) et le risque (un mauvais potentiel ralentit). Le théorème suppose aussi que l'agent observe les quantités dont dépend $\Phi$ ; en information cachée, on prend un potentiel des observations.

**Prédiction testable :** un agent avec un potentiel d'objectifs atteint au moins le même taux de victoire qu'un agent sans potentiel, après assez d'entraînement ou de recherche, et l'atteint plus vite. Un agent avec une récompense d'objectif **non** potentielle (un bonus à chaque atteinte, sans pénalité de perte) a un taux de victoire plus faible dans les decks où l'objectif peut se perdre et se regagner.

**Protocole :** trois agents identiques sauf la récompense (aucune ; potentiel ; bonus non potentiel), même budget, parties appariées sur les mêmes mélanges, taux de victoire par tranche d'entraînement, bootstrap.

**Statut :** à mesurer.

**Dans le code :** les playbooks compilés par deck portent les statistiques suivies et leurs poids ; la forme potentielle (la différence de $\Phi$ entre deux états) est la façon de les utiliser comme récompense.

**Liens :** parents ← 0.4, 5.2, 8.4 ; enfants → 10 (les lignes comme options), 21 (l'évaluation).

---

### 8.6 Les objectifs qui entrent en conflit

**En bref.** Deux objectifs entrent en conflit quand l'un remplit un stock que l'autre vide, comme le delirium et le delve de Murktide.

**Nature :** définition, un théorème simple, puis une hypothèse.

**Énoncé (joueur) :** avec Murktide Regent et Dragon's Rage Channeler dans le même deck, chaque carte que j'exile par delve peut me faire perdre le delirium. Je dois choisir quoi exiler, ou attendre.

**Modèle local.** Deux objectifs sont **en conflit** quand ils consomment ou lisent la même place du réseau de Petri (5.1) dans des sens opposés : l'un a besoin que le stock reste plein, l'autre le vide. Dans le vocabulaire des réseaux de Petri, deux transitions qui partagent une place d'entrée sont en **conflit structurel** : tirer l'une peut retirer à l'autre le jeton dont elle a besoin (Murata, 1989).

| Objectif A | Objectif B | Place partagée |
|---|---|---|
| delirium (garder 4 types au cimetière) | delve de Murktide Regent (exiler du cimetière) | mon cimetière |
| Barrowgoyf grand (types dans tous les cimetières) | exiler le cimetière adverse | les cimetières |
| Moonshadow (des cartes de permanent vont au cimetière) | garder ses terrains en jeu | le champ de bataille et le cimetière |
| un second sort dans le tour (Cori-Steel Cutter) | garder du mana pour un contresort | le bassin de mana du tour |

**Théorème (combien peut-on exiler sans perdre le delirium).** Soit un cimetière de $n$ cartes, dont les types couvrent au moins 4 types. Notons $m^\star$ le plus petit nombre de cartes du cimetière dont les types couvrent au moins 4 types. Alors on peut exiler au plus $n - m^\star$ cartes en gardant le delirium, et ce maximum est atteint.

*Preuve.* Après l'exil, les cartes restantes doivent couvrir 4 types, donc il en reste au moins $m^\star$. On atteint le maximum en gardant un ensemble de $m^\star$ cartes qui couvre 4 types et en exilant les autres. $\square$

$m^\star$ vaut au plus 4, et moins quand le cimetière contient des cartes à plusieurs types : une créature-artefact et une terre-artefact couvrent trois types avec deux cartes. Le calcul de $m^\star$ est un petit **problème de couverture d'ensemble**, trivial ici puisqu'il y a au plus neuf types.

**L'arbitrage.** Le théorème dit **ce qui est possible**, pas ce qui est bon. Exiler une carte de plus rend Murktide plus gros ou moins cher, mais peut coûter le delirium. Le bon choix maximise $W$, pas un objectif. Avec le potentiel de 8.5, l'arbitrage s'écrit simplement : on compare le gain de valeur de l'exil supplémentaire au coût $\hat V_{\text{delirium}}$ de la perte du seuil. Les deux objectifs sont exprimés dans la même unité, ce qui est le rôle du numéraire (17.3).

**Domaine de validité :** les conflits sur une même place. Deux objectifs peuvent aussi entrer en conflit par le **temps** (deux plans qui demandent le même tour) ou par le **mana** ; ce sont des conflits sur des droits périssables (2.1), qui relèvent du chapitre 11.

**Prédiction testable :** un agent qui suit les deux objectifs avec le potentiel de 8.5 exile d'abord les cartes dont le type est en double au cimetière, et garde le delirium plus souvent qu'un agent qui exile au hasard ; son taux de victoire est plus élevé dans Izzet Delver avec Murktide et Dragon's Rage Channeler.

**Protocole :** deux politiques de delve (au hasard parmi les choix légaux ; en préservant les types tant que la valeur ne dit pas le contraire), parties appariées, fréquence du delirium après un delve et taux de victoire, bootstrap.

**Statut :** à mesurer.

**Dans le code :** `factors._from_graveyard_feeders` repère les cartes qui retirent des cartes de mon cimetière (delve, lancer depuis le cimetière, coûts d'exil). Croisées avec les cartes qui lisent le cimetière (`distinctCardTypes`), elles donnent les paires d'objectifs en conflit.

**Liens :** parents ← 5.1, 8.3, 8.5 ; enfants → 18.3 (l'anti-synergie), 9, 10.

---

## Ce qui existe

- **Les sous-buts et les options** sont des notions établies de l'apprentissage par renforcement (Sutton, Precup et Singh, 1999), ainsi que le façonnage de récompense par potentiel (Ng, Harada et Russell, 1999). Ces travaux disent comment un agent peut poursuivre un objectif intermédiaire sans perdre de vue le vrai but.
- **La probabilité d'au moins $k$ événements parmi plusieurs**, qui donne le delirium, est un classique de la combinatoire (Feller, 1968, chapitre IV). La formule pour un tirage sans remise de types de cartes, avec des cartes à plusieurs types, est notre dérivation.
- **Chez les joueurs,** l'idée de compter les types pour le delirium ou la « densité » de cartes qui remplissent le cimetière est courante, mais presque toujours estimée à la main.

## Ce qui casse au niveau suivant

Atteindre le delirium seul contre un poisson rouge ne dit pas ce qu'il vaut contre un adversaire qui exile ton cimetière, tue ta créature retournée ou te force à jouer autrement. La **valeur** d'un objectif (8.4) dépend de l'adversaire et de la course (niveaux 2 et 3). Et poursuivre un objectif peut coûter du temps qu'un adversaire rapide ne te laisse pas.

## À ta table

1. **Un objectif secondaire n'est pas un but en soi.** Il vaut ce qu'il déclenche. Retourner Delver vaut la différence entre une 1/1 et une 3/2 volante, pas plus. Et cette différence peut être nulle : sans carte pour lire l'objectif, ou quand la partie se finit au même tour avec ou sans lui (8.4), ne paie rien pour l'atteindre.
2. **Compte les chemins vers ton seuil.** Pour le delirium, chaque type supplémentaire dans le deck ajoute une façon d'atteindre quatre types ; deux artefacts ou deux enchantements peuvent valoir dix points de probabilité.
3. **Méfie-toi des cartes qui défont ton objectif.** Un delve qui exile ton seul rituel du cimetière peut te coûter le delirium (8.6) : choisis ce que tu exiles.

## Références du chapitre

Apprentissage par renforcement :
- Sutton, R. S., Precup, D., & Singh, S. (1999). *Between MDPs and semi-MDPs: A framework for temporal abstraction in reinforcement learning*. Artificial Intelligence 112(1–2), 181–211.
- Ng, A. Y., Harada, D., & Russell, S. J. (1999). *Policy invariance under reward transformations: Theory and application to reward shaping*. Proceedings of the 16th International Conference on Machine Learning (ICML 1999), 278–287. Morgan Kaufmann.
- Devlin, S., & Kudenko, D. (2011). *Theoretical considerations of potential-based reward shaping for multi-agent systems*. Proceedings of the 10th International Conference on Autonomous Agents and Multiagent Systems (AAMAS 2011), 225–232.
- Sutton, R. S., & Barto, A. G. (2018). *Reinforcement Learning: An Introduction* (2nd ed.). MIT Press.

Probabilités et combinatoire :
- Feller, W. (1968). *An Introduction to Probability Theory and Its Applications*, Vol. 1 (3rd ed.). Wiley. Chapitre IV : la réalisation simultanée d'événements, dont la probabilité qu'au moins $k$ événements se produisent.
- Rota, G.-C. (1964). *On the foundations of combinatorial theory I. Theory of Möbius functions*. Zeitschrift für Wahrscheinlichkeitstheorie und verwandte Gebiete 2, 340–368.
- Kemeny, J. G., & Snell, J. L. (1960). *Finite Markov Chains*. Van Nostrand.

Réseaux de Petri et prix :
- Murata, T. (1989). *Petri nets: Properties, analysis and applications*. Proceedings of the IEEE 77(4), 541–580.
- Dorfman, R. (1969). *An economic interpretation of optimal control theory*. American Economic Review 59(5), 817–831.
