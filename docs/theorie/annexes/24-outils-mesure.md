# 24. Les outils de mesure

Tu hésites entre 18 et 20 terrains dans ton deck de Lightning Bolt. Tu joues cent parties avec chaque version, et la version à 18 gagne un peu plus souvent. Mais est-ce le deck, ou les mélanges ? Chaque fiche du guide se termine par un protocole, et cette annexe décrit les instruments communs à ces protocoles : le banc de parties appariées, qui joue les deux versions sur les mêmes mélanges ; le bootstrap, qui donne un intervalle à chaque chiffre ; les règles de score, qui jugent une prédiction de victoire ; et les classements de force, avec leur limite quand les matchups tournent en rond. Sur le deck jouet du chapitre 9, l'appariement divise le nombre de parties nécessaires par 3,5. L'annexe dit aussi ce qui existe déjà dans le code et ce qui reste à construire. Les résultats produits par ces outils sont générés dans [`mesures/`](../mesures/), jamais écrits à la main.

> **Ce que cette annexe pose.** Comme toutes les annexes, elle n'est pas un niveau de l'échelle et n'ajoute aucune hypothèse de jeu. Elle suppose un moteur qui joue des parties à la demande, avec des graines aléatoires fixées, et des agents dont on connaît la version. Les exemples chiffrés utilisent le deck jouet de Lightning Bolt du chapitre 9 (9.1) : 60 cartes, 20 terrains et 40 sorts qui infligent 3 dégâts pour un mana, joué seul, en commençant, sans mulligan.

## Le pont

| Instrument | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| parties appariées | nombres aléatoires communs ; réduction de variance | simulation | Glasserman (2004) |
| intervalle de confiance d'une valeur | bootstrap | statistique | Efron (1979) ; Efron et Tibshirani (1993) |
| la qualité d'une prédiction de victoire | règles de score propres (Brier, log-score) | statistique | Brier (1950) ; Gneiting et Raftery (2007) |
| une prédiction juste en moyenne, et qui sépare les cas | calibration et résolution | prévision météorologique | Murphy (1973) |
| la force d'un agent ou d'un deck | modèle de Bradley-Terry ; classement Elo | statistique | Bradley et Terry (1952) ; Elo (1978) |
| les matchups qui tournent en rond | évaluation non transitive | apprentissage automatique | Balduzzi et al. (2018) |
| l'importance d'une ressource | indices de Sobol | analyse de sensibilité | Sobol (2001) ; Saltelli et al. (2008) |
| expliquer une évaluation | valeur de Shapley ; SHAP | théorie des jeux, IA | Shapley (1953) ; Lundberg et Lee (2017) |

---

### 24.1 Le banc de parties appariées

**En bref.** On joue les deux versions sur les mêmes mélanges et on compare partie par partie. Le hasard commun s'annule, et il faut trois à quatre fois moins de parties.

**Nature :** protocole.

**Énoncé (joueur) :** pour savoir si une carte est meilleure qu'une autre, je joue les mêmes parties avec l'une puis avec l'autre.

**Modèle local.** Une partie est une fonction des deux mélanges et des décisions (2.4). Le banc apparié joue chaque paire de mélanges $(\omega_1, \omega_2)$ deux fois, une fois par version comparée, et mesure la **différence** de résultat. L'estimateur de la différence de valeur est la moyenne des différences :

$$\hat\Delta = \frac{1}{n}\sum_{k=1}^{n} \big[\, W_A(\omega_k) - W_B(\omega_k) \,\big].$$

Sa variance est $\mathrm{Var}(W_A - W_B)/n = \big[\mathrm{Var}(W_A) + \mathrm{Var}(W_B) - 2\,\mathrm{Cov}(W_A, W_B)\big]/n$. Plus les deux versions jouent des parties semblables, plus la **covariance** est forte et plus la variance baisse (Glasserman, 2004). C'est l'outil de base des fiches 5.2, 9.1, 16.3 et 18.1.

**Représentation : comment apparier deux decks différents.** Deux decks de 60 cartes n'ont pas les mêmes cartes, alors que veut dire « le même mélange » ? On numérote les 60 emplacements et on tire une seule permutation. Dans le deck A, les emplacements 1 à 20 sont des terrains ; dans le deck B, les emplacements 1 à 18 sont des terrains et les emplacements 19 et 20 des Lightning Bolt. Les deux decks reçoivent la même permutation : ils ne diffèrent que là où les deux cartes changées tombent. C'est un **couplage** des deux lois.

**Exemple : 18 ou 20 terrains, apparié ou non.** On simule 200 000 parties du deck jouet (graine fixée). Le résultat d'une partie est « tuer au tour 5 au plus tard ».

| | 20 terrains | 18 terrains |
|---|---|---|
| tuer au tour 5 au plus tard | 63,5 % | 67,5 % |
| temps de kill moyen | 5,35 tours | 5,21 tours |

L'écart vaut 4 points. On compare les deux façons de le mesurer :

| | Parties indépendantes | Parties appariées |
|---|---|---|
| corrélation entre les résultats A et B | 0 | 0,72 |
| paires où le résultat est le même | — | 87 % |
| variance d'une différence (victoire) | 0,452 | 0,127 |
| variance d'une différence (temps de kill) | 4,86 | 1,09 |
| parties pour voir l'écart de 4 points ($\alpha = 5\,\%$, puissance 80 %) | 2 272 par deck | 641 paires |

L'appariement divise la variance par 3,5 pour la victoire et par 4,4 pour le temps de kill. Dans 87 % des paires, les deux decks font la même chose : ces paires ne coûtent rien en bruit, et seules les 13 % restantes portent l'information. La simulation retrouve aussi la courbe de 9.1 : 39,9 % de kills au tour 4 avec 20 terrains.

**Domaine de validité :** une politique déterministe ou dont l'aléa est lui-même tiré des graines communes. Si les décisions divergent tôt, l'appariement aide moins. Avec un adversaire, il faut aussi apparier son mélange et ses décisions aléatoires.

**Dans le code :** les compétitions et benchmarks du Learner, avec des graines fixées ; à généraliser en banc apparié.

**Liens :** parents ← 2.4, 5.2 ; enfants → 24.2.

---

### 24.2 L'incertitude : bootstrap et intervalles

**En bref.** On rééchantillonne ses propres parties pour voir à quel point le résultat bouge. Sur des paires, il faut rééchantillonner les paires, pas les parties.

**Nature :** protocole.

**Énoncé (joueur) :** 55 % de victoires, c'est bien, mais à quel point j'en suis sûr ?

**Modèle local.** Le **bootstrap** (Efron, 1979) estime l'incertitude d'une statistique en la recalculant sur des rééchantillonnages des données. On tire avec remise $n$ paires de parties parmi les $n$ observées, on recalcule $\hat\Delta$, et on répète ; la dispersion obtenue donne un intervalle de confiance. La méthode ne suppose pas de loi particulière, ce qui convient aux statistiques complexes du guide : des rapports de prix, des indices de Sobol, des valeurs de Shapley.

**Le point clé : rééchantillonner l'unité indépendante.** Sur un banc apparié, l'unité indépendante est la **paire**. Si l'on rééchantillonne les parties de A et celles de B séparément, on casse l'appariement et on retrouve la variance des parties indépendantes.

**Exemple : le même écart, deux intervalles.** On reprend la comparaison de 24.1 sur un échantillon de 1 000 paires seulement, avec 5 000 rééchantillonnages (graine fixée).

| Méthode | Écart estimé (18 moins 20 terrains) | Intervalle à 95 % | Largeur |
|---|---|---|---|
| bootstrap sur les paires | +2,7 points | [+0,5 ; +4,8] | 4,3 points |
| bootstrap de deux échantillons indépendants (autres mélanges pour B) | +2,3 points | [−1,9 ; +6,5] | 8,4 points |

Avec 1 000 paires, le banc apparié voit que 18 terrains font mieux ; 1 000 parties indépendantes par deck ne le voient pas. L'intervalle apparié est deux fois plus étroit, ce qui correspond à la racine du rapport des variances, $\sqrt{3{,}5} \approx 1{,}9$. L'écart vrai, 4 points, est dans les deux intervalles.

**Règle du guide.** Tout chiffre publié dans `mesures/` est accompagné de son intervalle, du nombre de parties et de l'unité rééchantillonnée.

**Liens :** parents ← 23.2, 24.1.

---

### 24.3 Juger une prédiction : les règles de score propres

**En bref.** Une prédiction « 70 % de victoire » se juge sur beaucoup de parties : le score de Brier punit l'écart entre la probabilité annoncée et le résultat, et récompense celui qui dit honnêtement ce qu'il croit.

**Nature :** définition, et un protocole.

**Énoncé (joueur) :** mon évaluation dit « 70 % de chances de gagner ». Comment savoir si elle est bonne ?

**Modèle local.** Une évaluation de position (chapitre 21) annonce une probabilité $q$ de victoire. On la juge avec une **règle de score propre**, une règle qu'un prévisionniste honnête optimise en annonçant sa vraie croyance (Gneiting et Raftery, 2007). Les deux plus courantes :

- **le score de Brier** (Brier, 1950) : $(q - y)^2$, où $y$ vaut 1 en cas de victoire et 0 sinon ; plus il est bas, mieux c'est ;
- **le log-score** : $-\log q$ si victoire, $-\log(1 - q)$ sinon ; il punit très fort une certitude démentie.

Murphy (1973) décompose le score de Brier moyen en trois termes : l'**incertitude** propre aux événements, moins la **résolution** (la capacité à séparer les cas faciles des cas difficiles), plus le défaut de **calibration** (parmi les positions annoncées à 70 %, gagne-t-on 70 % du temps ?).

**Exemple : prédire le kill au tour 5 depuis la main de départ.** Sur le deck jouet, on veut prédire, avant de jouer, si le deck tuera au tour 5 au plus tard. On compare quatre prévisionnistes sur 100 000 parties, les taux ayant été appris sur 100 000 autres (graine fixée) :

| Prévisionniste | Score de Brier | Log-score |
|---|---|---|
| toujours 50 % | 0,250 | 0,693 |
| toujours 63,5 % (le taux moyen) | 0,231 | 0,655 |
| selon le nombre de terrains en main (tableau ci-dessous) | **0,162** | **0,493** |
| le même, mais trop sûr de lui (écarts à 50 % multipliés par 1,6) | 0,175 | 0,598 |

| Terrains dans la main de départ | 0 | 1 | 2 | 3 | 4 | 5 à 7 |
|---|---|---|---|---|---|---|
| prévision apprise | 17 % | 73 % | 89 % | 62 % | 22 % | 0 % |
| fréquence observée (autres parties) | 17 % | 73 % | 89 % | 62 % | 22 % | 0 % |

Le prévisionniste par terrains est **calibré** : ce qu'il annonce arrive. Il a aussi de la **résolution** : il sépare les mains à 89 % des mains à 22 %. Le taux moyen est calibré mais sans résolution : son score est presque l'incertitude seule, $p(1-p)$ avec $p \approx 0{,}635$, soit environ 0,23. Le prévisionniste trop sûr de lui sépare les mêmes cas mais exagère : il perd au score de Brier et beaucoup plus au log-score. Le 0 % pour 5 terrains ou plus est exact : avec 5 terrains dans les 7 cartes de départ, on ne voit que 2 + 4 = 6 sorts avant la fin du tour 5, il en faut 7.

**Prédiction testable :** une évaluation qui utilise les prix fictifs et les horloges (chapitres 5, 9 et 11) a un meilleur score de Brier qu'une évaluation qui ne compte que la vie et les cartes.

**Statut :** à mesurer.

**Liens :** parents ← 9.1, 11.3 ; enfants → 21.5 (juger une évaluation).

---

### 24.4 Classer des agents et des decks

**En bref.** Un seul nombre de force par deck suppose que si A bat B et B bat C, alors A bat C. En Magic, c'est souvent faux, et il faut garder la matrice des matchups.

**Nature :** définition.

**Énoncé (joueur) :** ce deck bat celui-là 60 % du temps, celui-là en bat un troisième 55 % du temps. Lequel est le plus fort ?

**Modèle local.** Le modèle de **Bradley-Terry** (1952) attribue à chaque agent ou deck $j$ une force $\gamma_j$, et modélise la probabilité que $j$ batte $k$ par $\gamma_j / (\gamma_j + \gamma_k)$. Le **classement Elo** (Elo, 1978) en est une version incrémentale, mise à jour après chaque partie ; un écart de $d$ points y correspond à une probabilité de victoire $1/(1 + 10^{-d/400})$.

**Exemple : ce que Bradley-Terry prédit.** A bat B à 60 %, donc $\gamma_A/\gamma_B = 1{,}5$. B bat C à 55 %, donc $\gamma_B/\gamma_C = 1{,}22$. Le modèle en déduit $\gamma_A/\gamma_C = 1{,}83$, donc A bat C à 64,7 %. En Elo, 60 % correspond à un écart de 70 points.

**Limite importante.** Ces modèles supposent un ordre total. En Magic, les matchups forment souvent des **cycles**, comme pierre-feuille-ciseaux (chapitre 20). Si en réalité C bat A à 60 % (un deck de contrôle qui bat l'aggro, qui bat le combo, qui bat le contrôle), Bradley-Terry annonce 64,7 % pour A quand la vérité est 40 % : une erreur de près de 25 points, qu'aucun réglage des forces ne peut corriger. Balduzzi et al. (2018) montrent que les classements de type Elo échouent dans ces cas et proposent des évaluations qui gardent la partie cyclique. Un classement unique perd alors de l'information, et il faut garder la **matrice des matchups** entière.

**Liens :** parents ← 24.1 ; enfants → 20 (les matchups).

---

### 24.5 Ce qui existe et ce qui reste à construire

**En bref.** Le code calcule déjà les probabilités exactes des lignes et des horloges ; il manque le banc apparié générique, les intervalles automatiques et la calibration.

**Nature :** inventaire.

| Outil | Sert à | État |
|---|---|---|
| `scripts/ir_primitive_coverage.py` | mesurer la complétude $\kappa$ de l'IR (2.8) | existe |
| `effect_graph/line_odds.py` | les probabilités exactes de mettre une ligne en place (6.3, 10.1) | existe |
| `effect_graph/castability.py` | la jouabilité par Monte Carlo (6.3) | existe |
| `effect_graph/lethal.py` | l'horloge d'un deck, $F(t)$ (9.1) | existe |
| `effect_graph/factors.py` | les statistiques suivies par deck (2.7, 16) | existe |
| compétitions et benchmarks du Learner | des parties entre agents, avec graines | existe |
| banc apparié générique (24.1) | les prix fictifs, $V(c \mid D)$, le gain d'adaptation | à construire |
| bootstrap et rapports dans `mesures/` | les intervalles (24.2) | à construire |
| SPRT pour accepter une nouvelle version d'agent (23.2) | arrêter tôt les comparaisons | à construire |
| calibration des évaluations (24.3) | juger l'évaluation de position | à construire |
| indices de Sobol par deck (17.2) | choisir les variables suivies | à construire |

**Liens :** parents ← 23 ; enfants → toutes les fiches au statut « à mesurer ».

---

## Ce qui existe

- **Les nombres aléatoires communs** sont la technique de réduction de variance la plus simple de la simulation (Glasserman, 2004).
- **Le bootstrap** (Efron, 1979 ; Efron et Tibshirani, 1993) est l'outil standard pour les intervalles de statistiques complexes.
- **Les règles de score propres** viennent de la prévision météorologique (Brier, 1950 ; Murphy, 1973) et sont aujourd'hui la norme pour juger une probabilité (Gneiting et Raftery, 2007).
- **Les classements Elo et Bradley-Terry** sont partout dans les jeux. Leur échec face aux cycles est étudié par Balduzzi et al. (2018).
- **Ce que cette annexe ajoute :** l'appariement de deux decks différents par un couplage des emplacements, et son gain mesuré (variance divisée par 3,5 sur le deck jouet), un exemple complet de score de Brier sur une prédiction de Magic, et l'inventaire des outils du projet.

## Où ça sert dans le guide

- Le banc apparié (24.1) mesure les prix fictifs (5.2), compare des nombres de terrains (9.1), estime la valeur d'un hoser (16.3) et la valeur marginale d'une carte (18.1).
- Le bootstrap (24.2) accompagne tout chiffre de `mesures/`, en particulier les indices de Sobol (17.2) et les valeurs de Shapley (18.4).
- Les règles de score (24.3) jugent l'évaluation de position du niveau 6 (21.2, 21.5).
- Les classements et leurs limites (24.4) servent au méta (20.5, 20.6).

## À ta table

1. **Teste tes variantes sur les mêmes mains.** Note tes mains de départ et tes pioches, et rejoue-les avec l'autre version. Dans 87 % des cas, les deux versions font la même chose : seules les autres parties t'apprennent quelque chose.
2. **Juge tes pronostics, pas seulement tes résultats.** Avant chaque partie, écris ta chance de gagner. Après cinquante parties, regarde si tes « 70 % » gagnent vraiment sept fois sur dix.
3. **Ne résume pas un méta par un classement.** « Le deck le plus fort » n'existe pas quand les matchups tournent en rond : regarde le tableau des matchups contre ce que tu vas rencontrer.

## Références du chapitre

- Balduzzi, D., Tuyls, K., Pérolat, J., & Graepel, T. (2018). *Re-evaluating evaluation*. NeurIPS 2018. arXiv:1806.02643.
- Bradley, R. A., & Terry, M. E. (1952). *Rank analysis of incomplete block designs: I. The method of paired comparisons*. Biometrika 39(3/4), 324–345.
- Brier, G. W. (1950). *Verification of forecasts expressed in terms of probability*. Monthly Weather Review 78(1), 1–3.
- Efron, B. (1979). *Bootstrap methods: Another look at the jackknife*. Annals of Statistics 7(1), 1–26.
- Efron, B., & Tibshirani, R. J. (1993). *An Introduction to the Bootstrap*. Chapman & Hall.
- Elo, A. E. (1978). *The Rating of Chessplayers, Past and Present*. Arco.
- Glasserman, P. (2004). *Monte Carlo Methods in Financial Engineering*. Springer.
- Gneiting, T., & Raftery, A. E. (2007). *Strictly proper scoring rules, prediction, and estimation*. Journal of the American Statistical Association 102(477), 359–378.
- Lundberg, S. M., & Lee, S.-I. (2017). *A unified approach to interpreting model predictions*. NeurIPS 2017.
- Murphy, A. H. (1973). *A new vector partition of the probability score*. Journal of Applied Meteorology 12, 595–600.
- Saltelli, A., Ratto, M., Andres, T., Campolongo, F., Cariboni, J., Gatelli, D., Saisana, M., & Tarantola, S. (2008). *Global Sensitivity Analysis: The Primer*. Wiley.
- Shapley, L. S. (1953). *A value for n-person games*. Dans *Contributions to the Theory of Games II*, Annals of Mathematics Studies 28. Princeton University Press.
- Sobol, I. M. (2001). *Global sensitivity indices for nonlinear mathematical models and their Monte Carlo estimates*. Mathematics and Computers in Simulation 55(1–3), 271–280.
