# 16. Les cartes qui réécrivent les règles

Tour 2, tu poses Blood Moon. Ton adversaire regarde ses quatre terrains : deux Volcanic Island, un Scalding Tarn, une Polluted Delta. Ce sont maintenant quatre Montagnes. Il a encore ses Brainstorm et ses Counterspell en main, mais plus aucun mana bleu pour les lancer. Tu n'as rien détruit, rien contré : tu as **changé une règle** de sa partie. Ce chapitre montre comment écrire ces cartes. Les règles en vigueur deviennent un vecteur de paramètres $\theta$, et le jeu une famille de jeux $G(\theta)$. On voit comment Magic garde ces changements sous contrôle, alors qu'un jeu comme Nomic n'y arrive pas, puis ce que vaut un **hoser**, une carte qui resserre une règle adverse. On le calcule sur Blood Moon, Thalia, Rest in Peace et Platinum Angel.

> **Hypothèses.** Celles du niveau 3 (chapitre 13) : les joueurs interagissent (blocages, contres, destruction), et tout ce qui est en jeu est visible. On ajoute :
>
> - **H28.** Les règles en vigueur se résument à un vecteur $\theta$ de nombres et d'ensembles (pioches, terrains par tour, taille de main, coûts, conditions de fin), lu dans l'IR. Il ne change que lorsqu'une carte entre en jeu ou en sort, ou lorsqu'un effet à durée commence ou finit.
> - **H29.** Le cadre qui applique ces changements (les règles d'or et le système de couches) est fixe : aucune carte ne le modifie. Chaque état a donc **un seul** $\theta$ effectif.
> - **H30.** Face à une règle qui le gêne, l'adversaire peut changer de plan, et il choisit le meilleur plan sous les nouvelles règles.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| les cartes qui changent les règles | jeu paramétré $G(\theta)$ ; Nomic, le jeu qui se modifie lui-même | théorie des jeux, logique | Suber (1982 ; 1990) |
| les règles d'or, « la carte l'emporte sur les règles » | raisonnement par défaut, non monotone | logique | CR 101.1, 101.2 ; 2.6 |
| le système de couches et les horodatages | un ordre total d'application qui garantit un résultat unique | logique des règles | CR 613 |
| ajouter ou retirer une condition de fin (Thassa's Oracle, Platinum Angel) | changer l'ensemble des états absorbants | processus stochastiques | 2.3 ; 3.4 |
| la valeur d'un hoser | multiplicateur de Lagrange ; théorème de l'enveloppe | optimisation | Luenberger et Ye (2008) ; Milgrom et Segal (2002) |
| la valeur d'un hoser dans le méta | espérance sur une distribution d'adversaires ; jeu matriciel | théorie des jeux | von Neumann et Morgenstern (1944) |

---

### 16.1 Le vecteur de règles $\theta$

**En bref.** Certaines cartes ne déplacent aucune carte : elles changent un **nombre** des règles, comme « une pioche » ou « un terrain par tour ». On range ces nombres dans un vecteur, et la carte devient un changement de ce vecteur.

**Nature :** définition.

**Énoncé (joueur) :** Narset, Exploration ou Reliquary Tower ne déplacent pas de cartes : ils changent ce que les joueurs ont le droit de faire.

**Deux familles de ludèmes.** Une carte est un paquet de ludèmes (2.7), et chacun appartient à l'une de deux familles :

- les **ludèmes de flux** déplacent des jetons entre les places du réseau : piocher, défausser, infliger des dégâts, créer un jeton (chapitre 5) ;
- les **ludèmes de règle** changent $\theta$ : un coût, une permission, une limite, une condition de fin (ce chapitre).

**Modèle local.** Pour chaque joueur, on regroupe les règles chiffrées dans un vecteur :

$$\theta^i = \big(n^i_{\text{pioche}},\ n^i_{\text{terrain}},\ H^i,\ \kappa^i,\ \Lambda^i_{\text{défaite}},\ \Lambda^i_{\text{victoire}},\ \dots\big)$$

Ses composantes sont :

- $n_{\text{pioche}}$ : le nombre de pioches possibles par tour (illimité par défaut, et 1 à l'étape de pioche) ;
- $n_{\text{terrain}}$ : le nombre de terrains qu'on peut jouer par tour (1 par défaut, CR 305.2) ;
- $H$ : la taille maximale de la main (7 par défaut, CR 402.2) ;
- $\kappa$ : les modificateurs de coût, ajoutés au coût d'un sort quand on le lance (CR 601.2f) ;
- $\Lambda_{\text{défaite}}$ et $\Lambda_{\text{victoire}}$ : les ensembles de seuils terminaux (3.4), par exemple « vie $\le 0$ » (CR 104.3b).

Une capacité statique est un changement de $\theta$ **tant que sa source est en jeu**. Un effet ponctuel peut aussi le changer **pour une durée**, comme Orim's Chant pour un tour.

**Représentation : quatre cartes, quatre composantes.**

| Carte | Texte (résumé) | Ce qui change dans $\theta$ ou dans le réseau |
|---|---|---|
| Thalia, Guardian of Thraben | les sorts non-créatures coûtent {1} de plus | $\kappa$ : +1 générique pour chaque sort non-créature, **pour tous les joueurs** |
| Blood Moon | les terrains non de base sont des Montagnes | l'ensemble des couleurs que produit chaque terrain non de base devient $\{R\}$ (CR 305.7) |
| Rest in Peace | ce qui irait au cimetière est exilé à la place | l'arc « vers le cimetière » du réseau de Petri (5.1) est redirigé vers l'exil (un effet de remplacement, CR 614.1a) |
| Platinum Angel | son contrôleur ne peut pas perdre, ses adversaires ne peuvent pas gagner | $\Lambda_{\text{défaite}}$ de son contrôleur devient vide, et $\Lambda_{\text{victoire}}$ adverse aussi |

Le tableau montre que les ludèmes de règle touchent des objets de nature différente : un nombre (le coût), un ensemble (les couleurs), un arc du réseau (le cimetière), un ensemble d'états absorbants (les fins de partie). Le vecteur $\theta$ est donc un **objet structuré**, pas une simple liste de nombres. Il reste fini, parce que les règles qu'une carte peut toucher sont listées par le moteur.

**Magic, un Nomic borné.** Le jeu **Nomic**, inventé par le philosophe Peter Suber (1982 ; 1990), pousse à l'extrême l'idée qu'un coup peut changer les règles. On y joue en proposant des changements de règles, que les joueurs votent. Ses règles initiales règlent surtout la façon de changer les règles, et même ces règles-là peuvent être modifiées. Suber note qu'y suivre l'état des règles et vérifier la légalité d'un coup devient aussi difficile que de jouer.

Magic se situe à mi-chemin. Les cartes changent les règles, et la carte l'emporte quand elle les contredit (CR 101.1). Mais ces changements restent dans un **cadre fixe**, que les cartes ne touchent jamais :

- les règles d'or (CR 101) : par exemple, une interdiction l'emporte sur une permission (CR 101.2). Si un effet dit « vous pouvez jouer un terrain de plus » et un autre « vous ne pouvez pas jouer de terrain », c'est l'interdiction qui gagne ;
- le **système de couches** (CR 613, voir 16.4), qui ordonne les effets continus pour que le résultat soit unique.

C'est ce cadre qui rend $G(\theta)$ bien défini (H29), et Magic calculable par un moteur. En langage de logique, Nomic est un système dont les règles de réécriture se réécrivent elles-mêmes ; Magic est un système à **deux étages** : un étage de règles modifiables ($\theta$) et un étage de méta-règles fixes (les règles d'or et les couches).

**Domaine de validité :** les règles qui se laissent chiffrer. Les restrictions de timing (Teferi : seulement en rythme de rituel) se représentent comme des ensembles de fenêtres autorisées. Elles relèvent du chapitre 19.

**Dans le code :** chaque ludème de règle est un modificateur du walker, par exemple `prohibitDraw`, `drawLimitPerTurn` (Narset), `noMaximumHandSize`, les droits de terrain supplémentaires (`landDrops`) et `castOnlyAtSorceryTiming` (Teferi).

**Liens :** parent ← 2.8 ; enfants → 16.2, 16.3, 16.4.

---

### 16.2 Les cartes qui changent les fins de partie

**En bref.** Une partie se termine quand un seuil est franchi : vie à zéro, bibliothèque vide. Certaines cartes ajoutent un seuil de victoire, d'autres retirent un seuil de défaite. Elles changent alors ce que vaut chaque ressource.

**Nature :** définition, avec des exemples tirés de l'IR.

**Énoncé (joueur) :** Thassa's Oracle transforme « ma bibliothèque est presque vide » en victoire ; Platinum Angel empêche de perdre.

**Modèle local.** Ces cartes modifient $\Lambda$ :

- **Ajouter un seuil de victoire.** Thassa's Oracle ajoute à $\Lambda_{\text{victoire}}$ le seuil $\ell \le \mathrm{dév}_{\text{bleu}}$, vérifié quand son déclencheur se résout. L'IR contient `compare(devotion, >=, countCards(library))` et `winGame`.
- **Retirer des seuils de défaite.** Platinum Angel retire des seuils à $\Lambda_{\text{défaite}}$ tant qu'il est en jeu.

**Représentation.** Au chapitre 2.3, les fins de partie sont les **états absorbants** d'une chaîne de Markov : une fois qu'on y entre, on n'en sort plus. Changer $\Lambda$, c'est changer **quels états sont absorbants**. Sous Platinum Angel, l'état « vie $= -3$ » n'est plus absorbant pour son contrôleur ; il le redevient dès que l'Ange quitte le champ de bataille, et la perte se constate alors à la prochaine vérification des actions d'état (CR 104.3b).

**Exemple : ce que vaut Platinum Angel quand on est mort.** Je suis à 2 points de vie, l'adversaire a de quoi m'infliger 5 dégâts par tour, et je pose Platinum Angel. Tant qu'il reste en jeu, je ne perds pas. Ma probabilité de victoire devient la probabilité que l'Ange **survive** jusqu'à ce que mon horloge tue l'adversaire. L'adversaire a 40 cartes dans sa bibliothèque, dont $r$ réponses qui détruisent l'Ange, et il pioche une carte par tour. La probabilité qu'il ne trouve aucune réponse en $k$ pioches est hypergéométrique : $\binom{40 - r}{k} / \binom{40}{k}$.

| Réponses $r$ dans ses 40 cartes | 1 pioche | 2 pioches | 3 pioches | 4 pioches | 5 pioches |
|---|---|---|---|---|---|
| 2 | 95,0 % | 90,1 % | 85,4 % | 80,8 % | 76,3 % |
| 4 | 90,0 % | 80,8 % | 72,3 % | 64,5 % | 57,3 % |
| 8 | 80,0 % | 63,6 % | 50,2 % | 39,3 % | 30,6 % |

Si mon horloge tue en trois tours de l'adversaire, l'Ange transforme une partie perdue en partie gagnée 72 % du temps contre un deck à 4 réponses, et 50 % contre un deck à 8. Sa valeur se lit donc dans le deck adverse, comme celle d'un hoser (16.3). On suppose ici que l'adversaire n'a pas déjà la réponse en main ; sinon, l'Ange ne vaut rien.

**Conséquence.** Changer $\Lambda$ peut **inverser le sens** d'une ressource. C'est démontré en 5.3 : sous Thassa's Oracle, une bibliothèque plus petite vaut plus. Sous Platinum Angel, mes points de vie perdent presque tout leur prix : en descendre de 2 à $-10$ ne change rien tant que l'Ange tient.

**Dans le code :** `factors.card_factors` extrait l'objectif de victoire (`goal`, axe `win`). `lines.library_lines` construit la ligne Doomsday puis Oracle.

**Liens :** parents ← 2.3, 3.4 ; enfant → 5.3.

---

### 16.3 La valeur d'une contrainte : les hosers

**En bref.** Un hoser vaut ce qu'il fait perdre à l'adversaire. On surestime toujours cette perte si l'on oublie que l'adversaire change de plan. L'erreur est minuscule pour une petite contrainte et grande pour une grosse.

**Nature :** définition, un théorème, puis une hypothèse.

**Énoncé (joueur) :** Narset est forte contre un deck à Brainstorm parce qu'elle lui retire précisément ce qu'il voulait faire.

**Modèle local.** Un **hoser** est une carte qui resserre une composante de $\theta^{-i}$, celui de l'adversaire. On définit sa valeur contre un deck adverse donné comme la perte de valeur que la contrainte lui impose :

$$V_{\text{hoser}} = W^{-i}\big(s;\ \theta^{-i}\big) - W^{-i}\big(s;\ \theta^{-i}_{\text{contraint}}\big).$$

En optimisation sous contraintes, c'est l'analogue d'un **multiplicateur de Lagrange** : le prix qu'on paierait pour relâcher la contrainte d'un cran (Luenberger et Ye, 2008). Ici, c'est ce que l'adversaire paierait pour se débarrasser du hoser.

**Exemple 1 : Thalia retarde les sorts bon marché d'un tour.** Un deck adverse de 60 cartes a 20 terrains et 4 copies d'un sort non-créature à un mana, comme Ponder. Sous Thalia, ce sort coûte deux mana. On calcule sa jouabilité $J_t$ (6.3), exacte ici puisqu'il n'y a pas de pioche supplémentaire (6.1, théorème 2) :

| Tour | Sans Thalia (commence) | Avec Thalia (commence) | Sans Thalia (pioche) | Avec Thalia (pioche) |
|---|---|---|---|---|
| 1 | 37,3 % | 0 % | 42,7 % | 0 % |
| 2 | 42,7 % | 34,6 % | 47,5 % | 41,2 % |
| 3 | 47,5 % | 41,2 % | 52,0 % | 47,2 % |

Au tour 1, Thalia supprime le sort. Ensuite, elle coûte 5 à 8 points de jouabilité par tour, soit à peu près un tour de retard. C'est une **petite** contrainte : l'adversaire ne change pas de deck pour elle, il joue simplement ses sorts un tour plus tard.

**Exemple 2 : Blood Moon coupe le bleu.** Un deck adverse a 20 terrains, dont 16 produisent du bleu, mais seulement 2 Îles de base. Sous Blood Moon, seules les Îles de base produisent encore du bleu (CR 305.7). La probabilité qu'il ait vu au moins une source bleue au tour 3, s'il joue en second (10 cartes vues), est :

- sans Blood Moon, avec 16 sources : **96,7 %** ;
- avec Blood Moon, avec 2 Îles de base : **30,8 %** ; avec 4 Îles de base : **52,8 %**.

C'est une **grande** contrainte : deux parties sur trois, l'adversaire ne lance plus aucun sort bleu. Et c'est précisément le cas où il change de plan : il met des terrains de base dans sa réserve, ou va chercher ses Îles en priorité avec ses fetchlands.

**Exemple 3 : Rest in Peace contre Murktide Regent.** Murktide coûte {5}{U}{U} avec delve : chaque carte exilée du cimetière paie un mana générique (3.5). Sous Rest in Peace, rien n'arrive au cimetière, et Murktide coûte vraiment sept mana. Avec 18 terrains sur 60, la probabilité d'avoir vu sept terrains au tour 7 en piochant (14 cartes vues) est de **6,5 %** ; au tour 9, de **14,0 %**. Une menace du tour 3 devient une carte morte. Rest in Peace bloque aussi Moonshadow (18.2) : ses cartes de permanent ne vont plus au cimetière, et elle reste une 1/1.

**Théorème (l'adaptation de l'adversaire).** Notons $J(\pi, \theta)$ la valeur qu'obtient l'adversaire en jouant la politique $\pi$ sous les règles $\theta$, et $W(\theta) = \max_\pi J(\pi, \theta)$ sa valeur quand il joue au mieux (H30). Soit $\pi^*$ sa meilleure politique **sans** le hoser. Alors :

$$V_{\text{hoser}} \;=\; \underbrace{J(\pi^*, \theta) - J(\pi^*, \theta_{\text{contraint}})}_{\text{effet direct : l'adversaire ne change pas de plan}} \;-\; \underbrace{\big[W(\theta_{\text{contraint}}) - J(\pi^*, \theta_{\text{contraint}})\big]}_{\text{gain d'adaptation} \;\ge\; 0}.$$

L'effet direct est donc **une borne supérieure** de la valeur du hoser.

*Preuve.* L'égalité s'obtient en ajoutant et en retranchant $J(\pi^*, \theta_{\text{contraint}})$, avec $W(\theta) = J(\pi^*, \theta)$. Le gain d'adaptation est positif parce que $W(\theta_{\text{contraint}})$ est un maximum sur toutes les politiques, $\pi^*$ comprise. $\square$

**La taille du gain d'adaptation : le théorème de l'enveloppe.** Le **théorème de l'enveloppe** (Milgrom et Segal, 2002) dit que, là où $W$ est dérivable, $W'(\theta) = \partial_\theta J(\pi^*, \theta)$ : pour une petite variation des règles, la valeur optimale bouge comme si l'on gardait le même plan. L'image est celle d'une courbe qui serait le « haut » de plusieurs courbes, une par plan : en un point, l'enveloppe touche la courbe du meilleur plan et a la même pente qu'elle. Pour une **petite** contrainte, le gain d'adaptation est donc du **second ordre** : on peut ignorer que l'adversaire change de plan. Pour une **grande** contrainte, il ne l'est plus.

**Exemple 4 : l'enveloppe en nombres (modèle illustratif).** L'adversaire choisit la part $x \in [0, 1]$ de sorts non-créatures dans son plan. Une taxe d'intensité $\tau$ (Thalia correspond à une petite taxe) lui donne la valeur choisie pour l'exemple :

$$J(x, \tau) = 0{,}5 + (0{,}4 - 0{,}3\,\tau)\,x - 0{,}2\,x^2.$$

Sans taxe, son meilleur plan est $x^* = 1$ et $W(0) = 0{,}7$. On calcule exactement, pour quelques taxes :

| Taxe $\tau$ | Nouveau plan $x$ | Effet direct | Vraie valeur du hoser | Gain d'adaptation |
|---|---|---|---|---|
| 0,1 | 0,925 | 3,0 points | 2,89 points | 0,11 point |
| 0,5 | 0,625 | 15,0 points | 12,19 points | 2,81 points |
| 1 | 0,25 | 30,0 points | 18,75 points | 11,25 points |

Le gain d'adaptation vaut ici exactement $0{,}1125\,\tau^2$ : il est **quadratique** en la taille de la contrainte. Pour une petite taxe, l'effet direct est juste à 4 % près ; pour une grande, il surestime le hoser de 60 %. Les coefficients sont illustratifs ; la forme quadratique, elle, est générale près d'un optimum intérieur lisse.

**Conséquence immédiate.** Un hoser ne vaut rien contre un deck qui n'atteint jamais la contrainte. Une limite d'une pioche par tour ne coûte rien à un deck qui ne pioche jamais plus. Blood Moon ne coûte rien à un deck de terrains de base. Sa valeur se lit donc **dans le deck adverse** : quelle part de ses capacités utilise le flux contraint ?

**La valeur dans un méta.** Contre une distribution d'adversaires $p = (p_j)$, où $p_j$ est la part du deck $D_j$ dans le méta, la valeur d'un hoser est la moyenne :

$$V_{\text{hoser}}(p) = \sum_j p_j \, V_{\text{hoser}}(D_j).$$

*Exemple (nombres illustratifs).* Narset vaut 12 points contre un deck à Brainstorm (40 % du méta), 3 points contre un deck de milieu de partie (35 %), et 0 contre un deck agressif (25 %). Sa valeur dans ce méta est $0{,}40 \times 12 + 0{,}35 \times 3 + 0{,}25 \times 0 = 5{,}85$ points.

Elle est **linéaire en $p$**. C'est ce qui permet de traiter le choix des cartes de réserve et le choix du deck comme un jeu matriciel, dont on cherche l'équilibre de Nash (chapitre 20). HSReplay (2020) applique cette démarche au choix d'archétype dans Hearthstone. Ramos et Soria (2026) font de même pour le Pokémon TCG, avec des preuves vérifiées par ordinateur : le deck le plus joué, à 15,5 % du méta, a un poids nul dans l'équilibre de Nash de leur matrice. C'est une prépublication, pas encore évaluée par les pairs.

**Prédictions testables :**

1. La valeur mesurée d'un hoser augmente avec la part des cartes adverses dont le graphe d'effets traverse le flux contraint. Par exemple, la valeur de Narset devrait croître avec le nombre de pioches supplémentaires dans le deck adverse.
2. Le gain d'adaptation est petit pour une petite contrainte (Thalia) et grand pour une grande contrainte (Blood Moon contre un deck à terrains non de base).

**Protocole :**

1. Des parties appariées avec et sans le hoser, sur les mêmes mélanges, contre des decks adverses qui ont plus ou moins de pioches supplémentaires. On mesure la pente.
2. Pour le gain d'adaptation, trois séries sur les mêmes mélanges : sans le hoser ; avec le hoser et le playbook adverse compilé **sans** lui ; avec le hoser et un playbook adverse **recompilé** en le connaissant. L'écart entre les deux dernières estime le gain d'adaptation.

**Statut :** théorème démontré ; exemples calculés ; les prédictions sont à mesurer.

**Dans le code :** `factors.card_negations` et `factors.negators`, qui disent quelles statistiques adverses une carte annule. Les arêtes `targets` des modificateurs de règle.

**Liens :** parent ← 16.1 ; enfants → 20 (les matchups), 15.5 (les hosers et la prison).

---

### 16.4 Le système de couches : un ordre qui rend le résultat unique

**En bref.** Quand plusieurs effets changent la même carte, l'ordre dans lequel on les applique pourrait changer le résultat. Les règles fixent cet ordre une fois pour toutes, en sept couches. C'est ce qui empêche Magic de devenir un Nomic.

**Nature :** axiome de règle, puis une conséquence.

**Énoncé (joueur) :** Giant Growth sur une créature transformée en grenouille 1/1 donne une 4/4, que la grenouille arrive avant ou après le +3/+3. Et Moonshadow transformée en grenouille meurt.

**Les règles.** Pour connaître les caractéristiques d'un objet, on part de ce qui est imprimé sur la carte, puis on applique les effets continus par **couches**, dans cet ordre (CR 613.1) :

1. les effets de copie ;
2. les changements de contrôle ;
3. les changements de texte ;
4. les changements de type ;
5. les changements de couleur ;
6. les ajouts et retraits de capacités ;
7. les changements de force et d'endurance.

La couche 7 a quatre sous-couches (CR 613.4) : 7a les capacités qui définissent la force, 7b les effets qui **fixent** une valeur, 7c les effets et **marqueurs** qui la **modifient**, 7d les échanges de force et d'endurance. À l'intérieur d'une couche, on applique les effets par ordre d'arrivée, l'**horodatage** (CR 613.7), sauf quand un effet **dépend** d'un autre : il attend alors que l'autre soit appliqué (CR 613.8).

**Exemple 1 : la grenouille et la croissance.** Turn to Frog fait d'une créature une grenouille de force et d'endurance **de base** 1/1 (sous-couche 7b). Giant Growth donne +3/+3 (sous-couche 7c). Quel que soit l'ordre dans lequel on a lancé les deux sorts, 7b passe avant 7c : $1 + 3 = 4$, une 4/4. Sans les couches, l'ordre « +3/+3 puis 1/1 » donnerait une 1/1.

**Exemple 2 : Moonshadow en grenouille.** Moonshadow est imprimée 7/7 et porte six marqueurs $-1/-1$ (7c) : une 1/1. Transformée en grenouille, sa base devient 1/1 (7b), puis ses six marqueurs s'appliquent (7c) : elle devient une $-5/-5$ et meurt, parce que son endurance est nulle ou négative. Death's Shadow obéit à la même logique : 13/13 imprimée, $-X/-X$ en 7c, où $X$ est la vie de son contrôleur.

**Exemple 3 : Blood Moon et Urborg, une dépendance.** Urborg, Tomb of Yawgmoth dit que chaque terrain est un Marais en plus de ses autres types ; Blood Moon dit que les terrains non de base sont des Montagnes. Les deux effets sont de la couche 4. Appliquer Blood Moon change l'**existence** de l'effet d'Urborg : devenu Montagne, Urborg perd sa capacité (CR 305.7). D'après la définition de la dépendance (CR 613.8a), l'effet d'Urborg dépend donc de celui de Blood Moon, qui s'applique en premier, quel que soit l'horodatage. Résultat : Urborg est une Montagne, et aucun terrain ne devient un Marais.

**Représentation : une fonction, pas une histoire.** Sans les couches, les caractéristiques d'un objet seraient le résultat d'une **suite** d'effets, et dépendraient de leur ordre d'arrivée. Avec elles, c'est une **fonction** de l'ensemble des effets actifs : on trie les effets par (couche, sous-couche, dépendance, horodatage), puis on les applique dans cet ordre. Formellement, l'état des règles est $\theta = F(\text{ensemble des effets actifs})$, et c'est cette fonction qui rend H29 vraie. Un moteur peut alors recalculer $\theta$ à partir de zéro à chaque changement, sans rejouer l'histoire.

**Conséquence.** Les cas difficiles restent possibles : une dépendance circulaire, où chaque effet dépend de l'autre, est tranchée par l'horodatage (CR 613.8). Les combinaisons célèbres comme Humility et Opalescence donnent un résultat qui étonne les joueurs, mais **un seul** résultat. C'est la différence avec Nomic (16.1) : un joueur peut ne pas savoir ce que donne une interaction, mais elle a une réponse.

**Domaine de validité :** les effets continus. Les effets de remplacement, comme Rest in Peace, suivent un autre mécanisme (CR 614), qui ne passe pas par les couches.

**Dans le code :** le moteur applique les couches ; le graphe d'effets ne lit que les ludèmes de l'IR et suppose $\theta$ déjà calculé.

**Liens :** parents ← 2.6 (les règles par défaut), 4.6 (les couches et leurs cas étranges), 16.1 ; enfants → 13.5 (Moonshadow), 17.1 (Death's Shadow).

---

## Ce qui existe

- **Nomic** (Suber, 1982 ; 1990) est le modèle de référence d'un jeu qui se modifie lui-même ; il sert d'exemple en philosophie du droit et en logique de l'autoréférence.
- **Le théorème de l'enveloppe** est un outil classique de l'économie ; Milgrom et Segal (2002) en donnent une version générale, qui ne suppose ni ensemble de choix convexe ni dérivabilité partout.
- **Les équilibres de méta** sont calculés pour Hearthstone (HSReplay, 2020) et, avec preuves formelles, pour le Pokémon TCG (Ramos et Soria, 2026).
- **Ce que ce chapitre ajoute :** l'écriture des cartes de règle comme un vecteur $\theta$ lu dans l'IR, la décomposition de la valeur d'un hoser en effet direct et gain d'adaptation, et des exemples calculés (Thalia, Blood Moon, Rest in Peace, Platinum Angel).

## Ce qui casse au niveau suivant

Ce chapitre suppose que je sais quelles règles touchent l'adversaire, et quel plan il joue. Au niveau 4 (chapitre 19), sa main et sa réserve sont cachées : je pose Blood Moon sans savoir s'il a gardé des Îles de base, et je joue Thalia sans savoir combien de sorts non-créatures il a en main. La valeur d'un hoser devient une **espérance sur mes croyances** au sujet de son deck. Au niveau 5 (chapitre 20), le méta s'adapte aux hosers eux-mêmes : plus Blood Moon est jouée, plus les decks ajoutent des terrains de base, et plus sa valeur baisse.

## À ta table

1. **Avant de jouer un hoser, compte ce qu'il coupe dans le deck adverse.** Blood Moon contre un deck à 2 Îles de base lui laisse environ 31 % de chances d'avoir du bleu au tour 3 ; contre un deck à 4 Îles, 53 %.
2. **Une petite taxe se compte en tours, une grosse en plans.** Thalia retarde les sorts à un mana d'environ un tour. Blood Moon ou Rest in Peace obligent l'adversaire à changer de plan, et il le fera après la première partie : la valeur en deuxième manche est plus faible.
3. **Quand une interaction de règles te dépasse, pense en couches.** Ce qui fixe une valeur (7b) passe avant ce qui la modifie (7c), quel que soit l'ordre des sorts.

## Références du chapitre

Logique, jeux et règles :
- Suber, P. (1982). *Nomic: A game of self-amendment*. Présenté dans la chronique « Metamagical Themas » de D. Hofstadter, Scientific American, juin 1982.
- Suber, P. (1990). *The Paradox of Self-Amendment: A Study of Logic, Law, Omnipotence, and Change*. Peter Lang.
- Wizards of the Coast. *Magic: The Gathering Comprehensive Rules*, règles 101.1, 101.2, 104.3b, 305.2, 305.7, 402.2, 601.2f, 613.1, 613.4, 613.7, 613.8, 614.1a.

Optimisation et théorie des jeux :
- Luenberger, D. G., & Ye, Y. (2008). *Linear and Nonlinear Programming* (3rd ed.). Springer.
- Milgrom, P., & Segal, I. (2002). *Envelope theorems for arbitrary choice sets*. Econometrica 70(2), 583–601.
- von Neumann, J., & Morgenstern, O. (1944). *Theory of Games and Economic Behavior*. Princeton University Press.

Méta et jeux de cartes :
- HSReplay (2020). *Game Theory and Deck Choice*. articles.hsreplay.net.
- Ramos, A. F., & Soria, T. (2026). *From Rules to Nash Equilibria: A Lean 4 Case Study in Game-Theoretic Analysis of a Competitive Trading Card Game*. Prépublication, arXiv:2607.08692. Non évaluée par les pairs.
