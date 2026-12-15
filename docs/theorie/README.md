# Théorie du jeu : Magic comme problème mathématique

Ce guide décompose Magic en concepts définis avec précision. Chaque principe y est un **modèle mathématique local** et une **hypothèse testable**. Il réunit trois traditions :

- **la théorie des jeux**, pour les jeux en forme extensive à information imparfaite, l'équilibre et l'exploitabilité ;
- **les probabilités et les statistiques**, pour les lois de tirage, les estimateurs, la causalité et la calibration ;
- **l'optimisation**, pour la recherche heuristique, la programmation dynamique et les prix fictifs.

Le but est double. D'abord nous éduquer, en comprenant pourquoi un coup est bon. Ensuite justifier les décisions des agents et les scores de l'analyse, avec des arguments que l'on peut vérifier.

> **Statut.** Brouillon complet en cours de relecture.
> L'implémentation (niveaux, estimateurs, boucle d'amélioration, validation) est décrite dans [`../modele-force-deck.md`](../modele-force-deck.md).

## Position du problème

Formellement, une partie de Magic à deux joueurs est un **jeu stochastique partiellement observable** (POSG, voir Hansen, Bernstein et Zilberstein, 2004). Un tel jeu a :

- des états cachés : l'ordre des bibliothèques et la main adverse ;
- du hasard : le mélange ;
- des actions simultanées de priorité ;
- deux politiques qui interagissent.

En forme extensive, c'est un arbre de jeu à **ensembles d'information** (Kuhn, 1953).

Résoudre ce jeu exactement est hors de portée. Déterminer l'issue d'une partie de Magic est même **non calculable dans le cas général** (Churchill, Biderman et Herrick, 2019). Le guide adopte donc une démarche de modélisation :

1. **Décomposer** le jeu en concepts : ressources, flux, seuils, horloges, échanges, fenêtres.
2. **Donner à chaque concept un modèle local**, valide sous des hypothèses écrites.
3. **Mesurer** ce que chaque modèle prédit, et le réfuter s'il le faut.
4. **Recomposer** une évaluation de position expliquée, au niveau 6.

## Principe directeur : aucune valeur n'est absolue

Une carte, un point de vie ou un mana n'ont pas de valeur fixe. Leur valeur est un **prix fictif** qui dépend de l'état, des règles en vigueur, du deck, du matchup et du moment de la partie ([5.2](1-langage/05-reseau-de-flux.md), [5.4](1-langage/05-reseau-de-flux.md)). La théorie des joueurs le constate ; le guide l'écrit et le mesure.

## Plan : une échelle de modèles

Le guide commence avec des hypothèses très fortes, sous lesquelles tout se calcule exactement, et en retire une à chaque niveau. Chaque chapitre déclare ses hypothèses, donne des exemples chiffrés, résume ce qui existe dans la littérature, dit ce qui casse au niveau suivant, et finit par ce que ça change à ta table.

| Niveau | Hypothèses | Chapitres | État |
|---|---|---|---|
| **Introduction** | — | [0. Pourquoi Magic est si complexe](0-intro/00-introduction.md) · [1. L'état de l'art](0-intro/01-etat-de-l-art.md) | réécrit |
| **Le langage** | on nomme les choses | [2. Ressources primaires et règles par défaut](1-langage/02-ressources-primaires.md) · [3. Ressources dérivées et compteurs](1-langage/03-ressources-derivees.md) · [4. Le déroulement d'une partie](1-langage/04-deroulement-partie.md) · [5. Le réseau de flux et le prix des ressources](1-langage/05-reseau-de-flux.md) | réécrit |
| **1. Le solitaire** | pas d'adversaire ; seul le mélange est aléatoire | [6. Le mana](2-solitaire/06-mana.md) · [7. Le mulligan](2-solitaire/07-mulligan.md) · [8. Les objectifs secondaires](2-solitaire/08-objectifs-secondaires.md) · [9. L'horloge du solitaire](2-solitaire/09-horloge-solitaire.md) · [10. Les lignes et les combos](2-solitaire/10-lignes-combos.md) | réécrit |
| **2. La course** | deux joueurs qui ne se touchent pas | [11. Les courses](3-course/11-courses.md) · [12. Archétypes et rôles](3-course/12-archetypes.md) | réécrit |
| **3. L'interaction visible** | interaction, tout est visible | [13. Le combat](4-interaction/13-combat.md) · [14. Le combat sur plusieurs tours](4-interaction/14-combat-plusieurs-tours.md) · [15. L'interaction](4-interaction/15-interaction.md) · [16. Les cartes qui réécrivent les règles](4-interaction/16-cartes-qui-reecrivent-les-regles.md) · [17. Les ressources propres à un deck](4-interaction/17-ressources-propres.md) · [18. Ce que vaut une carte dans son deck](4-interaction/18-valeur-carte.md) | réécrit |
| **4. L'information cachée** | main et bibliothèques cachées | [19. Le timing et l'information cachée](5-information/19-timing-information.md) | réécrit |
| **5. Le méta** | une population de decks | [20. Les matchups et le méta](6-meta/20-matchups.md) | réécrit |
| **6. Le jeu complet** | aucune hypothèse | [21. Lire et évaluer un état](7-jeu-complet/21-evaluer-etat.md) · [22. Les limites du calcul et des statistiques](7-jeu-complet/22-limites.md) | à réécrire ; 22 à compléter |
| **Annexes** | la méthode | [23. Comment un principe devient théorie](annexes/23-principe-theorie.md) · [24. Les outils de mesure](annexes/24-outils-mesure.md) · [25. Hiérarchiser les arguments](annexes/25-hierarchiser.md) · [26. La carte des concepts](annexes/26-carte-concepts.md) | réécrit |

Conventions : [notation](notation.md) · [méthode et modèle de fiche](methode.md) · [bibliographie](bibliographie.md) · [mesures](mesures/) (générées, jamais écrites à la main).

## Carte des concepts

```mermaid
flowchart TD
    P["Ressources primaires<br/>vie, bibliothèque, main, cimetière,<br/>terrain par tour, bassin de mana"]
    D["Ressources dérivées<br/>champ de bataille, exil,<br/>production de mana, compteurs"]
    R["Règles θ<br/>flux, limites, fins de partie"]
    F["Réseau de flux<br/>prix fictifs ∂W/∂R"]
    K["Deck<br/>stats propres, objectifs secondaires,<br/>valeur marginale"]
    T["Temps<br/>horloges, courses, rôles"]
    M["Mécaniques<br/>combat, interaction, timing, lignes"]
    E["Évaluation expliquée<br/>W(s), meilleur coup, P(A ≻ B)"]
    P --> D
    R --> P
    R --> D
    P --> F
    D --> F
    F --> K
    K --> T
    K --> M
    M --> T
    T --> E
    M --> E
```

La carte complète, chapitre par chapitre, avec le pont vers chaque discipline et trois parcours commentés, est au [chapitre 26](annexes/26-carte-concepts.md).

Un argument de joueur est un **chemin** dans cette carte. Prenons « Moonshadow est fort ici » : les ressources primaires (cimetière, terrain par tour) alimentent une statistique propre au deck (les permanents mis au cimetière), qui atteint un seuil (le retrait des compteurs). Ce seuil donne une capacité de combat à bas coût, qui raccourcit l'horloge, qui augmente $W$.

## Références

Toutes les références sont dans la [bibliographie](bibliographie.md). Chaque chapitre liste aussi les siennes.
