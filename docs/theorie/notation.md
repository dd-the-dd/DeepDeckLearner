# Notation et vocabulaire

Les symboles sont les mêmes dans tout le guide. Un terme défini ici n'est pas redéfini ailleurs.

## Le jeu

| Symbole | Sens |
|---|---|
| $i \in \{1, 2\}$ | un joueur ; $-i$ désigne son adversaire |
| $s$ | un **état** complet de la partie, information cachée comprise |
| $I(s)$ | l'**ensemble d'information** du joueur qui agit : les états qu'il ne peut pas distinguer de $s$ (Kuhn, 1953) |
| $b$ | une **croyance** : une loi de probabilité sur les états de $I(s)$. C'est le second axe de l'état, à côté des ressources |
| $a$ | une action : un sort, une capacité, un terrain, un passage de priorité, un choix |
| $\pi^i$ | la **politique** du joueur $i$ : une loi sur les actions sachant l'information |
| $\theta$ | les **paramètres de règles** en vigueur dans l'état (chapitre 16) |
| $t$ | le tour, compté à partir de 1 pour chaque joueur. C'est l'**axe** du temps, pas une ressource |

## Les ressources (le langage, chapitres 2 à 5)

| Symbole | Ressource | Type |
|---|---|---|
| $L^i$ | les points de vie | stock primaire, porte une fin de partie |
| $\ell^i$ | le nombre de cartes de la bibliothèque | stock primaire |
| $h^i$ | le nombre de cartes de la main | stock primaire |
| $g^i$ | le nombre de cartes du cimetière | stock primaire |
| $d^i_t$ | les terrains qu'on peut encore jouer au tour $t$ | droit primaire, périssable (fin du tour) |
| $p^i$ | le bassin de mana | droit primaire, périssable (fin d'étape ou de phase) |
| $B^i$ | les permanents en jeu, un multi-ensemble | dérivée |
| $X^i$ | l'exil définitif | dérivée |
| $X^{\text{j},i}$ | l'exil jouable : une extension de la main | dérivée |
| $M^i_t$ | la production de mana disponible au tour $t$ | dérivée |
| $c^i_k$ | les compteurs de type $k$ (poison, +1/+1, loyauté…) | dérivée |
| $O(c, z)$ | les observables importés par la carte $c$ dans la zone $z$ (2.7) | — |
| $O(s)$ | toutes les variables suivies dans l'état $s$ | — |
| $R$ | une ressource quelconque parmi celles-ci | — |

## Les valeurs

| Symbole | Sens |
|---|---|
| $W^i(s)$ | la **valeur** de l'état pour $i$, soit $P(i \text{ gagne} \mid s, \pi^1, \pi^2)$. Elle est **toujours relative aux politiques** |
| $\Delta_R W(s)$ | le **prix fictif** de $R$ : $W(s + e_R) - W(s)$, le gain d'une unité de $R$ (chapitre 5) |
| $T^i$ | le **temps de kill** : le premier tour où l'adversaire de $i$ a perdu. C'est une variable aléatoire |
| $V(c \mid D)$ | la **valeur marginale** de la carte $c$ dans le deck $D$ (chapitre 18) |

## Le deck (chapitres 8, 17 et 18)

| Symbole | Sens | Section |
|---|---|---|
| $n_t^E$ | compteur éphémère : les événements de type $E$ depuis le début du tour $t$ | 9.2 |
| $\nu(c)$ | vecteur de fonction d'un permanent (source de mana, menace, moteur, réponse) | 3.3 |
| $O(D)$ | les observables importés par toutes les cartes du deck, bibliothèque comprise | 17.1 |
| $S_R$, $S^T_R$ | indices de Sobol de premier ordre et total de la ressource $R$ | 17.2 |
| $R^\star$, $q_R$ | le numéraire du deck, et le prix relatif $\Delta_R W / \Delta_{R^\star} W$ | 17.3 |
| $g$, $H_g$, $V_g(s)$ | un objectif secondaire, son temps d'atteinte, sa valeur | 8.1, 8.4 |
| $\Phi$, $F(s,s')$ | potentiel et récompense de façonnage $\gamma\Phi(s') - \Phi(s)$ | 8.5 |
| $V(c \mid D)$, $c_\circ$ | valeur marginale d'une carte dans un deck ; la carte vierge de référence | 18.1 |
| $J_t(c)$ | jouabilité : probabilité de pouvoir lancer $c$ au tour $t$ | 6.3 |
| $I(A,B)$, $I^{\text{Sh}}_{AB}$ | synergie (différence seconde) ; indice d'interaction de Shapley | 18.3 |
| $\varphi_c$ | valeur de Shapley de la carte $c$ dans le deck | 18.4 |

## Le temps et le plan (niveaux 1 et 2)

| Symbole | Sens | Section |
|---|---|---|
| $F^i(t) = P(T^i \le t)$ | l'horloge de $i$ : la loi du temps avant de tuer | 9.1 |
| $O = S_T - L$ | le dépassement : les dégâts perdus au tour fatal | 11.2 |
| $\mu^i_t$ | le tempo comme taux d'avance de l'horloge | 11.4 |
| $\psi(D)$ | le profil d'un deck, lu dans ses ludèmes | 12.1 |
| $\iota^i(h)$ | l'inévitabilité : $P(i$ gagne $\mid$ la partie dure au-delà de $h)$ | 12.3 |
| $\tau$, $\varphi$, $\alpha$ | nombres de menaces, de protections et de réponses d'un deck | 20.2 |
| $A_{jk}$, $x_j$, $p^*$ | matrice du méta, part du deck $j$, équilibre de Nash | 20.5 |

## Les mécaniques (niveaux 3 et 4)

| Symbole | Sens | Section |
|---|---|---|
| $\beta^*$, $\gamma^*$, $\mu^*$ | fréquences de bluff et de blocage, et seuil de croyance à l'équilibre | 13.1 |
| $v^i(c \mid s)$ | valeur d'un permanent en jeu : $W^i(s) - W^i(s \setminus c)$ | 13.4 |
| $V_{\text{comb}}(s)$ | résultat du jeu de combat pur : « J1 gagne au tour $k$ », « J2 gagne au tour $k$ » ou « pat » | 14.1 |
| $P_X$, $T_X$ | force et endurance de la créature $X$ ; $X$ **domine** $Y$ si $P_X \ge T_Y$ et $T_X > P_Y$ | 14.2 |
| $\Delta_a V_{\text{comb}}(s)$ | prix d'un attribut $a$ : le changement de résultat du combat pur | 14.5 |
| $T_0$, $T_b$, $\rho$ | horloge sans blocage, horloge sous blocage, taux de conversion $T_0 / T_b$ | 14.9 |
| $V(r \mid s)$ | valeur d'une réponse : le prix de ce qu'elle retire | 15.2 |
| $c_{kl}$ | couverture : probabilité qu'une réponse de type $l$ arrête une menace de type $k$ | 15.4 |
| $\mathrm{VOI}$ | valeur de l'information | 19.2 |
| $\mathrm{Exp}(a)$ | exposition : l'information que l'action $a$ donne à l'adversaire | 19.4 |
| $\lambda$, $q_w$, $g(\lambda)$ | une ligne, la probabilité d'échec d'une étape, le coût de risque $-\log P(\lambda)$ | 10.1 |
| $\rho(\lambda)$ | résilience : taille d'une coupe minimale de la ligne | 15.6 |
| $m$, $V_m$ | nombre de mulligans, et valeur de Bellman à l'étape $m$ | 7.2 |

Le symbole $\varphi$ a deux usages, distingués par l'indice : $\varphi_c$ (Shapley, une carte) et $\varphi$ seul (protections, 20.2).

## Le vocabulaire, avec un sens précis

- **Stock :** une quantité attachée à une zone, qui dure et ne change que par des transitions.
- **Droit :** une capacité donnée par les règles (jouer un terrain, garder du mana), qui ne se remplit que par des cartes et **expire**.
- **Test des cartes vierges :** une ressource est primaire si elle existe et que les règles seules la font bouger dans une partie jouée avec des cartes sans type ni texte (chapitre 2.1).
- **Flux :** une transition qui déplace une quantité d'un stock à un autre, par exemple une pioche de la bibliothèque vers la main.
- **État terminal (absorbant) :** un état qui met fin à la partie et dont on ne sort plus.
- **Seuil :** une condition $x \ge k$ (ou $\le$) sur une quantité, qui active une capacité ou termine la partie.
- **Réservoir, source, puits, convertisseur, porte, boucle de rétroaction :** le vocabulaire de l'économie interne d'un jeu (Machinations ; voir 5.1).
- **Ludème :** une unité de règle. Une carte est un paquet de ludèmes (2.7).
- **Ressources nettes $N_R$ :** l'écart de ressources gagnées entre les deux joueurs sur une période (5.4).
- **Exogène / endogène :** une variable est exogène si les règles fixent son évolution, endogène si ce sont les cartes. Un flux se décompose en une part de chaque (2.1).
- **Input primaire :** une ressource dont une part du flux est exogène, ou à laquelle les règles attachent une fin de partie (2.1).
- **Ludème de flux / ludème de règle :** un ludème qui déplace des jetons, ou qui change $\theta$ (chapitre 16).
- **Gain d'adaptation :** ce que l'adversaire récupère en changeant de plan face à une contrainte (16.3).
- **Invariant de transition (T-invariant) :** une suite de tirs qui ramène le réseau au même marquage. Un combo infini en est un, avec un bilan positif sur au moins une place (5.1).
- **Règles par défaut ; jeux $G_{\text{vierge}} \subset G_{\text{vanilla}} \subset G_{\text{french}} \subset G_{\text{réel}}$ :** les règles conditionnées par le type d'une carte, et la suite de jeux qui isole chaque niveau de règles (2.6).
- **Valeur du texte $V_{\text{texte}}(c \mid D)$ :** ce que vaut une carte de plus que sa version vanilla (18.2).
- **Écrivains et lecteurs d'une ressource $\mathrm{Écr}(v)$, $\mathrm{Lec}(v)$ :** les cartes qui font varier une ressource dérivée, et celles dont un effet en dépend (3.1).
- **Portée :** l'ensemble des ressources dérivées qu'un match oblige à suivre : celles qui ont un écrivain et qui sont pertinentes pour l'issue de la partie (3.1).
- **Familles de ressources dérivées :** zone, bassin d'étape, compteur éphémère, compteur d'objet, compteur de joueur, agrégat, désignation (3.2).
- **Agrégat :** une ressource qui n'est pas stockée mais calculée à partir des zones, comme le nombre de types au cimetière ou la dévotion (3.2).
- **Désignation :** un drapeau porté par un joueur, comme le monarque ou l'initiative (3.2).
- **Compteur éphémère :** un compteur d'événements remis à zéro à chaque tour par les règles (9.2).
- **Synergie candidate :** deux cartes reliées par une ressource dérivée, l'une qui l'écrit et l'autre qui la lit (3.6).
- **Numéraire :** la ressource dans laquelle un deck exprime ses prix (17.3).
- **Horloge :** la loi du nombre de tours avant de tuer (9.1).
- **Inévitabilité :** la probabilité de gagner si la partie dure (12.3).
- **Saturation :** plus de menaces que l'adversaire n'a de réponses utiles (20.2).
- **Rendement d'un échange :** le bilan en prix fictifs d'une interaction (20.3, 15.1).
- **Coût d'option du mana :** ce qu'on perd en gardant du mana ouvert sans s'en servir (19.3).
- **Ligne :** une suite de coups vers un objectif ; on cherche la plus probable (10.1).
- **Prix fictif** (*shadow price*) : la variation de la valeur pour une unité de ressource de plus. Le terme vient de la dualité en optimisation linéaire (Luenberger et Ye, 2008). Ici, il désigne la différence finie $\Delta_R W$.
- **Hypothèse :** un énoncé testable qui n'a pas encore été mesuré.
- **Axiome de règle :** un énoncé vrai par les règles du jeu ; il cite sa règle (*Comprehensive Rules*, CR).
- **Définition :** une convention de vocabulaire. Elle n'est ni vraie ni fausse ; elle est utile ou non.
