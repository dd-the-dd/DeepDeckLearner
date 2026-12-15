# 17. Les ressources propres à un deck

Ton adversaire joue Death's Shadow. Il est à 8 points de vie, et il casse quand même son Scalding Tarn pour en perdre un de plus. Toi, avec ton deck de créatures, tu n'aurais jamais fait ça. Vous avez raison tous les deux : vous ne regardez pas la même partie. Un joueur de Death's Shadow compte ses points de vie à l'envers. Un joueur de storm compte ses sorts du tour. Un joueur de Murktide Regent compte les éphémères de son cimetière. Ce chapitre explique d'où viennent ces ressources **propres au deck** (17.1), comment mesurer leur importance avec les **indices de Sobol**, calculés sur un petit deck jouet (17.2), et comment choisir l'une d'elles comme unité de compte, le **numéraire** (17.3). Il calcule exactement, dans un modèle de course, quand payer de la vie fait gagner Death's Shadow.

> **Hypothèses.** Celles du niveau 3 (chapitre 13) : les joueurs interagissent, et tout ce qui est en jeu est visible. On ajoute :
>
> - **H31.** Une ressource ne compte pour un deck que si un ludème du deck la lit : dans une condition, un coût, un seuil ou une caractéristique (le principe d'importation, 2.7).
> - **H32.** On mesure l'importance d'une ressource par des **interventions** : on change sa quantité au hasard, indépendamment des autres, sur des mélanges communs et sous des politiques fixées.
> - **H33.** Les prix se lisent au premier ordre autour de l'état : un petit changement d'une ressource change la valeur $W$ à peu près proportionnellement. Le numéraire choisi a un prix non nul.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| Une ressource que le deck rend importante | Variable importée par les ludèmes ; représentation factorisée | IA, systèmes de règles | Piette et al. (2020) ; Boutilier, Dearden et Goldszmidt (2000) |
| « La vie est une ressource » (Death's Shadow) | Prix fictif de signe variable | Optimisation | Luenberger et Ye (2008) ; chapitre 5.3 |
| L'importance d'une ressource pour gagner | Indices de Sobol : premier ordre et total | Analyse de sensibilité | Sobol (2001) ; Homma et Saltelli (1996) ; Saltelli et al. (2008) |
| Ce qui compte, interactions comprises | Effet de Shapley en sensibilité | Analyse de sensibilité, jeux coopératifs | Owen (2014) ; Song, Nelson et Staum (2016) |
| Ne suivre que l'essentiel | Sélection de facteurs (*factor fixing*) | Analyse de sensibilité | Saltelli et al. (2008) |
| La « monnaie » d'un deck | Numéraire, prix relatifs | Économie | Walras (1874) ; Mas-Colell, Whinston et Green (1995) |

---

### 17.1 Une ressource devient importante par les ludèmes du deck

**En bref.** Ce qu'un deck doit surveiller dépend de ses cartes. Une carte peut créer une quantité nouvelle à compter, ou donner un nouveau prix à une ressource que tout le monde a, comme la vie.

**Nature :** définition, un théorème dans un modèle simple, puis une hypothèse.

**Énoncé (joueur) :** dans mon deck Death's Shadow, perdre de la vie me fait gagner. Avec Murktide Regent, mon cimetière est une réserve de mana. Avec Grapeshot, je compte mes sorts du tour. Ce que je dois surveiller dépend des cartes que j'ai mises dans mon deck.

**Modèle local.** Le principe d'importation (2.7) dit qu'une carte $c$ dans une zone $z$ apporte ses observables $O(c, z)$. Au niveau du deck, on prend l'union sur **toutes** ses cartes, y compris celles encore dans la bibliothèque (les variables potentielles de 2.7) :

$$O(D) = \bigcup_{c \in D}\ \bigcup_{z} O(c, z).$$

**Définition (ressource propre au deck).** Une ressource $R$ est **propre au deck** $D$ si elle appartient à $O(D)$ sans appartenir aux variables des règles $O_{\text{règles}}$, ou si c'est une ressource primaire dont un ludème de $D$ **change le prix** : un ludème la lit dans une condition, un coût, un seuil ou une caractéristique.

Il y a donc deux cas.

1. **Une variable nouvelle.** Le ludème crée une quantité que les règles ne suivent pas pour elles-mêmes, ou qu'elles suivent sans jamais l'utiliser.
2. **Une variable primaire re-prix.** Le ludème ne crée rien : il donne un nouveau prix à une ressource que tout le monde a déjà, comme la vie ou le cimetière.

| Ludème (lu dans l'IR) | Ressource | Cas | Ce qui change |
|---|---|---|---|
| Death's Shadow : sa puissance et son endurance baissent de la vie de son contrôleur | vie $L$ | re-prix | le prix de la vie peut changer de signe (ci-dessous) |
| delve : chaque carte exilée du cimetière paie un mana générique | cimetière $g$ | re-prix | le cimetière devient du mana (3.5) |
| Murktide Regent : delve, plus un compteur +1/+1 par éphémère ou rituel exilé | éphémères et rituels au cimetière | nouvelle | une composante du cimetière, filtrée par type |
| Moonshadow : retire un compteur -1/-1 quand une ou plusieurs cartes de permanent vont à mon cimetière | événements « carte de permanent vers mon cimetière » | nouvelle | un **taux d'événements**, pas un stock |
| Barrowgoyf : sa puissance compte les types de cartes dans **tous** les cimetières | types distincts au cimetière, des deux joueurs | nouvelle | les cartes adverses nourrissent la mienne |
| storm (Grapeshot) : une copie par sort lancé avant lui dans le tour | sorts lancés ce tour | nouvelle | un compteur périssable, remis à zéro à chaque tour |
| un gain de vie qui déclenche (une créature qui grandit quand je gagne de la vie) | événements « je gagne de la vie » | nouvelle | la vie devient un flux, pas seulement un stock |

Deux remarques sur ce tableau.

- **Le moteur suit déjà certaines de ces quantités.** Le nombre de sorts lancés dans le tour existe dans toute partie. Mais sans storm ni « second sort », aucune capacité ne le lit : il ne bouge pas la valeur. C'est la carte qui le rend important. Un compteur suivi n'est pas une ressource tant qu'aucun ludème n'en dépend.
- **Le grain compte.** Moonshadow ne lit pas « les cartes de permanent mises au cimetière » mais « les **événements** où une ou plusieurs y vont » (l'agrégation `oneOrMore` de son déclencheur dans l'IR). Un sort qui meule trois terrains d'un coup ne retire qu'un compteur. Une fetchland sacrifiée en retire un. La ressource propre est donc le **nombre d'événements**, et ses pourvoyeurs sont comptés en utilisations, pas en cartes.

**Un théorème dans un modèle simple : le prix de la vie de Death's Shadow change de signe.** Death's Shadow a une puissance $13 - L$ (une 13/13 qui reçoit $-L/-L$). On reprend le modèle de course de 11.3, où l'adversaire gagne si ses dégâts futurs $D$ atteignent ma vie, et on y ajoute mon horloge. Notons $K(L)$ la probabilité que je tue l'adversaire avant qu'il ne me tue, quand ma vie vaut $L$. On suppose $D$ indépendant de mon horloge, et $K$ décroissante en $L$ (une Shadow plus grande tue plus vite). Si la partie se termine par l'une ou l'autre horloge, une écriture de premier ordre de la valeur est :

$$W(L) \approx P(D < L) \cdot K(L).$$

Le prix d'un point de vie se décompose alors en deux **canaux** (deux chemins par lesquels la vie agit sur la victoire) :

$$\Delta_L W \approx P(D = L) \cdot K(L) + P(D < L + 1) \cdot \big[K(L + 1) - K(L)\big].$$

- Le premier terme est le **canal de survie** de 11.3 : positif, concentré là où les dégâts adverses peuvent me tuer.
- Le second est le **canal d'horloge** : négatif, puisque $K(L + 1) < K(L)$.

*Conséquence.* Loin de la létalité adverse, $P(D = L) \approx 0$, et $\Delta_L W < 0$ : payer de la vie est un **gain** (fetchland, Thoughtseize, Street Wraith). Près de la létalité, le canal de survie domine et $\Delta_L W > 0$. Le prix de la vie **change de signe** selon l'état. C'est le phénomène de 5.3, sans changement de condition de victoire : un seul ludème de caractéristique suffit. La décomposition est **notre dérivation**, au premier ordre ; elle ne remplace pas la mesure.

**Exemple : la course de Death's Shadow, calculée exactement.** On prend un modèle de course (11.1) où ma seule créature est Death's Shadow, de force $13 - L$. À chacun de mes tours, j'attaque ; l'attaque passe avec probabilité $3/4$ (sinon, l'adversaire bloque avec une créature jetable). À chacun de ses tours, l'adversaire m'inflige $D \sim \mathrm{Bin}(6, 1/2)$ dégâts, entre 0 et 6, en moyenne 3. Je commence, l'adversaire est à 16. On calcule $W(L)$ exactement par récurrence sur la chaîne de Markov, et on compare avec une créature de force fixe 4 (nombres du modèle, choisis pour l'exemple) :

| Ma vie $L$ | 2 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 12 |
|---|---|---|---|---|---|---|---|---|---|
| $W$ avec Death's Shadow | 6,2 % | 38,7 % | 55,3 % | 64,7 % | 60,2 % | 58,7 % | 64,7 % | 68,6 % | 67,9 % |
| $W$ avec une créature de force 4 | 0,0 % | 0,1 % | 0,5 % | 1,6 % | 4,1 % | 8,6 % | 15,2 % | 23,8 % | 42,8 % |

Trois lectures :

- **Payer 2 points de vie à 8 points de vie** (Thoughtseize, par exemple) fait passer Death's Shadow de 58,7 % à 64,7 % : **+6,0 points**. Le même paiement coûte 6,9 points au deck à force fixe (de 8,6 % à 1,6 %).
- **Payer 2 points de vie à 4 points de vie** fait tomber Death's Shadow de 38,7 % à 6,2 % : **−32,5 points**. Le canal de survie domine.
- Le prix de la vie change de signe **plusieurs fois** entre 5 et 12 : il est négatif de 6 à 8, positif de 8 à 11, négatif de 11 à 12. Ces sauts viennent des **paquets** de dégâts (11.2) : un point de vie de moins fait passer la Shadow à une force qui tue l'adversaire en une attaque de moins, ou non.

La décomposition au premier ordre ci-dessus donne le bon signe dans les deux régimes extrêmes ; la chaîne exacte montre qu'entre les deux, le prix dépend finement de l'état.

**Domaine de validité :** l'écriture $W \approx P(D < L) \cdot K(L)$ suppose que la vie n'agit sur ma victoire que par ces deux canaux, et que l'adversaire n'adapte pas son plan à ma vie (la même limite qu'en 11.3). Elle ignore les cartes qui comptent la vie d'une autre façon.

**Prédiction testable :** dans un deck Death's Shadow, le prix mesuré $\hat\Delta_L W$ (5.2) est **négatif** à vie haute contre un deck lent, et **positif** à vie basse contre du burn. Le même prix mesuré dans un deck sans ludème qui lit la vie est positif partout.

**Protocole :** parties appariées $L$ contre $L + 1$ (5.2) à plusieurs niveaux de vie, avec et sans Death's Shadow en jeu, contre deux decks adverses d'horloges différentes.

**Statut :** changement de signe démontré dans le modèle de course ci-dessus ; à mesurer en parties complètes.

**Dans le code :** `effect_graph/factors.py`. `card_factors` lit les observables de chaque carte sous forme de clés génériques (`stat_key`) ; `deck_factors` fusionne les statistiques identiques du deck et leur associe les cartes qui les lisent (`payoffs`) et celles qui les nourrissent (`feeders`, par `stat_feeders`). L'ensemble des clés produites est une estimation de $O(D)$.

**Liens :** parents ← 2.7, 5.2, 5.3 ; enfants → 17.2, 17.3, 8 (les seuils sur ces ressources), 18.2.

---

### 17.2 Mesurer l'importance d'une ressource : les indices de Sobol

**En bref.** On secoue chaque ressource au hasard, et on regarde quelle part des variations de la probabilité de victoire lui revient. Une ressource qui n'explique rien, ni seule ni avec d'autres, peut être oubliée sans perte.

**Nature :** définition, un théorème cité, puis une hypothèse.

**Énoncé (joueur) :** dans mon deck, il y a peut-être vingt choses que je pourrais compter. Lesquelles changent vraiment l'issue de la partie ? Celles-là, je les suis ; les autres, je les oublie.

**Le problème.** Le principe d'importation (2.7) produit beaucoup de variables. Il faut choisir celles que le playbook d'un deck suivra. Le prix fictif (5.2) mesure l'effet d'**une** unité dans **un** état. On veut ici une mesure **globale** : la part de l'issue de la partie qui dépend d'une ressource, sur toutes les parties et en tenant compte de ses interactions avec les autres.

**Le cadre scientifique : l'analyse de sensibilité globale.** Soit un modèle $Y = f(X_1, \dots, X_k)$ dont les entrées $X_i$ sont **aléatoires et indépendantes**. On cherche à savoir, quand $Y$ varie, « à qui la faute ». La **variance** de $Y$, la moyenne des carrés de ses écarts à sa moyenne, mesure combien elle varie. La décomposition de Sobol (Sobol, 2001) découpe la variance de $Y$ en parts attribuées à chaque entrée et à chaque groupe d'entrées. On en tire deux indices :

- l'**indice de premier ordre**, la part de variance expliquée par $X_i$ seule :

$$S_i = \frac{\mathrm{Var}\big(E[Y \mid X_i]\big)}{\mathrm{Var}(Y)} ;$$

- l'**indice total**, la part de variance où $X_i$ intervient, seule ou en interaction (Homma et Saltelli, 1996) :

$$S^T_i = \frac{E\big[\mathrm{Var}(Y \mid X_{-i})\big]}{\mathrm{Var}(Y)} = 1 - \frac{\mathrm{Var}\big(E[Y \mid X_{-i}]\big)}{\mathrm{Var}(Y)},$$

où $X_{-i}$ désigne toutes les entrées sauf $X_i$. On a toujours $S_i \le S^T_i$. L'écart $S^T_i - S_i$ est la part des **interactions** de $X_i$ avec les autres entrées.

**La transposition en Magic : des doses tirées au hasard.** Les ressources d'une partie ne sont pas indépendantes : un cimetière plein va avec une main vide. On ne peut donc pas appliquer Sobol aux ressources **observées**. On l'applique à des **interventions** :

1. Pour chaque ressource candidate $R$, on définit une **dose** $X_R$ : une perturbation de l'état à un tour fixé, par exemple $X_g \in \{-2, \dots, +2\}$ cartes au cimetière au tour 2, ou $X_L \in \{-4, \dots, +4\}$ points de vie.
2. On tire les doses **indépendamment**, selon un plan d'expérience. L'indépendance est donc garantie par construction.
3. On note $f(x) = W(D;\ \text{doses } x)$, la probabilité de victoire sous les politiques en vigueur. Le hasard du mélange est moyenné dans $f$, avec des nombres aléatoires communs (5.2).

Comme les doses sont **assignées** et non observées, l'effet mesuré est causal : c'est l'opérateur d'intervention $do(X_R = x)$ de Pearl (2009), et non une corrélation entre la ressource et la victoire.

**Théorème (une entrée d'indice total nul peut être fixée).** Si $S^T_i = 0$, alors $f$ ne dépend pas de $X_i$ : fixer $X_i$ à n'importe quelle valeur ne change pas la sortie, presque sûrement.

*Preuve.* $S^T_i = 0$ donne $E[\mathrm{Var}(Y \mid X_{-i})] = 0$. Une espérance de variances, positives, nulle impose $\mathrm{Var}(Y \mid X_{-i}) = 0$ presque sûrement : à $X_{-i}$ fixé, $Y$ ne varie plus avec $X_i$. $\square$

C'est le fondement du **factor fixing** de l'analyse de sensibilité (Saltelli et al., 2008). Le premier ordre ne suffit pas pour ce tri : une entrée peut avoir $S_i = 0$ et agir seulement en interaction. Dans un modèle simplifié, un éphémère de plus au cimetière ne vaut un compteur que si Murktide Regent est lancé, et Murktide sans éphémère ni rituel à exiler reste une 3/3 : l'essentiel de leur effet est dans l'interaction.

**La justification du principe de parcimonie.** Le principe de 2.7 dit de ne suivre que les variables importées. On peut maintenant le chiffrer :

$$\text{on suit } R \iff S^T_R \ge \varepsilon,$$

pour un seuil $\varepsilon$ choisi. Les statistiques du **playbook** d'un deck sont les ressources d'indice total élevé. Le théorème garantit qu'on ne perd presque rien en oubliant les autres : leur contribution à la variance de $f$ est inférieure à $\varepsilon$.

**Exemple : les indices de Sobol d'un deck jouet, calculés exactement.** On imagine un deck Murktide au tour 2, et quatre doses tirées indépendamment :

- $X_g \in \{0, 1, 2, 3, 4\}$, uniforme : les éphémères au cimetière ;
- $X_m \in \{0, 1\}$, avec probabilité $1/2$ chacune : Murktide Regent en main ;
- $X_L \in \{-4, \dots, +4\}$, uniforme : la variation de ma vie ;
- $X_h \in \{-1, 0, +1\}$, uniforme : une ressource qu'aucune carte du deck ne lit.

On choisit pour l'exemple une probabilité de victoire où Murktide vaut 10 points, chaque éphémère au cimetière 4 points **seulement si** Murktide est là, et chaque point de vie 1 point :

$$f(X) = 0{,}30 + 0{,}10\,X_m + 0{,}04\,X_m X_g + 0{,}01\,X_L.$$

En énumérant les $5 \times 2 \times 9 \times 3 = 270$ combinaisons, on obtient une moyenne de 0,39, une variance de 0,0104 et :

| Ressource | Premier ordre $S_i$ | Total $S^T_i$ | Part d'interaction $S^T_i - S_i$ | Effet de Shapley |
|---|---|---|---|---|
| Murktide en main $X_m$ | 0,781 | 0,859 | 0,077 | 0,820 |
| éphémères au cimetière $X_g$ | 0,077 | 0,154 | 0,077 | 0,116 |
| vie $X_L$ | 0,064 | 0,064 | 0 | 0,064 |
| ressource non lue $X_h$ | 0 | 0 | 0 | 0 |

Lectures :

- **Les éphémères au cimetière agissent pour moitié par interaction** : leur indice total est le double de leur premier ordre. Regardés seuls, ils paraissent deux fois moins importants qu'ils ne sont.
- **La vie n'interagit avec rien** dans ce modèle : $S = S^T$.
- **La ressource non lue a un indice total nul** : d'après le théorème ci-dessus, on peut l'oublier.
- Les premiers ordres somment à 0,923 ; les 0,077 restants sont l'interaction entre $X_m$ et $X_g$, comptée une fois dans chacun de leurs indices totaux. Les effets de Shapley, eux, somment exactement à 1 : ils partagent cette interaction en deux moitiés.

**Représentation.** La variance totale se lit comme un camembert : 78 % pour Murktide seul, 8 % pour les éphémères seuls, 6 % pour la vie, et 8 % pour le duo Murktide et éphémères. Le premier ordre d'une ressource est sa part seule ; son indice total est sa part seule plus toutes les parts qu'elle partage.

**Le lien avec Shapley.** Owen (2014) applique la valeur de Shapley (18.4) à la variance expliquée. L'**effet de Shapley** d'une entrée partage les interactions équitablement entre les entrées qui y participent. Pour des entrées indépendantes, il est compris entre $S_i$ et $S^T_i$, et la somme des effets vaut exactement la variance totale (Owen, 2014 ; Song, Nelson et Staum, 2016). On l'utilise quand on veut **répartir** l'importance, et l'indice total quand on veut **trier**.

**L'estimation.** Le schéma *pick-freeze* évalue $f$ sur deux matrices de doses $A$ et $B$, et sur des matrices hybrides $A_B^{(i)}$ (la colonne $i$ prise dans $B$, les autres dans $A$). Saltelli et al. (2010) comparent les estimateurs de l'indice total et recommandent celui de Jansen :

$$\hat S^T_i = \frac{1}{2N\,\widehat{\mathrm{Var}}(Y)} \sum_{j=1}^{N} \big(f(A)_j - f(A_B^{(i)})_j\big)^2.$$

Le coût est de $N(k + 2)$ évaluations pour $k$ ressources. Sur le deck jouet, avec $N = 4\,000$ lignes (24 000 évaluations, graine fixe), l'estimateur de Jansen donne 0,862, 0,155, 0,063 et 0,000, pour des valeurs exactes de 0,859, 0,154, 0,064 et 0. Chaque évaluation de $f$ est elle-même une moyenne de parties ; les nombres aléatoires communs entre $A$ et $A_B^{(i)}$ réduisent beaucoup la variance de la différence. L'intervalle de confiance se calcule par bootstrap (Efron, 1979).

**Domaine de validité :**

- les indices dépendent de la **loi des doses** : une dose plus large donne plus de poids à la ressource. On fixe donc des doses comparables, par exemple « l'écart d'un tour de jeu typique » ;
- ils dépendent du tour d'intervention, du matchup et des politiques, comme tout ce qui dérive de $W$ ;
- une sortie binaire ($Y \in \{0, 1\}$) a une variance dominée par le hasard du mélange ; on calcule donc les indices sur $f$ (la probabilité moyennée), pas sur une partie isolée.

**Prédiction testable :** les ressources d'indice total élevé sont **celles que les ludèmes du deck importent**, c'est-à-dire $O(D)$ de 17.1. Plus précisément :

1. dans un deck Death's Shadow, $S^T_L$ est plus élevé que dans un deck sans ludème qui lit la vie ;
2. dans Izzet Delver, les éphémères au cimetière ont un $S^T$ élevé et un $S$ faible (effet d'interaction avec Murktide) ;
3. une ressource absente de $O(D)$ a un $S^T$ proche de celui d'une ressource quelconque des règles.

**Protocole :** plan de Saltelli avec $k$ ressources candidates (celles de `deck_factors`, plus les ressources primaires), doses tirées indépendamment, $N$ lignes, nombres aléatoires communs entre $A$ et chaque $A_B^{(i)}$, bootstrap sur les lignes. Les politiques, le moteur et l'IR sont versionnés (méthode).

**Statut :** théorème démontré, estimateur vérifié sur le deck jouet ; à mesurer sur de vrais decks.

**Dans le code :** `factors.measure_growth` fait déjà une version **un facteur à la fois** : il compare l'horloge du deck avec un facteur de croissance nourri et le même facteur affamé, sur les mêmes ordres de bibliothèque. C'est un précurseur à deux niveaux de dose. Il ne voit pas les interactions, ce que l'indice total corrige. Le plan de Sobol est à construire avec les outils de mesure du chapitre 24.

**Liens :** parents ← 2.7, 5.2, 17.1 ; enfants → 17.3, 8.4, 18.4, 21 (les statistiques de l'évaluation), 24.

---

### 17.3 La monnaie du deck : le numéraire

**En bref.** Pour comparer des choses différentes, on les exprime dans une seule monnaie. Chaque deck a la sienne. Le choix ne change pas les décisions, mais un bon choix rend les prix lisibles.

**Nature :** définition, un théorème, puis une hypothèse.

**Énoncé (joueur) :** un joueur de storm ne pense pas en cartes mais en « sorts de plus dans la chaîne ». Un joueur de burn compte en dégâts : « cette carte, c'est 3 ». Chaque deck a sa monnaie.

**Modèle local.** En économie, le **numéraire** est un bien choisi comme unité de compte : on exprime les prix de tous les autres biens en unités de celui-là. L'idée remonte à Walras (1874). En équilibre général, seuls les prix **relatifs** sont déterminés, et on fixe le prix du numéraire à 1 (Mas-Colell, Whinston et Green, 1995).

Le chapitre 5.4 a montré que le taux de change entre deux ressources est le rapport de leurs prix fictifs. On choisit une ressource $R^\star$ du deck comme numéraire, et on définit le **prix relatif** de chaque ressource :

$$q_R(s) = \frac{\Delta_R W(s)}{\Delta_{R^\star} W(s)}.$$

$q_R$ se lit « une unité de $R$ vaut $q_R$ unités de $R^\star$ ». Le prix d'une carte, d'un sort ou d'un échange se donne alors dans la monnaie du deck. Une approximation linéaire de 5.2 devient :

$$\frac{W(s') - W(s)}{\Delta_{R^\star} W(s)} \approx \sum_R q_R(s) \cdot \Delta R(a).$$

**Théorème (les comparaisons ne dépendent pas du numéraire).** Pour deux numéraires $R^\star$ et $R^{\star\star}$ de prix non nuls, et pour tout $R$ :

$$q^{(R^{\star\star})}_R = q^{(R^\star)}_R \cdot q^{(R^{\star\star})}_{R^\star}.$$

En particulier, si $\Delta_{R^\star} W > 0$, le classement de deux coups par leur valeur en numéraire est le même que leur classement par $W$.

*Preuve.* Les deux membres valent $\Delta_R W / \Delta_{R^{\star\star}} W$. Diviser une différence de $W$ par une constante positive ne change pas l'ordre. $\square$

**Le choix du numéraire.** Le théorème dit que le choix ne change rien **en théorie**. En pratique, un bon numéraire rend les prix lisibles et stables. Trois critères :

1. **Un prix de signe constant.** Si $\Delta_{R^\star} W$ change de signe, tous les prix relatifs basculent. La vie est un mauvais numéraire pour Death's Shadow (17.1).
2. **Un indice total élevé (17.2).** La ressource qui explique le plus l'issue de la partie est celle dans laquelle on pense naturellement.
3. **Une faible variance d'estimation**, pour que les prix relatifs aient des intervalles de confiance étroits.

| Deck | Numéraire naturel | Pourquoi |
|---|---|---|
| storm | un sort de plus dans la chaîne du tour | Grapeshot convertit chaque sort en une copie, donc en un dégât |
| burn | un point de vie adverse | l'horloge est la somme des dégâts ; chaque carte « vaut » des dégâts |
| Murktide, delve | une carte au cimetière | elle paie un mana, et un compteur si c'est un éphémère ou un rituel |
| Death's Shadow | la vie **adverse**, ou une carte | sa propre vie change de signe de prix |

**Exemple : la vie comme monnaie de Death's Shadow, une mauvaise idée.** On reprend la course exacte de 17.1, l'adversaire à 16. On mesure deux prix : celui d'un point de ma vie, $\Delta_L W$, et celui d'un point de dégâts infligé à l'adversaire, $\Delta_{L^{-i}} W = W(L^{-i} - 1) - W(L^{-i})$. On prend la vie adverse comme numéraire, et on exprime le prix de ma vie dans cette monnaie :

| Ma vie $L$ | 6 | 7 | 8 | 9 | 10 | 11 |
|---|---|---|---|---|---|---|
| prix d'un point de ma vie | −4,4 | −1,5 | +6,0 | +3,9 | +1,0 | −1,7 |
| prix d'un dégât à l'adversaire | +1,6 | +9,1 | +6,3 | +3,8 | +3,6 | +3,8 |
| un point de ma vie, en dégâts adverses | −2,81 | −0,17 | +0,95 | +1,01 | +0,28 | −0,44 |

(prix en points de probabilité de victoire). Lectures :

- **Le prix d'un dégât à l'adversaire est positif ou nul dans tous les états** du modèle (vérifié sur toutes les vies de 1 à 12 et de 1 à 20 pour l'adversaire). Il a donc un signe constant : c'est le critère 1.
- **Il est pourtant nul quand ma vie est à 5 ou moins** : la Shadow, de force 8 ou plus, tue l'adversaire en deux attaques de toute façon, et un dégât de plus ne change rien. Là, le numéraire n'a pas de prix, et les prix relatifs ne sont pas définis.
- **Prendre ma vie comme numéraire serait pire** : son prix change de signe trois fois entre 5 et 12 (17.1), et tous les prix relatifs basculeraient avec lui.

Aucune ressource n'est donc un numéraire parfait. On choisit celle dont le prix s'annule le moins souvent dans les états qui comptent.

**Exemple : storm (nombres illustratifs).** Avec Grapeshot, chaque sort lancé avant lui dans le tour vaut une copie, donc un dégât. Si l'adversaire est à 10 et que j'ai déjà lancé 6 sorts, un rituel qui me permet de lancer deux sorts de plus vaut « 2 sorts », et la question « puis-je tuer ce tour ? » devient « ai-je 9 sorts avant Grapeshot ? ». Le numéraire « un sort de plus dans la chaîne » transforme une question de probabilité de victoire en une addition.

**Domaine de validité :** le numéraire doit avoir un prix non nul dans les états considérés. Comme tout prix fictif, $q_R$ dépend de l'état (5.4) : une monnaie de deck n'a pas de taux fixe avec les cartes, elle donne seulement une unité commune pour les comparer.

**Prédiction testable :** pour le numéraire choisi par les critères 1 à 3, les prix relatifs $\hat q_R$ ont une variance entre états plus faible que les prix absolus $\hat\Delta_R W$. Autrement dit, exprimer les prix dans la monnaie du deck **stabilise** les taux de change de 5.4, sans les rendre fixes.

**Protocole :** mesurer $\hat\Delta_R W$ pour les ressources de $O(D)$ dans un échantillon d'états d'un même deck (5.2), puis comparer la dispersion des $\hat\Delta_R W$ et celle des $\hat q_R$ pour chaque numéraire candidat, par bootstrap.

**Statut :** théorème démontré ; exemple calculé dans le modèle de course ; la prédiction est à mesurer.

**Liens :** parents ← 5.4, 17.1, 17.2 ; enfants → 18.1 (la valeur d'une carte en monnaie du deck), 21 (les arguments chiffrés).

---

## Ce qui existe

- **L'analyse de sensibilité globale** (Sobol, 2001 ; Homma et Saltelli, 1996 ; Saltelli et al., 2008) est un outil standard en ingénierie, en climatologie et en épidémiologie, pour trier les paramètres d'un modèle coûteux. Les effets de Shapley (Owen, 2014 ; Song, Nelson et Staum, 2016) en sont l'extension la plus récente.
- **Le numéraire** est un concept fondateur de l'équilibre général (Walras, 1874 ; Mas-Colell, Whinston et Green, 1995).
- **Chez les joueurs**, l'idée que « la vie est une ressource » est un lieu commun de Death's Shadow et des decks à fetchlands, mais sans prix mesuré.
- **Ce que ce chapitre ajoute :** la définition d'une ressource propre au deck lue dans l'IR, le calcul exact du changement de signe du prix de la vie dans une course à Death's Shadow, l'application des indices de Sobol à des **doses assignées** (donc causales), et le choix d'un numéraire par des critères mesurables.

## Ce qui casse au niveau suivant

Les ressources propres de l'**adversaire** sont, au niveau 3, visibles : je vois son cimetière, je compte ses sorts du tour. Au niveau 4 (chapitre 19), une partie de ce qui les nourrit est cachée : sa main contient peut-être les éphémères qui rempliront son cimetière, et je dois raisonner sur une croyance. Les indices de Sobol eux-mêmes dépendent de la loi des doses ; au niveau 5 (chapitre 20), cette loi change avec le méta, et la liste des ressources à suivre avec elle.

## À ta table

1. **Demande-toi ce que ton deck lit.** Les ressources à surveiller sont celles qu'une de tes cartes compte : la vie pour Death's Shadow, les éphémères au cimetière pour Murktide, les sorts du tour pour storm. Les autres peuvent attendre.
2. **Avec Death's Shadow, la vie a un prix qui change de signe.** Dans le modèle de course, payer 2 points de vie à 8 rapporte 6 points de probabilité, et en coûte 32 à 4. Paie ta vie (fetchlands, Thoughtseize) quand l'adversaire est loin de te tuer.
3. **Pense dans la monnaie de ton deck.** En storm, compte en sorts ; en burn, en dégâts ; avec Murktide, en cartes au cimetière. C'est plus simple et, d'après le théorème de 17.3, ça ne change pas la meilleure décision.

## Références du chapitre

Analyse de sensibilité :
- Sobol, I. M. (2001). *Global sensitivity indices for nonlinear mathematical models and their Monte Carlo estimates*. Mathematics and Computers in Simulation 55(1), 271–280. DOI 10.1016/S0378-4754(00)00270-6.
- Homma, T., & Saltelli, A. (1996). *Importance measures in global sensitivity analysis of nonlinear models*. Reliability Engineering & System Safety 52(1), 1–17.
- Saltelli, A., Ratto, M., Andres, T., Campolongo, F., Cariboni, J., Gatelli, D., Saisana, M., & Tarantola, S. (2008). *Global Sensitivity Analysis: The Primer*. Wiley.
- Saltelli, A., Annoni, P., Azzini, I., Campolongo, F., Ratto, M., & Tarantola, S. (2010). *Variance based sensitivity analysis of model output. Design and estimator for the total sensitivity index*. Computer Physics Communications 181(2), 259–270.
- Owen, A. B. (2014). *Sobol' indices and Shapley value*. SIAM/ASA Journal on Uncertainty Quantification 2(1), 245–251. DOI 10.1137/130936233.
- Song, E., Nelson, B. L., & Staum, J. (2016). *Shapley effects for global sensitivity analysis: Theory and computation*. SIAM/ASA Journal on Uncertainty Quantification 4(1), 1060–1083. DOI 10.1137/15M1048070.

Économie :
- Walras, L. (1874). *Éléments d'économie politique pure*. Lausanne, Corbaz.
- Mas-Colell, A., Whinston, M. D., & Green, J. R. (1995). *Microeconomic Theory*. Oxford University Press.
- Luenberger, D. G., & Ye, Y. (2008). *Linear and Nonlinear Programming* (3rd ed.). Springer.

Représentation, causalité et statistiques (déjà dans `methode.md`) :
- Piette, É., et al. (2020). *Ludii – The ludemic general game system*. ECAI 2020. arXiv:1905.05013.
- Boutilier, C., Dearden, R., & Goldszmidt, M. (2000). *Stochastic dynamic programming with factored representations*. Artificial Intelligence 121(1–2), 49–107.
- Pearl, J. (2009). *Causality* (2nd ed.). Cambridge University Press.
- Efron, B. (1979). *Bootstrap methods: Another look at the jackknife*. Annals of Statistics 7(1), 1–26.
