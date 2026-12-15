# 13. Le combat

Vendredi soir, tour 4. Ton adversaire attaque avec son 3/3. Tu as deux 3/3 dégagés. Bloquer, c'est échanger une de tes créatures contre la sienne ; ne pas bloquer, c'est perdre 3 points de vie. Ton voisin dit : « Bloque, c'est gratuit, ça s'échange. » Ce chapitre montre que ce n'est jamais gratuit, et que la bonne réponse change avec ta vie : dans l'exemple de 13.2, prendre les 3 dégâts gagne la partie à coup sûr à 17 points de vie, et la perd presque à coup sûr à 5. Il donne une façon de comparer les deux options en **prix fictifs**, explique pourquoi le combat de Magic suit la loi « linéaire » de Lanchester et non sa loi « carrée », chiffre un 2 contre 1 dont le signe dépend de l'état, et écrit un combat comme une **matrice de gains** que l'on résout par **minimax**. Il finit sur l'alpha strike, l'attaque totale qui rend les pertes sans importance.

> **Le niveau 3 : l'interaction visible.** Les chapitres 13 à 18 forment le troisième niveau du guide. On retire l'hypothèse H16 du niveau 2 : les joueurs ne se contentent plus de se tirer dessus. Ils **bloquent**, **contrent**, **détruisent** les cartes de l'autre. Les deux horloges ne sont plus indépendantes : chaque coup de l'un change l'horloge de l'autre. On garde le hasard du mélange (H2), le but relatif (H17) et le choix d'un plan (H18). On ajoute une hypothèse de travail forte :
>
> - **H19, l'information complète.** Chaque joueur voit tout ce que voit l'autre : le champ de bataille, les deux mains, les cimetières. Le seul inconnu est l'ordre des bibliothèques, et il est inconnu **des deux** joueurs : c'est le hasard du mélange, pas un secret.
>
> Les outils changent. Le niveau 2 comparait deux lois de probabilité ; le niveau 3 résout un **jeu**. Sous H19, la **théorie des jeux à information complète** dit qu'il n'y a jamais besoin de bluffer : le **minimax** (je choisis le meilleur coup en supposant que l'adversaire répond au mieux) donne la valeur, calculée à rebours sur l'arbre du jeu (Zermelo, 1913 ; Kuhn, 1953). Quand l'arbre est trop grand, on **mesure** les valeurs par **parties appariées** : les mêmes mélanges, rejoués avec et sans le coup étudié (5.2). Enfin, les valeurs deviennent **contextuelles** : une créature, un point de vie ou une réponse n'ont plus de prix fixe, leur prix dépend de ce que l'adversaire a en face. Le chapitre 14 retirera H20 et suivra le combat sur plusieurs tours ; le niveau 4 (chapitre 19) retirera H19 ; la section 13.1 en donne un aperçu.

> **Hypothèses.** Celles du niveau 3 ci-dessus (H2, H17, H18, H19). Pour ce chapitre, on ajoute :
>
> - **H20, la course après le combat.** Pour chiffrer les exemples, on suppose qu'après le combat étudié la partie redevient une course (chapitre 11) : les créatures restantes attaquent à chaque tour, et plus personne ne bloque. L'adversaire joue le deck de Bolts du chapitre 9 (20 terrains, 40 sorts à 3 dégâts pour un mana) et commence, comme en 11.3.
> - **H21, des créatures simples.** Les créatures n'ont que leur force, leur endurance et les capacités citées (menace, piétinement). Les dégâts marqués s'effacent à la fin du tour (CR 514.2).
> - **H22, deux joueurs qui jouent au mieux.** Chaque joueur choisit la meilleure réponse au coup de l'autre. Les valeurs sont celles du minimax, pas celles d'un plan fixé d'avance comme au niveau 2.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| attaquer, puis bloquer en voyant tout | jeu à information parfaite, récurrence à rebours | théorie des jeux | Zermelo (1913) ; Kuhn (1953) |
| choisir son blocage contre la meilleure attaque | minimax, point selle d'une matrice de gains | théorie des jeux | von Neumann (1928) |
| tenir compte des pioches à venir | arbre avec nœuds de hasard, expectiminimax | intelligence artificielle | Ballard (1983) |
| attaquer, puis bloquer sans voir la main adverse | jeu en forme développée à ensembles d'information | théorie des jeux | Kuhn (1953) |
| attaquer avec du mana ouvert, « représenter » un trick | équilibre de bluff, stratégie mixte | théorie des jeux | Kuhn (1950) ; von Neumann et Morgenstern (1944) |
| répartir ses bloqueurs entre plusieurs attaquants | jeu d'allocation de Colonel Blotto | théorie des jeux | Borel (1921) ; Roberson (2006) |
| bloquer ou prendre les dégâts | comparaison de prix fictifs | optimisation | 5.2, 11.3 |
| l'usure des armées au fil des combats | lois d'attrition de Lanchester | mathématiques appliquées, recherche opérationnelle | Lanchester (1916) ; Taylor (1983) |
| un échange de créatures « favorable », un 2 contre 1 | variation de valeur, ressources nettes | économie | 5.4 ; Feldman |
| une créature qui grandit pour un mana | rendement d'une ressource, capacité par unité d'input | économie de la production | 2.1 ; Miller et Blair (2009) |
| l'attaque totale qui ne laisse aucune issue | garantie minimax, horizon qui s'effondre | théorie des jeux, contrôle optimal | Dorfman (1969) |

---

### 13.1 Le combat est un jeu à information incomplète

**En bref.** Cette section sort un instant du niveau 3 : elle montre ce qui change quand le défenseur ne voit pas la main de l'attaquant. Il faut alors bluffer, mais pas trop souvent, et la bonne fréquence se calcule. C'est un aperçu du niveau 4 (chapitre 19).

**Nature :** axiome de règle, puis un théorème (notre dérivation).

**Énoncé (joueur) :** j'attaque avec mon 2/2 dans son 3/3, avec deux manas ouverts. S'il croit que j'ai un trick, il ne bloque pas. Si je n'en ai jamais quand j'attaque ainsi, il bloquera toujours. Il faut donc bluffer, mais pas trop souvent.

**Pourquoi un aperçu.** Sous H19, le défenseur voit ma main : s'il voit le trick, il ne bloque pas ; s'il ne le voit pas, il bloque. Le bluff n'existe pas, et la section 13.7 montre que le combat se résout alors par un calcul à rebours, sans hasard dans les choix. Le combat réel n'est pas ainsi : la main est cachée. On présente ici le plus petit modèle où cela compte, pour montrer ce que le niveau 4 ajoutera.

**Les règles.** Le joueur actif déclare d'abord ses attaquants (CR 508.1), puis le joueur défenseur déclare ses bloqueurs (CR 509.1). Après la déclaration des bloqueurs, le joueur actif reçoit la priorité (CR 509.2) : il peut lancer un éphémère, par exemple un sort qui donne +2/+2. Une créature bloquée inflige ses dégâts aux créatures qui la bloquent, une créature non bloquée au joueur (CR 510.1b, 510.1c).

Les déclarations ne sont donc pas simultanées au sens des règles : elles se suivent. Mais le défenseur bloque **sans connaître** la main de l'attaquant. En forme développée, ses positions « l'attaquant a un trick » et « l'attaquant n'en a pas » appartiennent au même **ensemble d'information** (Kuhn, 1953) : un ensemble de positions que le joueur ne sait pas distinguer, et où il doit donc choisir la même action. Du point de vue de l'information, c'est donc comme si les deux joueurs choisissaient en même temps : l'attaquant choisit sa ligne avec sa main, le défenseur choisit son blocage sans la voir. Le chapitre 19 développe ce cadre.

**Modèle local : le jeu du trick représenté.** On réduit la situation à son squelette, en unités de $W$ (probabilité de victoire) pour l'attaquant. Le jeu est à somme nulle : ce que gagne l'un, l'autre le perd.

- La nature tire la main de l'attaquant : il a un trick avec la probabilité $q$, que le défenseur connaît (sa croyance a priori, chapitre 19.1).
- L'attaquant attaque ou non. Sans attaque, le gain est 0.
- Le défenseur, s'il y a attaque, bloque ou non.
- Sans blocage, l'attaquant gagne $d > 0$ : la valeur des dégâts infligés, soit le prix de la vie adverse fois les dégâts (11.3).
- Blocage et trick : l'attaquant gagne $G > 0$, la valeur de l'échange gagné (13.4), trick dépensé compris.
- Blocage sans trick : l'attaquant perd sa créature, un gain de $-K < 0$.

**Représentation : un arbre de jeu.** La racine est un **nœud de hasard** (trick ou non). Sous chaque branche, un nœud de l'attaquant (attaquer ou non). Les deux nœuds « attaque » du défenseur sont reliés : ils forment un seul ensemble d'information. Les feuilles portent $d$, $G$, $-K$ ou 0.

Un attaquant qui a le trick attaque toujours, car il gagne au moins $\min(d, G) > 0$. Il reste deux inconnues : la fréquence de bluff $\beta$ (attaquer sans trick) et la fréquence de blocage $\gamma$.

**Théorème (l'équilibre du bluff).** On pose le seuil de croyance

$$\mu^* = \frac{d + K}{G + K}.$$

- Si $d \ge G$, alors $\mu^* \ge 1$ : le défenseur bloque toujours, et l'attaquant sans trick n'attaque pas.
- Si $d < G$ et $q \ge \mu^*$, l'attaquant attaque toujours et le défenseur ne bloque jamais.
- Si $d < G$ et $q < \mu^*$, l'équilibre est **mixte** : chaque joueur tire son action au hasard avec une probabilité fixée. L'attaquant sans trick bluffe avec la probabilité

$$\beta^* = \frac{q\,(1 - \mu^*)}{(1 - q)\,\mu^*},$$

et le défenseur bloque avec la probabilité

$$\gamma^* = \frac{d}{d + K}.$$

*Preuve.* Après une attaque, la croyance du défenseur que l'attaquant a le trick est, par la règle de Bayes, $\mu = q / (q + (1 - q)\beta)$. Bloquer lui coûte $\mu G - (1 - \mu) K$, et laisser passer lui coûte $d$. Si $d \ge G$, bloquer coûte au plus $G \le d$ quelle que soit $\mu$ : il bloque toujours, et l'attaquant sans trick, qui perdrait $K$, n'attaque pas. Sinon, il est indifférent quand $\mu (G + K) = d + K$, soit $\mu = \mu^*$. Résoudre $q / (q + (1 - q)\beta) = \mu^*$ en $\beta$ donne $\beta^*$. De son côté, l'attaquant sans trick est indifférent entre attaquer et ne pas attaquer quand $\gamma(-K) + (1 - \gamma) d = 0$, soit $\gamma = \gamma^*$. Si $q \ge \mu^*$, le défenseur préfère laisser passer même quand l'attaquant attaque toujours, et aucun bluff n'est nécessaire. $\square$

Nous n'avons pas trouvé ce modèle publié sous cette forme pour Magic. C'est la structure classique des jeux de bluff, dont le poker simplifié de Kuhn (1950) est le modèle de référence. Les formules ont été vérifiées numériquement : sur plusieurs jeux de paramètres, aucune déviation de $\beta$ ou de $\gamma$ ne rapporte plus que l'équilibre, la croyance a posteriori retombe sur $\mu^*$, et une simulation Monte Carlo du jeu retrouve la valeur calculée.

**Exemple : un bluff à 14 %.** Nombres illustratifs : laisser passer mon 2/2 me rapporte $d = 5$ points de $W$, gagner l'échange grâce au trick $G = 10$ points, perdre mon 2/2 sur un blocage $K = 10$ points, et j'ai un trick dans 30 % des cas ($q = 0{,}3$). Calcul exact :

- le seuil vaut $\mu^* = 15/20 = 3/4$, au-dessus de $q$ : l'équilibre est mixte ;
- sans trick, j'attaque avec la probabilité $\beta^* = (0{,}3 \times 0{,}25)/(0{,}7 \times 0{,}75) = 1/7$, environ 14 % ;
- j'attaque donc dans 40 % des cas en tout, et quand j'attaque, il croit au trick à $0{,}3/0{,}4 = 3/4$, pile le seuil ;
- il bloque avec la probabilité $\gamma^* = 5/15 = 1/3$ ;
- la valeur du jeu pour moi est $q\,(\gamma^* G + (1-\gamma^*) d) = 0{,}3 \times (10/3 + 10/3) = 2$ points.

Si $d$ passe à 15 points (il est bas en vie), $d > G$ : il bloque toujours, et je n'attaque qu'avec le trick.

**Ce que le théorème dit au joueur.**

- **Le défenseur bloque d'autant plus que l'attaque fait mal** : $\gamma^*$ croît avec $d$. L'attaquant ne bluffe que pour que le blocage reste risqué.
- **La fréquence de bluff dépend de la probabilité réelle d'avoir le trick.** Un deck qui joue beaucoup de tricks ($q$ grand) bluffe davantage, et un deck qui n'en joue aucun ne peut pas bluffer : son mana ouvert ne signale rien.
- **À vie basse, $d$ devient grand**, $\mu^*$ s'approche de 1 ou le dépasse, et le défenseur bloque presque toujours, puis toujours. La littérature des joueurs le dit : bluffer un trick contre un adversaire à 3 points de vie est inutile, car il bloquera (Draftsim, 2024, comme précédent).

**Plusieurs attaquants et plusieurs bloqueurs.** Avec $n$ attaquants et $m$ bloqueurs, le défenseur répartit ses bloqueurs entre les attaquants, et l'attaquant choisit qui attaque. C'est un **jeu d'allocation** de la famille du Colonel Blotto : deux joueurs répartissent des forces limitées sur plusieurs « champs de bataille », et chaque champ est gagné par le plus fort (Borel, 1921 ; Roberson, 2006). En Magic, les champs sont les attaquants, et la règle de chaque champ est la comparaison des forces et endurances. Chaque bloqueur choisit un attaquant ou aucun : il y a $(n + 1)^m$ affectations, soit déjà $4^4 = 256$ pour trois attaquants et quatre bloqueurs. C'est pourquoi les agents de Magic traitent le combat par recherche plutôt que par énumération (Cowling, Ward et Powley, 2012).

**Domaine de validité :** un seul attaquant, un trick d'un seul type, des gains $d$, $G$, $K$ connus. En vrai, $d$, $G$ et $K$ sont des prix fictifs qui dépendent de l'état (5.2). Le modèle ignore aussi que le défenseur peut avoir sa propre réponse, comme un sort de destruction, qui rend le bluff facile à démasquer (Draftsim, 2024).

**Prédiction testable :** contre un agent qui bloque selon $\gamma^*$, un agent qui ne bluffe jamais perd de la valeur par rapport à un agent qui bluffe à $\beta^*$, et l'écart grandit avec $q$.

**Protocole :** des parties appariées depuis des positions de combat tirées de parties réelles, avec trois politiques d'attaque (jamais de bluff, $\beta^*$, toujours) contre le même défenseur. Les mêmes graines (nombres aléatoires communs, 5.2).

**Statut :** théorème démontré dans le modèle ; l'effet en partie est à mesurer.

**Dans le code :** `strategic_graph._combat_exchange` évalue un échange **sans trick imaginé** : il ne modélise pas encore la croyance sur la main adverse.

**Liens :** parents ← 5.2, 19.1 ; enfants → 13.2, 13.7, 19.5 (le bluff comme signal).

---

### 13.2 Bloquer ou prendre les dégâts

**En bref.** Prendre les dégâts coûte les points de vie perdus, au prix de la vie (11.3). Bloquer coûte l'échange, au prix des créatures. On compare les deux, et la réponse bascule avec la vie.

**Nature :** théorème dans le modèle de course pure, puis une hypothèse.

**Énoncé (joueur) :** à 20 points de vie, je ne bloque pas avec mon meilleur bloqueur pour sauver 3 points de vie. À 5 points de vie contre un deck burn, je bloque tout ce que je peux.

**Modèle local.** On compare deux états qui suivent le combat :

- **prendre** les dégâts $x$ : ma vie passe de $L$ à $L - x$ ;
- **bloquer** : ma vie reste $L$, mais l'échange change les créatures en jeu.

Dans le modèle de course pure de 11.3, la valeur ne dépend de ma vie que par $W(L) = P(D < L)$, où $D$ est le total des dégâts adverses à venir. Le coût de prendre $x$ dégâts est donc la somme des prix des points de vie perdus :

$$C_{\text{prendre}}(x) = W(L) - W(L - x) = P(L - x \le D < L).$$

Le coût de bloquer est la perte de valeur liée à l'échange, notée $C_{\text{bloquer}}$ et évaluée par les prix fictifs des créatures (13.4). Elle est négative si l'échange est gagné.

**Théorème (la règle de blocage).** Dans le modèle de course pure, et si le blocage ne change pas la loi de $D$, bloquer est meilleur que prendre si et seulement si

$$P(L - x \le D < L) > C_{\text{bloquer}}.$$

*Preuve.* C'est la comparaison des deux variations de valeur, avec le coût de prendre donné par 11.3. $\square$

**Lecture.**

- **Loin de la masse de la loi de $D$**, prendre ne coûte presque rien : on garde ses bloqueurs. C'est la vie haute contre un deck lent.
- **Près des seuils de létalité**, $P(L - x \le D < L)$ devient grand, et on bloque même au prix d'un mauvais échange (un *chump block*).
- La condition « le blocage ne change pas la loi de $D$ » est la limite principale. Perdre un bloqueur change en général les dégâts futurs : un bloqueur en moins, ce sont des attaques adverses qui passeront plus tard. Il faut alors comparer les deux lois de $D$, avec et sans le bloqueur, et non une seule. C'est ce que fait une simulation de course, comme dans l'exemple suivant ; le chapitre 14 résout le combat sur plusieurs tours sans supposer que plus personne ne bloque.

**Exemple : bloquer son 3/3 ou prendre 3, calculé.** C'est la scène d'ouverture, dans le modèle H20. L'adversaire est à 10 points de vie et commence ; il joue le deck de Bolts et attaque avec un 3/3 à chacun de ses tours. J'ai deux 3/3, soit 6 dégâts par attaque : je le tue à ma 2ᵉ attaque. Son 3/3 attaque.

- **Prendre :** je garde mes deux 3/3 et je tue à ma 2ᵉ attaque. Il a deux tours : deux attaques de son 3/3 (6 dégâts) et deux tours de Bolts. Je gagne si $B_2 + 6 < L$, où $B_k$ est le total de ses Bolts en $k$ tours.
- **Bloquer :** un 3/3 contre un 3/3, les deux meurent. Il me reste 3 de puissance, et je le tue à ma 4ᵉ attaque. Son 3/3 ne frappe plus, mais il a quatre tours de Bolts. Je gagne si $B_4 < L$.

Sur 200 000 mélanges de son deck, rejoués à l'identique pour les deux options :

| Ma vie $L$ | 5 | 8 | 11 | 14 | 17 | 20 |
|---|---|---|---|---|---|---|
| $W$ si je prends | 0 % | 3,0 % | 4,9 % | 19,0 % | **100 %** | 100 % |
| $W$ si je bloque | **1,9 %** | 2,7 % | 4,9 % | 15,1 % | 32,3 % | 59,9 % |
| meilleure option | bloquer | prendre (de peu) | égalité | prendre | prendre | prendre |

À 17 points de vie, prendre gagne **à coup sûr** : en deux tours, il ne peut pas faire plus de 6 dégâts avec son 3/3 et 9 avec ses Bolts (un terrain au tour 1, deux au tour 2), soit 15. Bloquer lui donne deux tours de plus et fait tomber ma probabilité à 32 %. À 5 points de vie, prendre me met à 2, et je ne survis à aucun Bolt : il faut bloquer. Le « bloque, ça s'échange » du voisin coûte donc 68 points de probabilité à 17 points de vie. Les valeurs ont une erreur type inférieure à 0,15 point.

**Le pont avec la théorie des joueurs.** La question « qui est le *beatdown* ? » de Flores (1999, comme précédent) dit qu'il faut d'abord savoir quel joueur gagne la course si rien ne change. Le joueur en retard dans la course est celui pour qui la vie a un prix élevé : c'est lui qui bloque. Le théorème ci-dessus donne à cette intuition une forme calculable.

**Prédiction testable :** la fréquence de blocage d'un bon agent croît avec $P(L - x \le D < L)$ estimée par la simulation de l'horloge adverse. Sur des positions appariées qui ne diffèrent que par $L$, la décision de bloquer bascule près des seuils de létalité.

**Protocole :** des positions de combat appariées, à plusieurs niveaux de vie. On mesure $\hat W$ après blocage et après prise des dégâts par parties appariées (5.2), et on compare l'écart à la prédiction du modèle de course.

**Statut :** théorème démontré dans le modèle de course ; l'effet en partie réelle est à mesurer.

**Dans le code :** `strategic_graph._block_race_delta` compare un blocage et sa course ; `effect_graph/lethal.py` (la classe `Defense`) simule le côté défenseur : les créatures adverses restent en défense et bloquent le plus gros attaquant qu'elles peuvent.

**Liens :** parents ← 11.3, 13.1 ; enfants → 11.1 (les courses), 13.4, 13.7.

---

### 13.3 Les lois d'attrition de Lanchester, et leurs limites

**En bref.** Quand chaque soldat ne combat qu'un adversaire à la fois, la force d'une armée croît comme son nombre ; quand chacun peut viser n'importe qui, comme le carré de son nombre. Le blocage de Magic relève du premier cas.

**Nature :** définition (le modèle de Lanchester), un théorème pour le cas Magic, puis une hypothèse.

**Énoncé (joueur) :** quand le board est bloqué avec des créatures de même taille, c'est l'écart du nombre de créatures qui compte. Mais un seul moteur qui tue une créature par tour finit par gagner la guerre d'usure.

**Le modèle de Lanchester.** Lanchester (1916) a modélisé l'usure de deux armées $A(t)$ et $B(t)$ par des équations différentielles. Il en tire deux lois (Taylor, 1983).

- **La loi linéaire** (combat corps à corps, une paire d'adversaires à la fois) :

$$\frac{dA}{dt} = -\beta, \qquad \frac{dB}{dt} = -\alpha.$$

La quantité $\alpha A - \beta B$ reste constante : la force d'une armée est proportionnelle à son **nombre**.

- **La loi carrée** (tir visé, chaque unité peut viser n'importe quelle unité adverse) :

$$\frac{dA}{dt} = -\beta B, \qquad \frac{dB}{dt} = -\alpha A.$$

La quantité $\alpha A^2 - \beta B^2$ reste constante : la force d'une armée est proportionnelle au **carré** de son nombre. C'est la loi de la **concentration** : deux fois plus d'unités valent quatre fois plus.

*Vérification de l'invariant.* Pour la loi carrée, $\frac{d}{dt}(\alpha A^2 - \beta B^2) = 2\alpha A(-\beta B) - 2\beta B(-\alpha A) = 0$. Le calcul est le même pour la loi linéaire.

**Exemple : cinq contre trois.** Deux armées d'unités de même efficacité ($\alpha = \beta$), 5 contre 3. L'invariant donne directement les survivants du camp le plus nombreux quand l'autre est détruit :

| Loi | Invariant | Survivants de $A$ |
|---|---|---|
| linéaire | $A - B = 5 - 3$ | 2 |
| carrée | $A^2 - B^2 = 25 - 9 = 16$ | $\sqrt{16} = 4$ |

Avec la loi carrée, le camp le plus nombreux perd deux fois moins d'unités : chaque unité de plus tire, et elle est aussi une cible de plus qui dilue le feu adverse. À 10 contre 8, l'écart est encore plus net : 2 survivants en loi linéaire, $\sqrt{100 - 64} = 6$ en loi carrée.

**La traduction en Magic.**

- **Le blocage est un combat apparié.** Un bloqueur bloque en général un seul attaquant (CR 509.1a), et une créature bloquée n'inflige ses dégâts qu'à ses bloqueurs (CR 510.1c). Le combat de créatures relève donc de la **loi linéaire**. Cinq 2/2 attaquent dans trois 2/2 : trois échanges, deux 2/2 passent, $5 - 3 = 2$, exactement la loi linéaire.
- **La concentration existe, mais du côté du défenseur.** Les règles permettent à plusieurs bloqueurs de bloquer le même attaquant. Deux 2/2 qui bloquent un 4/4 le tuent, et meurent tous les deux. C'est un « 2 contre 1 », chiffré en 13.4. La menace (CR 702.111b) impose cette concentration au défenseur.
- **Le tir visé existe aussi** : un moteur qui tue une créature adverse par tour (un pinger contre des créatures d'endurance 1, un moteur de destruction) choisit sa cible sans être engagé en retour. Deux moteurs de ce type face à face relèvent de la **loi carrée**.

**Théorème (la loi linéaire des échanges un contre un).** Deux armées de créatures identiques, $n$ d'un côté et $m$ de l'autre, qui ne font que des échanges un contre un (chaque échange tue une créature de chaque côté), gardent l'écart $n - m$ constant. Si $n > m$, il reste $n - m$ créatures quand l'adversaire n'en a plus.

*Preuve.* Chaque échange retire 1 à $n$ et 1 à $m$. $\square$

**Les limites, qui sont fortes.**

1. **Le temps est discret et les dégâts s'effacent.** Les dégâts marqués sur les permanents disparaissent à l'étape de nettoyage (CR 514.2). Une créature n'est pas « usée » : elle meurt ou elle revient intacte. Les équations continues de Lanchester décrivent un taux d'usure, Magic n'a que des morts.
2. **Les petits nombres.** Le modèle déterministe vaut pour de grandes armées. Avec quelques unités, le hasard pèse. Dans une version aléatoire de la loi carrée (à chaque pas, une unité de $A$ meurt avec la probabilité $B/(A+B)$, sinon une unité de $B$), on calcule exactement, par récurrence : à 10 contre 8, $A$ ne gagne que dans 79 % des cas, avec 6,6 survivants en moyenne quand il gagne, contre 6 prévus ; à 40 contre 32, il gagne dans 95 % des cas, avec 23,6 survivants pour 24 prévus. L'invariant revient quand les armées grandissent. Driggs (1956) avait déjà étudié la loi carrée par un modèle de Monte Carlo.
3. **Le défenseur choisit d'engager ou non.** À la guerre, Lanchester suppose que les deux armées s'affrontent. En Magic, le défenseur peut ne pas bloquer et prendre les dégâts (13.2). L'usure n'est donc pas subie mais choisie.
4. **L'objectif n'est pas l'usure.** Le but est d'amener la vie adverse à 0 (CR 704.5a), pas de détruire l'armée adverse. Les créatures non bloquées, la **différence** $n - m$, font les dégâts. La loi linéaire dit donc directement combien de dégâts passent chaque tour dans un board symétrique.
5. **Les créatures sont hétérogènes.** Vol, menace (CR 702.111b : il faut au moins deux bloqueurs), piétinement (CR 702.19b) changent qui peut bloquer qui. Le modèle d'unités identiques ne s'applique qu'à un board homogène.
6. **La validité empirique est discutée, même à la guerre.** Une étude de la Royal Air Force conclut que le combat aérien de la Seconde Guerre mondiale, de la Corée et du Vietnam ne suit pas la loi carrée (Air Power Review, vol. 17, n° 2).

**Ce qu'on garde.** La distinction entre les deux lois est utile pour un joueur : un avantage en **nombre de créatures** dans un board apparié vaut linéairement, mais un **moteur de destruction répétée** vaut de plus en plus à mesure que la partie dure, comme la loi carrée le prédit pour le tir concentré.

**Prédiction testable :** dans des boards homogènes de créatures identiques sans capacité, le prix fictif d'une créature de plus (5.2) est à peu près constant en $n - m$ (loi linéaire). Dans des boards où un côté a un moteur de destruction répétée, ce prix croît avec le nombre de tours restants.

**Protocole :** des positions synthétiques à créatures vanilla, $n$ et $m$ variables, mesurées par parties appariées $n$ contre $n + 1$ ; puis les mêmes positions avec un moteur de destruction d'un côté.

**Statut :** à mesurer.

**Liens :** parents ← 13.2, 5.2 ; enfants → 11 (les horloges), 13.4 (le 2 contre 1), 15 (la destruction répétée comme interaction).

---

### 13.4 Évaluer un échange de créatures par les prix fictifs

**En bref.** Un échange se juge en additionnant ce que valent, maintenant, les créatures perdues de chaque côté. Le coût en mana n'y entre pas, et un 2 contre 1 peut être bon ou mauvais selon l'état.

**Nature :** définition, puis un théorème.

**Énoncé (joueur) :** échanger mon 2/2 à un mana contre son 3/3 à trois manas est un bon échange. Mais échanger mon seul bloqueur volant contre un ours, quand il a un dragon en main, est une erreur, même si les deux cartes coûtent pareil.

**Définition (valeur d'une créature en jeu).** La valeur d'un permanent $c$ dans l'état $s$, pour le joueur $i$, est son prix fictif (5.2) :

$$v^i(c \mid s) = W^i(s) - W^i(s \setminus c),$$

où $s \setminus c$ est l'état $s$ où $c$ a quitté le champ de bataille pour le cimetière, toutes choses égales par ailleurs.

**Théorème (la valeur d'un échange).** Un échange où je perds les créatures $c_1, \dots, c_k$ et où l'adversaire perd $c'_1, \dots, c'_l$ change ma valeur, au premier ordre, de

$$\Delta W^i \approx \sum_{j=1}^{l} v^{-i}(c'_j \mid s) - \sum_{j=1}^{k} v^i(c_j \mid s).$$

L'échange est favorable quand cette somme est positive.

*Preuve.* La valeur pour $i$ d'une créature adverse retirée est la perte de valeur adverse, soit $v^{-i}(c')$ dans un jeu à somme nulle où $W^i = 1 - W^{-i}$. On applique ensuite l'approximation linéaire de 5.2 aux ressources nettes de l'échange (5.4). $\square$

**Le calcul exact, par étapes.** On peut aussi retirer les créatures une à une, chaque prix étant mesuré dans l'état laissé par le retrait précédent. La somme est alors **exacte** : c'est une somme télescopique, $W(s_k) - W(s_0) = \sum_j \big(W(s_j) - W(s_{j-1})\big)$. Le premier ordre, lui, mesure tous les prix dans l'état de départ, et il se trompe quand un retrait change le prix d'un autre.

**Exemple : l'échange de 13.2 en prix fictifs.** Reprenons le blocage 3/3 contre 3/3 de 13.2, à 14 points de vie. Dans l'état de départ, $W = 19{,}0$ %.

- Retirer d'abord **son** 3/3 : je gagne à coup sûr ($W = 100$ %), car il n'a plus que deux tours de Bolts, au plus 9 dégâts. Son 3/3 vaut donc $v^{-i} = 81{,}0$ points pour moi.
- Retirer ensuite **mon** 3/3 : je passe de 100 % à 15,1 %, car je le tue en quatre attaques au lieu de deux. Dans cet état, mon 3/3 vaut 84,9 points.
- Bilan exact : $81{,}0 - 84{,}9 = -3{,}9$ points. L'échange est défavorable, comme le tableau de 13.2 le disait.

Le premier ordre, lui, mesure le prix de mon 3/3 dans l'état de départ, où il ne vaut que 17,8 points (sans lui, je tombe de 19,0 % à 1,2 %). Il annonce donc $81{,}0 - 17{,}8 = +63{,}2$ points : le mauvais signe. Mon 3/3 vaut peu tant que son 3/3 me menace, et beaucoup dès qu'il a disparu. Les deux prix ne s'additionnent pas : c'est l'**effet non linéaire** décrit plus bas, et il est énorme dans une course courte.

**Exemple : un 2 contre 1 qui n'a pas de prix fixe.** J'ai un 4/4 et un 2/2 (6 de puissance), je suis à 16 points de vie. L'adversaire attaque avec deux 2/2 à chaque tour et joue ses Bolts (modèle H20). Ses deux 2/2 bloquent mon 4/4 : mon 4/4 inflige 2 à chacun, ils meurent ; ils lui infligent 4, il meurt. J'ai gagné un « deux pour un » en cartes. Il me reste 2 de puissance et lui 0. Selon sa vie, sur 200 000 mélanges :

| Sa vie | 5 | 7 | 9 | 11 |
|---|---|---|---|---|
| mes attaques pour tuer, avant / après | 1 / 3 | 2 / 4 | 2 / 5 | 2 / 6 |
| $W$ avant l'échange | 100 % | 19,0 % | 19,0 % | 19,0 % |
| $W$ après l'échange | 70,4 % | 32,3 % | 16,7 % | 7,1 % |
| gain du 2 contre 1 | **−29,6** | **+13,3** | −2,3 | **−11,9** |

Le même échange, deux cartes contre une, rapporte 13 points quand l'adversaire est à 7, et en coûte 12 quand il est à 11. Ce qui décide n'est pas le compte de cartes, mais le **rendement en prix** : ce que valent ses deux 2/2 (les 8 dégâts qu'ils m'infligeraient en deux tours) contre ce que vaut mon 4/4 (les tours de Bolts qu'il me fait gagner). Le chapitre 20.3 développe cette idée à l'échelle d'un matchup.

**Ce que l'échange compte, et ce qu'il ne compte pas.**

- **Le coût en mana des créatures n'y apparaît pas directement.** Il ne compte que par la valeur que la créature a **maintenant**. Le mana dépensé hier est un coût irrécupérable. Le « bon échange » des joueurs, « mon 1 mana contre son 3 manas », est une **approximation** : elle suppose que la valeur d'une créature est proportionnelle à son coût, ce qui est souvent vrai en début de partie et souvent faux ensuite.
- **Les cartes dépensées comptent.** Un trick utilisé dans l'échange est une carte de moins en main ; son prix fictif s'ajoute au coût (5.4).
- **Les effets non linéaires.** L'approximation linéaire échoue quand l'échange franchit un seuil : le dernier bloqueur, la créature qui empêchait la létalité, la créature qui active un seuil propre au deck (3.4). On évalue alors $W$ des deux états directement, ou par étapes comme ci-dessus.

**Le pont avec la théorie des joueurs.** L'« avantage de cartes » de Weissman (cité par Wizards of the Coast, 2014) compte les cartes, et le « deux pour un » est un échange de deux cartes adverses contre une des miennes. Le théorème ci-dessus remplace le compte de cartes par un compte de **prix fictifs** : deux cartes adverses de faible valeur peuvent valoir moins qu'une seule carte décisive.

**Prédiction testable :** sur des positions appariées, le signe de $\Delta W$ mesuré pour un échange coïncide plus souvent avec le signe de la somme des prix fictifs qu'avec celui de la différence des coûts en mana.

**Protocole :** des combats tirés de parties réelles ; on estime $v(c)$ par parties appariées avec et sans $c$ (5.2), puis $\Delta W$ de l'échange directement. On compare les deux prédicteurs par leur taux d'accord de signe.

**Statut :** à mesurer.

**Dans le code :** `strategic_graph._combat_exchange` renvoie le matériel adverse perdu moins le nôtre ; c'est une heuristique, pas encore une somme de prix fictifs mesurés.

**Liens :** parents ← 5.2, 5.4, 13.2, 13.3 ; enfants → 15.1 (une réponse est un échange), 20.3 (le rendement des échanges), 21 (l'évaluation).

---

### 13.5 Moonshadow : une grande capacité de combat pour un mana

**En bref.** Une créature à un mana qui grandit avec un flux que le deck produit de toute façon a un rendement énorme. Sa vitesse dépend du rythme de ce flux, donc du deck.

**Nature :** hypothèse, avec un modèle local exact.

**Énoncé (joueur) :** Moonshadow coûte un mana et finit en 7/7 avec la menace. Dans un deck qui met des permanents au cimetière à chaque tour (fetchs, Wasteland, mill), c'est l'une des menaces les plus efficaces du format pour son coût.

**Ce que dit l'IR.** La carte se lit ainsi dans l'IR du moteur (les ludèmes, 2.7) :

- un coût de $\{B\}$, une créature 7/7 ;
- la menace (`menace`) : elle ne peut être bloquée que par deux créatures ou plus (CR 702.111b) ;
- un effet de remplacement : elle entre avec six marqueurs $-1/-1$ (`putEnteringCounters`) ;
- un déclencheur : quand **une ou plusieurs** cartes de permanent de son contrôleur sont mises dans son cimetière (`aggregation: oneOrMore`), si elle a un marqueur $-1/-1$, on en retire un.

**Modèle local.** On note $E_t$ le nombre d'**événements** déclencheurs depuis son arrivée jusqu'au tour $t$. L'agrégation compte les événements, pas les cartes : meuler trois cartes de permanent d'un coup ne retire qu'un marqueur. Sa force au tour $t$ est

$$P_t = 1 + \min(6, E_t).$$

Les dégâts qu'elle inflige sans être bloquée, entre son premier tour d'attaque $t_0$ et le tour $T$, sont

$$D(T) = \sum_{t = t_0}^{T} \big(1 + \min(6, E_t)\big).$$

**Exemple : trois rythmes d'événements.** Moonshadow arrive au tour 1 et attaque dès le tour 2 ; les événements du tour ont lieu avant le combat, et personne ne la bloque (calcul exact) :

| Rythme | Force aux tours 2, 3, 4, 5, 6 | Dégâts cumulés au tour 6 | Tour où elle seule tue de 20 |
|---|---|---|---|
| un événement tous les deux tours | 2, 2, 3, 3, 4 | 14 | 8 |
| un événement par tour (une fetch) | 2, 3, 4, 5, 6 | 20 | 6 |
| deux événements par tour (une fetch et un sort de mill) | 3, 5, 7, 7, 7 | 29 | 5 |

Doubler le rythme fait gagner un tour ; le diviser par deux en coûte deux. Avec un événement par tour, une carte à un mana inflige 20 dégâts en cinq attaques, presque autant que sept Lightning Bolt (21 dégâts).

**Le rendement en combat.** On appelle **rendement** d'une créature sa capacité de combat (force, et la difficulté à la bloquer) par unité de ressource dépensée. Ici, l'input est un seul mana, une carte, et un flux que le deck produit **de toute façon** : chaque fetch utilisée, chaque Wasteland sacrifiée met un permanent au cimetière. C'est le point de l'exemple : Moonshadow transforme un sous-produit des inputs primaires (le terrain par tour, le cimetière, 2.1) en capacité de combat. Son coût marginal est presque nul pour le deck qui produit déjà ces événements, et élevé pour un deck qui doit dépenser des cartes pour les produire.

**La menace double le coût du blocage.** Il faut deux bloqueurs pour la bloquer (CR 702.111b). Dans la loi linéaire de 13.3, une créature à menace compte comme deux unités pour le défenseur. Un 7/7 à menace bloqué par deux petites créatures en tue en général une ou deux, ce qui rend le blocage coûteux et favorise la prise des dégâts (13.2).

**Domaine de validité :**

- la carte est lue dans l'IR, jamais dans son nom : tout ce qui précède vaut pour toute carte qui a les mêmes ludèmes ;
- le modèle ignore la destruction adverse, qui la retire quelle que soit sa taille ; contre un deck riche en destruction ciblée, son prix fictif est surtout celui d'une carte à un mana ;
- l'horloge dépend du rythme d'événements, donc de la composition du deck : fetchs, terrains sacrifiables et sorts de mill à un mana.

**Prédiction testable :** la valeur marginale de Moonshadow (chapitre 18) croît avec le nombre d'événements « permanent au cimetière » que le deck produit par tour. Dans un deck avec des fetchs, Wasteland et des sorts de mill à un mana, sa première attaque est plus grosse et plus précoce que dans un deck sans eux. Le classement entre Moonshadow et une créature de référence du même deck peut s'**inverser** d'une liste à l'autre.

**Protocole :** la valeur marginale avec nombres aléatoires communs et bootstrap (chapitre 24), Moonshadow contre une carte de référence du même coût, dans deux listes qui diffèrent par le nombre de fetchs et de sorts de mill. La croissance se mesure sans adversaire (goldfish), comme une borne inférieure reproductible.

**Statut :** à mesurer. C'est le premier cas de test prévu pour la valeur marginale ([modèle de force d'un deck](../../modele-force-deck.md)).

**Dans le code :** `effect_graph/walker.py` lit les marqueurs d'entrée et le déclencheur « cartes mises au cimetière » ; `factors.event_schedule` et `factors.measure_growth` simulent le rythme des événements et la croissance ; `lines.py` compte un marqueur retiré par tour dans l'horloge.

**Liens :** parents ← 2.1, 3.4, 5.3 (un cimetière plein comme atout) ; enfants → 17 (les ressources propres au deck), 18 (la valeur d'une carte), 11 (les horloges).

---

### 13.6 L'alpha strike : quand la fin est garantie, les pertes ne comptent plus

**En bref.** Si une attaque totale tue l'adversaire quoi qu'il réponde, les créatures perdues en route ne valent plus rien. C'est un raisonnement minimax : la garantie doit tenir contre sa meilleure réponse.

**Nature :** théorème, puis une règle de décision.

**Énoncé (joueur) :** si j'attaque avec tout, je perds des créatures dans les blocages, mais l'adversaire est mort au tour suivant quoi qu'il fasse. Les créatures perdues ne comptent pas.

**Exemple.** L'adversaire est à 8 avec un seul bloqueur 4/4 ; j'ai trois 3/3 et 10 points de vie. Tout est visible (H19) : il n'a rien en main qui change le combat.

- J'attaque avec les trois. S'il ne bloque pas, il prend 9 et meurt. S'il bloque, il tue un 3/3 et prend 6 : il reste à 2.
- S'il contre-attaque avec son 4/4, mes 3/3 qui ont attaqué sont encore engagés : je prends 4 et passe à 6, je survis.
- Au tour suivant, mes deux 3/3 attaquent. S'il a contre-attaqué, son 4/4 est encore engagé et ne bloque pas ; sinon, il en bloque un au plus. L'autre inflige 3, plus que ses 2 points de vie.

Le kill est garanti en deux tours **pour toutes les réponses de l'adversaire dans le modèle** (blocage ou non, contre-attaque ou non). Perdre un 3/3 n'a rien coûté.

**Représentation : un arbre minimax.** La racine est mon choix (tout attaquer ou non). Sous « tout attaquer », un nœud adverse à deux branches (bloquer ou non), puis un nœud adverse (contre-attaquer ou non), puis mon attaque suivante. Chaque feuille vaut 1 si je gagne. La valeur d'un nœud adverse est le **minimum** de ses enfants ; celle d'un de mes nœuds, le **maximum**. Ici, les quatre feuilles sous « tout attaquer » valent 1 : le minimum vaut 1.

**Modèle local.** Notons $A$ la ligne « attaquer avec tout » et $\mathcal{R}$ l'ensemble des réponses adverses possibles (blocages, sorts, contre-attaque). On dit que $A$ est **létale en $k$ tours** si :

$$\min_{r \in \mathcal{R}} \; \mathbf{1}\big[\text{l'adversaire a perdu avant mon tour } t + k \text{, et moi pas}\big] = 1.$$

C'est un **minimax** : la garantie doit tenir contre la meilleure réponse.

**Théorème.** Si la ligne $A$ est létale en $k$ tours depuis l'état $s$, alors $W(s) = 1$, et le prix fictif (5.2) de toute ressource qui ne sert pas à la ligne est nul :

$$\Delta_R W(s) = 0 \quad \text{pour toute ressource } R \text{ dont la ligne } A \text{ ne dépend pas}.$$

*Preuve.* La ligne $A$ gagne contre toute réponse, donc $W(s) = 1$, le maximum possible. Ajouter une unité de $R$ laisse la ligne $A$ disponible et toujours gagnante, donc $W(s + e_R) = 1$. Retirer une unité de $R$ ne la touche pas non plus. La différence est nulle. $\square$

**Lecture : l'horizon s'effondre.** Les créatures perdues sont une perte de **ressources nettes** (5.4). Mais leur prix vient de ce qu'elles rapporteront encore d'ici la fin de la partie ; en contrôle optimal, la variable adjointe d'un capital s'annule à la fin de l'horizon (Dorfman, 1969). Une fin garantie au tour $t + k$ ramène l'horizon à $k$ tours, et tout ce qui ne sert pas dans ces $k$ tours ne vaut plus rien. C'est ce qui rend l'échange « défavorable » correct. L'exemple de 13.2 le montrait déjà : à 17 points de vie, mes deux 3/3 me suffisent à gagner, et c'est pourquoi la vie que je perds en prenant ne vaut rien.

**Règle de décision avec une pioche inconnue.** Même sous H19, la garantie n'est presque jamais certaine : l'adversaire **pioche** avant mon attaque suivante, et la carte piochée peut être un bloqueur, un sort de dégâts de zone ou un gain de vie. Avec $q = P(A \text{ tue en } k \text{ tours})$, calculée sur les cartes qu'il peut piocher (et, au niveau 4, sur la croyance $b$ du chapitre 19) :

$$W(A) = q + (1 - q)\, W(s_{\text{échec}}),$$

où $s_{\text{échec}}$ est l'état après un alpha strike raté, souvent très mauvais puisqu'on a perdu des créatures et ouvert sa garde. On attaque avec tout si $W(A)$ dépasse la valeur de la meilleure ligne prudente.

**Exemple : un Fog dans la bibliothèque.** Dans l'exemple ci-dessus, sa bibliothèque compte 53 cartes, dont 4 Fogs (un sort qui empêche les dégâts de combat du tour), et il pioche une carte avant mon attaque suivante. Alors $q = 49/53 \approx 92{,}5$ %. Avec une valeur d'échec illustrative de $W(s_{\text{échec}}) = 20$ %, l'attaque totale vaut $0{,}925 + 0{,}075 \times 0{,}2 \approx 94{,}0$ %. Elle reste la bonne ligne tant que la ligne prudente vaut moins que cela.

**Domaine de validité :** le théorème suppose que l'ensemble $\mathcal{R}$ décrit **toutes** les réponses. Avec de l'information cachée (niveau 4), la garantie n'est qu'une probabilité ; une carte inconnue en main adverse (un Fog, un Settle the Wreckage) peut la briser.

**Prédiction testable :** les agents qui attaquent avec tout quand $q$ est élevé gagnent plus que ceux qui conservent leurs créatures, et l'écart est le plus grand quand l'horizon garanti est court ($k \le 2$).

**Protocole :** sur des positions où un alpha strike est létal en deux tours dans le modèle, comparer par parties appariées (mêmes mélanges) la ligne « tout attaquer » et la meilleure ligne prudente, en faisant varier la part de réponses surprises dans le deck adverse.

**Statut :** théorème démontré dans le modèle à information complète ; la règle sous incertitude est à mesurer.

**Dans le code :** `effect_graph/lethal.py` calcule le tour létal d'une ligne ; la recherche de lignes (`lines.py`, chapitre 10) en est le cadre naturel pour la garantie minimax.

**Liens :** parents ← 5.2, 5.4, 11.1, 11.2, 13.2 ; enfants → 13.7 (le minimax du combat), 10 (lignes et combos), 19 (la garantie sous information cachée).

---

### 13.7 Le combat à information complète : arbre, matrice et minimax

**En bref.** Quand tout est visible, un combat se résout à rebours : on regarde la meilleure réponse du défenseur à chaque attaque, puis la meilleure attaque. Il existe toujours une solution sans hasard dans les choix, et donc pas de bluff.

**Nature :** théorème classique, puis un exemple calculé.

**Énoncé (joueur) :** s'il attaque avec son 3/3 alors que je peux simplement prendre et gagner la course, il fait une erreur. Avant d'attaquer, il faut regarder ce que le défenseur fera de chaque option qu'on lui donne.

**Modèle local.** Un combat sous H19 est un **jeu à information parfaite** : chaque joueur, quand il choisit, connaît tous les choix déjà faits. Il s'écrit comme un arbre : des nœuds de l'attaquant (qui attaque), des nœuds du défenseur (qui bloque qui), et des **nœuds de hasard** pour les pioches. La valeur d'un nœud se calcule à rebours :

- à un nœud de hasard, l'espérance des enfants ;
- à un nœud du joueur qui maximise $W$, le maximum ;
- à un nœud de l'adversaire, le minimum.

C'est l'**expectiminimax** (Ballard, 1983).

**Théorème (Zermelo, Kuhn).** Tout jeu fini à information parfaite, même avec des nœuds de hasard, a un équilibre en **stratégies pures** : chaque joueur choisit une action précise à chaque nœud, sans tirer au sort. La récurrence à rebours le trouve (Kuhn, 1953). Zermelo (1913) en avait posé l'idée pour les échecs ; Schwalbe et Walker (2001) discutent ce que Zermelo a vraiment démontré.

*Idée de preuve.* On remonte l'arbre depuis les feuilles. À chaque nœud de décision, le joueur choisit l'enfant de meilleure valeur pour lui ; à chaque nœud de hasard, on prend l'espérance. Chaque choix est pur, et aucun joueur n'a intérêt à en changer, puisqu'il a pris le meilleur enfant. $\square$

**Conséquence.** Sous H19, **il n'y a jamais besoin de bluffer**. La stratégie mixte de 13.1 n'apparaît que parce que le défenseur ne voit pas le trick : c'est l'information cachée, et non le combat, qui crée le bluff.

**Représentation : la matrice de gains du combat de 13.2.** On reprend la scène de 13.2 : il est à 10, attaque avec son 3/3, j'ai deux 3/3. On écrit le combat en **forme normale** : chaque joueur choisit une stratégie complète, et la case donne ma probabilité de victoire $W$.

- L'attaquant choisit **attaquer** ou **rester en défense**. S'il reste en défense, son 3/3 bloque un de mes 3/3 à mon tour : l'échange a lieu quand même, et la course continue comme après un blocage. (Il pourrait aussi ne pas bloquer, mais il prendrait alors 6 et mourrait plus vite : c'est pire pour lui.)
- Le défenseur choisit sa réponse **s'il est attaqué** : **bloquer** ou **prendre**.

Avec les valeurs calculées en 13.2 (200 000 mélanges) :

| Ma vie : 17 | bloquer si attaqué | prendre si attaqué |
|---|---|---|
| **attaquer** | 32,3 % | 100 % |
| **rester en défense** | 32,3 % | 32,3 % |

| Ma vie : 5 | bloquer si attaqué | prendre si attaqué |
|---|---|---|
| **attaquer** | 1,9 % | 0 % |
| **rester en défense** | 1,9 % | 1,9 % |

**L'équilibre calculé.** L'attaquant veut minimiser $W$, le défenseur la maximiser. On cherche un **point selle** : une case qui est la plus petite de sa colonne et la plus grande de sa ligne.

- **À 17 points de vie**, la case (rester en défense, prendre) vaut 32,3 % : c'est le minimum de la colonne « prendre » (32,3 contre 100) et le maximum de sa ligne. C'est un point selle (la case « rester en défense, bloquer » en est un autre, de même valeur), et la valeur du combat est **32,3 %**. Attaquer serait une erreur grave : je prendrais les 3 dégâts et je gagnerais à coup sûr. La récurrence à rebours dit la même chose : s'il attaque, je prends (100 % contre 32,3 %) ; il compare donc 100 % à 32,3 % et reste en défense.
- **À 5 points de vie**, s'il attaque, je bloque (1,9 % contre 0 %). Attaquer ou rester en défense lui donne la même valeur, **1,9 %** : les deux cases de la colonne « bloquer » sont des points selles.

Dans les deux cas, l'équilibre est **pur**, comme le théorème l'annonce. Et dans cet exemple, rester en défense ne fait jamais moins bien pour lui qu'attaquer : attaquer ne fait qu'offrir au défenseur une option de plus, celle de prendre.

**Domaine de validité :** l'arbre complet d'une partie de Magic est bien trop grand pour être parcouru (chapitre 22). La récurrence à rebours ne s'applique exactement qu'à des sous-jeux courts, comme un combat suivi d'une course (H20). Au-delà, on coupe l'arbre et on estime les feuilles par une évaluation (chapitre 21) ou par des parties appariées.

**Prédiction testable :** sur des positions de combat où un calcul à rebours à deux tours est possible, la décision d'attaque d'un bon agent coïncide avec celle de la récurrence, et les attaques qui « offrent » au défenseur une option gagnante (comme l'attaque à 17 points de vie ci-dessus) sont rares chez les agents forts.

**Protocole :** extraire des parties réelles les combats à un attaquant et un bloqueur possibles ; calculer la matrice par parties appariées depuis chaque position (5.2) ; comparer la décision jouée au point selle.

**Statut :** théorème classique ; la prédiction est à mesurer.

**Dans le code :** `effect_graph/lethal.py` (la classe `Defense`) applique une règle de blocage fixe, et non une meilleure réponse calculée : c'est une approximation du nœud « défenseur » de l'arbre.

**Liens :** parents ← 13.1, 13.2, 13.6 ; enfants → 19.6 (la recherche sous information cachée), 21 (l'évaluation des feuilles), 22 (pourquoi l'arbre complet est hors de portée).

---

## Ce qui existe

- **La théorie des jeux à information parfaite** remonte à Zermelo (1913), et le théorème des équilibres purs avec nœuds de hasard à Kuhn (1953). Le **minimax** de von Neumann (1928) et l'**expectiminimax** (Ballard, 1983) sont les outils standard des programmes de jeu.
- **Les lois de Lanchester** (1916) sont un classique de la recherche opérationnelle militaire (Taylor, 1983), avec des versions aléatoires étudiées depuis Driggs (1956). Le **Colonel Blotto** (Borel, 1921 ; Roberson, 2006) est le modèle de référence de l'allocation de forces.
- **Chez les joueurs,** le combat est le sujet le plus écrit : qui est le *beatdown* (Flores, 1999), l'avantage de cartes, le bluff de trick (Draftsim, 2024). Les agents de Magic traitent le combat par recherche (Cowling, Ward et Powley, 2012).
- **Ce que ce chapitre ajoute :** la règle de blocage par prix fictifs, chiffrée sur une course ; le calcul exact d'un échange par étapes, et l'échec du premier ordre sur un exemple ; l'équilibre du bluff d'un trick représenté ; une matrice de combat résolue par point selle.

## Ce qui casse au niveau suivant

Tout ce chapitre, sauf 13.1, suppose que le défenseur voit la main de l'attaquant. Dès qu'il ne la voit plus, la matrice de 13.7 n'a plus de point selle en général : le trick caché crée l'équilibre mixte de 13.1, le mana ouvert devient un **signal**, et la garantie de l'alpha strike (13.6) n'est plus qu'une probabilité calculée sur une croyance. C'est le niveau 4 : l'information cachée (chapitre 19).

## À ta table

1. **Avant de bloquer, demande-toi si tu gagnes la course en prenant.** Si oui, garde tes créatures : dans l'exemple de 13.2, à 17 points de vie, prendre 3 gagne à coup sûr et bloquer ne gagne qu'une fois sur trois.
2. **Ne compte pas les cartes, compte ce qu'elles font maintenant.** Le même 2 contre 1 rapporte 13 points quand l'adversaire est à 7, et en coûte 12 quand il est à 11 (13.4).
3. **Avant d'attaquer, regarde chaque option que tu offres au défenseur.** Une attaque qui lui laisse « prendre et gagner la course » est une erreur, même si le blocage t'est favorable. Et si l'adversaire voit tout, ne bluffe pas : bluffe seulement quand ta main est cachée, et pas plus souvent que ta probabilité réelle d'avoir le trick ne le permet (13.1).

## Références du chapitre

Théorie des jeux :
- Borel, É. (1921). *La théorie du jeu et les équations intégrales à noyau symétrique gauche*. Comptes rendus de l'Académie des sciences 173, 1304–1308. (Certaines sources omettent « gauche » dans le titre.)
- Kuhn, H. W. (1950). *A simplified two-person poker*. In H. W. Kuhn & A. W. Tucker (dir.), *Contributions to the Theory of Games I*, Annals of Mathematics Studies 24, 97–103. Princeton University Press.
- Kuhn, H. W. (1953). *Extensive games and the problem of information*. In *Contributions to the Theory of Games II*, Annals of Mathematics Studies 28, 193–216.
- Roberson, B. (2006). *The Colonel Blotto game*. Economic Theory 29, 1–24. DOI 10.1007/s00199-005-0071-5.
- Schwalbe, U., & Walker, P. (2001). *Zermelo and the early history of game theory*. Games and Economic Behavior 34(1), 123–137. DOI 10.1006/game.2000.0794.
- von Neumann, J. (1928). *Zur Theorie der Gesellschaftsspiele*. Mathematische Annalen 100, 295–320.
- von Neumann, J., & Morgenstern, O. (1944). *Theory of Games and Economic Behavior*. Princeton University Press.
- Zermelo, E. (1913). *Über eine Anwendung der Mengenlehre auf die Theorie des Schachspiels*. Proceedings of the Fifth International Congress of Mathematicians (Cambridge, 1912), vol. 2, 501–504. Cambridge University Press.

Intelligence artificielle :
- Ballard, B. W. (1983). *The \*-minimax search procedure for trees containing chance nodes*. Artificial Intelligence 21(3), 327–350. DOI 10.1016/S0004-3702(83)80015-0.
- Cowling, P. I., Ward, C. D., & Powley, E. J. (2012). *Ensemble determinization in Monte Carlo tree search for the imperfect information card game Magic: The Gathering*. IEEE Transactions on Computational Intelligence and AI in Games 4(4), 241–257.

Attrition :
- Lanchester, F. W. (1916). *Aircraft in Warfare: The Dawn of the Fourth Arm*. Constable, Londres.
- Driggs, I. (1956). *A Monte Carlo model of Lanchester's square law*. Operations Research 4(2), 148–151. DOI 10.1287/opre.4.2.148.
- Taylor, J. G. (1983). *Lanchester Models of Warfare*, vol. I et II. Operations Research Society of America, Military Applications Section (Ketron, Arlington).
- Royal Air Force, Centre for Air and Space Power Studies. *Air Power Review*, vol. 17, n° 2. Article sur l'application de la loi carrée au combat aérien. https://www.raf.mod.uk/what-we-do/centre-for-air-and-space-power-studies/aspr/apr-vol17-iss2-4-pdf/

Économie et contrôle optimal :
- Dorfman, R. (1969). *An economic interpretation of optimal control theory*. American Economic Review 59(5), 817–831.
- Miller, R. E., & Blair, P. D. (2009). *Input-Output Analysis: Foundations and Extensions* (2e éd.). Cambridge University Press.

Magic :
- Wizards of the Coast. *Magic: The Gathering Comprehensive Rules*, version du 19 juin 2026. Règles citées : 508.1, 509.1, 509.1a, 509.2, 510.1b, 510.1c, 514.2, 702.19b, 702.111b, 704.5a.

Littérature de joueurs (citée comme précédent) :
- Flores, M. (1999). *Who's the Beatdown?* The Dojo. Repris par StarCityGames.
- Wizards of the Coast (2014). *Card Advantage*. Making Magic, magic.wizards.com, 10 février 2014. Attribue le terme « avantage de cartes » à Brian Weissman.
- Feldman, R. *Why We Need To Kill Tempo (And How to Replace It)*. StarCityGames.
- Draftsim (2024). *MTG bluffing*. https://draftsim.com/mtg-bluffling/
