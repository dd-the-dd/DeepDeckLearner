# 7. Le mulligan

Tu regardes ta main : cinq terrains, un sort, une carte qui ne sert à rien. Tu hésites, tu gardes « parce que mulliganer à six, c'est pire ». Ce chapitre montre que cette phrase compare la mauvaise chose. Il faut comparer ta main non pas à une main idéale, ni à « une six cartes quelconque », mais à **ce que vaut en moyenne un mulligan joué intelligemment**, mulligans suivants compris. C'est un problème que les mathématiciens savent résoudre exactement : un **problème d'arrêt optimal**, résolu par **programmation dynamique à rebours** (Bellman, 1957). Le chapitre pose la règle, écrit l'équation du mulligan, en tire deux théorèmes, les illustre sur un exemple chiffré, puis remplace le critère « nombre de terrains » par la probabilité d'exécuter son plan.

> **Hypothèses.** Celles du niveau 1 (chapitre 6) : pas d'adversaire, un seul hasard (le mélange), un but simple. On ajoute :
>
> - **H8.** On connaît la valeur $W(K)$ de chaque main gardée $K$ : sa probabilité de victoire. En 7.4, on l'approche par la probabilité d'exécuter son plan à temps.
> - **H9.** Mulliganer ne révèle rien d'utile à l'adversaire. La section 7.5 et le niveau 4 relâchent cette hypothèse.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| garder ou mulliganer | un problème d'arrêt optimal | probabilités, décision séquentielle | Chow, Robbins et Siegmund (1971) |
| la main à partir de laquelle on garde | une règle de seuil ; l'équation de Bellman | programmation dynamique | Bellman (1957) |
| les cartes mises au-dessous | une optimisation sous contrainte de taille | optimisation combinatoire | — |
| « une main à 3 terrains » | une statistique hypergéométrique | probabilités | Feller (1968) ; Karsten (2017), comme précédent |
| la valeur d'une main | la probabilité d'exécuter le plan avant l'horloge adverse | probabilités, planification | chapitres 11 et 10 |
| la main dépend du matchup | une valeur conditionnelle à l'adversaire ; une croyance sur son deck | théorie de la décision bayésienne | Kaelbling, Littman et Cassandra (1998) |

---

### 7.1 La règle : le mulligan de Londres

**En bref.** On peut repiocher sept cartes autant de fois qu'on veut, mais chaque mulligan coûte une carte, mise au-dessous de la bibliothèque.

**Nature :** axiome de règle.

**Énoncé (joueur) :** je pioche sept cartes. Si je n'en veux pas, je remélange et je repioche sept cartes, puis j'en mets au-dessous de ma bibliothèque autant que j'ai pris de mulligans.

**La règle (CR 103.5).** Chaque joueur pioche une main de la taille de départ, normalement sept cartes. Un joueur insatisfait peut prendre un mulligan :
- le joueur qui commence déclare d'abord s'il prend un mulligan, puis les autres dans l'ordre du tour ; les mulligans sont ensuite pris en même temps ;
- prendre un mulligan, c'est remélanger sa main dans sa bibliothèque et piocher une nouvelle main de sept cartes ;
- le joueur qui garde sa main met ensuite au-dessous de sa bibliothèque, dans l'ordre de son choix, autant de cartes qu'il a pris de mulligans ;
- on peut recommencer tant que la main gardée ne serait pas réduite à zéro carte.

En multijoueur et en Brawl, le premier mulligan ne compte pas dans le nombre de cartes à mettre au-dessous (CR 103.5c). Cette règle, dite « de Londres », est devenue officielle avec la mise à jour des règles de Core Set 2020, en juillet 2019 (Wizards of the Coast, 2019). Les actions permises par certaines cartes depuis la main de départ, comme Leyline of the Void, ont lieu une fois le processus de mulligan terminé (CR 103.6).

**Modèle local.** Après $m$ mulligans, le joueur voit une main $H$ de sept cartes et en garde $7 - m$. Il choisit les cartes à mettre au-dessous ; on note

$$W^*_m(H) = \max_{K \subset H,\ |K| = 7 - m} W(K)$$

la valeur de la meilleure main gardée, où $W(K)$ est la probabilité de gagner avec la main $K$ (0.4). La nouveauté de la règle de Londres, par rapport à l'ancienne, est ce **maximum** : on voit toujours sept cartes, puis on choisit.

**Domaine de validité :** les règles en vigueur au 6 novembre 2026. Les cartes mises au-dessous ne sont pas perdues : elles sont au fond de la bibliothèque, ce qui compte pour les effets qui la lisent ou la comptent.

**Dans le code :** `effect_graph/hands.py` (`HandEvaluator.bottom`) met au-dessous une carte qu'aucune ligne n'utilise, d'abord un terrain en trop s'il y en a quatre ou plus. C'est une règle simple, pas encore le maximum ci-dessus.

**Liens :** parent ← 2.1 (la main, stock primaire) ; enfants → 7.2, 7.3.

---

### 7.2 Garder ou mulliganer : un problème d'arrêt optimal

**En bref.** Garder ou mulliganer, c'est s'arrêter ou continuer. On garde une main quand elle vaut plus que ce qu'on obtiendrait, en moyenne, en repiochant.

**Nature :** théorème, dans un modèle.

**Énoncé (joueur) :** je garde si ma main vaut mieux que ce que j'obtiendrai, en moyenne, en mulliganant.

**Modèle local.** Un problème d'**arrêt optimal** est une suite d'observations aléatoires où l'on choisit à chaque étape d'**arrêter**, et d'empocher la valeur observée, ou de **continuer** (Chow, Robbins et Siegmund, 1971). Le mulligan en est un, avec au plus huit étapes, $m = 0, 1, \dots, 7$ :
- à l'étape $m$, on observe une main $H$ tirée au hasard ;
- **arrêter**, c'est garder, et empocher $W^*_m(H)$ ;
- **continuer**, c'est mulliganer, et passer à l'étape $m + 1$.

On note $V_m$ la valeur, avant de voir la main, d'arriver à l'étape $m$ en jouant de façon optimale ensuite. À la dernière étape, la main gardée est vide : $V_7 = W(\varnothing)$. L'**équation de Bellman** (Bellman, 1957) donne les autres valeurs à rebours :

$$V_m = \mathbb{E}_H\big[\max\big(W^*_m(H),\ V_{m+1}\big)\big].$$

**Théorème (la règle de seuil).** La politique optimale est de garder la main $H$ à l'étape $m$ si et seulement si

$$W^*_m(H) \ge V_{m+1}.$$

*Preuve.* À l'étape $m$, une fois $H$ vue, garder vaut $W^*_m(H)$ et mulliganer vaut $V_{m+1}$, par définition de $V_{m+1}$. Le principe d'optimalité de Bellman dit qu'une politique optimale prend, à chaque étape, l'action de plus grande valeur sachant qu'elle jouera ensuite de façon optimale. $\square$

**Lecture joueur.** Le seuil $V_{m+1}$ est **la valeur moyenne d'une main à $6 - m$ cartes jouée de façon optimale**, mulligans suivants compris. On ne compare donc pas sa main à une « main idéale », mais à la moyenne de ce que donnerait un mulligan.

**Comment on le calcule.** Il suffit de connaître $W^*_m(H)$ pour chaque main, puis de remonter de $m = 7$ à $m = 0$. Pour une loi de $W$ qui ne dépend que de quelques classes de cartes (terrains, pièces de ligne, autres), l'espérance est une somme sur la loi hypergéométrique multivariée de ces classes, exacte et rapide (Feller, 1968). C'est **notre dérivation** appliquée au mulligan de Londres. Elle a été vérifiée numériquement sur un modèle jouet (un deck de 60 cartes, une valeur qui ne dépend que de la taille de la main et du nombre de terrains) : la simulation de la règle de seuil retrouve la valeur $V_0$ calculée par la récurrence.

**Représentation : un arbre de décision.** Le mulligan se dessine comme un arbre. À chaque étape, la nature tire une main (un nœud de hasard), puis je choisis de garder ou de continuer (un nœud de décision). La programmation dynamique « replie » l'arbre de bas en haut : on remplace chaque nœud de hasard par sa moyenne et chaque nœud de décision par sa meilleure branche. C'est exactement la méthode des arbres de décision de la théorie de la décision (Raiffa, 1968).

**Exemple chiffré (un modèle jouet).** Un deck de 60 cartes avec 24 terrains. On suppose qu'une main gardée de 5 cartes ou plus vaut une probabilité de victoire de 55 % (7 cartes), 47 % (6), 38 % (5) si elle a entre 2 et 4 terrains, et 25 points de moins sinon. La récurrence donne :

| Étape $m$ (mulligans déjà pris) | 0 | 1 | 2 | 3 |
|---|---|---|---|---|
| Valeur $V_m$ d'arriver à cette étape | 52,8 % | 45,3 % | 36,4 % | 26,7 % |
| Seuil pour garder : $V_{m+1}$ | 45,3 % | 36,4 % | 26,7 % | 14,8 % |
| Mains de 7 cartes vues que l'on garde | 2 à 4 terrains | 2 à 5 terrains | 2 à 6 terrains | 1 à 6 terrains |

À sept cartes, on mulligane une main à cinq terrains : elle vaut 30 %, sous le seuil de 45,3 %. Après un mulligan, la même main de sept cartes vues à cinq terrains se garde, parce qu'on met un terrain au-dessous et qu'il en reste quatre. La règle n'est pas « exigeant puis moins exigeant » par principe : elle découle du calcul.

**Domaine de validité.**
- On suppose $W(K)$ connu. En pratique, c'est une estimation (7.4), et l'erreur sur $W$ se reporte sur le seuil.
- Le modèle ignore l'information que donne un mulligan à l'adversaire : il est public, et il change sa croyance sur ma main (chapitre 19).
- En première manche, $W$ est une moyenne sur les decks adverses possibles (7.5).

**Dans le code :** `effect_graph/hands.py` compare la main à une **référence** : la probabilité de victoire d'une main de six cartes obtenue par un mulligan, puis gardée quelle qu'elle soit (`HandEvaluator.baseline`, `verdict`). C'est la règle de seuil avec un seuil approché, discuté en 7.3.

**Liens :** parents ← 7.1, 0.4 (l'utilité) ; enfants → 7.3, 7.4.

---

### 7.3 Deux conséquences : des seuils qui baissent, et une référence trop basse

**En bref.** Plus on a mulligané, moins on doit être exigeant. Et comparer sa main à « une main de six quelconque » fait garder trop de mauvaises mains.

**Nature :** théorèmes.

**Énoncé (joueur) :** plus j'ai mulligané, moins je suis exigeant. Et comparer ma main à « une six cartes quelconque » me fait garder trop souvent.

**Théorème 1 (les seuils baissent).** On suppose la **libre disposition** : une carte de plus dans la main gardée ne fait jamais baisser sa valeur. Alors

$$V_0 \ge V_1 \ge \dots \ge V_7,$$

et le seuil pour garder à l'étape $m$, $V_{m+1}$, baisse avec $m$.

*Preuve.* Pour une même main $H$ de sept cartes, garder $7 - m$ cartes permet de garder les $6 - m$ meilleures plus une autre ; par libre disposition, $W^*_m(H) \ge W^*_{m+1}(H)$. On raisonne par récurrence descendante. D'abord $V_6 = \mathbb{E}[\max(W^*_6, V_7)] \ge V_7$. Si $V_{m+1} \ge V_{m+2}$, alors

$$V_m = \mathbb{E}\big[\max(W^*_m, V_{m+1})\big] \ge \mathbb{E}\big[\max(W^*_{m+1}, V_{m+2})\big] = V_{m+1},$$

car le maximum est croissant en ses deux arguments. $\square$

**Théorème 2 (une référence myope est trop basse).** Soit $\bar W_1 = \mathbb{E}_H[W^*_1(H)]$, la valeur moyenne d'une main de six cartes **gardée quelle qu'elle soit**. Alors $\bar W_1 \le V_1$. Une règle qui garde la main de sept cartes si $W(H) \ge \bar W_1$ garde donc **au moins aussi souvent** que la règle optimale, et parfois des mains qu'il faudrait mulliganer.

*Preuve.* $V_1 = \mathbb{E}[\max(W^*_1, V_2)] \ge \mathbb{E}[W^*_1] = \bar W_1$. Toute main gardée par la règle optimale, $W(H) \ge V_1$, vérifie donc $W(H) \ge \bar W_1$. $\square$

Dans l'exemple de 7.2, $\bar W_1 = 43,1 \%$ alors que $V_1 = 45,3 \%$ : la référence myope est trop basse de plus de deux points. L'écart $V_1 - \bar W_1$ est la **valeur de l'option** de mulliganer encore une fois : elle est d'autant plus grande que les mains de six cartes sont variables. Le même argument vaut quand on met au-dessous par une règle simple plutôt qu'optimale : la référence baisse encore. Les deux théorèmes sont **notre dérivation**, et ont été vérifiés numériquement sur le modèle jouet de 7.2.

**Domaine de validité.** La libre disposition est fausse pour les cartes qui pénalisent une main pleine, ou qui récompensent une main vide. Le prix d'une carte peut être négatif (5.3) ; le théorème 1 tombe alors, mais l'équation de Bellman de 7.2 reste vraie.

**Prédiction testable :** dans `hands.py`, remplacer la référence $\bar W_1$ par $V_1$ calculé par la récurrence fait mulliganer plus de mains de sept cartes, et augmente le taux de victoire du deck en parties appariées.

**Protocole :** sur un deck et un adversaire fixés, jouer $n$ parties appariées (mêmes mélanges ; Glasserman, 2004) avec les deux règles de garde, et comparer les taux de victoire par bootstrap (Efron, 1979).

**Statut :** les deux théorèmes sont démontrés dans le modèle ; l'effet sur le taux de victoire est à mesurer.

**Liens :** parent ← 7.2 ; enfants → 7.4, 24 (les outils de mesure).

---

### 7.4 Ce que vaut une main : la probabilité d'exécuter le plan

**En bref.** Une bonne main n'est pas une main à trois terrains : c'est une main qui joue son plan à temps.

**Nature :** hypothèse.

**Énoncé (joueur) :** une main à trois terrains n'est pas une bonne main par principe. Une bonne main est une main qui joue son plan à temps.

**Le précédent des joueurs.** La littérature des joueurs juge depuis longtemps une main de départ par son nombre de terrains. Karsten (2017) calcule, par la loi hypergéométrique et la simulation, combien de terrains un deck doit jouer pour toucher ses premiers terrains à temps, en fixant une règle de mulligan simple fondée sur le nombre de terrains. Ce travail est le bon outil pour **construire** une base de mana. Il ne dit pas quelles mains garder dans un deck donné, puisque deux mains à trois terrains n'ont pas la même valeur si l'une a les pièces d'une ligne et l'autre non.

**Modèle local.** On remplace le critère « terrains » par le **plan** du deck. Soit $\Lambda$ l'ensemble des lignes du deck (chapitre 10), et $T^i(H)$ le tour où l'adversaire est mort avec la main $H$ (le temps de kill, voir la [notation](../notation.md)). Contre une horloge adverse $T^{-i}$, une approximation de la valeur d'une main est la probabilité de gagner la course (chapitre 11) :

$$W(H) \approx P\big(T^i(H) < T^{-i}\big) = \sum_{t} P\big(T^i(H) = t\big)\, P\big(T^{-i} > t\big).$$

$T^i(H)$ se lit dans les lignes : une ligne est en place au tour $t$ si ses pièces et son mana ont été vus, ce qui se calcule exactement à main connue par la loi hypergéométrique sur les cartes restantes. Le nombre de terrains n'est qu'un des facteurs de cette probabilité.

**Prédiction testable :** pour prédire la victoire à partir de la main de départ, la probabilité d'exécuter les lignes du deck, $P(T^i(H) \le t)$, est un meilleur prédicteur que le nombre de terrains seul. Elle a une log-loss et un score de Brier plus faibles (Brier, 1950 ; Gneiting et Raftery, 2007), surtout pour les decks combo.

**Protocole :** sur un échantillon de parties d'un même deck, comparer deux modèles de victoire sachant la main : l'un fondé sur le nombre de terrains, l'autre sur $P(T^i(H) \le t)$ calculé par `hands.py` ; scores sur un échantillon de test, avec courbes de calibration.

**Statut :** à mesurer.

**Dans le code :** `effect_graph/hands.py` (`HandEvaluator.evaluate`) calcule, pour une main, la probabilité que chaque ligne ait tué seule d'ici le tour $T$, exactement, et l'horloge cumulée du deck par Monte Carlo sur les ordres de bibliothèque qui complètent la main. `hand_profiles` en tire les plus petits ensembles de pièces qui rendent une ligne létale tôt (les mains à garder) et les mains sans ligne (à mulliganer). La valeur de la main y est la probabilité que l'adversaire soit mort, pas le nombre de terrains. L'horloge adverse $T^{-i}$ n'y est pas encore.

**Liens :** parents ← 11 (l'horloge), 10.1 (les lignes), 7.2 ; enfant → 7.5.

---

### 7.5 Une main qui dépend du matchup, et du fait de commencer

**En bref.** La même main peut être bonne contre un adversaire et mauvaise contre un autre. Sans savoir contre qui on joue, on fait la moyenne sur ce qu'on croit du méta.

**Nature :** hypothèse.

**Énoncé (joueur) :** contre l'aggro, je garde une main lente si elle a de quoi bloquer et retirer ; contre le contrôle, je la mulligane, car elle n'a pas de menace.

**Modèle local.** La valeur d'une main dépend de l'adversaire $o$ par les deux termes de la course de 7.4 :
- **son horloge** $T^{-i}_o$ : contre un deck rapide, une main lente perd la course même si elle joue son plan ;
- **son interaction** : contre un deck à contres ou à défausse, la probabilité qu'une ligne aille au bout est multipliée par son taux de survie $r(\lambda \mid o)$ (15.6).

On écrit donc $W(H \mid o)$. En première manche, l'adversaire est inconnu, et le joueur a une **croyance** $b(o)$ sur son deck, tirée du méta (chapitre 20) et de ce qu'il a vu (chapitre 19). La valeur de la main est alors une espérance :

$$W(H) = \sum_{o} b(o)\, W(H \mid o).$$

C'est la forme d'une décision dans un POMDP (Kaelbling, Littman et Cassandra, 1998) : la politique de mulligan est une fonction de la croyance, pas du seul contenu de la main. En deuxième et troisième manches, $b$ se concentre sur un seul deck, et les seuils $V_m$ de 7.2 se recalculent pour ce matchup.

**Commencer ou piocher.** Le joueur qui commence passe l'étape de pioche de son premier tour (CR 103.8a). Au tour $t$, il a vu $7 + t - 1$ cartes, contre $7 + t$ pour celui qui pioche. Pour une même main, la probabilité qu'une ligne soit en place au tour $t$ est donc plus haute en piochant, mais l'adversaire joue ses tours plus tôt. Les deux effets changent $W(H)$, et donc les seuils de garde. L'avantage du premier joueur est traité au chapitre 2.

**Prédiction testable :**
1. Les mains que la règle optimale garde diffèrent selon le deck adverse : contre un deck rapide, elle garde plus de mains à interaction bon marché ; contre un deck à contres, plus de mains à menaces multiples.
2. Une règle de garde qui connaît le deck adverse bat, en parties appariées, la règle qui utilise la croyance moyenne du méta ; l'écart est la **valeur de l'information** sur le deck adverse au moment du mulligan (Howard, 1966).

**Protocole :** pour un deck et trois adversaires de vitesses et d'interaction différentes, calculer les seuils $V_m$ par adversaire et pour la croyance moyenne ; jouer des parties appariées avec chaque règle ; comparer les taux de victoire et les ensembles de mains gardées.

**Statut :** à mesurer.

**Dans le code :** `effect_graph/line_odds.py` (`seen_cards`) compte les cartes vues au tour $t$ selon qu'on commence ou qu'on pioche, et `LineSearch` reçoit `on_the_play`. L'adversaire entre dans les lignes par `effect_graph/lethal.py` (`Defense`) ; les seuils de mulligan par matchup ne sont pas encore calculés.

**Liens :** parents ← 2 (l'avantage du premier joueur), 20 (les matchups), 19 (la croyance), 15.6, 7.4.

---

## Ce qui existe

- **L'arrêt optimal** est une théorie classique des probabilités (Chow, Robbins et Siegmund, 1971). Son exemple le plus connu est le « problème du secrétaire » : choisir le meilleur candidat en les voyant un par un, sans revenir en arrière. Le mulligan en est une version courte, avec au plus huit étapes, ce qui permet de le résoudre exactement.
- **Chez les joueurs,** Karsten (2017) calcule par simulation les mains à garder selon le nombre de terrains, avec une règle de mulligan simple. C'est le bon outil pour construire un deck, pas pour juger une main précise.
- **Ce que ce chapitre ajoute :** l'équation de Bellman du mulligan de Londres, les deux théorèmes de 7.3 (les seuils baissent ; une référence myope garde trop) et le passage du nombre de terrains à la probabilité d'exécuter le plan.

## Ce qui casse au niveau suivant

La valeur d'une main dépend de l'adversaire : de sa vitesse (niveau 2, la course) et de ses réponses (niveau 3). Et mulliganer est **public** : l'adversaire voit que j'ai pris un mulligan et combien de cartes j'ai mises au-dessous, ce qui change sa croyance sur ma main (niveau 4). La section 7.5 donne un aperçu de ces effets.

## À ta table

1. **Compare ta main à la moyenne d'un mulligan, pas à une main idéale.** Une main médiocre se garde si un mulligan donnerait en moyenne encore moins.
2. **Sois moins exigeant à chaque mulligan.** C'est un théorème, pas une habitude : le seuil baisse à chaque étape.
3. **« Une six cartes quelconque » est une référence trop basse.** Elle oublie que tu pourras encore mulliganer. Avec cette référence, tu gardes trop de mains.

## Références du chapitre

Littérature académique :
- Bellman, R. (1957). *Dynamic Programming*. Princeton University Press.
- Brier, G. W. (1950). *Verification of forecasts expressed in terms of probability*. Monthly Weather Review 78(1), 1–3.
- Chow, Y. S., Robbins, H., & Siegmund, D. (1971). *Great Expectations: The Theory of Optimal Stopping*. Houghton Mifflin.
- Efron, B. (1979). *Bootstrap methods: Another look at the jackknife*. Annals of Statistics 7(1), 1–26.
- Feller, W. (1968). *An Introduction to Probability Theory and Its Applications*, Vol. 1 (3e éd.). Wiley.
- Glasserman, P. (2004). *Monte Carlo Methods in Financial Engineering*. Springer.
- Gneiting, T., & Raftery, A. E. (2007). *Strictly proper scoring rules, prediction, and estimation*. Journal of the American Statistical Association 102(477), 359–378.
- Howard, R. A. (1966). *Information value theory*. IEEE Transactions on Systems Science and Cybernetics 2(1), 22–26.
- Kaelbling, L. P., Littman, M. L., & Cassandra, A. R. (1998). *Planning and acting in partially observable stochastic domains*. Artificial Intelligence 101(1–2), 99–134.
- Raiffa, H. (1968). *Decision Analysis: Introductory Lectures on Choices under Uncertainty*. Addison-Wesley.

Règles :
- Wizards of the Coast. *Magic: The Gathering Comprehensive Rules*, version en vigueur au 6 novembre 2026. CR 103.5 (mulligans), 103.5c (multijoueur et Brawl), 103.6 (actions depuis la main de départ), 103.8a (le premier joueur passe sa pioche).
- Wizards of the Coast (2019). *« London » Mulligan Rule Goes Official With M20*. Wizards Play Network, 6 juin 2019. https://wpn.wizards.com/en/news/london-mulligan-rule-goes-official-m20

Littérature de joueurs (citée comme précédent) :
- Karsten, F. (2017). *How Many Lands Do You Need to Consistently Hit Your Land Drops?* ChannelFireball, 30 mai 2017.
