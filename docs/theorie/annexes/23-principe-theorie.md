# 23. Comment un principe devient théorie

Vendredi soir, un ami pose son nouveau deck sur la table : « Il est meilleur que l'ancien, j'en ai gagné 7 sur 10. » Tout le monde hoche la tête. Pourtant, avec dix parties, un deck qui gagne exactement une fois sur deux fait 7 sur 10 ou mieux dans 17 % des cas. Les joueurs ont accumulé des principes précieux : « qui est le beatdown ? », « ne manque pas tes land drops », « Force of Will est mauvais contre l'aggro ». Le guide veut les transformer en **théorie** : des énoncés précis, avec leur domaine de validité, et soit démontrés, soit confrontés aux données. Cette annexe décrit ce passage. Elle montre comment écrire un principe pour qu'une mesure puisse le contredire, combien de parties il faut pour voir un écart de 3 points, comment s'arrêter plus tôt quand les données sont nettes, et comment ne pas se laisser piéger quand on teste vingt cartes à la fois.

> **Ce que cette annexe pose.** Les annexes ne sont pas un niveau de l'échelle : elles n'ajoutent ni ne retirent d'hypothèse de jeu. Elles disent comment **établir** un énoncé du guide, par une preuve ou par une mesure. Les règles de forme (le modèle de fiche et les quatre natures d'énoncé) sont dans [methode.md](../methode.md). Cette annexe suppose seulement qu'on sait jouer des parties en grand nombre, avec des graines fixées, comme le fait le moteur du projet. Les nombres de parties calculés ici supposent des parties **indépendantes**, sauf mention contraire.

## Le pont

| Concept du guide | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| une hypothèse et sa prédiction testable | la réfutabilité | philosophie des sciences | Popper (1959) |
| comparer deux versions d'un deck ou d'un agent | test d'hypothèse ; risque de première et de seconde espèce | statistique | Neyman et Pearson (1933) |
| combien de parties jouer avant de conclure | puissance d'un test, taille d'échantillon | statistique | Cohen (1988) |
| décider tôt qu'une version est meilleure | test séquentiel du rapport de vraisemblance (SPRT) | statistique | Wald (1945) ; Wald et Wolfowitz (1948) |
| tester beaucoup de cartes à la fois | erreur de famille (Bonferroni) ; taux de fausses découvertes | statistique | Dunn (1961) ; Benjamini et Hochberg (1995) |
| chercher jusqu'à trouver une mesure qui confirme | le « jardin aux sentiers qui bifurquent » ; flexibilité d'analyse | méthodologie | Simmons et al. (2011) ; Gelman et Loken (2014) |
| annoncer le protocole avant la mesure | préenregistrement | méthodologie | Nosek et al. (2018) |
| refaire une mesure avec d'autres graines | reproductibilité | apprentissage par renforcement | Henderson et al. (2018) |

---

### 23.1 Un principe de joueur est une hypothèse mal posée

**En bref.** Un principe devient une hypothèse quand on dit de quoi il parle, où il s'applique, ce qu'il prédit, et quel résultat le rendrait faux.

**Nature :** définition.

**Énoncé (joueur) :** « Force of Will est mauvais contre l'aggro » est vrai la plupart du temps, mais pas toujours. Quand exactement ?

**Modèle local.** Un principe de joueur devient une **hypothèse** au sens du guide quand on précise quatre choses :

1. **la quantité** dont il parle, par exemple la valeur marginale $V(c \mid D)$ d'une carte (chapitre 18) ou un prix fictif (5.2) ;
2. **le domaine** : quels decks, quels matchups, quelle phase de la partie ;
3. **la prédiction** : un signe, un ordre, une pente ou une valeur, avec la précision attendue ;
4. **la réfutation** : quel résultat de mesure prouverait que l'hypothèse est fausse.

Le quatrième point est le critère de **réfutabilité** de Popper (1959). Un énoncé qui ne peut être contredit par aucune mesure n'est pas une hypothèse : c'est une définition ou une opinion.

**Exemple.** « Force of Will est mauvais contre l'aggro » devient : *dans un deck de contrôle bleu, contre un deck dont la courbe de mana a une moyenne inférieure à 2, $V(\text{Force of Will} \mid D) < V(\text{carte neutre} \mid D)$.* Cette hypothèse est réfutée si l'intervalle de confiance de la différence mesurée est entièrement positif.

**Exemple : un principe qu'on ne peut pas réfuter.** « Force of Will est bon quand on le joue bien. » Toute partie perdue avec Force of Will sera attribuée à un mauvais usage, toute partie gagnée à un bon usage. Aucune mesure ne peut contredire cet énoncé : il ne dit rien. Pour en faire une hypothèse, il faut définir « bien jouer » sans regarder le résultat, par exemple « le garder pour une menace dont le prix fictif dépasse celui de deux cartes » (15.2), puis mesurer.

**Liens :** parents ← [methode.md](../methode.md) ; enfants → 23.2, 25.

---

### 23.2 Tester une hypothèse : erreurs, puissance et tests séquentiels

**En bref.** Pour voir qu'un deck gagne 53 % au lieu de 50 %, il faut environ 2 200 parties. Les parties appariées et le test séquentiel divisent ce coût.

**Nature :** définition, et un protocole.

**Énoncé (joueur) :** après 10 parties, mon nouveau deck gagne 7 fois. Est-il meilleur ?

**Modèle local.** Comparer deux versions (deux decks, deux agents, une carte contre une autre) est un **test d'hypothèse** (Neyman et Pearson, 1933). On fixe deux risques :

- $\alpha$, le risque de **première espèce** : déclarer une différence qui n'existe pas ;
- $\beta$, le risque de **seconde espèce** : manquer une différence qui existe.

La **puissance** du test est $1 - \beta$ : la probabilité de voir l'écart quand il existe. Avec des parties indépendantes, le taux de victoire estimé $\hat p$ sur $n$ parties a un écart-type $\sqrt{p(1-p)/n}$. Pour $p$ proche de 0,5, cet écart-type vaut environ $0{,}5/\sqrt n$. Pour détecter un écart $\delta$ avec un risque $\alpha$ bilatéral et une puissance $1-\beta$, il faut environ

$$n \approx \left( \frac{z_{1-\alpha/2}\sqrt{p_0(1-p_0)} + z_{1-\beta}\sqrt{p_1(1-p_1)}}{\delta} \right)^2$$

parties, où $z_u$ est le quantile de la loi normale (Cohen, 1988). Le nombre de parties croît comme $1/\delta^2$ : un écart deux fois plus petit demande quatre fois plus de parties.

**Exemple 1 : les 7 victoires sur 10.** Si le deck gagne en vérité une partie sur deux, la probabilité d'en gagner 7 ou plus sur 10 est de 17,2 %. Le test bilatéral donne une valeur p de 0,34. L'intervalle de confiance exact (Clopper-Pearson) à 95 % du taux de victoire va de 35 % à 93 %. Dix parties ne disent presque rien.

**Exemple 2 : détecter 3 points avec 80 % de puissance.** On veut savoir si un deck gagne 53 % contre une référence connue à 50 %, avec $\alpha = 5\,\%$ bilatéral et une puissance de 80 % ($z_{0,975} = 1{,}96$, $z_{0,8} = 0{,}84$) :

| Situation | Parties nécessaires |
|---|---|
| un deck, contre une référence connue à 50 % | 2 178 |
| deux decks, mesurés sur des parties indépendantes | 4 355 par deck, 8 711 en tout |
| deux decks, sur les mêmes mélanges, corrélation des résultats 0,5 | 2 176 paires |
| deux decks, sur les mêmes mélanges, corrélation 0,8 | 871 paires |
| deux decks, sur les mêmes mélanges, corrélation 0,9 | 435 paires |

Le calcul exact avec la loi binomiale donne, pour 2 178 parties, une puissance de 79 % (la loi est discrète, l'approximation normale arrondit à peine). Comparer deux decks coûte deux fois plus que comparer un deck à une valeur connue, parce que les deux estimations sont bruitées. L'appariement rattrape ce coût, et au-delà dès que la corrélation dépasse 0,5. La corrélation obtenue sur un vrai banc est mesurée en 24.1 : environ 0,72 pour le deck jouet de Lightning Bolt.

Deux techniques réduisent donc ce coût :

- **les parties appariées** avec nombres aléatoires communs (5.2, 24.1) : on compare les deux versions sur les mêmes mélanges, ce qui retire une grande part de la variance due au hasard ;
- **le test séquentiel du rapport de vraisemblance** (SPRT, Wald, 1945) : on s'arrête dès que les données sont assez concluantes, dans un sens ou dans l'autre. Les développeurs du moteur d'échecs Stockfish l'utilisent pour accepter ou rejeter chaque modification du moteur (littérature d'ingénierie).

**Représentation : le SPRT est une course entre deux barrières.** Après chaque partie, on ajoute au score $\Lambda$ le logarithme du rapport de vraisemblance : $\ln(p_1/p_0)$ en cas de victoire, $\ln\big((1-p_1)/(1-p_0)\big)$ en cas de défaite. On accepte $H_1$ quand $\Lambda \ge \ln\big((1-\beta)/\alpha\big)$ et $H_0$ quand $\Lambda \le \ln\big(\beta/(1-\alpha)\big)$. C'est une marche aléatoire entre deux barrières, et la durée du test est un **temps de premier passage**, exactement comme l'horloge d'un deck (9.1). Wald et Wolfowitz (1948) ont montré que, parmi tous les tests dont les deux risques ne dépassent pas ceux d'un SPRT, le SPRT demande en moyenne le moins d'observations, sous $H_0$ comme sous $H_1$.

**Exemple 3 : un SPRT entre 50 % et 53 %.** On prend $p_0 = 0{,}50$, $p_1 = 0{,}53$ et $\alpha = \beta = 5\,\%$. Les barrières sont à $\pm 2{,}944$ ; une victoire ajoute $+0{,}0583$, une défaite $-0{,}0619$. On simule 20 000 tests (graine fixée) pour chaque valeur vraie :

| Taux de victoire vrai | Conclut « meilleur » | Parties en moyenne | Médiane | 9 tests sur 10 finissent avant |
|---|---|---|---|---|
| 47 % | 0,01 % | 550 | 493 | 900 |
| 50 % | 4,9 % | 1 493 | 1 188 | 2 881 |
| 53 % | 94,9 % | 1 503 | 1 197 | 2 917 |
| 56 % | 99,99 % | 544 | 490 | 870 |

Un test à taille fixe avec les mêmes risques (unilatéral, 5 % et 5 %) demande 3 001 parties. Le SPRT en demande deux fois moins en moyenne quand la vérité est l'une des deux hypothèses, et plus de cinq fois moins quand l'écart réel est plus grand que prévu. La formule approchée de Wald donne 1 470 parties en moyenne sous chaque hypothèse ; la simulation confirme. Le revers : la durée est variable, et un test sur dix dépasse 2 900 parties.

**Prédiction testable :** à précision égale, les parties appariées demandent nettement moins de parties que des parties indépendantes. Le gain dépend de la corrélation entre les résultats appariés.

**Protocole :** mesurer la corrélation entre les résultats de paires de parties sur les mêmes mélanges, pour quelques comparaisons typiques, et en déduire le gain.

**Statut :** à mesurer sur des comparaisons réelles ; sur le deck jouet de Lightning Bolt, le gain est calculé en 24.1.

**Liens :** parents ← 5.2, 23.1 ; enfants → 24 (outils de mesure).

---

### 23.3 Tester beaucoup de choses à la fois

**En bref.** Si on teste vingt cartes, une sortira « significative » par pur hasard. La procédure de Benjamini et Hochberg garde la part de fausses alertes sous contrôle.

**Nature :** définition, et une règle.

**Énoncé (joueur) :** j'ai mesuré la valeur des 60 cartes de mon deck, et 3 semblent mauvaises. Le sont-elles vraiment ?

**Modèle local.** Quand on fait beaucoup de tests, certains sortent « significatifs » par hasard. Avec 60 tests au risque $\alpha = 0{,}05$, on attend environ 3 fausses alertes même si aucune carte n'est mauvaise. Deux corrections existent :

- la correction de **Bonferroni** (Dunn, 1961) teste chaque carte au risque $\alpha/m$, pour $m$ tests. Elle contrôle l'**erreur de famille**, la probabilité d'avoir au moins une fausse alerte. Elle est sûre mais très prudente ;
- la procédure de **Benjamini et Hochberg** (1995) contrôle le **taux de fausses découvertes**, c'est-à-dire la part de fausses alertes parmi les résultats déclarés. On trie les valeurs p, $p_{(1)} \le \dots \le p_{(m)}$, on cherche le plus grand rang $k$ tel que $p_{(k)} \le q\,k/m$, et on déclare les $k$ premières. Elle garde plus de vraies découvertes.

**Exemple : 20 cartes, dont 3 vraiment différentes.** On simule une mesure jouet (graine fixée) : 20 cartes, 17 sans effet et 3 dont l'effet vaut trois erreurs-types. Chaque test donne une valeur p. Triées, les six premières sont :

| Rang $k$ | Valeur p | Carte vraiment différente ? | Seuil brut | Seuil de Bonferroni | Seuil BH $0{,}05\,k/20$ |
|---|---|---|---|---|---|
| 1 | 0,0003 | oui | 0,05 | 0,0025 | 0,0025 |
| 2 | 0,0018 | oui | 0,05 | 0,0025 | 0,0050 |
| 3 | 0,0041 | oui | 0,05 | 0,0025 | 0,0075 |
| 4 | 0,0201 | non | 0,05 | 0,0025 | 0,0100 |
| 5 | 0,192 | non | 0,05 | 0,0025 | 0,0125 |
| 6 | 0,206 | non | 0,05 | 0,0025 | 0,0150 |

Les 14 autres valeurs p sont toutes au-dessus de 0,2. Le seuil brut déclare 4 cartes, dont une fausse alerte. Bonferroni n'en déclare qu'une : il manque deux vraies cartes. Benjamini-Hochberg déclare les 3 vraies, et seulement elles. Ce tirage a été choisi parmi les premières graines pour montrer les trois comportements ; voici ce qui se passe en moyenne, sur 100 000 répétitions :

| Méthode | Taux de fausses découvertes | Au moins une fausse alerte | Part des 3 vraies cartes trouvées |
|---|---|---|---|
| seuil brut 0,05 | 21 % | 58 % | 85 % |
| Bonferroni | 1,9 % | 4,1 % | 49 % |
| Benjamini-Hochberg, $q = 0{,}05$ | 4,2 % | 12 % | 59 % |

Benjamini-Hochberg tient sa promesse : moins de 5 % de fausses découvertes. Il trouve plus de vraies cartes que Bonferroni. Le seuil brut trouve le plus de vraies cartes, mais une carte déclarée sur cinq est une fausse alerte.

**Règle du guide.** Toute mesure qui porte sur plusieurs cartes, plusieurs matchups ou plusieurs paramètres à la fois indique le nombre de tests et la correction appliquée. Par défaut : Benjamini-Hochberg à $q = 0{,}05$ pour chercher des pistes, Bonferroni quand une seule fausse alerte coûterait cher (par exemple retirer une carte d'une liste de tournoi).

**Liens :** parent ← 23.2 ; enfant → 18 (la valeur des cartes).

---

### 23.4 Préenregistrer, reproduire, versionner

**En bref.** Si on essaie dix analyses et qu'on garde celle qui marche, on a quatre chances sur dix de « trouver » un effet qui n'existe pas. Écrire le protocole avant de mesurer l'empêche.

**Nature :** règles de méthode.

**Énoncé (joueur) :** si je cherche assez longtemps, je finirai par trouver une mesure qui confirme ce que je pensais.

**Modèle local.** Le piège a un nom : le **jardin aux sentiers qui bifurquent** (Gelman et Loken, 2014). Chaque choix d'analyse fait après avoir vu les données (quels matchups garder, à partir de quel tour compter, quelles parties exclure) ouvre un nouveau test, même si on n'en fait qu'un. Simmons et al. (2011) ont montré par simulation que quelques libertés de ce genre suffisent à rendre « significatif » presque n'importe quoi.

**Exemple : dix façons de regarder.** Si l'on essaie dix analyses indépendantes au risque de 5 % et qu'on garde la meilleure, la probabilité d'au moins un « effet » faux vaut $1 - 0{,}95^{10} = 40\,\%$. Avec vingt analyses, 64 %. Les analyses réelles ne sont pas indépendantes, ce qui baisse un peu ces chiffres, mais l'ordre de grandeur reste.

Trois règles protègent contre ce biais :

1. **Préenregistrer.** Le protocole de chaque fiche (la quantité, le domaine, la prédiction, la réfutation) est écrit **avant** la mesure (Nosek et al., 2018). C'est le rôle des champs *Prédiction testable* et *Protocole* du modèle de fiche.
2. **Reproduire.** Une mesure se refait avec d'autres graines aléatoires. En apprentissage par renforcement, Henderson et al. (2018) ont montré que les résultats publiés changent souvent d'une graine à l'autre, et que beaucoup de comparaisons ne tiennent pas.
3. **Versionner.** Une mesure dépend de la **politique** des agents qui jouent les parties. Chaque résultat indique la version des agents, du moteur et des decks. Une mesure obtenue avec une politique ancienne est périmée quand la politique change : c'est la boucle d'amélioration statistique et décisions décrite dans [le modèle de force des decks](../../modele-force-deck.md) et en 21.4.

**Liens :** parents ← 23.1, 23.2 ; enfants → 21, 25.

---

## Ce qui existe

- **Les tests d'hypothèse et le calcul de puissance** sont des classiques depuis Neyman et Pearson (1933) ; Cohen (1988) en a fait un manuel pratique, avec des tables de taille d'échantillon.
- **Le SPRT** (Wald, 1945) et son optimalité (Wald et Wolfowitz, 1948) sont la base des tests séquentiels. Le cadre *Fishtest* de Stockfish l'applique à grande échelle pour accepter ou rejeter des modifications d'un moteur de jeu : c'est le précédent le plus proche de ce que le guide propose pour les agents de Magic.
- **Les tests multiples** : Bonferroni (Dunn, 1961) et Benjamini et Hochberg (1995) sont les deux références standard.
- **La crise de reproductibilité** a rendu ces règles populaires : Simmons et al. (2011) en psychologie, Henderson et al. (2018) en apprentissage par renforcement. Le préenregistrement (Nosek et al., 2018) est la réponse la plus répandue.
- **Ce que cette annexe ajoute :** les ordres de grandeur pour Magic (combien de parties pour 3 points, ce que gagne l'appariement, ce que gagne le SPRT) et la règle de forme qui oblige chaque principe de joueur à dire ce qui le réfuterait.

## Où ça sert dans le guide

- Chaque fiche au statut « à mesurer » applique 23.1 : sa *Prédiction testable* et son *Protocole* sont écrits avant la mesure.
- Les comparaisons de decks et de nombres de terrains (9.1), la valeur marginale d'une carte (18.1) et le gain d'un hoser (16.3) sont des tests de 23.2, sur parties appariées.
- La mesure de la valeur de toutes les cartes d'un deck (chapitre 18) et des indices de Sobol (17.2) relève de 23.3.
- Au niveau 6, la boucle entre statistiques et décisions (21.4) dépend de 23.4 : chaque mesure dit sous quelle politique elle a été obtenue. Le chapitre 22 dit où ces outils cessent de suffire.

## À ta table

1. **Ne conclus rien sur 10 parties.** 7 victoires sur 10 laissent un taux vrai entre 35 % et 93 %. Pour voir 3 points d'écart, il faut de l'ordre de 2 000 parties : c'est le travail d'un ordinateur, pas d'un vendredi soir.
2. **Compare sur les mêmes mains.** Si tu testes deux versions de ton deck, joue les mêmes mains de départ et les mêmes pioches avec l'une puis l'autre. Tu divises le nombre de parties nécessaires par trois ou plus.
3. **Écris ton hypothèse avant de regarder.** « Je pense que la 4ᵉ copie de cette carte est mauvaise contre l'aggro, et je le croirai si… » : sinon, tu trouveras toujours une façon de regarder les résultats qui te donne raison.

## Références du chapitre

- Benjamini, Y., & Hochberg, Y. (1995). *Controlling the false discovery rate: A practical and powerful approach to multiple testing*. Journal of the Royal Statistical Society B 57(1), 289–300.
- Cohen, J. (1988). *Statistical Power Analysis for the Behavioral Sciences* (2e éd.). Lawrence Erlbaum Associates.
- Dunn, O. J. (1961). *Multiple comparisons among means*. Journal of the American Statistical Association 56(293), 52–64.
- Gelman, A., & Loken, E. (2014). *The statistical crisis in science*. American Scientist 102(6), 460. DOI 10.1511/2014.111.460.
- Henderson, P., Islam, R., Bachman, P., Pineau, J., Precup, D., & Meger, D. (2018). *Deep reinforcement learning that matters*. AAAI 2018.
- Neyman, J., & Pearson, E. S. (1933). *On the problem of the most efficient tests of statistical hypotheses*. Philosophical Transactions of the Royal Society A 231, 289–337.
- Nosek, B. A., Ebersole, C. R., DeHaven, A. C., & Mellor, D. T. (2018). *The preregistration revolution*. PNAS 115(11), 2600–2606.
- Popper, K. (1959). *The Logic of Scientific Discovery*. Hutchinson.
- Simmons, J. P., Nelson, L. D., & Simonsohn, U. (2011). *False-positive psychology: Undisclosed flexibility in data collection and analysis allows presenting anything as significant*. Psychological Science 22(11), 1359–1366.
- Wald, A. (1945). *Sequential tests of statistical hypotheses*. Annals of Mathematical Statistics 16(2), 117–186.
- Wald, A., & Wolfowitz, J. (1948). *Optimum character of the sequential probability ratio test*. Annals of Mathematical Statistics 19(3), 326–339.
- Stockfish, *Fishtest* : le cadre de test distribué du moteur d'échecs Stockfish, qui accepte ou rejette les modifications par SPRT. tests.stockfishchess.org (littérature d'ingénierie).
