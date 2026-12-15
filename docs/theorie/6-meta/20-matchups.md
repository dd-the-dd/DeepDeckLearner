# 20. Les matchups et le méta

Jeudi soir, veille du tournoi du magasin. La semaine dernière, presque la moitié de la salle jouait Midrange, et c'est un deck aggro qui a gagné. Que faut-il apporter demain ? Le deck le plus fort ? Il n'existe pas : il y a le deck le plus fort **contre ce que les autres vont jouer**, et les autres se posent la même question que toi. Ce chapitre regarde d'abord les matchups de l'intérieur : ce que chaque plan doit compter, le rendement des échanges, le déni de ressources, la saturation de menaces. Puis il monte d'un niveau, au **méta** : la population des decks joués, vue comme un jeu matriciel dont on calcule l'équilibre, puis comme une dynamique qui tourne en rond, à la manière de pierre-feuille-ciseaux. Il finit par ce qui rend le méta difficile à mesurer : des données biaisées, et une cible qui bouge.

> **Le niveau 5 : le méta.** Jusqu'ici, on étudiait **une** partie, entre deux decks connus. Le niveau 5 monte d'un cran : on regarde une **population** de decks, qui change de semaine en semaine. On garde, à l'intérieur de chaque partie, tout ce qui précède (interaction, information cachée), mais on le résume par un seul nombre, la probabilité qu'un deck batte un autre. On ajoute :
>
> - **H41, une population de decks.** Chaque joueur choisit un deck parmi $D_1, \dots, D_m$ avant le tournoi, sans savoir qui il affrontera. La liste adverse n'est plus connue (on retire H38) : on connaît seulement la part $q_k$ de chaque deck dans la salle.
> - **H42, une matrice fixe.** La probabilité $A_{jk}$ que $D_j$ batte $D_k$ ne dépend que des deux decks, pas des joueurs ni de la date. Elle résume les politiques en vigueur.
> - **H43, une partie unique sans nulle.** $A_{jk} + A_{kj} = 1$ : le jeu est à somme constante.
> - **H44, des joueurs qui imitent.** D'une semaine à l'autre, la part d'un deck croît avec son avance sur la moyenne (20.6).
>
> **Les outils** sont ceux des jeux matriciels (meilleure réponse, équilibre de Nash, programmation linéaire) et des jeux évolutionnaires (dynamique du réplicateur, jeu fictif). **Ce qui devient difficile, pour la statistique :** la matrice $A$ n'est jamais connue, elle est **estimée**, et trois choses faussent l'estimation (20.7). Le méta n'est pas **stationnaire** : le taux de victoire d'un deck change quand la salle change, même si ses cartes ne changent pas. Les **échantillons sont biaisés** : les données publiques viennent de joueurs volontaires, plus forts que la moyenne. Et les données mélangent des **joueurs de niveaux différents**, qui ne choisissent pas leur deck au hasard.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| le rendement d'un échange (2 contre 1, 1 contre 1) | la somme des ressources nettes pondérées par les prix fictifs | économie, optimisation | 5.2, 5.4 |
| l'absence de taux de change carte contre tempo | des prix relatifs qui dépendent de l'état | économie | 5.4 ; Wizards of the Coast (2014) |
| le terrain manqué, Wasteland | un seuil sur un stock périssable ; le prix d'une unité au seuil | probabilités | 2.1, 6.1 ; Feller (1968) |
| la saturation de menaces | une comparaison de tirages hypergéométriques, une loi des grands nombres | probabilités | Feller (1968) |
| le méta | un jeu matriciel symétrique à somme constante ; l'analyse empirique de jeux | théorie des jeux | von Neumann (1928) ; Nash (1950) ; Wellman (2006) |
| le choix du deck pour un tournoi | la meilleure réponse à une distribution d'adversaires | théorie des jeux | HSReplay (2020) ; Ramos et Soria (2026, prépublication) |
| l'évolution du méta, semaine après semaine | la dynamique du réplicateur ; le jeu fictif | jeux évolutionnaires | Taylor et Jonker (1978) ; Hofbauer et Sigmund (1998) ; Brown (1951) |
| le triangle aggro, contrôle, combo | un cycle pierre-feuille-ciseaux, une composante non transitive | jeux évolutionnaires | Sinervo et Lively (1996) ; Czarnecki et al. (2020) |
| « ce deck a 55 % sur 17Lands » | biais de sélection, confusion, paradoxe de Simpson | statistique, inférence causale | Heckman (1979) ; Simpson (1951) ; Pearl (2009) |
| « le méta a changé, mes stats ne valent plus rien » | non-stationnarité, dérive de concept | statistique, apprentissage automatique | Gama et al. (2014) |
| un équilibre calculé sur peu de parties | incertitude d'estimation, bootstrap | statistique | Efron (1979) |

---

### 20.1 Ce que deviennent les métriques dans chaque matchup

**En bref.** Ce qu'il faut compter dépend de l'adversaire : sa vie contre l'aggro, ses menaces contre le contrôle, ses réponses et les tours qui restent contre le combo. Le même deck change de tableau de bord d'un matchup à l'autre.

**Nature :** hypothèse.

**Énoncé (joueur) :** contre l'aggro, je compte mes points de vie ; contre le contrôle, je compte mes menaces ; contre le combo, je compte mes réponses et les tours qui restent. Ma métrique dépend de l'adversaire, pas seulement de mon deck.

**Modèle local.** Pour une métrique $m$ (12.4) et un matchup $(D^i, D^{-i})$, on note $\Delta_m W(D^i, D^{-i})$ son prix fictif moyen sur les états de ce matchup. L'hypothèse dit que le classement des métriques par prix change d'une colonne à l'autre du tableau suivant. Le tableau donne les métriques **prédites** comme dominantes pour le joueur de la ligne contre celui de la colonne :

| Je joue ↓ / contre → | Aggro | Tempo | Midrange | Contrôle | Combo |
|---|---|---|---|---|---|
| **Aggro** | l'horloge, qui commence (11.1) | l'horloge ; mes terrains contre le déni | l'horloge avant les bloqueurs | l'horloge et la saturation (20.2) | l'horloge : finir avant l'assemblage |
| **Tempo** | la vie, les bloqueurs, le rapport des taux | les terrains joués et détruits (20.4), le rapport des taux | le rapport des taux, les tours gagnés (11.4) | la saturation (20.2), le mana net | les réponses gratuites sur les pièces, les tours gagnés |
| **Midrange** | la vie, le tour de stabilisation | les cartes piochées, les terrains joués (20.4) | le rendement des échanges (20.3) | l'horloge (rôle de beatdown, 12.3) | la vitesse, les hosers (16.3) |
| **Contrôle** | la vie, le tour de stabilisation | les cartes piochées, les terrains joués (20.4) | l'avantage de cartes | l'avantage de cartes, la dernière menace | les réponses au bon moment (chapitre 19) |
| **Combo** | la vitesse d'assemblage | la résilience aux réponses gratuites | la vitesse d'assemblage | la résilience, la protection | la vitesse : qui assemble d'abord |

**Lecture.** Le tableau n'est pas symétrique. Un même plan change de métrique selon la colonne, et c'est le rôle relatif de 12.3 qui le dicte : le joueur qui perd la partie longue regarde l'horloge, celui qui la gagne regarde ses ressources nettes.

**Exemple : le même terrain n'a pas le même prix.** La métrique « terrains joués » vaut beaucoup plus pour un deck à 18 terrains que pour un deck à 24 : un Wasteland au tour 2 lui coûte en moyenne 0,88 tour productif sur les tours 3 à 6, contre 0,39 au deck à 24 terrains (calcul exact en 20.4). Contre un deck sans destruction de terrain, la même métrique ne vaut presque rien pour les deux. C'est la case « terrains joués » du tableau, chiffrée.

**Domaine de validité :** un tableau de prédictions, à valider case par case. Un deck réel mélange plusieurs archétypes (12.5), et sa ligne du tableau est un mélange des lignes.

**Prédiction testable :** pour chaque case, la métrique indiquée a le plus grand effet causal mesuré $\hat\Delta_m W$ parmi les métriques de 12.4.

**Protocole :** celui de 12.4, répété pour chaque paire d'archétypes représentés dans la base de decks.

**Statut :** à mesurer.

**Liens :** parents ← 12.2, 12.3, 12.4 ; enfants → 20.2, 20.3, 20.4, 21.

---

### 20.2 La saturation de menaces

**En bref.** Un deck de réponses ne gagne que s'il a plus de réponses que l'adversaire n'a de menaces et de protections. Un Force of Will compte presque comme une menace de plus.

**Nature :** théorème dans un modèle de comptage, puis une hypothèse.

**Énoncé (joueur) :** douze menaces à bas coût plus quatre Force of Will battent un deck de réponses : il ne peut pas tout tuer, et chaque Force of Will protège une menace comme s'il en était une de plus.

**Modèle local (le registre des menaces et des réponses).** On compte, sur les $n$ premières cartes vues par chaque joueur :

- $X$ le nombre de menaces du deck agressif ;
- $F$ le nombre de ses Force of Will (des protections) ;
- $Y$ le nombre de réponses du deck adverse.

Chaque réponse détruit une menace, sauf si une protection la contre. On dit que le deck agressif **sature** si une menace au moins survit.

**Théorème (la protection compte comme une menace).** Dans ce modèle, une menace au moins survit si et seulement si $X \ge 1$ et

$$X + F > Y.$$

*Preuve.* Les protections annulent $\min(F, Y)$ réponses ; il en reste $\max(0, Y - F)$, et chacune détruit une menace. Il reste une menace si $X > \max(0, Y - F)$, ce qui équivaut, pour $X \ge 1$, à $X > Y - F$. $\square$

Dans ce registre, **Force of Will compte comme une menace**, même s'il coûte deux cartes : ce qui compte n'est pas le nombre de cartes, mais le solde menaces contre réponses. Le 2 contre 1, mauvais en rendement de cartes (20.3), est ici sans importance, car la carte bleue exilée n'était pas une menace. Ce modèle de registre, la formule exacte ci-dessous et le théorème de densité sont notre dérivation.

**Le calcul exact.** Les deux decks sont mélangés indépendamment. $(X, F)$ suit une loi hypergéométrique multivariée sur le deck agressif, $Y$ une loi hypergéométrique sur l'autre (Feller, 1968) :

$$P(\text{saturation}) = \sum_{x \ge 1} \sum_{f} P(X = x, F = f)\, P(Y < x + f).$$

Exemple : decks de 60 cartes, le deck agressif avec 12 menaces et 4 Force of Will, chaque joueur voyant $n = 10$ cartes.

| Réponses adverses | 12 menaces + 4 FoW | 12 menaces seules | 16 menaces |
|---|---|---|---|
| 12 | 0,53 | 0,38 | 0,54 |
| 16 | 0,39 | 0,25 | 0,39 |
| 20 | 0,26 | 0,15 | 0,27 |

Ces valeurs sont le calcul exact du modèle, vérifié par Monte Carlo ; ce ne sont pas des mesures de parties. Elles montrent que 4 Force of Will valent presque 4 menaces de plus. L'écart restant vient de la condition $X \ge 1$ : une protection sans menace ne fait rien.

**Théorème (la densité décide à long terme).** Notons $\tau$, $\varphi$ et $\alpha$ les nombres de menaces, de protections et de réponses dans des decks de $N$ cartes. On fait grandir les decks à densités fixées ($\tau/N$, $\varphi/N$ et $\alpha/N$ constants) et le nombre de cartes vues $n$ avec eux. Alors $(X + F - Y)/n$ tend en probabilité vers $(\tau + \varphi - \alpha)/N$. Si $\tau + \varphi > \alpha$, la probabilité de saturation tend vers 1 ; si $\tau + \varphi < \alpha$, elle tend vers 0.

*Preuve.* Chaque proportion tirée sans remise converge vers la proportion du deck (loi des grands nombres pour les tirages hypergéométriques, dont la variance est bornée par celle des tirages binomiaux). La différence converge vers une constante non nulle, de signe fixé. $\square$

Le calcul exact le montre déjà sur de petits $n$ : avec 12 réponses, la saturation **monte** de 0,49 à 0,56 quand $n$ passe de 8 à 12 ; avec 20 réponses, elle **baisse** de 0,27 à 0,26. Une partie longue favorise donc le camp le plus dense. C'est la forme quantitative de l'énoncé : le deck de réponses ne gagne que s'il a plus de réponses que l'adversaire n'a de menaces et de protections, **et** s'il survit jusqu'à ce que la densité joue.

**Le modèle dynamique.** Le registre ignore le temps : une menace qui survit trois tours avant d'être tuée a infligé ses dégâts. Le modèle complet est une chaîne de Markov dont l'état contient les menaces en jeu, les réponses en main, le mana et la vie du joueur de contrôle. La saturation y devient une course (11.1) : les dégâts cumulés par les menaces non répondues contre le tour où la densité de réponses prend le dessus.

**Domaine de validité :** une réponse tue une menace, et une seule ; pas de destruction de masse (un Wrath change tout le registre) ; pas de contrainte de mana sur les réponses ; les deux joueurs voient le même nombre de cartes. Les pioches supplémentaires du deck de contrôle augmentent son $n$, ce qui l'aide si sa densité est la plus forte.

**Prédiction testable :** dans des parties réelles, le taux de victoire du deck agressif contre un deck de réponses croît avec la différence de densités $(\tau + \varphi - \alpha)/N$, et une protection a un effet mesuré proche de celui d'une menace de plus.

**Protocole :** varier le nombre de menaces, de Force of Will et de réponses dans deux decks de test ; parties appariées sur les mêmes mélanges ; régression du taux de victoire sur les densités, et comparaison de l'effet d'une protection à celui d'une menace.

**Statut :** théorèmes démontrés dans le modèle de comptage ; à mesurer dans le jeu réel.

**Liens :** parents ← 11.1, 12.2 ; enfants → 20.3, 15 (l'interaction), 7 (le mulligan).

---

### 20.3 Le rendement des échanges : un 2 contre 1 n'a pas de prix fixe

**En bref.** Donner deux cartes pour une peut être excellent ou mauvais : tout dépend de ce que valent, à ce moment et dans ce matchup, une carte, un mana et la menace arrêtée.

**Nature :** définition, puis un théorème.

**Énoncé (joueur) :** Force of Will est un 2 contre 1 : je donne deux cartes pour une. C'est un excellent échange contre une pièce de combo, et un mauvais contre un deck tempo dont chaque menace coûte une carte et un mana.

**Modèle local.** Un **échange** $a$ (un sort contre un sort, un blocage, une destruction) change les ressources nettes $N_R(a)$ des deux joueurs (5.4). On définit son **rendement** comme l'approximation au premier ordre de son effet sur la valeur :

$$r(a) = \sum_R \Delta_R W(s)\, N_R(a).$$

**Exemple : Force of Will contre une menace de coût $c$.** On le compare à la situation où la menace se résout. Force of Will coûte deux cartes (lui-même et la carte bleue exilée) et 0 mana ; la menace contrée a coûté à l'adversaire une carte et $c$ mana. Les ressources nettes de l'échange sont donc :

- $N_{\text{cartes}} = -2 + 1 = -1$ ;
- $N_{\text{mana}} = +c$ : le mana dépensé par l'adversaire pour rien, ce tour-ci ;
- l'effet sur l'horloge ou sur le plan adverse, noté $\Delta W_{\text{menace}}$ : la valeur que la menace aurait eue en se résolvant.

$$r(\text{FoW}) \approx -\Delta_{\text{carte}} W + c\, \Delta_{\text{mana}} W + \Delta W_{\text{menace}}.$$

**Théorème (le signe du rendement dépend du matchup).** Le rendement de Force of Will est positif si et seulement si

$$c\, \Delta_{\text{mana}} W + \Delta W_{\text{menace}} > \Delta_{\text{carte}} W.$$

Aucun des trois prix n'est fixe (5.4), donc le signe change d'un état à l'autre.

*Preuve.* C'est la condition $r > 0$, dans l'approximation linéaire de 5.2. $\square$

**Les deux cas extrêmes.**

- **Contre une pièce de combo**, $\Delta W_{\text{menace}}$ est presque la totalité de la partie : si la pièce se résout, l'adversaire gagne. Le terme domine et le 2 contre 1 est excellent.
- **Contre un deck tempo**, chaque menace coûte une carte et un mana ($c = 1$). Le mana adverse « perdu » vaut peu, car l'adversaire en a peu besoin ; $\Delta W_{\text{menace}}$ est celui d'une seule menace parmi douze (20.2) ; et la carte perdue compte, car le matchup se joue souvent à l'usure. Le rendement est faible, voire négatif.

**Pourquoi un même 1 contre 1 n'a pas non plus de prix fixe.** Comparons Force of Will à Counterspell (une carte, deux mana) sur la même menace. La différence entre les deux est $(-1 \text{ carte}, +2 \text{ mana})$, quel que soit $c$. Force of Will vaut mieux que Counterspell exactement quand $2\, \Delta_{\text{mana}} W > \Delta_{\text{carte}} W$, c'est-à-dire tôt dans la partie, ou quand on est engagé sur autre chose (le mana est rare), et pas en fin de partie (le mana abonde, les cartes manquent). C'est la raison formelle pour laquelle Force of Will est fort au tour 1 et faible au tour 10.

**Exemple : trois échanges, prix illustratifs.** Les prix fictifs sont choisis pour l'exemple, en points de probabilité de victoire : une carte vaut $\Delta_{\text{carte}} W = 6$ points ; un mana vaut 4 points tôt dans la partie et 1 point tard.

| Échange | Calcul | Rendement |
|---|---|---|
| Force of Will tôt sur une pièce de combo à 3 mana, qui gagnerait la partie à 50 points près | $-6 + 3 \times 4 + 50$ | **+56 points** |
| Force of Will tôt sur une menace de tempo à 1 mana, qui vaut 3 points | $-6 + 1 \times 4 + 3$ | **+1 point** |
| Force of Will plutôt que Counterspell, tôt | $2 \times 4 - 6$ | +2 points |
| Force of Will plutôt que Counterspell, tard | $2 \times 1 - 6$ | **−4 points** |

Le même 2 contre 1 vaut une partie contre le combo et presque rien contre le tempo ; et la même comparaison avec Counterspell change de signe entre le début et la fin de la partie.

**Domaine de validité :** l'approximation linéaire. Elle vaut pour des échanges petits devant l'état ; elle sous-estime les échanges qui changent le **rôle** (12.3), comme contrer la seule menace d'un deck de contrôle.

**Prédiction testable :** le rendement mesuré de Force of Will est élevé contre le combo et faible contre le tempo ; pour un même deck, il décroît avec le tour.

**Protocole :** parties appariées (5.2), avec et sans Force of Will en main, depuis des positions où l'adversaire lance une menace ; plusieurs matchups et plusieurs tours ; estimation de $\hat\Delta_{\text{carte}} W$ et $\hat\Delta_{\text{mana}} W$ dans les mêmes positions pour vérifier la condition du théorème.

**Statut :** théorème dans le modèle linéaire ; à mesurer.

**Dans le code :** `effect_graph/interaction.py` décrit chaque échange par la classe `Exchange` (cartes nettes, mana net). Sa méthode `factor` les combine avec un **taux fixe**, cartes plus la moitié du mana. Le théorème dit que ce taux devrait être le rapport des prix fictifs de l'état et du matchup : c'est un écart entre le code et la théorie.

**Liens :** parents ← 5.2, 5.4, 12.4, 20.2 ; enfants → 15 (l'interaction), 21.

---

### 20.4 Le déni de ressources : terrains joués, terrains détruits

**En bref.** Détruire un terrain ne fait mal que si l'adversaire en a juste assez. Le même Wasteland coûte plus du double à un deck à 18 terrains qu'à un deck à 24.

**Nature :** théorème dans un modèle à seuil, puis une hypothèse.

**Énoncé (joueur) :** contre le tempo, il faut piocher plus que lui, ne pas rater ses land drops, et lui détruire un terrain avec Wasteland quand il en a peu. Un deck à 18 terrains qui en perd un au tour 2 peut ne plus jamais lancer ses sorts à deux mana à temps.

**Modèle local.** Le droit de jouer un terrain expire à la fin du tour (2.1) : un terrain manqué est perdu pour toujours. Sans accélération, la production de mana $M_u$ au tour $u$ est le nombre de terrains joués (6.1). On simplifie en disant qu'un tour est **productif** si $M_u \ge k$, où $k$ est le coût des sorts dont le deck a besoin, par exemple $k = 2$ pour lancer une menace et garder une réponse.

**Théorème (le prix d'un terrain est la probabilité d'être au seuil).** Si un terrain de l'adversaire est détruit au tour $t$ et qu'il ne peut toujours jouer qu'un terrain par tour, alors $M'_u = M_u - 1$ pour tout $u > t$, et le nombre moyen de tours productifs perdus d'ici le tour $H$ vaut :

$$\mathbb{E}[\text{tours productifs perdus}] = \sum_{u = t+1}^{H} P(M_u = k).$$

*Preuve.* Jouer un terrain par tour au plus, depuis une main qui en contient un nombre fixé, donne $M_u = \min(u, \text{terrains vus en } u)$ ; détruire un terrain déjà joué retire 1 à ce minimum pour tous les tours suivants. Pour chaque tour, $\mathbf{1}[M_u \ge k] - \mathbf{1}[M_u - 1 \ge k] = \mathbf{1}[M_u = k]$. On somme les espérances. $\square$

C'est la même forme que le prix de la vie, $P(D = L)$ (11.3), et que le prix d'un point de vie dans une course déterministe (11.2) : **une unité de ressource ne vaut que si elle est au seuil**. Ce résultat est notre dérivation ; nous l'avons vérifié par Monte Carlo.

**Exemple calculé exactement.** Deck de 60 cartes, adversaire qui commence, Wasteland sur un de ses terrains au tour 2, seuil $k = 2$, horizon des tours 3 à 6. Les terrains vus au tour $u$ suivent la loi hypergéométrique (Feller, 1968), sur $6 + u$ cartes.

- Avec **18 terrains**, $\sum_{u=3}^{6} P(M_u = 2) \approx 0{,}88$ tour productif perdu en moyenne.
- Avec **24 terrains**, la même somme vaut environ $0{,}39$.

Le même Wasteland coûte donc plus du double au deck qui joue peu de terrains. C'est pourquoi détruire un terrain est fort contre un deck tempo à base de 18 terrains, et pourquoi, contre lui, la métrique d'un deck plus lent est de **jouer ses terrains et de piocher** : chaque terrain au-delà du seuil éloigne $M_u$ de $k$, et rend le déni inoffensif.

**Lien avec le tempo.** Un tour productif perdu retarde l'horloge du joueur qui le perd. Le prix de ce retard est la probabilité d'une course serrée, $P(T^{-i} < T^i \le T^{-i} + \delta)$ (11.4). Le déni de terrain est donc une action de tempo dont la valeur se calcule en deux étapes : tours productifs perdus, puis prix d'un tour.

**Domaine de validité :** un seuil unique $k$ ; en réalité un deck a des sorts de plusieurs coûts, et le seuil est une courbe. Le modèle ignore les terrains qui cherchent d'autres terrains (fetchlands) et les accélérations de mana (6.1), qui changent la loi de $M_u$ sans changer la forme du résultat.

**Prédiction testable :** la valeur mesurée d'une destruction de terrain au tour 2 croît avec $\sum_u P(M_u = k)$ du deck visé, calculé à partir de son nombre de terrains et de sa courbe.

**Protocole :** parties appariées avec et sans la destruction, sur les mêmes mélanges, contre des decks de 16 à 26 terrains ; comparaison de $\hat\Delta W$ à la somme théorique.

**Statut :** théorème démontré dans le modèle à seuil ; à mesurer dans le jeu réel.

**Dans le code :** `effect_graph/land_play.py` et `castability.py` donnent la loi de la production de mana ; `cuts.py` décrit les coupures (dont `DENY`) qu'une carte impose au deck adverse.

**Liens :** parents ← 2.1, 6.1, 11.3, 11.4 ; enfants → 15 (l'interaction), 7 (le mulligan).

---

### 20.5 Le méta est un jeu matriciel

**En bref.** On range les matchups dans un tableau. Contre une salle donnée, on choisit le deck qui gagne le plus en moyenne ; à l'équilibre, aucun deck ne gagne plus d'une partie sur deux, et un deck très joué peut ne pas y figurer du tout.

**Nature :** définition, puis un théorème.

**Énoncé (joueur) :** le meilleur deck n'existe pas. Il y a le meilleur deck **contre ce que les autres vont jouer**.

**Modèle local.** Soient $D_1, \dots, D_m$ les decks d'un format. On note $A_{jk}$ la probabilité que $D_j$ batte $D_k$ sous les politiques en vigueur (méthode, règle 2). Sans partie nulle, $A_{jk} + A_{kj} = 1$ : c'est un **jeu matriciel symétrique à somme constante** (von Neumann, 1928). Un joueur choisit un deck, ou une loi $p$ sur les decks, c'est-à-dire une **stratégie mixte**.

- Contre un méta $q$ (la part $q_k$ de chaque deck dans le tournoi), le taux de victoire attendu du deck $D_j$ est $(A q)_j$. Le **meilleur choix** est la **meilleure réponse** $\arg\max_j (A q)_j$.
- Un **équilibre de Nash** (Nash, 1950) est un méta $p^*$ contre lequel aucun deck ne fait mieux que les autres decks joués : $(A p^*)_j \le p^{*\top} A p^*$ pour tout $j$.

**Théorème (la valeur du méta est 1/2).** Dans un jeu symétrique à somme constante, $p^\top A p = 1/2$ pour toute stratégie $p$, et à l'équilibre aucun deck ne gagne plus de la moitié de ses parties contre $p^*$.

*Preuve.* On écrit $A = \tfrac12 J + B$, où $J$ est la matrice de uns et $B$ est antisymétrique, puisque $A_{jk} + A_{kj} = 1$. Alors $p^\top J p = 1$ et $p^\top B p = 0$ pour toute loi $p$. La condition d'équilibre donne $(A p^*)_j \le 1/2$. $\square$

**Lecture.**

- **Un deck dominé disparaît de l'équilibre**, même s'il est populaire. Ramos et Soria (2026, prépublication, non évaluée par les pairs) calculent, avec une preuve vérifiée par l'assistant Lean 4, l'équilibre d'un méta de 14 archétypes du Pokémon TCG. Le deck le plus joué, à 15,5 % du méta, y a un poids nul ; l'équilibre symétrique de la version à somme constante est unique et compte sept decks.
- **Le choix d'un deck pour un tournoi** est une meilleure réponse au méta **attendu**, pas un équilibre. HSReplay (2020) applique cette démarche au choix d'archétype dans Hearthstone.
- **Les hosers et la réserve** ont une valeur linéaire en $q$ (16.3) : choisir sa réserve revient à résoudre le même jeu matriciel, avec des colonnes modifiées.

**Représentation : la matrice des matchups.** Une matrice de nombres illustratifs (choisis pour l'exemple, pas mesurés), pour quatre decks. La case donne la probabilité que le deck de la ligne batte celui de la colonne ; chaque case et sa symétrique font 1.

| Ligne bat colonne | Aggro | Contrôle | Combo | Midrange |
|---|---|---|---|---|
| **Aggro** | 0,50 | 0,60 | 0,40 | 0,55 |
| **Contrôle** | 0,40 | 0,50 | 0,65 | 0,45 |
| **Combo** | 0,60 | 0,35 | 0,50 | 0,52 |
| **Midrange** | 0,45 | 0,55 | 0,48 | 0,50 |

**Exemple : la meilleure réponse et l'équilibre.**

- **Contre la salle de la semaine dernière**, $q = (20\,\%, 20\,\%, 15\,\%, 45\,\%)$, les taux de victoire attendus $(A q)_j$ valent 52,75 % pour Aggro, 48,0 % pour Contrôle, 49,9 % pour Combo et 49,7 % pour Midrange. La meilleure réponse est Aggro.
- **L'équilibre de Nash**, calculé par programmation linéaire, vaut $p^* = (3/7, 2/7, 2/7, 0) \approx (42,9\,\%, 28,6\,\%, 28,6\,\%, 0)$. Contre lui, Aggro, Contrôle et Combo gagnent exactement 50 %, et Midrange seulement $3{,}41/7 \approx 48{,}7\,\%$. Cet équilibre est unique : Midrange perd contre $p^*$, donc il a un poids nul dans tout équilibre, et les trois autres forment un cycle dont l'équilibre intérieur est unique.
- **Midrange, le deck le plus joué (45 %), est absent de l'équilibre.** Il n'est dominé par aucun autre deck (il bat Contrôle, à 55 %), mais contre le mélange d'équilibre des trois autres, il fait un peu moins bien qu'eux.

**La matrice est estimée, pas connue.** En pratique, chaque $A_{jk}$ est estimé par $n_{jk}$ parties, simulées ou observées. C'est l'**analyse empirique des jeux** (*empirical game-theoretic analysis*) : on construit le jeu à partir de simulations, puis on en calcule les équilibres (Wellman, 2006 ; Tuyls et al., 2018). Un équilibre calculé sur une matrice bruitée peut changer de support quand on rééchantillonne les parties : il faut donner l'équilibre avec son incertitude.

**Exemple : l'équilibre bouge avec le bruit.** On simule l'estimation de la matrice ci-dessus avec $n$ parties par case (2 000 répétitions, graine fixe), et on recalcule l'équilibre à chaque fois.

| Parties par case | Midrange entre dans l'équilibre | Poids d'Aggro, intervalle à 90 % |
|---|---|---|
| 100 | 34 % des répétitions | de 0 à 0,63 |
| 1 000 | 9,7 % des répétitions | de 0 à 0,49 |

Même avec 1 000 parties par case, le poids d'Aggro à l'équilibre peut tomber à zéro : dans un cycle, un petit changement d'un matchup fait basculer tout l'équilibre. Un équilibre de méta sans intervalle ne veut rien dire.

**Domaine de validité :** une partie unique, sans nulle, avec des politiques fixées. Le match en deux manches gagnantes, avec réserve, change la matrice ; les points de la ronde suisse changent l'utilité (0.4). Les politiques comptent : $A$ mesurée sous des agents faibles n'est pas celle des joueurs experts.

**Prédiction testable :** l'équilibre de Nash de la matrice des matchups estimée par le moteur prédit mieux les decks gagnants d'un tournoi (au sens de la log-loss, méthode, règle 5) que les parts du méta seules.

**Protocole :** matrice $A$ estimée par parties simulées entre les decks d'un format (taille fixée selon le chapitre 24) ; équilibre par programmation linéaire ; intervalles par bootstrap sur les parties de chaque case ; comparaison aux résultats de tournois réels.

**Statut :** théorème démontré ; prédiction à mesurer.

**Dans le code :** `src/deepdeck_learner/matchup_analysis.py` et `effect_graph/matchup_report.py` analysent un matchup à la fois ; aucun module ne construit encore la matrice $A$ ni son équilibre.

**Liens :** parents ← 0.6, 16.3, 12.5 ; enfants → 20.6, 20.7, 24 (outils de mesure).

---

### 20.6 La dynamique du méta : réplicateur et cycles

**En bref.** Si les joueurs copient ce qui gagne, un méta en pierre-feuille-ciseaux ne se stabilise jamais : il tourne autour de l'équilibre, et seules les moyennes sur plusieurs cycles s'en approchent.

**Nature :** théorème (résultat classique), puis une hypothèse.

**Énoncé (joueur) :** l'aggro bat le contrôle, le contrôle bat le combo, le combo bat l'aggro. Quand tout le monde joue l'aggro, le combo monte, puis le contrôle revient. Le méta tourne.

**Modèle local.** On suit les parts $x_j(t)$ des decks dans la population. La **dynamique du réplicateur** (Taylor et Jonker, 1978) dit qu'un deck gagne des joueurs à proportion de son avance sur la moyenne :

$$\dot x_j = x_j \big[ (A x)_j - x^\top A x \big].$$

Elle traduit une règle simple : les joueurs copient ce qui gagne. Ses points fixes intérieurs sont les équilibres de Nash de 20.5 (Hofbauer et Sigmund, 1998 ; 2003).

**Théorème (le méta tourne sans converger).** Supposons que le jeu est à somme constante, $A = \tfrac12 J + B$ avec $B$ antisymétrique (20.5), et qu'il a un équilibre intérieur $p^*$, avec toutes les parts strictement positives. Alors la quantité

$$H(x) = \sum_j p^*_j \ln x_j$$

est constante le long de chaque trajectoire. Le méta ne converge donc pas vers l'équilibre : il tourne autour, sur une courbe fermée par exemple pour trois decks.

*Preuve.* Comme $B$ est antisymétrique, $x^\top A x = 1/2$, et $(A x)_j - 1/2 = (B x)_j$. Donc $\frac{d}{dt} H = \sum_j p^*_j (B x)_j = p^{*\top} B x = -(B p^*)^\top x$. Un équilibre intérieur d'un jeu antisymétrique vérifie $B p^* = 0$. La dérivée est nulle. $\square$

Ce résultat est classique pour les jeux à somme nulle et le jeu pierre-feuille-ciseaux (Hofbauer et Sigmund, 1998). Nous l'avons vérifié numériquement sur deux matrices de trois decks : $H$ reste constant, et les moyennes temporelles des parts s'approchent de l'équilibre.

**Exemple : un cycle aggro, contrôle, combo simulé.** Nombres illustratifs : Aggro bat Contrôle à 60 %, Contrôle bat Combo à 65 %, Combo bat Aggro à 62 %, et les miroirs sont à 50 %. L'équilibre intérieur vaut $p^* = (15/37, 12/37, 10/37) \approx (40,5\,\%, 32,4\,\%, 27,0\,\%)$. On part d'une salle à 60 % Aggro, 25 % Contrôle et 15 % Combo, et on intègre la dynamique du réplicateur (intégrateur de Runge-Kutta, tolérance relative $10^{-11}$).

- Les parts **tournent** sans s'arrêter : Aggro oscille entre 22 % et 61 %, Contrôle entre 16 % et 53 %, Combo entre 12 % et 47 %. La période vaut environ 95 unités de temps du modèle.
- La quantité $H(x)$ reste constante à $10^{-14}$ près, comme le prévoit le théorème.
- **La moyenne sur quatre périodes** retombe sur $p^*$ à $10^{-6}$ près.
- Partie près de l'équilibre, à $(42,5\,\%, 31,4\,\%, 26,0\,\%)$, la salle tourne sur un petit cycle : Aggro entre 38,6 % et 42,5 %. Le méta ne s'approche jamais plus de l'équilibre qu'au départ.

**Représentation : le triangle des parts.** Une salle à trois decks est un point d'un triangle (les trois parts font 100 %). Chaque trajectoire du réplicateur y est une courbe fermée autour de $p^*$, d'autant plus large que la salle de départ en est loin : c'est la courbe de niveau $H(x) = \text{constante}$.

**Les moyennes convergent, pas les parts.** Le jeu fictif (Brown, 1951), où chaque joueur choisit la meilleure réponse au méta **observé jusqu'ici**, a des fréquences moyennes qui convergent vers un équilibre dans les jeux à somme nulle (Robinson, 1951). C'est une meilleure image d'un méta réel, où les joueurs réagissent aux résultats des semaines passées.

**Le précédent biologique.** Sinervo et Lively (1996) observent un cycle pierre-feuille-ciseaux chez un lézard, dont trois formes de mâles se battent en cycle ; leurs fréquences oscillent sur six ans d'observation. Dans les jeux réels, Czarnecki et al. (2020) décrivent la géométrie d'une « toupie » : un axe de force transitive, et des cycles non transitifs d'autant plus nombreux que le niveau est moyen. Le méta de Magic a les deux composantes : des decks meilleurs que d'autres, et des cycles entre decks de force voisine.

**Domaine de validité :** une population grande, des joueurs qui imitent ce qui gagne, une matrice $A$ fixe. Une nouvelle extension ou une interdiction change $A$ (chapitre 16) ; la réserve rend la matrice plus plate ; les joueurs attachés à un deck ne suivent pas la dynamique.

**Prédiction testable :**

1. Dans un format stable (sans nouvelle carte ni interdiction), les parts des archétypes oscillent autour de l'équilibre de la matrice estimée, et leurs moyennes sur plusieurs semaines s'en approchent.
2. Un deck dont la part dépasse sa part d'équilibre voit son taux de victoire baisser à la période suivante.

**Protocole :** séries temporelles des parts d'archétypes dans un format, classés par la méthode de 12.5 ; matrice $A$ estimée par simulation (20.5) ; comparaison des moyennes glissantes à l'équilibre, et test de signe sur la prédiction 2.

**Statut :** théorème classique pour le modèle ; prédictions à mesurer.

**Liens :** parents ← 16.3, 20.5 ; enfants → 20.7, 23 (comment un principe devient théorie), 24.

---

### 20.7 Mesurer le méta : échantillons biaisés, joueurs différents, cible qui bouge

**En bref.** Un taux de victoire publié mélange la force du deck, la force de ceux qui le jouent et la salle du moment. Sans corriger ces trois effets, un deck plus faible peut paraître meilleur.

**Nature :** définitions, un exemple calculé, puis une hypothèse.

**Énoncé (joueur) :** « Ce deck a 55 % de victoires sur 17Lands, c'est le meilleur. » Peut-être. Ou peut-être que ceux qui le jouent sont simplement meilleurs que les autres.

**Trois sources d'erreur.** La matrice $A$ et les taux de victoire des decks s'estiment sur des parties. Trois choses séparent la mesure de la vérité.

- **Le biais de sélection.** Un échantillon est **biaisé** quand la façon dont les données sont collectées dépend de ce qu'on mesure. 17Lands, par exemple, collecte les parties de joueurs volontaires sur MTG Arena (chapitre 1) : ces joueurs ne sont pas tirés au hasard dans la population. Heckman (1979) a montré que ce biais se traite comme une variable oubliée dans le modèle.
- **La confusion par le niveau des joueurs.** Les bons joueurs ne choisissent pas leur deck au hasard. Si un deck attire les meilleurs joueurs, son taux de victoire mélange la force du deck et celle de ses pilotes. Le renversement possible de la conclusion quand on regroupe des données s'appelle le **paradoxe de Simpson** (Simpson, 1951) ; l'inférence causale dit quand et comment le corriger (Pearl, 2009). Ramos (2026, prépublication) applique ces outils aux données de draft.
- **La non-stationnarité.** Une série est **stationnaire** quand sa loi ne change pas avec le temps. Le taux de victoire global d'un deck, $(A x)_j$, dépend de la salle $x$, qui change chaque semaine (20.6), et la matrice $A$ elle-même change à chaque extension ou interdiction. En apprentissage automatique, on parle de **dérive de concept** (Gama et al., 2014) : un modèle appris sur le passé se trompe sur le présent.

**Exemple : un deck plus faible qui paraît meilleur (paradoxe de Simpson).** Nombres illustratifs. Deux decks, A et B. On modélise la probabilité de victoire par une loi logistique : $P = 1/(1 + e^{-z})$, où $z$ additionne la force du joueur (+0,4 pour un joueur fort, −0,4 pour un faible), celle de son deck (A vaut −0,1, B vaut 0) et soustrait celle de l'adversaire. Les adversaires sont tirés dans une population moitié forts, moitié faibles. Dans l'échantillon, 90 % des joueurs de A sont forts, contre 60 % des joueurs de B.

| | Deck A | Deck B |
|---|---|---|
| Joueurs forts | 57,2 % | 59,5 % |
| Joueurs faibles | 38,2 % | 40,5 % |
| **Échantillon (tous les joueurs)** | **55,3 %** | **51,9 %** |
| Population équilibrée (moitié forts) | 47,7 % | 50,0 % |

À niveau égal, A perd 2,3 points sur B, chez les forts comme chez les faibles. Mais dans l'échantillon, A paraît **meilleur de 3,4 points**, parce que ses joueurs sont plus forts. Les deux taux de l'échantillon sont aussi au-dessus de 50 % : l'échantillon contient plus de joueurs forts que la population (sélection). La correction consiste à comparer **à niveau égal** (stratifier par niveau, ou ajuster sur un classement des joueurs, 24.4), puis à repondérer selon la population visée.

**Exemple : un taux de victoire qui bouge sans que le deck change.** Dans le cycle simulé de 20.6, le taux de victoire global d'Aggro, $(A x(t))_{\text{Aggro}}$, oscille entre 46,5 % et 53,3 % au fil des semaines, alors que ses matchups sont fixes. Une moyenne sur toute la saison ne décrit aucune semaine en particulier. Il faut publier les **matchups** (les cases de $A$), qui sont stables tant que les cartes ne changent pas, plutôt que le taux global, qui ne l'est pas.

**Domaine de validité :** l'exemple suppose une seule variable de confusion (le niveau), mesurée sans erreur. En pratique, le niveau se mesure mal, et d'autres facteurs comptent : le format (Bo1 ou Bo3), l'heure, le rang sur l'échelle de classement.

**Prédiction testable :** sur des données de joueurs, l'écart entre deux decks diminue (et peut changer de signe) quand on ajuste sur le classement des joueurs ; et les cases de $A$ estimées sur des semaines successives varient moins que les taux de victoire globaux des mêmes decks.

**Protocole :** estimer $A$ et les taux globaux par semaine ; comparer leurs variances d'une semaine à l'autre ; régression logistique du résultat sur le deck, avec et sans le classement des deux joueurs ; intervalles par bootstrap (Efron, 1979 ; 24.2). Sur des parties simulées entre agents de même niveau, la confusion par le niveau disparaît par construction : c'est l'avantage des parties appariées du moteur (24.1).

**Statut :** biais démontrés sur l'exemple ; à mesurer sur des données réelles.

**Liens :** parents ← 1.6, 20.5, 20.6 ; enfants → 22 (les limites), 24.1, 24.4.

---

## Ce qui existe

- **Les jeux matriciels** et leur équilibre sont classiques (von Neumann, 1928 ; Nash, 1950), comme leur version évolutionnaire (Taylor et Jonker, 1978 ; Hofbauer et Sigmund, 1998). L'analyse empirique des jeux construit la matrice par simulation (Wellman, 2006 ; Tuyls et al., 2018), et Czarnecki et al. (2020) décrivent la forme « en toupie » des jeux réels, mi-transitifs, mi-cycliques.
- **Pour les jeux de cartes**, HSReplay (2020) applique la meilleure réponse au choix de deck dans Hearthstone, et Ramos et Soria (2026, prépublication) calculent un équilibre de méta vérifié en Lean pour le Pokémon TCG. Côté statistique, les sites de données (17Lands pour le Limité) publient des taux de victoire dont les biais de sélection et de confusion sont connus (chapitre 1), et la correction causale de ces données commence à peine (Ramos, 2026, prépublication).
- **Ce que ce chapitre ajoute :** la saturation de menaces comme théorème de comptage, le prix d'un terrain au seuil, le rendement d'un échange au signe variable, et une lecture du méta de Magic comme jeu matriciel dont l'équilibre se donne avec son incertitude.

## Ce qui casse au niveau suivant

Ce chapitre résume chaque partie par un nombre fixe, $A_{jk}$. Au niveau 6, on retire cette dernière simplification. La matrice dépend des **politiques** des joueurs, qui apprennent ; des **listes**, qui se modifient d'une carte à l'autre dans un espace immense ; de la **réserve** et des matchs en deux manches gagnantes ; et d'adversaires qui s'adaptent à ce que l'on joue. On ne peut plus rien calculer exactement : on estime, on apprend, et l'on doit dire où la statistique classique cesse de suffire (chapitres 21 et 22).

## À ta table

1. **Choisis ton deck contre la salle, pas dans l'absolu.** Avec la matrice de l'exemple, contre une salle à 45 % de Midrange, Aggro gagne 52,75 % de ses parties : c'est le bon choix cette semaine, même s'il ne domine pas le format.
2. **Méfie-toi du deck le plus joué.** Il peut n'être la meilleure réponse à rien : dans l'exemple, le Midrange à 45 % de la salle a un poids nul à l'équilibre. Et si les joueurs copient ce qui gagne, un deck qui monte attire ses contre-decks (20.6).
3. **Lis un taux de victoire public comme un indice, pas comme une mesure du deck.** Demande qui le joue : un deck plus faible piloté par de meilleurs joueurs peut afficher 3 points de plus. Compare plutôt les matchups, à niveau de joueurs égal.

## Références du chapitre

Théorie des jeux :
- von Neumann, J. (1928). *Zur Theorie der Gesellschaftsspiele*. Mathematische Annalen 100, 295–320.
- Nash, J. F. (1950). *Equilibrium points in n-person games*. PNAS 36(1), 48–49.
- Brown, G. W. (1951). *Iterative solution of games by fictitious play*. In T. C. Koopmans (dir.), *Activity Analysis of Production and Allocation*, 374–376. Wiley.
- Robinson, J. (1951). *An iterative method of solving a game*. Annals of Mathematics 54(2), 296–301.
- Wellman, M. P. (2006). *Methods for empirical game-theoretic analysis*. AAAI 2006.
- Tuyls, K., Pérolat, J., Lanctot, M., Leibo, J. Z., & Graepel, T. (2018). *A generalised method for empirical game theoretic analysis*. AAMAS 2018. arXiv:1803.06376.
- Czarnecki, W. M., Gidel, G., Tracey, B., Tuyls, K., Omidshafiei, S., Balduzzi, D., & Jaderberg, M. (2020). *Real world games look like spinning tops*. NeurIPS 2020. arXiv:2004.09468.

Jeux évolutionnaires :
- Taylor, P. D., & Jonker, L. B. (1978). *Evolutionary stable strategies and game dynamics*. Mathematical Biosciences 40(1–2), 145–156. DOI 10.1016/0025-5564(78)90077-9.
- Hofbauer, J., & Sigmund, K. (1998). *Evolutionary Games and Population Dynamics*. Cambridge University Press.
- Hofbauer, J., & Sigmund, K. (2003). *Evolutionary game dynamics*. Bulletin of the American Mathematical Society 40(4), 479–519. DOI 10.1090/S0273-0979-03-00988-1.
- Sinervo, B., & Lively, C. M. (1996). *The rock–paper–scissors game and the evolution of alternative male strategies*. Nature 380, 240–243.

Méta des jeux de cartes :
- HSReplay (2020). *Game Theory and Deck Choice*. articles.hsreplay.net.
- Ramos, A. F., & Soria, T. (2026). *From Rules to Nash Equilibria: A Lean 4 Case Study in Game-Theoretic Analysis of a Competitive Trading Card Game*. arXiv:2607.08692. Prépublication, non évaluée par les pairs.

Statistique et inférence causale :
- Efron, B. (1979). *Bootstrap methods: Another look at the jackknife*. Annals of Statistics 7(1), 1–26.
- Gama, J., Žliobaitė, I., Bifet, A., Pechenizkiy, M., & Bouchachia, A. (2014). *A survey on concept drift adaptation*. ACM Computing Surveys 46(4), article 44, 1–37. DOI 10.1145/2523813.
- Heckman, J. J. (1979). *Sample selection bias as a specification error*. Econometrica 47(1), 153–161. DOI 10.2307/1912352.
- Pearl, J. (2009). *Causality* (2nd ed.). Cambridge University Press.
- Simpson, E. H. (1951). *The interpretation of interaction in contingency tables*. Journal of the Royal Statistical Society, Series B 13(2), 238–241.

Données de joueurs :
- 17Lands. Statistiques publiques de draft sur MTG Arena. https://www.17lands.com
- Ramos, M. L. F. (2026). *Embarrassingly Causal: Causal use of associational data in Magic The Gathering drafts*. Prépublication, arXiv:2604.18314. Non évaluée par les pairs ; liste d'auteurs non entièrement vérifiée.

Probabilités :
- Feller, W. (1968). *An Introduction to Probability Theory and Its Applications*, Vol. 1 (3rd ed.). Wiley.

Littérature de joueurs (citée comme précédent) :
- Wizards of the Coast (2014). *Tempo & Card Advantage: A Delicate Balance*. magic.wizards.com.
