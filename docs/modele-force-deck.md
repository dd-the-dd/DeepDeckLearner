# Modèle de force des decks : niveaux, estimateurs, validation

Statut : **brouillon à griller**. Rien ici n'est encore codé, sauf ce qui est marqué *(existe)*.

## 0. But et exigences

Le but final est un évaluateur de position pour Magic. Pour un état donné, il doit dire :

- qui a l'avantage, et de combien : $P(\text{victoire})$ avec un intervalle de confiance ;
- le meilleur coup, et si c'est le **seul** coup ;
- **pourquoi**, avec des arguments nommés et chiffrés, qu'un joueur reconnaît.

On en tire aussi la force d'un deck contre un autre : $P(A \succ B)$.

Les exigences :

1. **Chaque score a une définition mathématique** : son estimateur, sa variance et ses hypothèses.
2. **Chaque sous-problème a la méthode qui lui convient.** A* est optimal pour les uns et faux pour les autres (§2).
3. **Tout est lu dans l'IR du moteur**, jamais dans un nom de carte ou un texte. Les cartes de référence ne servent qu'aux tests.
4. **Tout est falsifiable.** Une prédiction se compare à des parties ; un niveau qui n'améliore pas la prédiction est retiré (§6).
5. **Tout est expliqué.** Chaque évaluation se décompose en termes nommés (§5).

## 1. Notations

- **Les decks :** $D$ est un deck, une liste multi-ensemble de cartes ; $c \in D$ est une carte.
- **Le jeu :** $s$ est un état (une position), $a$ une action, et $\pi$ une politique, c'est-à-dire un agent.
- **La victoire :** $W_\pi(s) = P(\text{je gagne} \mid s, \pi_{\text{moi}}, \pi_{\text{adv}})$. C'est une valeur **relative aux politiques**, jamais absolue.
- **Le temps de kill :** $T_D$ est le premier tour où l'adversaire est mort. C'est une variable aléatoire, à cause du mélange et des choix.
- **L'horizon :** $H$, en tours.

## 2. Les niveaux : une question, une méthode

| Niveau | Question | Nature | Méthode | Dépend de $\pi$ ? |
|---|---|---|---|---|
| 0 | Que fait la carte ? | déterministe | lecture de l'IR, graphe d'effets *(existe)* | non |
| 1 | Que vaut la carte **dans ce deck** ? | stochastique, sans adversaire | Monte Carlo en goldfish, valeur marginale | faiblement (politique simple, fixée) |
| 2 | Quelle séquence courte est optimale ? | info parfaite, horizon court, coûts additifs | A* avec heuristique admissible *(lignes, boucles : existe)* | non : c'est un optimum |
| 3 | Que faire face à un adversaire ? | info cachée, adversaire qui s'adapte | croyance + espérance ou équilibre sur un jeu abstrait | oui |
| 4 | Deck A contre deck B ? | course entre deux distributions | modèle de course + calibration | oui |

**Pourquoi A* est correct au niveau 2.** L'état est entièrement connu : ma main, la pile choisie par Doomsday, mon mana. Le coût est additif (mana, risque par fenêtre) et l'heuristique ne surestime jamais, par exemple quand c'est le minimum de pioches restantes multiplié par le plus petit coût. Sous ces conditions, A* rend l'optimum.

**Pourquoi A* est faux au niveau 3.** L'adversaire n'est pas un coût fixe : il choisit en fonction de ce que je fais, et sa main est cachée. Une recherche qui suppose tout visible (A*, ou la recherche arborescente d'AlphaZero) optimise contre un adversaire qui verrait ma main ou dont je verrais la main : elle est biaisée. Les méthodes valides raisonnent sur des **états de croyance** : expectimax sur la croyance, CFR, ReBeL ou Student of Games.

## 3. Estimateurs par niveau

### 3.1 Niveau 1 : la valeur marginale d'une carte

La définition :

$$V(c \mid D) = \mathbb{E}[M(D)] - \mathbb{E}[M(D - c + r)]$$

- **$M$ est une métrique de résultat en goldfish**, par exemple $P(T_D \le t)$, la puissance cumulée en jeu à T3, ou le tour de la première attaque utile.
- **$r$ est la carte de remplacement.** On calcule les deux variantes :
  - $r_{\text{deck}}$ est la meilleure autre carte du deck au même coût : la carte mérite-t-elle sa place ?
  - $r_{\text{étalon}}$ est une carte générique du même coût, par exemple une créature vanilla : c'est un repère absolu, comparable d'un deck à l'autre.

**Les nombres aléatoires communs.** Les deux decks sont joués sur les mêmes mélanges, avec la même graine par partie, la carte permutée à la même position. La variance de la différence est alors
$\mathrm{Var}(X - Y) = \mathrm{Var}X + \mathrm{Var}Y - 2\,\mathrm{Cov}(X, Y)$, et la covariance est forte. On a besoin de beaucoup moins de parties.

**L'intervalle de confiance** se calcule par bootstrap des parties appariées, avec 1000 rééchantillonnages. On affiche $V \pm$ IC95.

**La politique de goldfish** est fixe et simple, lue dans l'IR. Elle joue d'abord le moins cher, puis priorise les cartes qui nourrissent un déclencheur présent ou à venir (`factors`). Elle reste volontairement simple : la mesure devient une **borne inférieure reproductible** de ce qu'un bon joueur tire de la carte.

**Exemple à valider (Moonshadow).**
- Avec fetchs, Wasteland et mill à 1 mana : la première attaque se fait en 4/4 menace dès T2, avec une probabilité $p$.
- Sans eux, avec des mill à 2 : elle plafonne vers 2/2.
- On compare à $r_{\text{deck}}$, par exemple la créature rouge 3/3 avec delirium. La mesure doit faire ressortir cette inversion.

*(existe en partie : `factors.measure_growth`, `event_schedule`.)*

### 3.2 Niveau 2 : les optimums combinatoires

C'est une recherche A* courte, avec un coût en **risque** plutôt qu'en mana :

$$g(\text{chemin}) = \sum_{\text{fenêtres } w} -\log\big(1 - q_w\big)$$

- $q_w$ est la probabilité que l'adversaire réponde dans la fenêtre $w$ ; elle vient du niveau 3.
- Minimiser $g$ revient à maximiser $\prod_w (1 - q_w)$, la probabilité que la ligne passe, tant que les fenêtres sont indépendantes. Cette hypothèse est à écrire dans chaque rapport.

Le cas Doomsday :
- **L'état :** la main, le mana, le terrain joué, le tour et la position dans la pile.
- **Le choix de la pile :** une action qui pioche *choisit* la carte piochée parmi celles qui restent. La pile et son ordre sont le chemin même.
- **Les profils d'adversaire** (contre, défausse, Bowmasters) changent les $q_w$, donc la pile optimale.

### 3.3 Niveau 3 : l'interaction

**La croyance sur la main adverse.** La loi est hypergéométrique sur sa liste moins les cartes vues, puis conditionnée par ce qu'il a fait. Par exemple, il a gardé 2 manas ouverts sans rien jouer : la probabilité qu'il tienne un counter augmente. La mise à jour est bayésienne :

$$P(h \mid o) \propto P(o \mid h, \pi_{\text{adv}})\, P(h)$$

**Les choix de timing.** On les traite comme un petit jeu abstrait en forme extensive : « je garde $k$ manas ou je joue maintenant ».

$$U(\text{garder}) = \sum_{a_{\text{adv}}} P(a_{\text{adv}})\, \max_{r \in \text{réponses}} u(r, a_{\text{adv}})$$

Le terme de repli (Bowmasters en fin de tour) est inclus dans le $\max$. L'**exposition** d'une action jouée en rythme de rituel vaut la différence de $U$ pour l'adversaire, entre décider avec et sans l'information.

**La surcharge de menaces.** C'est une chaîne de Markov sur l'état (menaces en jeu, réponses en main adverse, Force of Will en main). Les transitions sont : je pioche et je déploie, il pioche et il répond, FoW annule une réponse. Le résultat est $P(\text{au moins une menace survit jusqu'à } T_k)$, calculé exactement par programmation dynamique tant que l'état reste petit.

### 3.4 Niveau 4 : le matchup

**Un modèle de course.** On a
$P(A \succ B) \approx P(T_A < T_B \mid \text{qui commence})$, où $T_A$ et $T_B$ sont **corrigés par l'interaction** : les réponses retardent l'horloge et la surcharge la protège.

*(existe en partie : `lethal.py`, une horloge Monte Carlo.)*

**La calibration.** Une régression logistique s'apprend sur des parties réelles :

$$\text{logit}\,P(A \succ B) = \beta_0 + \beta_1\,\text{logit}\,\hat P_{\text{course}} + \sum_j \beta_j\, x_j$$

Les $x_j$ sont les termes nommés du §5. Les $\beta$ disent quels arguments le modèle analytique sous-estime.

## 4. La boucle d'amélioration : le ping-pong statistiques ↔ décisions

**Le problème.** Une statistique mesurée avec une IA faible est biaisée : le deck paraît faible parce qu'il est mal joué.

**Le cadre.** C'est l'itération de politique généralisée :

1. **Évaluer** sous $\pi_k$ : les statistiques, les valeurs et les matchups, chacun marqué « sous $\pi_k$ ».
2. **Améliorer :** $\pi_{k+1}$ = une recherche qui s'appuie sur les évaluations de l'étape 1, à la fois comme a priori de coups et comme valeur aux feuilles.
3. **Recommencer.**

**Ce qui casse la circularité :**

- **Des invariants indépendants de $\pi$** : les niveaux 0 et 2, et les bornes en goldfish. Ce sont des faits, utilisés comme ancres. Un exemple : « ce deck ne tue jamais avant T3 dans 92 % des cas, quelle que soit l'IA ».
- **Le marquage par version :** chaque statistique stockée porte l'identifiant de la politique.
- **Un critère de convergence mesurable.** On s'arrête quand trois conditions tiennent :
  - les classements de decks sont stables entre $\pi_k$ et $\pi_{k+1}$ (Kendall $\tau$ > seuil) ;
  - l'Elo entre générations plafonne ;
  - l'**exploitabilité** cesse de baisser. Elle est approchée ainsi : on entraîne un agent qui joue la meilleure réponse contre $\pi_k$ figée, et on mesure son gain.

## 5. Explicabilité : une évaluation décomposée

L'évaluation d'une position est une somme de **termes nommés**, chacun lu dans le graphe :

$$\text{logit}\,W(s) = \sum_j w_j\, \phi_j(s) + \varepsilon_{\text{appris}}(s)$$

| Terme $\phi_j$ | Sens Magic |
|---|---|
| horloge relative | $\mathbb{E}[T_{\text{adv}}] - \mathbb{E}[T_{\text{moi}}]$, en tours |
| lignes en place | probabilité et impact des lignes en jeu au prochain tour |
| réponses probables | ses réponses selon la croyance, pondérées par mes menaces |
| surcharge | $P$(une menace survit) |
| fenêtres de timing | la valeur du mana gardé et le repli |
| exposition | l'information donnée par mon prochain coup |
| cartes | l'avantage de cartes, pondéré par la phase de la partie |

- **$\varepsilon_{\text{appris}}$** est la correction d'un modèle appris (`oracle_ai`). On la **reprojette** sur les $\phi_j$ par attribution de Shapley. On peut alors dire « le modèle ajoute +8 % parce que la surcharge pèse plus que prévu ».
- **Le pourquoi d'un coup :** sa variante principale, plus la différence des $\phi_j$ entre ce coup et le deuxième meilleur.
- **Le « seul coup »** est défini ainsi : $W(a_1) - W(a_2) >$ deux fois l'erreur type de l'estimation. Sous ce seuil, on dit « plusieurs coups se valent ».

## 6. Protocole de validation

1. **La vérité terrain** : des parties jouées par le moteur, avec les **mêmes agents des deux côtés** pour contrôler la qualité des agents. Une validation externe sur des taux de matchup publiés ne se fera qu'à la demande.
2. **Les scores propres :** la log-loss et le score de Brier sur $P(A \succ B)$, plus des courbes de calibration : un « 70 % » doit gagner environ 70 % du temps.
3. **Les ablations :** chaque niveau et chaque terme $\phi_j$ doivent réduire la log-loss sur des **decks tenus à l'écart**. Sinon, on le corrige ou on le retire.
4. **La puissance statistique.** L'intervalle d'un taux de victoire sur $n$ parties vaut environ $\pm 1{,}96\sqrt{p(1-p)/n}$ : $\pm 31$ points pour $n = 10$ et $\pm 10$ points pour $n = 100$. Les séries commencent à 10 parties, assez pour voir un gros écart. Les séries de calibration sont plus longues, et se lancent à la demande.
5. **La reproductibilité :** les graines, les versions de la politique, du moteur et de l'IR sont stockées avec chaque résultat.

## 7. Approximations assumées (à revoir)

- Les fenêtres de risque sont indépendantes au niveau 2.
- La politique de goldfish du niveau 1 est simple : la mesure est une borne inférieure.
- La croyance du niveau 3 suppose que l'adversaire joue sa liste connue, en open decklist.
- Le niveau 4 traite T_A et T_B comme indépendants, sauf par les corrections d'interaction.

## 8. Ordre de construction proposé

1. Niveau 1 : la valeur marginale avec nombres aléatoires communs et bootstrap. Moonshadow est le premier cas de test.
2. Le niveau 3 de la surcharge : la chaîne de Markov menaces contre réponses, avec FoW.
3. Le niveau 3 du timing : les paquets de fenêtre, le repli et l'exposition.
4. Le niveau 2 de Doomsday : la pile choisie par A*, avec le coût en risque.
5. L'évaluation décomposée (§5) et la calibration du niveau 4 sur des parties.
6. La boucle (§4) avec `oracle_ai` : marquage des versions, critère de convergence, exploitabilité.

Voir aussi [`theorie/README.md`](theorie/README.md) : les principes de jeu, testés un par un, qui alimentent les termes $\phi_j$.
