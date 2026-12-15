# 25. Hiérarchiser les arguments

Fin de soirée, deux joueurs discutent d'une carte. L'un cite un article d'un joueur professionnel : « elle est excellente dans ce matchup ». L'autre sort son carnet : « j'ai 200 parties, elle gagne moins de la moitié du temps ». Un troisième a fait le calcul exact de ses chances de la lancer au tour 2. Qui croire ? Une décision de Magic s'appuie sur des arguments de natures très différentes : un calcul exact, une simulation, l'avis d'un grand joueur, une intuition. Cette annexe les range par **niveau de preuve**, sur le modèle de la médecine fondée sur les preuves, qui classe les études selon la confiance qu'on peut leur accorder (Guyatt et al., 2008). Elle montre ensuite comment combiner deux arguments par la règle de Bayes, avec un exemple chiffré où l'avis d'expert pèse autant que 40 parties. Ce classement sert enfin à **expliquer** une décision : l'agent dit sur quel niveau de preuve repose son choix.

> **Ce que cette annexe pose.** Comme toutes les annexes, elle n'est pas un niveau de l'échelle et n'ajoute aucune hypothèse de jeu. Attention à ne pas confondre : les **niveaux du guide** (1 à 6) disent quelles hypothèses de jeu on retire ; les **niveaux de preuve** (1 à 6 aussi, dans le tableau de 25.1) disent comment un argument a été établi. Un calcul exact du niveau 1 du guide (le solitaire) est un argument de niveau de preuve 2 ; une mesure au niveau 6 du guide est au mieux de niveau de preuve 3.

## Le pont

| Concept du guide | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| les niveaux de preuve | gradation de la qualité des preuves | médecine fondée sur les preuves | Guyatt et al. (2008) |
| combiner des arguments | mise à jour bayésienne ; loi a priori conjuguée (bêta-binomiale) | statistique | Bayes (1763) ; Jaynes (2003) ; Gelman et al. (2013) |
| se méfier d'un « significatif » isolé | bon usage des valeurs p | statistique | Wasserstein et Lazar (2016) |
| dire pourquoi un coup est meilleur | attribution par la valeur de Shapley | théorie des jeux, IA | Lundberg et Lee (2017) |

---

### 25.1 Les niveaux de preuve

**En bref.** « Je l'ai démontré » bat « je l'ai calculé », qui bat « je l'ai mesuré », qui bat « un pro l'a dit », qui bat « je le sens ». Mais chacun ne vaut que dans son domaine.

**Nature :** définition.

**Énoncé (joueur) :** « je l'ai calculé » vaut plus que « je le sens ».

**Modèle local.** On classe un argument selon la façon dont il a été établi, du plus fort au plus faible :

| Niveau | Nature | Exemple |
|---|---|---|
| **1. Démontré** | un théorème ou un axiome de règle | « le joueur qui commence ne pioche pas au premier tour » (CR 103.8) ; la condition de Hall pour le mana (6.2) |
| **2. Calculé exactement** | un calcul exact sous des hypothèses explicites | la probabilité d'avoir le delirium au tour 3 (8.3) |
| **3. Mesuré causalement** | une mesure par parties appariées, avec intervalle, sous la politique actuelle | $V(c \mid D)$ mesuré par le banc apparié (24.1) |
| **4. Mesuré par corrélation** | une association observée dans des données de parties ou de decks | le *lift* d'EDHREC ; un taux de victoire brut sur MTG Arena |
| **5. Expertise** | un principe de joueur reconnu, non encore testé | « Who's the Beatdown? » (Flores, 1999) |
| **6. Intuition** | un avis non argumenté | « cette carte a l'air forte » |

**Règles de lecture :**

- un argument de niveau supérieur l'emporte sur un argument de niveau inférieur **dans son domaine de validité** ;
- hors de ce domaine, il ne dit rien. Un calcul exact sous l'hypothèse « pas d'interaction » ne contredit pas une mesure faite avec interaction ;
- un argument de niveau 5 est une **hypothèse en attente** (23.1). Le guide le formule pour qu'il puisse monter au niveau 3.

**Exemple : deux arguments qui ne se contredisent pas.** Le calcul de 9.1 (niveau de preuve 2, ou 3 quand il passe par une simulation appariée) dit que le deck jouet de Lightning Bolt tue plus vite avec 16 à 18 terrains qu'avec 20 : 67,5 % de kills au tour 5 avec 18 terrains, 63,5 % avec 20 (24.1). Un joueur expérimenté répond : « contre un deck à Wasteland, joue 20 terrains ». Les deux peuvent avoir raison, car le calcul est fait au niveau 1 du guide, sans adversaire, et l'avis d'expert parle d'une partie avec interaction, où l'adversaire détruit des terrains (le déni de ressources, 20.4). Le calcul ne réfute pas l'expert ; il dit seulement ce que coûtent les deux terrains de plus quand l'adversaire ne les détruit pas : 4 points de kills au tour 5.

**Exemple : pourquoi la corrélation est au-dessous de la causalité.** Sur MTG Arena, une carte que les joueurs ne gardent que dans leurs meilleures mains aura un fort taux de victoire « quand elle est jouée », même si elle est médiocre : elle est jouée quand la partie va déjà bien. C'est un **biais de sélection**. Le banc apparié l'évite, parce qu'il change la carte et seulement la carte, sur les mêmes mélanges.

**Liens :** parents ← [methode.md](../methode.md), 23 ; enfants → 21 (expliquer une évaluation).

---

### 25.2 Combiner des arguments : la mise à jour bayésienne

**En bref.** L'avis d'expert donne un point de départ, les parties le déplacent. Avec 20 parties, l'expert pèse encore lourd ; avec 200, ce sont les parties qui décident.

**Nature :** définition.

**Énoncé (joueur) :** les pros disent que cette carte est forte, mais mes 200 parties disent le contraire. Que croire ?

**Modèle local.** La règle de Bayes combine une **croyance a priori** et des **données** :

$$P(H \mid \text{données}) \propto P(\text{données} \mid H) \cdot P(H).$$

L'avis d'expert (niveau 5) fixe l'a priori $P(H)$ ; les mesures (niveaux 3 et 4) apportent la vraisemblance. Avec peu de données, l'a priori domine ; avec beaucoup, les données l'emportent (Jaynes, 2003). C'est une façon rigoureuse de dire « les pros ont probablement raison, sauf si mes données sont nombreuses et propres ».

**Représentation : la loi bêta, ou l'expert compté en parties.** Pour un taux de victoire $p$, on écrit l'a priori comme une **loi bêta** $\mathrm{Beta}(a, b)$. Elle se lit comme « $a$ victoires et $b$ défaites déjà vues ». Après $w$ victoires sur $n$ parties, la loi a posteriori est $\mathrm{Beta}(a + w,\ b + n - w)$ : on ajoute simplement les parties (Gelman et al., 2013). Le poids de l'expert est $a + b$, en nombre de parties équivalentes.

**Exemple : l'expert contre le carnet.** Les pros annoncent 55 % de victoires pour ce deck dans ce matchup. On leur accorde le poids de 40 parties : a priori $\mathrm{Beta}(22, 18)$, de moyenne 55 %. Le carnet donne 92 victoires sur 200 parties (46 %).

| Ce qu'on sait | Taux de victoire estimé | Intervalle à 95 % | $P(p > 50\,\%)$ |
|---|---|---|---|
| l'expert seul | 55,0 % | [39,6 % ; 69,9 %] | 74 % |
| l'expert, puis 9 victoires sur 20 parties | 51,7 % | [39,1 % ; 64,1 %] | 60 % |
| l'expert, puis 92 victoires sur 200 parties | 47,5 % | [41,2 % ; 53,8 %] | 22 % |
| les 200 parties seules (a priori uniforme) | 46,0 % | [39,2 % ; 52,9 %] | 13 % |

Avec 20 parties, l'expert garde le dessus : on croit encore plutôt que le deck est favori. Avec 200 parties, les données dominent, mais l'expert tire encore l'estimation de 1,5 point vers le haut et fait passer la probabilité d'être favori de 13 % à 22 %. Aucun des deux arguments n'efface l'autre ; leurs poids sont explicites. Si les 200 parties sont des parties de mauvaise qualité (adversaires mal joués, versions anciennes, 23.4), on le dit en leur donnant moins de poids, pas en les ignorant.

**Mise en garde.** Un résultat « statistiquement significatif » isolé n'est pas une preuve forte. Une valeur p ne mesure ni la taille de l'effet, ni la probabilité que l'hypothèse soit vraie (Wasserstein et Lazar, 2016). Le guide publie donc des **intervalles** (24.2) plutôt que des verdicts « significatif » ou « non significatif ».

**Liens :** parents ← 23.2, 25.1 ; enfant → 21.

---

### 25.3 Expliquer une décision par ses arguments

**En bref.** Une bonne explication donne le coup, l'écart avec le deuxième meilleur coup et son incertitude, les raisons, et le niveau de preuve de chaque raison.

**Nature :** règle de présentation.

**Énoncé (joueur) :** je veux savoir **pourquoi** c'est le meilleur coup.

**Modèle local.** Une explication de l'agent (chapitre 21) suit la même structure qu'une fiche :

1. **la conclusion** : le coup choisi, et l'écart de valeur avec le deuxième meilleur coup, avec son incertitude ;
2. **les raisons**, décomposées par concept : la valeur se répartit entre les ressources et les objectifs par la valeur de Shapley (Lundberg et Lee, 2017), et chaque part renvoie à une fiche du guide ;
3. **le niveau de preuve** de chaque raison (25.1).

Un coup est déclaré **seul bon coup** quand son écart avec le deuxième dépasse nettement l'incertitude de la mesure, par exemple deux erreurs-types.

**Exemple : un écart trop petit pour conclure (nombres illustratifs).** L'agent estime deux coups par 400 suites de partie appariées : attaquer donne $W = 62\,\%$, garder les bloqueurs $W = 60\,\%$. Supposons que l'écart-type de la différence appariée, suite par suite, vaille 0,35. L'erreur-type de l'écart est $0{,}35/\sqrt{400} = 1{,}75$ point ; l'écart de 2 points ne vaut que 1,14 erreur-type. L'agent dit donc « attaquer, de peu, et sans certitude », pas « seul bon coup ». Pour qu'un écart de 2 points atteigne deux erreurs-types, il faudrait $(2 \times 0{,}35 / 0{,}02)^2 = 1\,225$ suites. Sans appariement, l'erreur-type serait de 3,4 points : il faudrait environ quatre fois plus de suites.

**Liens :** parents ← 25.1, 25.2 ; enfants → 18, 26.

---

## Ce qui existe

- **Les niveaux de preuve** viennent de la médecine fondée sur les preuves ; le système GRADE (Guyatt et al., 2008) est la référence actuelle. Le guide en adapte l'idée : un essai contrôlé y correspond à notre banc apparié, une étude d'observation à nos statistiques de parties brutes.
- **La mise à jour bayésienne** est classique (Bayes, 1763 ; Jaynes, 2003). Le modèle bêta-binomial est l'exemple de base des manuels (Gelman et al., 2013).
- **Le bon usage des valeurs p** a fait l'objet d'une déclaration officielle de l'American Statistical Association (Wasserstein et Lazar, 2016).
- **Ce que cette annexe ajoute :** un classement des arguments de joueurs selon leur niveau de preuve, la distinction entre niveau de preuve et niveau du guide, et la traduction d'un avis d'expert en un nombre de parties équivalentes.

## Où ça sert dans le guide

- Chaque fiche déclare sa **nature** (axiome, définition, théorème, hypothèse) : c'est le niveau de preuve de son énoncé.
- Les précédents de joueurs cités « comme précédent » (Flores en 12.3, par exemple) sont des arguments de niveau 5 que le guide formalise pour les faire monter.
- L'explication d'une évaluation au niveau 6 (21.3) suit la structure de 25.3.
- La carte des concepts (chapitre 26) montre, pour chaque parcours de joueur, quels maillons sont démontrés et lesquels restent à mesurer.

## À ta table

1. **Demande « dans quel domaine ? » avant « qui a raison ? ».** Un calcul sans adversaire et un conseil contre Wasteland peuvent tous les deux être justes.
2. **Compte l'avis d'un pro comme quelques dizaines de parties.** Il vaut plus que tes 10 premières parties, moins que tes 200 suivantes si elles sont propres.
3. **Quand deux coups se valent presque, ne te reproche pas d'avoir choisi l'autre.** Un écart de 2 points de probabilité de victoire est souvent plus petit que l'incertitude de n'importe quelle estimation.

## Références du chapitre

- Bayes, T. (1763). *An essay towards solving a problem in the doctrine of chances*. Philosophical Transactions of the Royal Society 53, 370–418.
- Flores, M. (1999). *Who's the Beatdown?* The Dojo (littérature de joueurs).
- Gelman, A., Carlin, J. B., Stern, H. S., Dunson, D. B., Vehtari, A., & Rubin, D. B. (2013). *Bayesian Data Analysis* (3e éd.). CRC Press.
- Guyatt, G. H., Oxman, A. D., Vist, G. E., Kunz, R., Falck-Ytter, Y., Alonso-Coello, P., & Schünemann, H. J. (2008). *GRADE: an emerging consensus on rating quality of evidence and strength of recommendations*. BMJ 336(7650), 924–926.
- Jaynes, E. T. (2003). *Probability Theory: The Logic of Science*. Cambridge University Press.
- Lundberg, S. M., & Lee, S.-I. (2017). *A unified approach to interpreting model predictions*. NeurIPS 2017.
- Wasserstein, R. L., & Lazar, N. A. (2016). *The ASA statement on p-values: Context, process, and purpose*. The American Statistician 70(2), 129–133.
