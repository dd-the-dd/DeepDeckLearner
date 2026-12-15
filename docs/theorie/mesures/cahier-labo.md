# Cahier de laboratoire

Chaque entrée : hypothèse, protocole, résultat, verdict (gardé ou rejeté). Les scripts sont dans le dossier de travail de la session ; ceux qui servent au guide sont copiés dans `../outils/`.

## E1 — Solveur de combat rapide (2026-12-15)

- **Hypothèse.** Les réflexes de joueur (monotonie du blocage, blocages dominés) et des techniques classiques (table indépendante de l'horizon, gagné/nul/perdu, portefeuille d'ordres) accélèrent le solveur exact sans changer ses résultats.
- **Protocole.** 300 boards tirés au hasard (capacités comprises), comparaison avec le solveur de référence ; temps sur 9 positions types.
- **Résultat.** 0 différence ; gains de 4 à 100 fois. La monotonie et la table indépendante de l'horizon font l'essentiel ; l'élagage des blocages dominés gagne peu. Aucun ordre des coups n'est le meilleur partout : la plus grosse attaque d'abord gagne sur les courbes, ne pas attaquer d'abord gagne sur les boards bloqués.
- **Verdict.** Gardé (section 14.10, `outils/combat_rapide.py`). Prochain gain : langage compilé, tables précalculées, test rapide de board bloqué.

## E2 — Quotation multi-axes par estimateurs bon marché (2026-12-15)

- **Hypothèse.** Quatre estimateurs analytiques bon marché (dégâts au visage, tempo en mana, avantage de cartes, valeur défensive), pondérés par régression, prédisent la valeur marginale d'une carte mesurée en parties appariées.
- **Protocole.** Jeu jouet (`toy.py` : terrains, créatures p/p, brûlures, removal, pioche, balayage ; politiques aggro ou contrôle). Deux decks de base avec 4 emplacements libres, trois adversaires, 23 variantes de cartes ; valeur vraie = victoires avec 4 copies − victoires avec 4 cartes vierges, 1 200 parties à nombres aléatoires communs. Régression linéaire, R² en validation croisée « un de côté ».
- **Résultat.**
  - La vraie valeur se mesure très bien : fiabilité test-retest r ≥ 0,99 entre deux graines, bruit ≈ 0,01 pour des écarts de valeur de 0,07 à 0,17. Coût : environ 3 secondes de calcul par carte et par matchup.
  - Les estimateurs analytiques prédisent mal : R² entre −0,5 et 0,7 selon le contexte, négatif contre le deck contrôle. Un estimateur de domination en combat (chapitre 14) améliore trois contextes sur six, sans régler les autres.
  - Les poids ajustés changent de signe d'un matchup à l'autre : il n'y a pas de pondération universelle.
  - La valeur dépend de ce que la carte rencontre en face : contre le deck contrôle, les meilleures cartes du deck aggro sont celles qui battent ses 5/5 (removal, grosse brûlure, 5/6), ce qu'aucun axe générique ne voit.
- **Verdict.** Rejeté comme prédicteur. Leçon : la quotation doit être **mesurée par matchup**, en précalcul (le coût le permet), et les axes servent à **expliquer** la valeur mesurée, non à la prédire. À retester avec des estimateurs propres au matchup (ce que la carte retire ou bat parmi les menaces adverses clés).

## E3 — Estimateur propre au matchup : la couverture des menaces adverses (2026-12-15)

- **Hypothèse.** La valeur d'une carte dans un matchup suit d'abord la part des menaces adverses qu'elle neutralise ou domine, pesée par leur force.
- **Estimateurs.** Pour une carte $c$ contre le deck adverse : `couvre` = (somme des forces des créatures adverses que $c$ tue ou domine) / (somme des forces de toutes ses créatures) ; `menace` = force × part des créatures adverses qui ne la bloquent pas utilement ; `pioche` = cartes nettes ; chacun multiplié par la probabilité de lancer la carte à temps.
- **Résultat.** Mêmes données que E2. R² en validation croisée 0,44 à 0,86 (contre −0,5 à 0,7 pour E2), corrélation de rang 0,64 à 0,90. Le poids de `couvre` domine dans les six contextes.
- **Réserve.** Ces estimateurs ont été choisis après avoir vu les données de E2 : le résultat doit être confirmé sur des variantes et des decks neufs, jamais vus (à faire).
- **Verdict.** Prometteur, à confirmer. Leçon provisoire : la bonne quotation d'une carte est **relative aux menaces clés de l'adversaire**, comme le dit 15.8, et non un score absolu.

## E4 — Test sur adversaires jamais vus, et l'échelle logistique (2026-12-15)

- **Hypothèse.** Les estimateurs de E3, avec des poids appris sur les trois anciens adversaires, classent les cartes contre deux adversaires neufs (un deck de grosses créatures, un deck large de petites créatures).
- **Résultat 1, sur l'échelle des victoires.** Le classement transfère en partie (corrélation de rang 0,23 à 0,78), mais l'échelle est fausse (R² très négatif). Cause : contre le deck large, la base gagne déjà 92 à 97 % ; quand un matchup est presque décidé, aucune carte ne le change beaucoup.
- **Correction.** Modéliser l'effet d'une carte sur l'échelle logistique : $\text{logit}\,W(\text{avec } c) - \text{logit}\,W(\text{sans})$, où $\text{logit}\,p = \ln\frac{p}{1-p}$. Une même poussée sur cette échelle vaut beaucoup de victoires à 50 %, et peu à 95 %.
- **Résultat 2, sur l'échelle logistique.** R² 0,16 à 0,56 et rang 0,63 à 0,77 sur trois contextes neufs sur quatre ; échec sur le quatrième (contrôle contre large : rang 0,23).
- **Verdict.** Partiellement confirmé. Deux leçons gardées : (1) la valeur d'une carte se modélise sur l'échelle logistique, et sa valeur en victoires est d'autant plus faible que le matchup est déjà décidé ; (2) un estimateur bon marché donne un **classement** utilisable, pas une valeur précise : pour la valeur, on mesure en précalcul.

## E5 — Banc Legacy : le classement du moteur contre la communauté (2026-12-15)

- **Hypothèse.** Le classement actuel des cartes par le moteur (poids des lignes gagnantes, `line_card_weights`) retrouve les cartes que la communauté juge importantes.
- **Vérité terrain.** MTGTop8, listes récentes (2 semaines ou 2 mois) de 15 archétypes Legacy, 9 à 15 listes chacun ; pour chaque carte, le nombre moyen de copies dans le main. Accès conforme au robots.txt (5 s entre requêtes).
- **Protocole.** 15 decks de l'utilisateur, un par archétype, analysés par l'API locale (`/analysis/lines`, au tirage et à la pioche). Corrélation de rang de Spearman sur les cartes hors terrains ; et parmi les seules cartes jouées à 4 copies (le cœur contre l'appoint). Témoin : le nombre de copies dans le deck de l'utilisateur.
- **Résultat** (moyenne sur 15 archétypes) :

| Classement | Toutes cartes hors terrains | Parmi les 4-of |
|---|---|---|
| Copies (témoin) | 0,40 | — |
| Moteur, lignes seules | −0,15 | −0,05 |
| Copies départagées par les lignes | 0,46 | −0,05 |
| Copies départagées par lignes + sélection (« digs ») | 0,47 | −0,03 |

- **Lecture.** Le moteur seul classe à l'envers du consensus : il ne note que les pièces de ses lignes (1 à 14 cartes par deck), et donne 0 à Force of Will, Daze, Swords to Plowshares, Aether Vial, Brainstorm. Il apporte un peu en départageant les copies (+0,06), mais ne sait pas distinguer le cœur de l'appoint parmi les 4-of (≈ 0).
- **Verdict.** Le classement actuel n'est pas une quotation des cartes, c'est une liste de pièces de plan. Il manque les composantes interaction (contre le méta), sélection et défense. Prochain test (E6) : ajouter une valeur d'interaction contre le méta, pesée par les parts de méta de MTGTop8, calculée depuis l'IR.
- **Données.** `D:\User\Documents\Projet\DeepDeckLearner-recherche\` (`mtgtop8/decks.json`, `legacy/*.json`, `bench_eval2.py`).

### E5 — revue critique (2026-12-15)

Trois faiblesses de E5, vérifiées par les chiffres :

1. **Les ex aequo faussent le Spearman.** Le moteur donne 0 à 73 % des cartes hors terrains. Avec autant d'égalités, la corrélation de rang mesure surtout « quelles cartes ont un plan », pas l'ordre. Mesure plus juste, l'**exactitude par paires** (part des paires de cartes ordonnées comme la communauté, en ignorant les égalités) : moteur **0,60** (IC 95 % [0,52 ; 0,69]), témoin des copies 0,81 [0,77 ; 0,85]. Quand le moteur note deux cartes, il les ordonne un peu mieux que le hasard : il n'est pas « à l'envers », il est **muet** sur la plupart des cartes.
2. **Le témoin des copies est en partie circulaire.** Tes listes suivent le consensus (écart moyen de 1,3 copie par carte). Le seul test équitable est le départage **à nombre de copies égal** ; il porte sur peu de cartes, donc il est bruité.
3. **La vérité terrain n'en est qu'une approximation.** Le nombre moyen de copies mesure combien on veut une carte, pas ce qu'elle rapporte ; il plafonne à 4 ; il ignore la réserve. Et 33 % de tes cartes ne figurent dans aucune liste communautaire : elles reçoivent une vérité de 0, qui pèse lourd.

Leçons de méthode : (a) toujours rapporter un **intervalle de confiance** (bootstrap sur les archétypes) ; (b) préférer l'exactitude par paires aux corrélations quand il y a beaucoup d'égalités ; (c) **fixer le critère de réussite avant** de regarder les résultats (la variante « sélection » de E5 a été ajoutée après coup).

## E6 — Valeur d'interaction contre le méta (protocole fixé avant le calcul, 2026-12-15)

- **Hypothèse.** La valeur d'une carte contre le méta, lue dans les rapports de matchup (`cutValue` : ce que la carte retire au plan adverse ; `dropEarly` : ce que son absence coûte à notre plan), rapproche le classement du moteur du consensus.
- **Protocole.** Chacun des 15 decks de E5, sur le tirage, contre 5 adversaires fixés d'avance (Dimir Tempo, Reanimator, Eldrazi Aggro, Death & Taxes, Doomsday), pondérés également. 70 rapports, calculés par l'analyse (pas de simulation d'agents) ; la qualité des agents n'entre donc pas en jeu.
- **Scores.** `interaction` = moyenne de `cutValue` sur les adversaires ; `plan` = moyenne de `dropEarly` ; `total` = interaction + plan.
- **Critères, fixés d'avance.**
  - C1 : l'exactitude par paires de `total` dépasse celle du moteur de E5 (0,60), avec un IC 95 % de la différence qui exclut 0.
  - C2 : « copies départagées par `total` » bat le témoin des copies en Spearman, avec un IC 95 % de la différence qui exclut 0.
  - C3 (descriptif) : la part des cartes notées 0 tombe sous 30 %.
- **Réserves connues.** Adversaires pondérés également faute de parts de méta fiables ; un seul côté de la pièce (le tirage) ; la vérité terrain garde les limites de E5.
- **Résultat** (15 archétypes, 4 à 5 adversaires chacun, 70 rapports ; moyenne et IC 95 % par bootstrap) :

| Mesure | Valeur |
|---|---|
| Paires bien ordonnées, moteur E5 | 0,60 [0,52 ; 0,69] |
| Paires bien ordonnées, `total` E6 | **0,70** [0,65 ; 0,75] |
| Spearman, copies seules | 0,40 [0,29 ; 0,49] |
| Spearman, copies départagées par `total` | 0,47 [0,40 ; 0,56] |
| Part des cartes notées 0 | 0,61 [0,55 ; 0,67] (E5 : 0,73) |

- **Critères.** C1 **réussi** : +0,10 [+0,03 ; +0,17]. C2 **réussi, de peu** : +0,07 [+0,01 ; +0,13]. C3 **échoué** : 61 % des cartes restent à 0.
- **Les trous, par les cartes.** Cartes jouées à 3 copies ou plus par la communauté mais notées 0 : Brainstorm et Ponder (5 decks), Green Sun's Zenith (3), Chalice of the Void (2), puis Natural Order, Crop Rotation, Once Upon a Time, Recruiter of the Guard, Burning Wish, Aether Vial, Chrome Mox, Mox Opal, Thoughtseize ; et des **pièces de combo de leur propre deck** : Food Chain, Doomsday, Animate Dead.
- **Verdict.** Confirmé : la valeur contre le méta améliore le classement, et c'est la bonne direction. Il manque trois familles, dans cet ordre de poids : (1) **la sélection et les tuteurs**, qui ne font ni dégâts ni interaction directe mais trouvent les pièces (valeur = gain de probabilité d'assembler une ligne) ; (2) **les verrous et la défausse** (Chalice, Thoughtseize), dont la valeur passe par le retard du plan adverse, pas par une coupure de ligne ; (3) **des lignes manquées** : Food Chain, Doomsday et Animate Dead à 0 dans leur propre deck signalent des trous dans la recherche de lignes, à corriger en premier car ce sont des bugs.
