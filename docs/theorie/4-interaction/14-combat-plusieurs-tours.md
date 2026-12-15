# 14. Le combat sur plusieurs tours : des créatures à la victoire

Vendredi soir, tour 6 d'une partie de draft. Tu as un 3/3 et un 2/2, ton adversaire aussi. Depuis trois tours, personne n'attaque. Ton voisin dit : « Mets ta plus grosse créature, c'est elle qui gagne le sol. » Un autre : « Joue des volants, c'est l'évasion qui casse les boards bloqués. » Un troisième : « Attaque avec ce dont tu n'as pas besoin en défense. » Ce sont trois phrases justes, mais chacune n'est vraie que dans certains boards. Ce chapitre les rend calculables. Il traite le combat comme un **jeu sur plusieurs tours**, résolu exactement par un petit programme. Il dit quand une créature **se convertit** en dégâts, puis en victoire, et quand elle ne sert qu'à tenir le sol. Il montre qu'un board bloqué est une **nulle** au sens de la théorie des jeux, chiffre ce que vaut un attribut (vol, premier coup, contact mortel, menace) **selon le board d'en face**, compare des decks par la **courbe** de créatures qu'ils mettent en jeu (aggro, gros, évasion, ou un deck dispersé qui ne fait pas assez tôt), et montre pourquoi des menaces semblables finissent par déborder les réponses une-pour-une, là où un combo tient à deux cartes.

> **Hypothèses.** Celles du niveau 3 (H2, H17, H18, H19), avec H21 (des créatures simples) et H22 (deux joueurs qui jouent au mieux) du chapitre 13. Les capacités citées sont le vol, la portée, la menace, le piétinement, le premier coup, le contact mortel et la vigilance. Le chapitre 13 supposait qu'après le combat étudié la partie redevenait une course où plus personne ne bloque (H20). Ce chapitre retire H20 et la remplace par deux hypothèses :
>
> - **H23, le combat pur.** Aucun sort n'est lancé, et aucune carte piochée ne compte. Les seules ressources sont les points de vie et les créatures : celles qui sont en jeu au départ, et celles qui arrivent à des tours connus d'avance (une **courbe**). Les deux joueurs attaquent, bloquent et répartissent leurs dégâts au mieux, en voyant tout.
> - **H24, l'horizon.** Si aucun joueur ne peut forcer la victoire avant un nombre de tours fixé (l'**horizon**, donné avec chaque tableau), la position est dite **pat** : aucun des deux ne peut gagner par le combat seul.

## Le pont

| Concept de Magic | Concept scientifique | Domaine | Référence |
|---|---|---|---|
| jouer plusieurs tours de combat en voyant tout | jeu fini à information parfaite, récurrence à rebours | théorie des jeux | Zermelo (1913) ; Kuhn (1953) |
| chercher la meilleure attaque sans tout parcourir | élagage alpha-bêta, table de transposition | intelligence artificielle | Knuth et Moore (1975) |
| la créature qui « gagne le sol » | relation de domination entre deux unités | ce chapitre | Verhey (2016), comme précédent |
| le board bloqué | position nulle, valeur du jeu égale à zéro | théorie des jeux | Zermelo (1913) |
| l'armée la plus nombreuse finit par passer | loi linéaire de Lanchester | recherche opérationnelle | 13.3 ; Lanchester (1916) |
| le double blocage contre la grosse créature | concentration des forces | recherche opérationnelle | 13.3 |
| le minimum de dégâts d'une attaque totale | borne combinatoire sur une affectation | combinatoire | Handy (2016), comme précédent |
| ce que vaut le vol ou le premier coup ici | différence de valeur de jeu, prix fictif d'un attribut | optimisation | 5.2 |
| attaquer avec ce dont on n'a pas besoin en défense | coût d'opportunité d'une ressource engagée | économie | Duke (2015a), comme précédent |
| qui gagne la partie longue | inévitabilité, valeur au-delà de l'horizon | théorie des joueurs | Mowshowitz, comme précédent |
| aggro, tempo, grosses créatures | jeu à arrivées programmées, courbe de déploiement | ce chapitre | 11.4 ; Flores (1999) |

---

### 14.1 Le jeu de combat pur, résolu exactement

**En bref.** Si on retire les sorts et qu'on laisse les créatures se battre, le combat devient un jeu à information parfaite. Un programme le résout exactement : il dit qui gagne, à quel tour, ou que personne ne peut gagner.

**Nature :** définition, puis un théorème classique appliqué.

**Énoncé (joueur) :** sur un board donné, je veux savoir si mes créatures suffisent à gagner, et en combien de tours, si l'adversaire bloque au mieux.

**Modèle local.** Une position du **jeu de combat pur** (H23) est faite de :

- les points de vie $L_1$ et $L_2$ des deux joueurs ;
- les créatures de chaque joueur, chacune avec sa force, son endurance et ses capacités ;
- l'état de chaque créature : prête, engagée (elle a attaqué au tour précédent, CR 508.1f), ou arrivée ce tour (elle ne peut pas encore attaquer, CR 302.6) ;
- le joueur actif et le numéro du tour ;
- les créatures que chaque joueur recevra plus tard, selon sa courbe.

Un tour se joue ainsi :

1. le joueur actif dégage ses créatures (CR 502.3) ;
2. il déclare ses attaquants parmi ses créatures prêtes (CR 508.1) ;
3. le défenseur déclare ses bloqueurs parmi ses créatures non engagées (CR 509.1) ;
4. chaque attaquant bloqué répartit ses dégâts entre ses bloqueurs comme son contrôleur le veut, depuis la mise à jour des règles de 2024 qui a supprimé l'ordre d'assignation des dégâts (CR 510.1c) ;
5. les dégâts sont infligés, d'abord ceux des créatures à premier coup (CR 510.4), et un joueur à 0 point de vie ou moins perd (CR 704.5a) ;
6. les créatures de la courbe arrivent, puis le tour passe.

Une créature qui a attaqué reste **engagée** pendant le tour adverse, sauf si elle a la vigilance (CR 702.20b) : elle ne peut pas bloquer. C'est la mécanique de la **contre-attaque**, et elle compte beaucoup (14.6).

**Le résultat du jeu.** On note $V_{\text{comb}}(s)$ le résultat du jeu de combat pur depuis la position $s$, quand les deux joueurs jouent au mieux. Il prend une de trois formes : « J1 gagne au tour $k$ », « J2 gagne au tour $k$ », ou « pat ». Le joueur qui gagne cherche à gagner le plus tôt possible, et le joueur qui perd à perdre le plus tard possible.

**Théorème (le jeu de combat pur a une valeur).** Avec un horizon fini (H24), le jeu de combat pur depuis toute position $s$ a une valeur $V_{\text{comb}}(s)$, et chaque joueur a une stratégie **pure** qui l'atteint.

*Preuve.* Avec un horizon fini, le jeu est un arbre fini à information parfaite, sans hasard (H23). Le théorème de Zermelo et Kuhn (13.7) s'applique : la récurrence à rebours donne la valeur et une stratégie pure pour chaque joueur. $\square$

**Le solveur.** Pour chiffrer ce chapitre, nous avons écrit un petit programme qui fait exactement cette récurrence à rebours. À chaque tour, il essaie toutes les attaques, toutes les façons de bloquer et toutes les répartitions de dégâts utiles. Deux techniques classiques le rendent rapide :

- l'**élagage alpha-bêta** : on cesse d'examiner une attaque dès qu'une réponse du défenseur la rend pire qu'une attaque déjà trouvée (Knuth et Moore, 1975) ;
- une **table de transposition** : une position déjà résolue n'est pas recalculée.

Il traite des boards de quelques créatures par joueur, ce qui suffit pour tous les exemples du chapitre. Son code est dans [`outils/combat_pur.py`](../outils/combat_pur.py). Toutes les valeurs des tableaux qui suivent en viennent, et elles sont exactes dans le modèle.

**Exemple : deux ours face à face.** Chacun a un 2/2 (un « ours »), les deux sont à 20 points de vie, et J1 commence. Le solveur répond : **pat**. Si J1 attaque, J2 bloque et les deux ours meurent ; si J2 laisse passer, J1 prend la course puisqu'il frappe le premier. Avec deux ours contre un, J1 gagne à son 10ᵉ tour : J2 doit échanger son ours contre un des siens, et il reste un ours qui frappe 2 par tour.

**L'avantage du défenseur.** Le défenseur bloque **après** avoir vu l'attaque, et il peut mettre plusieurs bloqueurs sur le même attaquant. Dans l'arbre, c'est l'ordre des coups : l'attaquant choisit d'abord, le défenseur répond au mieux. Les joueurs le disent aussi : l'attaquant donne l'information le premier et le défenseur choisit les blocages (Verhey, 2016, comme précédent).

**Domaine de validité :** pas de sort, pas de pioche utile, pas de capacité activée, des créatures connues d'avance. C'est le squelette du combat, sans les tricks (13.1), les sorts de destruction (chapitre 15) ni l'information cachée (chapitre 19).

**Statut :** théorème classique ; le solveur est un outil de travail du guide, pas encore une partie du code de DeepDeck.

**Dans le code :** `effect_graph/lethal.py` (la classe `Defense`) bloque par une règle fixe : le plus gros attaquant qu'elle peut. Le jeu de combat pur en est la version exacte, avec un défenseur qui répond au mieux.

**Liens :** parents ← 13.7, 11.1 ; enfants → 14.2 à 14.10.

---

### 14.2 La domination : quand une créature gagne le sol

**En bref.** Dans un duel de deux créatures sans capacité, une créature gagne si elle tue l'autre en bloc sans mourir, et si elle gagne aussi la course que l'autre lui offre en contre-attaquant. Sinon, personne ne gagne.

**Nature :** définition, puis un théorème (notre dérivation, vérifié par le solveur).

**Énoncé (joueur) :** « Ma 3/3 gagne le sol contre ses 2/2. » Un joueur sent qu'une créature en « domine » une autre ; on va dire exactement ce que cela veut dire, et ce que cela rapporte.

**Définition (domination).** Une créature $X$ de force $P_X$ et d'endurance $T_X$ **domine** une créature $Y$ (force $P_Y$, endurance $T_Y$) quand :

$$P_X \ge T_Y \quad \text{et} \quad T_X > P_Y,$$

où :

- $P_X$ et $P_Y$ sont les forces des deux créatures ;
- $T_X$ et $T_Y$ sont leurs endurances.

Autrement dit, dans un blocage de $Y$ par $X$ ou de $X$ par $Y$, $Y$ meurt et $X$ survit. Une 3/3 domine une 2/2 ; une 3/3 ne domine pas une 3/2, car elles meurent toutes les deux.

**Le duel, calculé.** Chaque joueur a une seule créature, les deux sont à 20, et J1 commence. La case donne le résultat pour J1 : « +$k$ » s'il gagne au tour $k$, « −$k$ » s'il perd au tour $k$, « pat » sinon. Horizon : 30 tours chacun.

| J1 \ J2 | 1/1 | 2/2 | 3/3 | 2/3 | 3/2 | 4/4 | 1/4 | 4/1 |
|---|---|---|---|---|---|---|---|---|
| **1/1** | pat | −11 | −8 | −11 | −8 | −6 | −21 | pat |
| **2/2** | +11 | pat | −8 | −11 | pat | −6 | pat | pat |
| **3/3** | +8 | +8 | pat | +8 | pat | −6 | pat | pat |
| **2/3** | +11 | +11 | −8 | pat | pat | −6 | pat | pat |
| **3/2** | +8 | pat | pat | pat | pat | −6 | pat | pat |
| **4/4** | +6 | +6 | +6 | +6 | +6 | pat | +6 | pat |
| **1/4** | +21 | pat | pat | pat | pat | −6 | pat | pat |
| **4/1** | pat | pat | pat | pat | pat | pat | pat | pat |

Le tableau suit exactement la domination. Une 4/1 ne gagne contre rien : n'importe quel bloqueur la tue. Une 1/4 gagne contre une 1/1, lentement (21 tours), et tient le sol contre tout le reste sauf la 4/4. La 4/4 gagne contre tout ce qu'elle domine, et fait pat contre la 4/1, qu'elle ne domine pas (les deux meurent en bloc).

**Théorème (le duel).** Deux créatures sans capacité, $X$ à J1 et $Y$ à J2, les joueurs à $L_1$ et $L_2$ points de vie. J1 gagne si et seulement si

$$X \text{ domine } Y \quad \text{et} \quad \left(\left\lceil \frac{L_2}{P_X} \right\rceil - 1\right) P_Y < L_1,$$

où :

- $\lceil L_2 / P_X \rceil$ est le nombre d'attaques de $X$ qu'il faut pour tuer J2 (l'arrondi vers le haut) ;
- $\left(\lceil L_2 / P_X \rceil - 1\right) P_Y$ est le total des contre-attaques de $Y$ pendant ce temps ;
- $L_1$ est la vie de J1.

La condition est la même pour J2, en échangeant les rôles. Si aucun des deux ne la remplit, le duel est pat. Le résultat ne dépend pas de qui commence.

*Preuve.* Si $X$ ne domine pas $Y$, chaque attaque de $X$ peut être bloquée par $Y$ avec un résultat qui ne coûte rien à J2 : les deux meurent (plus personne ne peut gagner), $X$ meurt seul, ou personne ne meurt (aucun dégât ne passe). J1 ne peut donc rien forcer.

Si $X$ domine $Y$, $Y$ n'attaque jamais dans $X$ non engagée, car $X$ bloquerait et le tuerait. $Y$ ne peut frapper que pendant les tours où $X$ est engagée, c'est-à-dire juste après une attaque de $X$. Bloquer $X$ coûte $Y$ à J2 sans le sauver : il ne le fait qu'en dernier recours, pour retarder sa mort d'un tour. Il faut $\lceil L_2 / P_X \rceil$ attaques à $X$ pour tuer J2, et chaque attaque sauf la dernière offre une contre-attaque à $Y$. J1 survit à ces contre-attaques si et seulement si la condition est remplie. S'il ne la remplit pas, il ne peut pas gagner : chaque attaque, quel que soit le moment, ouvre une contre-attaque. Il ne gagne pas non plus en n'attaquant pas, et c'est pat. $\square$

Le solveur retrouve ce théorème sans exception sur 300 duels tirés au hasard (forces de 0 à 5, endurances de 1 à 6, vies de 1 à 12).

**Exemple : dominer sans gagner.** Une 2/5 domine une 3/2 : elle la tue en bloc et survit. Mais à 20 points de vie chacun, il lui faut 10 attaques, et les 9 contre-attaques de la 3/2 font 27 dégâts. La 2/5 **tient le sol** : la 3/2 n'attaque jamais. Mais elle ne **gagne** pas : c'est pat. Dominer suffit pour défendre ; pour gagner, il faut aussi gagner la course qu'on offre en attaquant.

**Lecture : deux usages d'une créature.** Une créature dominante a deux emplois, et ils ne valent pas la même chose :

- **tenir le sol** : elle empêche l'autre d'attaquer, tant qu'elle reste dégagée ;
- **convertir** : elle attaque, et ses dégâts deviennent une victoire, à condition de gagner la course.

C'est la première trace de la question de Flores (1999, comme précédent) : celui qui gagne la course est le beatdown, l'autre tient le sol. La section 14.6 montre que la vigilance supprime ce dilemme.

**Domaine de validité :** une créature de chaque côté, sans capacité. Avec plusieurs créatures, il faut compter le double blocage (14.3) ; avec des capacités, la domination change (14.5).

**Prédiction testable :** dans les parties réelles, quand une seule créature de chaque côté est en jeu et qu'aucun sort n'est joué pendant plusieurs tours, la créature dominante qui gagne la course attaque, et l'autre ne bloque qu'au dernier tour.

**Protocole :** extraire des parties enregistrées les séquences de tours sans sort avec une créature de chaque côté ; comparer les attaques et les blocages joués à ceux du théorème.

**Statut :** théorème démontré dans le modèle, vérifié par le solveur.

**Liens :** parents ← 14.1, 11.1 (la course), 13.3 ; enfants → 14.3, 14.6, 14.8.

---

### 14.3 Le nombre et la concentration

**En bref.** Une grosse créature ne domine pas une armée : deux bloqueurs qui additionnent leurs forces la tuent. À l'inverse, des créatures identiques en plus grand nombre finissent par passer, à un rythme qui se calcule.

**Nature :** deux théorèmes, une borne, puis des valeurs calculées.

**Énoncé (joueur) :** « Ma 4/4 domine ses 2/2. » Ce n'est vrai qu'une à une : s'il en a deux, il peut bloquer à deux.

**Théorème (l'attaque sans risque).** Un attaquant sans capacité $X$ ne peut pas mourir au combat si et seulement si la somme des forces des créatures adverses qui peuvent le bloquer est inférieure à son endurance :

$$\sum_{Y \in \mathcal{B}(X)} P_Y < T_X,$$

où :

- $\mathcal{B}(X)$ est l'ensemble des créatures adverses non engagées qui peuvent bloquer $X$ ;
- $P_Y$ est la force de chacune ;
- $T_X$ est l'endurance de $X$.

*Preuve.* Si la somme atteint $T_X$, le défenseur bloque avec toutes ces créatures et $X$ meurt. Sinon, aucun blocage ne lui inflige assez de dégâts. $\square$

C'est la **concentration** de 13.3, vue du défenseur : la loi carrée de Lanchester n'existe en Magic que dans le blocage multiple. Une 4/4 contre deux 2/2 : $2 + 2 = 4$, elle meurt en tuant les deux.

**Le nombre et la grosse créature, calculés.** Les deux joueurs à 20, J1 commence. Horizon : 25 tours chacun.

| J1 | J2 | Résultat |
|---|---|---|
| 4/4 | 2/2 | J1 gagne au tour 6 |
| 4/4 | 2/2 + 2/2 | pat |
| 4/4 | 2/2 + 2/2 + 2/2 | pat |
| 4/4 | 3/3 + 3/3 | pat |
| 5/5 | 3/3 + 3/3 | pat |
| 4/4 + 2/2 | 3/3 + 3/3 | pat |
| 2/2 + 2/2 | 2/2 | J1 gagne au tour 10 |
| 2/2 × 3 | 2/2 | J1 gagne au tour 5 |
| 2/2 × 3 | 2/2 × 2 | J1 gagne au tour 10 |
| 2/2 × 4 | 2/2 × 2 | J1 gagne au tour 5 |
| 2/2 × 2 | 2/2 × 3 | J2 gagne à son tour 10 |

Une 4/4 bat un ours, mais deux ours la tiennent en respect. Même une 5/5 ne passe pas deux 3/3. À l'inverse, les ours en surnombre passent toujours, et le tour de la victoire ne dépend que de l'**écart** entre les deux armées.

**Théorème (deux armées identiques).** Deux armées de créatures identiques sans capacité, de force $P$ et d'endurance $T \le P$ (un blocage un contre un tue les deux), $n$ d'un côté et $m < n$ de l'autre, les deux joueurs à $L$ points de vie. En attaquant avec tout à chaque tour, le joueur aux $n$ créatures gagne au plus tard à son tour

$$k = \left\lceil \frac{L}{(n - m)\,P} \right\rceil,$$

où :

- $n$ et $m$ sont les tailles des deux armées ;
- $P$ est la force commune ;
- $L$ est la vie de l'adversaire ;
- $(n - m)P$ est ce qui passe à chaque tour une fois les blocages faits.

*Preuve.* Chaque bloqueur arrête un attaquant au plus et meurt avec lui ; un double blocage tue un seul attaquant pour deux bloqueurs, ce qui laisse passer davantage. L'écart entre les armées ne diminue donc jamais, et au moins $n - m$ attaquants passent à chaque tour, soit au moins $(n - m)P$ dégâts. Si le défenseur ne bloque pas pour contre-attaquer, il prend $nP$ par tour et ne rend que $mP$ : il perd la course, puisque ses contre-attaques ne viennent qu'après les attaques. $\square$

Le tableau montre que la défense ne fait pas mieux que ce tour : 3 contre 2 et 2 contre 1 donnent le tour 10 ($\lceil 20/2 \rceil$), 4 contre 2 et 3 contre 1 le tour 5 ($\lceil 20/4 \rceil$). C'est la **loi linéaire** de Lanchester (13.3), qui devient ici un compte de tours.

**Une borne pour l'attaque totale.** Les joueurs utilisent un raccourci : quand $n$ attaquants foncent dans $m$ bloqueurs, il passe au moins la force des $n - m$ plus petits attaquants (Handy, 2016, comme précédent). C'est un théorème simple.

**Théorème (le minimum de dégâts d'une attaque totale).** On suppose que chaque bloqueur peut bloquer chaque attaquant et qu'aucun attaquant n'a le piétinement. Si $n$ attaquants de forces $p_1 \le p_2 \le \dots \le p_n$ attaquent dans $m < n$ bloqueurs, les dégâts non bloqués valent au moins

$$D_{\min} = \sum_{i=1}^{n-m} p_i,$$

où :

- $p_1, \dots, p_n$ sont les forces des attaquants, rangées de la plus petite à la plus grande ;
- $n - m$ est le nombre d'attaquants qui restent forcément non bloqués ;
- $D_{\min}$ est le total de leurs forces quand ce sont les plus petits.

*Preuve.* Chaque bloqueur bloque un seul attaquant (CR 509.1a), donc au plus $m$ attaquants sont bloqués et au moins $n - m$ passent. Le total le plus petit possible est celui des $n - m$ plus petites forces, et le défenseur l'atteint en bloquant les $m$ plus fortes. $\square$

Le vol et la menace changent l'ensemble des blocages possibles, et le piétinement ajoute des dégâts : la borne n'est alors qu'un point de départ.

**Domaine de validité :** des créatures sans capacité, sauf mention. Le second théorème suppose des armées identiques.

**Prédiction testable :** dans des boards réels sans sort, une grosse créature n'attaque pas quand la somme des forces des bloqueurs adverses atteint son endurance, et les attaques totales passent au moins $D_{\min}$.

**Protocole :** sur des parties enregistrées, comparer les attaques jouées avec le théorème de l'attaque sans risque, et les dégâts passés avec $D_{\min}$.

**Statut :** théorèmes démontrés dans le modèle ; les tours du tableau sont calculés par le solveur.

**Dans le code :** `effect_graph/lethal.py` (la classe `Defense`) bloque le plus gros attaquant avec un seul bloqueur ; elle ne voit pas le double blocage.

**Liens :** parents ← 13.3, 14.2 ; enfants → 14.4, 14.8.

---

### 14.4 Le board bloqué, et ce qui le casse

**En bref.** Un board bloqué est un pat du jeu de combat pur : aucune attaque n'est rentable pour personne. Il se casse par l'évasion, le nombre ou un attribut qui crée une domination. Tant qu'il tient, la partie se décide ailleurs : aux cartes.

**Nature :** définition, puis une hypothèse, avec des exemples calculés.

**Énoncé (joueur) :** « Le board est bloqué, il faut un volant ou de l'avantage de cartes. » Reid Duke écrit que, quand les créatures se bloquent, on ne peut plus pousser le tempo, et qu'il faut chercher l'avantage de cartes (Duke, 2015b, comme précédent).

**Définition (board bloqué).** Un board est **bloqué** quand le jeu de combat pur depuis ce board est pat (H24) : aucun joueur ne peut forcer la victoire par ses seules créatures.

**Un board bloqué typique.** Chacun a un 3/3 et un 2/2, les deux à 20. Le solveur répond : pat. Toute attaque du 3/3 est bloquée par l'autre 3/3 (les deux meurent) ou par les deux créatures ensemble ; toute attaque du 2/2 est bloquée par le 2/2 ou par le 3/3. Et chaque attaque laisse une créature engagée, ouverte à la contre-attaque.

**Ce qui le casse.** On change **une seule** chose chez J1 :

| Changement chez J1 | Résultat |
|---|---|
| rien | pat |
| son 3/3 gagne le vol | J1 gagne au tour 7 |
| son 3/3 gagne le premier coup | J1 gagne au tour 8 |
| son 3/3 devient un 4/4 | pat |
| son 3/3 gagne le contact mortel | pat |
| son 3/3 gagne la menace | pat |
| son 3/3 gagne le piétinement | pat |
| son 3/3 gagne la vigilance | pat |
| un 2/2 de plus | voir 14.3 : le nombre passe |

Le vol casse le board : personne ne peut bloquer le 3/3, qui tue en 7 attaques ($\lceil 20/3 \rceil$). Le premier coup aussi : un 3/3 à premier coup tue son bloqueur avant de recevoir des dégâts, et survit même au double blocage du 3/3 et du 2/2, car il tue le 3/3 d'abord et ne reçoit que les 2 dégâts du 2/2. Il **domine** alors tout le board adverse. Un 4/4 ne suffit pas : le 3/3 et le 2/2 adverses le bloquent ensemble ($3 + 2 \ge 4$).

**La conversion bloquée.** Un board bloqué ne veut pas dire que les créatures ne valent rien. Elles valent ce qu'elles **empêchent** : sans elles, les créatures adverses passeraient. Mais leur taux de conversion en dégâts est nul. La partie se décide alors par ce qui n'est pas sur le board : les cartes piochées, les sorts, les moteurs (9.3). C'est l'**inévitabilité** de Mowshowitz : le joueur qui gagnera la partie longue si rien ne change (Mowshowitz, comme précédent). Le modèle le dit sous une forme précise : quand le board est bloqué, la valeur de la partie est entièrement portée par ce que H23 a retiré.

**Domaine de validité :** sans sort. Un seul sort de destruction sur le bon bloqueur débloque le board ; c'est le « coup de tempo » des joueurs (Duke, 2015b), étudié au chapitre 15.

**Prédiction testable :** dans les parties réelles, les positions dont le board est pat dans le modèle sont suivies de plusieurs tours sans attaque, et le gagnant est plus souvent celui qui pioche le plus de cartes ou qui a un moteur.

**Protocole :** classer les positions de parties enregistrées par le solveur (pat ou non) ; mesurer le nombre d'attaques des tours suivants et le lien entre gagnant et avantage de cartes, par régression logistique.

**Statut :** définition et exemples exacts dans le modèle ; la prédiction est à mesurer.

**Liens :** parents ← 14.1, 14.3 ; enfants → 14.5, 9.3 (les moteurs), 12.3 (le beatdown), 15 (l'interaction).

---

### 14.5 Le prix d'un attribut dépend du board d'en face

**En bref.** Le vol, le premier coup, le contact mortel ou la menace ne valent rien en soi : ils valent ce qu'ils changent au résultat du combat. Le même attribut est décisif contre un board et inutile contre un autre.

**Nature :** définition, puis une hypothèse, avec des valeurs calculées.

**Énoncé (joueur) :** « Le vol est la meilleure capacité de combat. » « Le premier coup est meilleur en défense qu'en attaque. » « Le contact mortel arrête les grosses créatures. » Chacune de ces phrases est vraie dans certains boards.

**Définition (le prix d'un attribut).** Le prix d'un attribut $a$ sur une créature $c$, dans la position $s$, est la différence entre les résultats du jeu de combat pur avec et sans l'attribut :

$$\Delta_a V_{\text{comb}}(s) = V_{\text{comb}}\big(s \text{ avec } a \text{ sur } c\big) - V_{\text{comb}}\big(s \text{ sans } a\big),$$

où :

- $V_{\text{comb}}$ est le résultat du jeu de combat pur (14.1) ;
- $s$ est la position ;
- $c$ est la créature qui reçoit ou perd l'attribut $a$.

C'est le **prix fictif** de 5.2, appliqué à une capacité au lieu d'une ressource. On le lit comme un changement de résultat : un pat qui devient une victoire au tour 7, par exemple.

**Trois boards adverses.** J1 a un 3/3 et un 2/2 ; on donne un attribut à son 3/3. J2 a l'un de trois boards. Les deux à 20, J1 commence, horizon 20 tours chacun.

| Attribut du 3/3 de J1 | contre 3/3 + 2/2 | contre 3/3 volant + 2/2 | contre une 4/4 seule |
|---|---|---|---|
| aucun | pat | pat | pat |
| vol | **tour 7** | pat | **tour 7** |
| premier coup | **tour 8** | **tour 8** | pat |
| contact mortel | pat | pat | **tour 11** |
| menace | pat | pat | **tour 7** |
| piétinement | pat | pat | pat |
| vigilance | pat | pat | pat |
| portée | pat | pat | pat |
| devenir un 4/4 | pat | pat | **tour 11** |

Aucune ligne n'est bonne partout :

- **le vol** ne vaut rien contre un adversaire qui a lui-même un volant : son 3/3 volant bloque ;
- **le premier coup** casse les deux premiers boards, mais pas la 4/4 : 3 dégâts en premier ne la tuent pas ;
- **le contact mortel** ne sert que contre la grosse créature : la 4/4 ne peut plus bloquer sans mourir, et ne peut plus attaquer dans le 3/3 ;
- **la menace** gagne contre une créature seule, qui ne peut pas la bloquer (CR 702.111b), et rien contre deux bloqueurs.

**Le premier coup en défense.** Les joueurs disent que le premier coup vaut plus en défense, et qu'un seul bloqueur à premier coup tient plusieurs attaquants (Verhey, 2017, comme précédent). J1 attaque avec des ours dans une seule créature de J2 :

| Défenseur de J2 | contre 2 ours | contre 3 ours |
|---|---|---|
| 2/2 | J1 gagne au tour 10 | J1 gagne au tour 5 |
| 2/2 à premier coup | **pat** | **pat** |
| 3/3 | pat | pat |
| 2/2 à contact mortel | J1 gagne au tour 10 | J1 gagne au tour 5 |
| 1/1 à contact mortel | J1 gagne au tour 10 | J1 gagne au tour 5 |

Un ours à premier coup tient seul trois ours : chaque attaquant qu'il bloque meurt sans le toucher, et l'attaquant n'a aucun intérêt à perdre un ours par tour. Il vaut ici une 3/3. Le contact mortel, lui, n'aide pas contre des ours : un ours ordinaire les échange déjà un contre un.

**Lecture.** Un attribut n'a pas de valeur fixe, et une liste de « bonnes capacités » ne suffit pas pour juger une carte. Il faut le board en face, ou à défaut la **population** des boards que le deck rencontrera (chapitre 20). C'est la même leçon qu'en 8.4 pour les objectifs secondaires : un effet ne vaut que s'il change l'issue.

**Domaine de validité :** des boards de deux ou trois créatures, sans sort. Le prix mesuré est un changement de résultat du combat pur, pas encore une probabilité de victoire : il faut le combiner à la pioche pour obtenir $W$ (14.8).

**Prédiction testable :** la valeur marginale d'un attribut, mesurée par parties appariées (5.2) dans un format, est plus grande contre les decks dont les boards typiques sont cassés par cet attribut dans le jeu de combat pur.

**Protocole :** pour un format, échantillonner les boards adverses des parties enregistrées ; calculer avec le solveur la part des boards où l'attribut change le résultat ; la comparer à la valeur marginale mesurée de cartes qui ne diffèrent que par cet attribut.

**Statut :** valeurs exactes dans le modèle ; la prédiction est à mesurer.

**Dans le code :** `strategic_graph._combat_exchange` évalue un échange sans regarder les capacités de blocage ; le prix d'un attribut selon le board n'y existe pas encore.

**Liens :** parents ← 5.2, 14.2, 14.4 ; enfants → 18 (la valeur d'une carte), 20 (le méta).

---

### 14.6 La contre-attaque : attaquer, c'est ne plus défendre

**En bref.** Une créature qui attaque reste engagée pendant le tour adverse. Attaquer coûte donc la défense qu'elle aurait offerte. La vigilance supprime ce coût, et elle transforme souvent un pat en victoire.

**Nature :** théorème (corollaire de 14.2), puis des exemples calculés.

**Énoncé (joueur) :** « Attaque avec les créatures dont tu n'auras pas besoin pour bloquer » (Duke, 2015a, comme précédent). Et : les créatures évasives font de bonnes coureuses mais de mauvaises bloqueuses (Clair, 2004, comme précédent).

**Le coût d'une attaque.** Dans le jeu de combat pur, attaquer avec une créature a deux effets : les dégâts qu'elle inflige ou l'échange qu'elle provoque, et son **absence** en défense au tour suivant. Le second effet est un **coût d'opportunité** : la valeur de la meilleure utilisation qu'on abandonne, ici le blocage. Le théorème du duel (14.2) le montre : une créature dominante qui perd la course ne gagne pas, uniquement à cause des contre-attaques qu'elle offre.

**Théorème (la vigilance et le duel).** Si la créature $X$ de J1 a la vigilance et domine $Y$, alors J1 gagne le duel, quelles que soient les vies.

*Preuve.* Avec la vigilance, $X$ reste dégagée après avoir attaqué (CR 702.20b). $Y$ ne peut jamais attaquer, car $X$ bloquerait et le tuerait. Les attaques de $X$ ne coûtent donc rien, et la condition de course du théorème du duel disparaît. $\square$

**Exemples calculés.** Des positions où seule la vigilance change le résultat, trouvées par le solveur en tirant des boards au hasard (J1 commence, horizon 12 tours chacun) :

| J1 (vie) | J2 (vie) | Sans vigilance | Avec vigilance sur les créatures de J1 |
|---|---|---|---|
| 3/4 (4) | 2/2 (8) | pat | J1 gagne au tour 4 |
| 3/4 (2) | 3/2 (5) | pat | J1 gagne au tour 3 |
| 2/4 (3) | 2/2 (8) | pat | J1 gagne au tour 5 |
| 1/3 + 3/3 (2) | 1/4 (6) | pat | J1 gagne au tour 6 |

Dans la première ligne, la 3/4 domine la 2/2, mais il lui faut 3 attaques pour tuer J2, et les 2 contre-attaques de la 2/2 font 4 dégâts : exactement la vie de J1. Sans vigilance, J1 ne peut que tenir le sol. Avec, il gagne, et le tour 4 vient de ce que J2 bloque en dernier recours pour retarder sa mort.

**Lecture : retourner la situation.** Duke (2015a) appelle « retourner la situation » (*turning the corner*) le moment où un joueur qui défendait passe à l'attaque. Dans le modèle, c'est le moment où la condition de course du théorème du duel devient vraie : la vie adverse est assez basse, ou la sienne assez haute, pour que les contre-attaques ne tuent plus. Avant ce moment, attaquer ne fait qu'ouvrir la garde. Clair (2004) le dit autrement : quand l'adversaire est bas en vie, chacune de tes créatures devient un bloqueur obligatoire pour lui.

**Domaine de validité :** sans sort et sans trick. Avec un trick possible, attaquer dans du mana ouvert change le calcul (13.1).

**Prédiction testable :** sur des positions réelles, les agents qui tiennent compte de la contre-attaque (en gardant à la maison les créatures nécessaires au blocage) perdent moins de parties par contre-attaque létale que ceux qui attaquent avec tout ce qui « gagne son combat ».

**Protocole :** parties appariées (mêmes mélanges) entre un agent qui choisit ses attaquants par le jeu de combat pur à deux tours et l'agent actuel ; comptage des défaites sur contre-attaque.

**Statut :** théorème démontré dans le modèle ; exemples calculés ; la prédiction est à mesurer.

**Liens :** parents ← 14.2, 13.6 (l'alpha strike) ; enfants → 14.7, 12.3 (le beatdown).

---

### 14.7 Le profil de créatures dicte le plan : aggro, gros, évasion, dispersé

**En bref.** La courbe de créatures d'un deck, c'est-à-dire ce qu'il met en jeu et à quel tour, décide déjà de son rôle : qui doit attaquer, qui doit tenir. Un deck qui mélange grosses créatures et gros sorts déploie trop tard, et le combat pur le montre.

**Nature :** définition, puis des valeurs calculées et une hypothèse.

**Énoncé (joueur) :** « Avec beaucoup de petites créatures, tu joues tempo et tu essaies de submerger l'adversaire. Avec des grosses, tu tiens puis tu frappes. Et si tu mets de grosses créatures **et** de gros sorts, tu n'arrives à rien : tu ne peux pas tout lancer, et tu fais trop peu au début. »

**Définition (courbe de créatures).** La **courbe** d'un deck, dans le jeu de combat pur, est la liste des créatures qu'il met en jeu et du tour où chacune arrive. Elle résume deux choses que le deck ne contrôle pas séparément :

- **la taille** des créatures, qui décide des dominations (14.2) ;
- **le moment** où elles arrivent, qui décide de qui frappe le premier, et qui dépend du mana (chapitre 6) et des autres cartes à lancer.

Une courbe est **dispersée** quand des tours passent sans créature parce que le mana sert à autre chose. Dans le jeu de combat pur, un sort qui ne touche pas le board est un tour sans créature.

**Quatre courbes.** Quatre decks jouets, trois créatures chacun :

| Deck | Tour 1 | Tour 2 | Tour 3 | Tour 4 | Tour 5 | Tour 6 |
|---|---|---|---|---|---|---|
| aggro | 2/1 | 2/2 | 3/3 | | | |
| évasion | 1/1 volant | 2/1 volant | 2/2 volant | | | |
| gros | | 2/3 | 4/4 | 5/5 | | |
| dispersé | | 2/3 | (un sort) | 4/4 | (un sort) | 5/5 |

Le deck dispersé a **les mêmes créatures** que le deck gros. Il lance simplement un gros sort au tour 3 et au tour 5, qui ne change rien au board : c'est l'exemple du deck qui mélange grosses créatures et gros sorts.

**Résultats.** Les deux à 20, horizon 15 tours chacun. Chaque case donne le vainqueur et son tour de victoire, selon le deck qui commence.

| Rencontre | Le premier deck commence | Le second deck commence |
|---|---|---|
| aggro contre gros | gros, tour 9 | gros, tour 9 |
| aggro contre dispersé | dispersé, tour 11 | dispersé, tour 11 |
| évasion contre gros | gros, tour 7 | gros, tour 7 |
| évasion contre dispersé | **évasion, tour 7** | dispersé, tour 9 |
| aggro contre évasion | aggro, tour 12 | aggro, tour 12 |

**Ce que montre le tableau.**

- **Disperser coûte deux tours et un matchup.** Le deck gros bat tout le monde, quel que soit le joueur qui commence. Avec les mêmes créatures, le deck dispersé gagne deux tours plus tard contre l'aggro, et il **perd** contre l'évasion quand l'évasion commence. Ses créatures sont aussi bonnes ; elles arrivent trop tard. C'est exactement l'intuition des joueurs : ce n'est pas la force des cartes qui manque, c'est le rythme.
- **Les rôles sortent du calcul.** Dans la ligne optimale contre l'évasion, le deck gros attaque dès son tour 3 avec sa 2/3 : il est le beatdown. Contre lui, l'aggro n'attaque presque jamais, car la 2/3 domine ses 2/1 et 2/2. Le rôle n'est pas choisi d'avance, il découle des dominations et des courbes, comme le disait Flores (1999) : qui est le beatdown dépend de l'adversaire (12.3).
- **Il y a un cycle.** L'aggro bat l'évasion, car ses créatures au sol dominent les petits volants en défense et passent en attaque. L'évasion bat le deck dispersé quand elle commence, et le dispersé bat l'aggro. Aucun deck n'est le meilleur contre tous : c'est la structure d'un jeu matriciel, que le niveau 5 étudie (20.5).

**Lecture : lire l'intention d'un deck dans ses créatures.** La courbe se lit dans la liste de decks, avant de jouer : les forces, endurances, capacités et coûts des créatures. Le jeu de combat pur la transforme en trois informations utiles :

- **le rôle naturel** du deck contre chaque adversaire, beatdown ou contrôle, lu dans la ligne optimale ;
- **le rythme à tenir** : à partir de quel tour ses créatures dominent, et donc quand il doit passer à l'attaque (14.6) ;
- **le prix de la dispersion** : combien de tours, et quels matchups, le deck perd quand une partie de son mana sert à autre chose que le board.

Ce dernier point permet de justifier, chiffres à l'appui, qu'un deck « s'éparpille ». On le mesure en comparant la courbe réelle à la courbe sans les sorts qui ne touchent pas le board, et en regardant ce que ces sorts doivent rapporter pour compenser les tours perdus.

**Domaine de validité :** des decks jouets à courbe fixe, sans pioche ni sorts. Dans une vraie partie, la courbe est aléatoire (la pioche, 6.3) et les sorts dispersés font quelque chose : un sort de destruction ou de pioche peut valoir les deux tours perdus. Le modèle dit **combien** il doit valoir.

**Prédiction testable :** à cartes égales, les decks dont la courbe de créatures a des trous (des tours sans créature jouable) ont un taux de victoire plus bas contre les decks aggro et évasion que les decks de même puissance totale sans trou, et l'écart grandit quand ils jouent second.

**Protocole :** sur des listes réelles, calculer la courbe de créatures attendue (la jouabilité par tour, 6.3) ; mesurer les taux de victoire par matchup dans des parties appariées, en remplaçant les sorts « hors board » par des créatures de même coût ; régresser l'écart sur le nombre de tours sans créature.

**Statut :** valeurs exactes dans le modèle ; la prédiction est à mesurer.

**Dans le code :** les playbooks (12.1) lisent le profil d'un deck dans ses ludèmes ; ils ne calculent pas encore les dominations ni le jeu de combat pur entre deux courbes.

**Liens :** parents ← 14.2, 14.6, 6.3, 12.3 ; enfants → 20.5 (le méta comme jeu matriciel), 18 (la valeur d'une carte dans son deck).

---

### 14.8 La redondance contre le removal : pourquoi les menaces du même type finissent par passer

**En bref.** Un combo gagne avec deux cartes précises : sa probabilité se calcule en deux lignes, mais une seule réponse au bon moment l'arrête. Un deck de créatures gagne avec n'importe lesquelles de ses créatures : il est plus dur à prédire, car il faut comprendre le combat, mais chaque réponse adverse ne retire qu'une unité d'une armée redondante. Au-delà d'une certaine densité de menaces, les Swords to Plowshares ne suffisent plus.

**Nature :** un théorème (corollaire de 14.3), puis un calcul exact.

**Énoncé (joueur) :** « Contre un combo, garde ta réponse pour la pièce. Contre un deck de créatures, une réponse n'est qu'un échange : à force de jouer des menaces du même type, ses removals ne suffisent plus. »

**Deux façons de gagner.** Les deux plans n'ont pas la même structure mathématique :

- **le combo** (10.2) gagne s'il réunit deux cartes précises, $A$ et $B$, et qu'aucune n'est retirée. Sa probabilité de gagner est un produit : la probabilité de trouver les deux pièces (une loi hypergéométrique, 6.1), fois celle de ne pas être interrompu (15.6). Le calcul est court et exact ;
- **le deck de créatures** gagne si **assez** de créatures, n'importe lesquelles, survivent pour passer les bloqueurs. Les cartes sont **interchangeables** : on compte des classes de cartes, pas des cartes précises. Mais pour savoir ce que « assez » veut dire, il faut le jeu de combat pur (14.1 à 14.3).

Le combo est donc plus facile à prédire, et le deck de créatures plus difficile, car sa prédiction passe par le combat. En échange, le second est plus robuste.

**Théorème (une réponse vaut un bloqueur).** Dans le cadre du théorème des deux armées identiques (14.3), $n$ créatures contre $m$ bloqueurs identiques, chaque sort qui retire une créature attaquante (un removal) diminue $n$ de 1, exactement comme un bloqueur de plus. Après $r$ removals, le joueur aux $n$ créatures gagne au tour

$$k = \left\lceil \frac{L}{(n - r - m)\,P} \right\rceil \quad \text{si } n - r > m,$$

et le board est bloqué sinon, où :

- $n$ est le nombre de créatures de l'attaquant ;
- $r$ est le nombre de removals que le défenseur a lancés sur elles ;
- $m$ est le nombre de bloqueurs du défenseur ;
- $P$ est la force commune et $L$ la vie du défenseur.

*Preuve.* Un removal retire une créature attaquante sans contrepartie sur le board du défenseur, donc il réduit $n$ de 1. C'est le même effet sur l'écart $n - m$ qu'un bloqueur de plus, qui l'aurait réduit de 1 en mourant avec elle. On applique le théorème des deux armées identiques avec $n - r$ créatures. $\square$

La conséquence est la **saturation** de 20.2, vue par le combat : ce qui compte est l'écart entre le nombre de menaces et le nombre de réponses plus bloqueurs, et non la qualité de chaque menace. Une Swords to Plowshares est un excellent échange contre une créature ; contre une armée de créatures semblables, elle ne fait que réduire l'écart de 1.

**Exemple : combo contre créatures, face aux mêmes réponses.** Deck de 60 cartes, au 6ᵉ tour. Le joueur du deck étudié a vu 12 cartes (il commence) ; l'adversaire en a vu 13 et a un bloqueur 2/2. Calcul exact, par lois hypergéométriques :

- **le combo** a 4 copies de chacune de ses deux pièces. Il les a toutes les deux avec la probabilité 34,9 %. On suppose que **n'importe quelle** réponse adverse vue arrête la combinaison ;
- **le deck de créatures** a $t$ créatures 2/2 et en pose au plus 5 en 6 tours (une par tour à partir du tour 2). Son board passe si le nombre de créatures posées dépasse d'au moins 2 le nombre de réponses vues, soit au moins une créature de plus que les réponses et le bloqueur réunis.

| Réponses dans le deck adverse | 0 | 4 | 8 | 12 |
|---|---|---|---|---|
| Combo (2 pièces, 4 copies de chaque) | 34,9 % | 12,8 % | 4,3 % | 1,3 % |
| 12 créatures | 75,6 % | 50,4 % | 30,5 % | 16,8 % |
| 20 créatures | 96,3 % | 83,7 % | 65,5 % | 45,4 % |
| 28 créatures | 99,7 % | 96,7 % | 86,5 % | 67,1 % |

Quatre réponses divisent les chances du combo par près de trois. Contre le deck à 28 créatures, même douze réponses laissent passer le board deux fois sur trois. C'est l'intuition des joueurs : à force de jouer des menaces du même type, les réponses une-pour-une ne suffisent plus.

**Lecture.**

- **La redondance est une assurance.** Plusieurs cartes qui font la même chose rendent le deck insensible à la perte d'une carte précise : c'est la différence entre « il me faut **cette** carte » et « il m'en faut **assez** ».
- **Le prix de la redondance.** Le combo gagne vite et d'un coup ; le deck de créatures gagne au tour que donne le théorème, plus tard s'il reste peu d'écart. Le combo est plus fragile, le deck de créatures plus lent.
- **L'adversaire répond à la structure.** Contre la redondance, les réponses une-pour-une perdent leur efficacité ; ce sont les réponses qui retirent **plusieurs** créatures (un balayage du board, 15.8) ou un bloqueur qui en **domine** plusieurs (14.5) qui rétablissent l'équilibre. Contre le combo, une seule réponse bien placée suffit (15.6).

**Domaine de validité :** des créatures identiques, un seul bloqueur adverse, des réponses qui retirent une créature chacune, et un combo arrêté par n'importe quelle réponse. Un combo avec des pièces de rechange (des tuteurs, des copies de fonction) se rapproche du deck de créatures : sa redondance augmente, et son calcul aussi.

**Prédiction testable :** à nombre de réponses adverses égal, le taux de victoire d'un deck de créatures baisse moins vite que celui d'un combo quand on ajoute des réponses au deck adverse ; et la baisse est plus faible quand le deck de créatures a plus de menaces semblables.

**Protocole :** parties appariées (mêmes mélanges) d'un combo et d'un deck de créatures contre une série de decks adverses qui ne diffèrent que par le nombre de réponses ; pente du taux de victoire en fonction du nombre de réponses, par bootstrap.

**Statut :** théorème démontré dans le modèle ; tableau exact ; la prédiction est à mesurer.

**Liens :** parents ← 14.3, 10.2 (les combos), 6.1 ; enfants → 15.6 (la résilience d'une ligne), 15.8 (régler son plan sur les réponses adverses), 20.2 (la saturation de menaces), 18 (la valeur d'une carte dans son deck).

---

### 14.9 De la créature à l'objectif : l'horloge sous blocage

**En bref.** L'horloge sans blocage de 2.6 dit en combien de tours mes créatures tuent si personne ne bloque. L'horloge sous blocage dit en combien de tours elles tuent quand l'adversaire bloque au mieux. Leur rapport mesure à quel point le board adverse freine la conversion de mes créatures en victoire.

**Nature :** définition, puis des valeurs calculées et une hypothèse.

**Énoncé (joueur) :** « J'ai 5 de force en jeu, il est à 20 : je le tue en 4 tours. » C'est vrai seulement s'il ne bloque pas.

**Définitions.** Pour un board de J1 face à un board de J2, J2 à $L$ points de vie :

- l'**horloge sans blocage** est $T_0 = \lceil L / F \rceil$, où $F$ est la somme des forces des créatures de J1. C'est l'horloge des cartes vanilla de 2.6 ;
- l'**horloge sous blocage** $T_b$ est le tour de victoire de J1 dans le jeu de combat pur (14.1), où J2 bloque et contre-attaque au mieux. Elle est infinie si le board est bloqué ;
- le **taux de conversion** est $\rho = T_0 / T_b$. Il vaut 1 si le board adverse ne freine rien, et 0 si le board est bloqué.

**Exemple : 5 de force contre sept boards.** J1 a un 3/3 et un 2/2 ($F = 5$, donc $T_0 = 4$). Les deux à 20, J1 commence, horizon 20 tours chacun.

| Board de J2 | Horloge sous blocage $T_b$ | Taux de conversion $\rho$ |
|---|---|---|
| rien | 4 | 1 |
| 1/1 | 5 | 0,80 |
| 2/2 | 7 | 0,57 |
| 0/4 (un mur) | 10 | 0,40 |
| 3/3 | 11 | 0,36 |
| 2/2 + 2/2 | 12 | 0,33 |
| 4/4 | pat | 0 |

Une seule 2/2 adverse fait presque doubler le temps qu'il me faut pour gagner. Un mur 0/4, qui ne fera jamais un point de dégâts, freine autant qu'une 3/3. Et une 4/4 bloque tout : elle domine le 3/3 et le 2/2, et elle ne peut pas être bloquée à deux avec profit.

**Lecture : la vraie valeur d'une créature.** Ce tableau donne la réponse à la question du chapitre. Une créature se convertit en victoire au taux que lui laisse le board d'en face, et ce taux se calcule. Sa valeur ne se lit pas sur ses chiffres seuls (2.6), ni sur son coût :

- **en attaque**, elle vaut ce qu'elle fait gagner en tours sur l'horloge sous blocage ;
- **en défense**, elle vaut ce qu'elle fait perdre en tours à l'horloge adverse, comme le mur 0/4 ;
- **dans un board bloqué**, elle vaut ce qu'elle empêche, et la partie se décide ailleurs (14.4).

**Vers la probabilité de victoire.** Le jeu de combat pur ignore les sorts et la pioche (H23). Pour revenir à $W$, la probabilité de victoire, on peut utiliser son résultat comme une **caractéristique** de l'évaluation décomposée du chapitre 21 : $T_b$ pour les deux joueurs, et l'indicatrice du board bloqué. C'est le pas qui manque aux heuristiques actuelles du code, qui comptent les forces sans calculer les blocages.

**Domaine de validité :** des boards de quelques créatures, résolus exactement. Au-delà, il faut une recherche coupée, avec une évaluation aux feuilles (chapitre 21).

**Prédiction testable :** dans une régression logistique de la victoire sur des positions réelles, $T_b$ calculé par le jeu de combat pur prédit mieux que $T_0$, et la différence est la plus grande dans les boards où les deux joueurs ont des créatures.

**Protocole :** échantillonner des positions de parties enregistrées ; calculer $T_0$ et $T_b$ (par le solveur sur les créatures en jeu) ; comparer deux régressions logistiques par le score de Brier (21.5) sur des parties tenues à l'écart.

**Statut :** définitions et tableau exacts dans le modèle ; la prédiction est à mesurer.

**Dans le code :** `effect_graph/lethal.py` calcule un tour létal avec une défense par règle fixe ; `strategic_graph._block_race_delta` compare un blocage et une course. L'horloge sous blocage est leur version exacte, à porter dans le code.

**Liens :** parents ← 2.6, 11.1, 14.1 à 14.5 ; enfants → 21.2 (l'évaluation décomposée), 18 (la valeur d'une carte), 14.10.

---

### 14.10 Calculer vite : les raccourcis exacts du combat

**En bref.** Un joueur ne calcule pas tous les blocages possibles. Il regarde sa plus grosse créature, se demande combien de bloqueurs il faut pour la tuer, et sait que si une créature meurt en bloc, les plus petites mourraient aussi. Ces réflexes sont des théorèmes. Avec eux, et avec des techniques classiques de recherche, le solveur de ce chapitre devient 10 à 100 fois plus rapide sans perdre l'exactitude.

**Nature :** cinq lemmes (notre dérivation, le troisième et le quatrième reprenant des techniques classiques de recherche), puis des mesures de temps.

**Énoncé (joueur) :** « Je regarde ma plus grosse créature : combien de bloqueurs ça lui prend, et qu'est-ce que je remporte. Dès qu'une de mes créatures bloquée meurt, je sais que toutes celles qui ont moins d'endurance mourraient aussi. Et avec la force, je regarde le meilleur échange que le bloqueur peut faire. »

**Pourquoi il faut aller vite.** Le solveur des sections précédentes demandait de 10 secondes à plus d'une minute pour un board de deux ou trois créatures par joueur. Pour évaluer des centaines de boards par matchup (14.9), ou pour décider en partie, il faut des fractions de seconde.

**Lemme 1 (la monotonie du blocage, le réflexe du joueur).** On fixe un ensemble de bloqueurs $S$ sans capacité, de force totale $P_S$, et des attaquants sans capacité. Alors :

- si un attaquant d'endurance $T$ meurt bloqué par $S$, tout attaquant d'endurance $T' \le T$ meurt aussi ;
- si un attaquant de force $P$ tue un bloqueur d'endurance $t$, tout attaquant de force $P' \ge P$ le tue aussi.

*Preuve.* Un attaquant bloqué par $S$ meurt si et seulement si $P_S \ge T$ (CR 510.1, 704.5g), ce qui reste vrai pour $T' \le T$. Il tue un bloqueur s'il peut lui assigner $t$ dégâts, ce qui reste vrai avec plus de force. $\square$

**Conséquence : un dictionnaire des duels.** Le résultat d'un combat entre deux créatures sans capacité ne dépend que de deux comparaisons, $P_X \ge T_Y$ et $P_Y \ge T_X$, soit quatre cas : les deux meurent, $X$ seule meurt, $Y$ seule meurt, personne ne meurt. Les capacités ajoutent quelques cas (premier coup, contact mortel). Pour un format, on peut donc précalculer une fois la table de toutes les paires de créatures du format : c'est le **dictionnaire** que le joueur a dans la tête. En rangeant les créatures par endurance, le lemme 1 dit que chaque bloqueur coupe la liste en deux, ce qui se trouve par une recherche dichotomique.

**Lemme 2 (les blocages dominés).** Si un bloqueur $b$ seul tue l'attaquant $a$ sans mourir, quelle que soit la répartition des dégâts, alors tout blocage qui met $b$ **et d'autres** bloqueurs sur $a$ est au moins aussi mauvais, pour le défenseur, que le même blocage sans les autres.

*Preuve.* L'attaquant meurt dans les deux cas. Les bloqueurs ajoutés ne changent pas sa mort, mais lui offrent des cibles pour ses dégâts : il peut en tuer un, ce qu'il ne pouvait pas faire contre $b$ seul. Ces bloqueurs pouvaient rester sans bloquer, ce qui ne leur coûtait rien, puisque bloquer n'engage pas une créature. $\square$

Le solveur ne considère donc jamais ces blocages. Le lemme suppose que l'attaquant n'a pas le piétinement : avec lui, des bloqueurs en plus absorbent des dégâts, et le blocage n'est plus dominé. Dans nos essais, ce lemme fait gagner peu de temps : ces blocages sont rares.

**Lemme 3 (une victoire prouvée le reste avec plus de temps).** Si un joueur peut forcer la victoire en $d$ demi-tours depuis une position, avec un horizon $h \ge d$, il la force aussi avec tout horizon plus long, et au même tour. À l'inverse, si personne ne peut forcer la victoire avec l'horizon $h$, personne ne le peut avec un horizon plus court.

*Preuve.* La stratégie gagnante ne dépend pas de l'horizon : elle gagne contre toute réponse en $d$ demi-tours. Le perdant ne peut pas retarder davantage, sinon sa réponse aurait donné un pat avec l'horizon $h$. La seconde partie est la contraposée de la première. $\square$

On peut donc ranger une position déjà résolue dans une **table de transposition** sans le numéro du tour, et la réutiliser à tout moment de la recherche : c'est un gain d'un facteur 3 à 4 à lui seul.

**Lemme 4 (qui gagne, puis quand).** Le résultat « gagné, nul ou perdu » est monotone en l'horizon (lemme 3). On peut donc d'abord résoudre la question à trois valeurs, puis trouver le tour de victoire par **dichotomie** sur l'horizon : chercher le plus petit horizon qui donne encore la victoire. Avec trois valeurs, l'élagage alpha-bêta coupe dès qu'un coup gagnant est trouvé (Knuth et Moore, 1975).

**Lemme 5 (les formes fermées).** Le duel (14.2), les armées identiques (14.3) et l'attaque sans risque (14.3) se décident sans recherche. Ils peuvent servir de feuilles à la recherche : dès qu'une position tombe dans un de ces cas, sa valeur est donnée par une formule. Ce raccourci n'est pas encore branché dans le solveur rapide.

**L'ordre des comparaisons.** L'alpha-bêta coupe d'autant plus que les bons coups sont essayés en premier. Deux ordres naturels s'opposent :

- **la plus grosse attaque d'abord** : c'est le réflexe du joueur, et il trouve vite les victoires ;
- **ne pas attaquer d'abord** : il établit vite qu'on peut au moins faire nul, ce qui prouve un board bloqué en quelques coups.

Aucun des deux n'est le meilleur partout : sur la courbe aggro contre la courbe évasion, le premier conclut en 0,1 seconde et le second en 12 secondes ; sur les boards bloqués, le second est 3 à 5 fois plus rapide. On les fait donc tourner **en alternance**, chacun avec un budget de positions qui double à chaque tour, et on garde le premier qui conclut. C'est un **portefeuille d'algorithmes** (Gomes et Selman, 2001) : on paie au plus quelques fois le temps du meilleur ordre, sans avoir à le deviner.

**Les gains mesurés.** Même ordinateur, même langage (Python), mêmes résultats sur tous les cas. Le solveur rapide a été vérifié contre le premier sur 300 boards tirés au hasard, capacités comprises : aucune différence.

| Position | Première version | Solveur rapide : qui gagne | Solveur rapide : avec le tour |
|---|---|---|---|
| 3/3 + 2/2 contre 3/3 + 2/2 (pat) | 12,1 s | 1,3 s | 1,1 s |
| 3/3 à premier coup + 2/2 contre 3/3 + 2/2 | 13,7 s | 0,8 s | 1,7 s |
| courbe aggro contre courbe gros (14.7) | 78 s | 0,8 s | 3,7 s |
| 3 créatures contre 3 (pat) | non mesuré | 1,9 s | 1,8 s |
| 4 créatures contre 4 (pat) | non mesuré | 4,9 s | 4,8 s |

Le meilleur des deux ordres seul fait encore mieux : 0,18 seconde pour le premier cas, 1,75 seconde pour le 4 contre 4. Le portefeuille paie sa robustesse.

**Ce qui reste à gagner.** Le temps réel demande encore un ou deux ordres de grandeur :

- **un langage compilé**, avec les mêmes algorithmes : ce type de calcul y gagne en général un facteur de plusieurs dizaines ;
- **des tables précalculées** : pour les créatures d'un format, on peut résoudre à l'avance toutes les petites positions, comme les **tables de finales** des échecs, calculées par analyse rétrograde (Thompson, 1986). En partie, la réponse devient une simple lecture ;
- **l'abstraction de la vie** : le résultat ne dépend de la vie qu'à travers quelques seuils (le nombre d'attaques qu'il faut pour tuer, 14.2). Regrouper les vies qui donnent les mêmes seuils réduirait fortement le nombre de positions. C'est une piste ouverte ;
- **prouver un board bloqué** reste le cas le plus cher, car il faut montrer qu'aucune attaque ne marche. Une condition suffisante rapide de board bloqué serait le raccourci le plus utile.

**Domaine de validité :** les lemmes valent pour le jeu de combat pur (H23) ; les lemmes 1 et 2 pour des créatures sans capacité qui modifient les dégâts reçus. Les temps sont ceux d'un ordinateur personnel en Python, et ne valent que comme ordre de grandeur.

**Statut :** lemmes démontrés ; temps mesurés ; exactitude vérifiée contre le solveur de référence.

**Dans le code :** les deux solveurs sont dans [`outils/combat_pur.py`](../outils/combat_pur.py) (référence) et [`outils/combat_rapide.py`](../outils/combat_rapide.py) (rapide). Ni l'un ni l'autre n'est encore branché dans les agents.

**Liens :** parents ← 14.1, 14.2, 14.3 ; enfants → 14.9 (évaluer beaucoup de boards), 21.2 (l'évaluation décomposée), 22 (les limites du calcul).

---

## Ce qui existe

- **La résolution exacte des jeux à information parfaite** par récurrence à rebours remonte à Zermelo (1913) et Kuhn (1953), et l'élagage alpha-bêta est analysé par Knuth et Moore (1975). Les programmes d'échecs et de dames résolvent ainsi des finales entières, et les tables de finales calculées par analyse rétrograde (Thompson, 1986) en sont le modèle pour des tables de combat précalculées. Les portefeuilles d'algorithmes (Gomes et Selman, 2001) combinent plusieurs méthodes quand aucune n'est la meilleure partout.
- **Les lois de Lanchester** (1916) et leurs prolongements (Taylor, 1983) décrivent l'usure de deux armées ; le chapitre 13.3 en donne la traduction pour Magic.
- **Chez les joueurs,** le combat est le sujet le plus écrit : qui est le *beatdown* (Flores, 1999), l'inévitabilité (Mowshowitz), la course (Duke, 2015a ; Clair, 2004), le tempo et le board bloqué (Duke, 2015b), l'avantage du défenseur (Verhey, 2016), le premier coup en défense (Verhey, 2017), les raccourcis de calcul d'une attaque totale (Handy, 2016). Ce sont des règles d'expérience, presque toujours justes dans les situations que leurs auteurs décrivent.
- **Ce que ce chapitre ajoute :** le combat comme jeu sur plusieurs tours résolu exactement ; le théorème du duel (domination plus course) ; le compte de tours de deux armées identiques, et la réponse qui vaut un bloqueur ; le board bloqué comme pat ; le prix d'un attribut selon le board, calculé ; l'horloge sous blocage et le taux de conversion ; la comparaison de courbes de decks par le combat ; des raccourcis exacts (monotonie du blocage, blocages dominés, table indépendante de l'horizon) qui rendent le solveur 10 à 100 fois plus rapide.

## Ce qui casse au niveau suivant

Tout ce chapitre suppose que chaque joueur voit tout, et qu'aucun sort n'est joué (H23). Dès qu'un trick est possible, l'attaque dans du mana ouvert devient un pari (13.1) ; dès que la main est cachée, le défenseur ne sait plus s'il doit garder un bloqueur pour un sort de destruction. Le jeu de combat pur reste alors un **squelette** : il donne la valeur du board, et l'information cachée (chapitre 19) ajoute la croyance sur ce qui peut le changer.

## À ta table

1. **Une créature ne gagne le sol que si elle domine ET gagne la course.** Elle doit tuer en bloc sans mourir, et tes attaques ne doivent pas offrir assez de contre-attaques pour te tuer (14.2). Sinon, elle ne fait que tenir.
2. **Compte les bloqueurs à deux.** Ta 4/4 ne domine pas deux 2/2 : leurs forces s'additionnent (14.3).
3. **Un attribut ne vaut que contre le board d'en face.** Le vol ne casse pas un board qui a déjà un volant ; le premier coup ne tue pas une 4/4 ; la menace ne sert que contre peu de bloqueurs (14.5).
4. **Attaque avec ce dont tu n'as pas besoin en défense.** Une créature qui attaque ne bloque pas au tour suivant. La vigilance supprime ce dilemme (14.6).
5. **Contre des réponses une-pour-une, joue plus de menaces semblables.** Chaque réponse ne retire qu'une unité de ton armée ; c'est l'écart qui compte, pas la qualité de chaque menace (14.8).
6. **Avant de compter ton horloge, compte ses bloqueurs.** Cinq de force contre une seule 2/2 ne tuent pas en 4 tours, mais en 7 (14.9).

## Références du chapitre

Théorie des jeux et intelligence artificielle :
- Zermelo, E. (1913). *Über eine Anwendung der Mengenlehre auf die Theorie des Schachspiels*. Proceedings of the Fifth International Congress of Mathematicians (Cambridge, 1912), vol. 2, 501–504. Cambridge University Press.
- Kuhn, H. W. (1953). *Extensive games and the problem of information*. In *Contributions to the Theory of Games II*, Annals of Mathematics Studies 28, 193–216.
- Knuth, D. E., & Moore, R. W. (1975). *An analysis of alpha-beta pruning*. Artificial Intelligence 6(4), 293–326.
- Thompson, K. (1986). *Retrograde analysis of certain endgames*. ICCA Journal 9(3), 131–139.
- Gomes, C. P., & Selman, B. (2001). *Algorithm portfolios*. Artificial Intelligence 126(1–2), 43–62.

Attrition :
- Lanchester, F. W. (1916). *Aircraft in Warfare: The Dawn of the Fourth Arm*. Constable, Londres.
- Taylor, J. G. (1983). *Lanchester Models of Warfare*, vol. I et II. Operations Research Society of America, Military Applications Section (Ketron, Arlington).

Magic :
- Wizards of the Coast. *Magic: The Gathering Comprehensive Rules*, version du 19 juin 2026. Règles citées : 302.6, 502.3, 508.1, 508.1f, 509.1, 509.1a, 510.1, 510.1c, 510.4, 704.5g, 702.2c, 702.7b, 702.9b, 702.17b, 702.19b, 702.20b, 702.111b, 704.5a.

Littérature de joueurs (citée comme précédent) :
- Flores, M. (1999). *Who's the Beatdown?* The Dojo. Repris par StarCityGames.
- Mowshowitz, Z. *Who's the Beatdown II: Multitasking*. The Dojo, date non vérifiée. Définit l'inévitabilité.
- Clair, M. (2004). *Your Life Is A Pile Of Chips, And You Bet With It Each Round: Racing Effectively For The Win*. StarCityGames, 19 novembre 2004.
- Duke, R. (2015a). *Damage Racing*. magic.wizards.com, 4 mai 2015. https://magic.wizards.com/en/news/feature/damage-racing-2015-05-04
- Duke, R. (2015b). *Tempo*. magic.wizards.com, 20 juillet 2015. https://magic.wizards.com/en/news/feature/tempo-2015-07-20
- Verhey, G. (2016). *Cutting through Combat*. magic.wizards.com, 21 juillet 2016. https://magic.wizards.com/en/news/feature/cutting-through-combat-2016-07-21
- Verhey, G. (2017). *Striking First*. magic.wizards.com, 23 mars 2017. https://magic.wizards.com/en/news/feature/striking-first-2017-03-23
- Handy, E. (2016). *Utilizing Shortcuts*. StarCityGames, 20 octobre 2016. (La page est signée Carmen Handy.)
