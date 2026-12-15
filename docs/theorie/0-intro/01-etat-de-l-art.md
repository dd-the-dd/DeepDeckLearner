# 1. L'état de l'art : ce qui existe déjà

Beaucoup de gens intelligents ont déjà travaillé sur Magic et sur les jeux qui lui ressemblent. Des mathématiciens ont prouvé des résultats sur sa complexité. Des chercheurs en intelligence artificielle ont écrit des programmes qui jouent, draftent et construisent des decks. Les meilleurs joueurs ont forgé des concepts, comme le tempo ou l'avantage de cartes, qui guident encore les parties du vendredi soir. Des sites publient chaque jour des millions de résultats de parties. Ce chapitre fait le tour de ce savoir. Il dit, pour chaque domaine, ce qui existe, ce que ça a apporté et ce qui manque encore. Il sert à deux choses. D'abord à savoir sur quelles épaules le guide se tient. Ensuite à comprendre pourquoi un conseil de joueur, une statistique de site ou un résultat d'IA ne valent pas tous la même chose.

Les références sont vérifiées. Celles qui n'ont pas pu l'être entièrement sont signalées dans la liste finale.

---

### 1.1 Magic est aussi dur que les mathématiques elles-mêmes

**Ce qui existe.** Churchill, Biderman et Herrick (2019) construisent une position de Magic qui simule une **machine de Turing universelle**, c'est-à-dire un ordinateur théorique capable d'exécuter n'importe quel programme. Les créatures jetons servent de ruban, des déclencheurs obligatoires font avancer le calcul. Savoir qui gagne depuis cette position revient à résoudre le **problème de l'arrêt** : savoir si un programme finit un jour. Turing a prouvé en 1936 qu'aucun algorithme ne le résout. Magic est donc **Turing-complet**, et la question « qui gagne ? » est **indécidable** dans le cas général : aucun programme ne peut y répondre pour toutes les positions.

Biderman (2020) va plus loin. Il montre que trouver le bon coup peut demander de résoudre des questions d'arithmétique arbitrairement difficiles. Magic se place alors dans la **hiérarchie arithmétique**, une échelle qui classe les problèmes selon leur degré d'impossibilité.

Un autre résultat regarde le jeu à la loupe. Chatterjee et Ibsen-Jensen (2016) montrent que décider si **une seule action** est légale (par exemple une attaque avec des contraintes de blocage) est déjà **coNP-difficile** : aussi dur que les problèmes combinatoires pour lesquels on ne connaît pas de méthode rapide. Même l'arbitre a, en principe, un problème difficile.

**Ce que ça a apporté.** Une borne nette. Aucune théorie, aucune IA ne « résoudra » Magic comme on a résolu le jeu de dames. Toute méthode sérieuse doit être **locale** : valide sur une famille de positions, sous des hypothèses écrites.

**Ce qui manque.** Ces preuves utilisent des positions artificielles, avec des cartes choisies pour construire l'ordinateur. Elles disent que le pire cas est impossible. Elles ne disent rien de la difficulté d'une partie typique de Standard ou de Commander. Entre « une pioche hypergéométrique » et « une machine de Turing », il n'existe pas de carte des niveaux de difficulté intermédiaires.

**Ce que ça apporte au joueur.** Personne, pas même un ordinateur, ne peut tout calculer. Votre travail est de choisir les bons raccourcis, et ce guide les rend explicites.

---

### 1.2 Les programmes qui jouent à Magic

**Ce qui existe.** Les premiers travaux universitaires sont ceux de Ward et Cowling (2009). Ils comparent des joueurs aléatoires, des joueurs à règles et des joueurs **Monte Carlo** : le programme joue des milliers de fins de partie au hasard pour estimer chaque coup. Monte Carlo aide déjà à choisir la carte à jouer.

Cowling, Ward et Powley (2012) ajoutent la **déterminisation**. Le programme ne connaît pas la main adverse ni l'ordre des bibliothèques. Il en tire plusieurs versions plausibles, résout chacune comme si tout était visible, puis combine les réponses. C'est une approche simple et efficace. Elle a un défaut connu : elle suppose qu'on saura plus tard ce qu'on ignore maintenant, donc elle sous-estime la valeur de l'information et du bluff (chapitre 15).

Côté logiciel libre, **Forge** est un moteur de règles de Magic open source, écrit en Java, qui implémente des dizaines de milliers de cartes. Son IA n'est pas entraînée : elle suit des règles écrites à la main, carte par carte. Le wiki du projet le reconnaît : l'IA joue mieux les decks agressifs et milieu de gamme, et on peut la battre en connaissant ses faiblesses.

Le **draft** a reçu plus d'attention. Ward et al. (2021) publient plus de 100 000 drafts humains anonymisés venant de Draftsim et comparent quatre agents : deux heuristiques, un classifieur bayésien naïf et un réseau de neurones. Le réseau imite le mieux les choix humains. Bertram, Fürnkranz et Müller (2024) apprennent une représentation des cartes à partir de leur texte, ce qui permet de drafter des cartes jamais vues à l'entraînement.

Enfin, **17Lands** collecte les parties de joueurs volontaires sur MTG Arena et publie des statistiques par carte. La plus citée est le **GIH WR** (*games in hand win rate*) : le taux de victoire des parties où la carte a été en main, piochée ou dans la main de départ.

**Ce que ça a apporté.** La preuve que Monte Carlo et la déterminisation marchent sur Magic. Un moteur libre complet, qui sert de référence à de nombreux projets, dont celui-ci. Des jeux de données publics de draft. Et des milliers de joueurs qui utilisent chaque semaine un taux de victoire par carte.

**Ce qui manque.** Il n'existe aucune IA de Magic de niveau expert, et aucune ne sait **expliquer** ses coups. Les agents de draft imitent les humains ; ils n'optimisent pas la victoire. Les statistiques de 17Lands sont des **associations**, pas des causes (1.6). Et presque tous les travaux portent sur le Limité, pas sur le Construit.

**Ce que ça apporte au joueur.** Un taux de victoire de 17Lands est un indice utile, pas un verdict. Et quand une IA comme celle de Forge joue mal, c'est souvent parce qu'elle ne raisonne pas sur ce qu'elle ne voit pas.

---

### 1.3 Les autres jeux de cartes à collectionner

**Ce qui existe.** Hearthstone et des jeux conçus pour la recherche ont servi de terrain d'essai.

- **Compétitions.** Dockhorn et Mostaghim (2019) lancent la Hearthstone-AI Competition, fondée sur le simulateur Sabberstone, avec une interface qui ne montre à l'agent que ce qu'un humain verrait. Kowalski et Miernik ont créé **Legends of Code and Magic** (LOCM), un petit jeu de cartes fait pour la recherche ; leur bilan de cinq ans de compétitions (Kowalski et Miernik, 2023) montre que les gagnants combinent une recherche (MCTS, évolution à horizon glissant) et une **fonction d'évaluation** de l'état.
- **Construction de decks.** García-Sánchez et al. (2016) utilisent un **algorithme évolutionnaire** : on part de decks au hasard, on garde ceux qui gagnent le plus en simulation, on les croise et on les mute. Bjørke et Fludal (2017) font de même pour Magic dans un mémoire de master. Kowalski et Miernik (2020) font évoluer une stratégie de draft pour l'arène de LOCM. Chen et al. (2018), avec **Q-DeckRec**, apprennent une politique de recherche de deck par **apprentissage par renforcement** (un agent apprend par essais et erreurs, guidé par une récompense) : une fois entraîné, il construit vite un deck adapté à un adversaire donné.
- **Analyse du méta.** Le clustering de decks (Dockhorn et al., 2019 ; Mora et al., 2022) retrouve les archétypes à partir des listes (chapitre 10).

**Ce que ça a apporté.** Des bancs d'essai reproductibles. La preuve qu'une recherche guidée par une bonne évaluation bat la plupart des méthodes. Et l'idée qu'un deck se construit **contre** un méta, pas dans le vide.

**Ce qui manque.** Ces jeux sont plus simples que Magic : pas de pile, peu de réponses à vitesse d'éphémère, peu de cartes qui changent les règles. Les decks évolués optimisent un taux de victoire **contre l'IA du simulateur**, pas contre des humains. Et le score d'un deck vient d'un nombre limité de parties, souvent sans intervalle de confiance.

**Ce que ça apporte au joueur.** Tester un deck, c'est faire de l'évolution à la main : changez une chose à la fois, contre les adversaires que vous allez vraiment affronter, et jouez assez de parties pour que le résultat ne soit pas du bruit.

---

### 1.4 Les jeux où l'on ne voit pas tout

Magic cache de l'information. Les plus grands progrès de l'IA sur ce point viennent du poker.

**Ce qui existe.**

- **La minimisation du regret contrefactuel** (CFR, Zinkevich et al., 2007). Le **regret** d'un coup, c'est ce qu'on aurait gagné en le jouant à la place de ce qu'on a joué. CFR rejoue le jeu contre lui-même et augmente peu à peu la fréquence des coups qu'il regrette de ne pas avoir joués. La moyenne de ses stratégies converge vers un **équilibre de Nash** : une stratégie que l'adversaire ne peut pas exploiter.
- **DeepStack** (Moravčík et al., 2017) et **Libratus** (Brown et Sandholm, 2018) battent des professionnels au poker à deux en no-limit. DeepStack remplace le calcul complet par une **intuition** apprise : un réseau de neurones qui estime la valeur d'une situation. **Pluribus** (Brown et Sandholm, 2019) passe à six joueurs.
- **ReBeL** (Brown et al., 2020) et **Student of Games** (Schmid et al., 2023) unifient recherche et apprentissage pour les jeux à information parfaite et imparfaite. L'idée clé : raisonner sur des **croyances publiques**, c'est-à-dire la distribution des mains possibles que les deux joueurs peuvent calculer.
- **ISMCTS** (Cowling, Powley et Whitehouse, 2012) adapte la recherche arborescente Monte Carlo aux **ensembles d'information**, les groupes de positions qu'un joueur ne peut pas distinguer. Un seul arbre est construit, sur ce que le joueur sait vraiment.
- **AlphaZero** (Silver et al., 2018) apprend les échecs, le shogi et le go par **auto-apprentissage** : il joue contre lui-même, sans données humaines. **MuZero** (Schrittwieser et al., 2020) apprend en plus un modèle des règles.

**Ce que ça a apporté.** Des méthodes prouvées pour jouer sans tout voir, avec une garantie : l'**exploitabilité**, c'est-à-dire ce qu'un adversaire parfait gagnerait contre vous, tend vers zéro. Et un vocabulaire précis : ensemble d'information, croyance, stratégie mixte.

**Ce qui manque.** Le poker a 52 cartes fixes et des règles fixes. Magic change de règles à chaque carte, et la taille de ses ensembles d'information explose : la main adverse est tirée d'un deck que l'on ne connaît pas toujours. Ces méthodes demandent aussi un calcul énorme et ne produisent pas d'explication lisible. Aucune n'a été appliquée avec succès à Magic complet.

**Ce que ça apporte au joueur.** Jouer « comme si l'adversaire avait le pire » ou « comme s'il n'avait rien » sont deux erreurs. La bonne question est : quelle est la distribution de ses mains possibles, et quel coup marche bien sur l'ensemble de cette distribution ?

---

### 1.5 La théorie des joueurs

Les joueurs ont inventé leurs propres concepts bien avant les chercheurs. Ils sont puissants, mais ils restent des **heuristiques** : des règles empiriques utiles, ni définies avec précision, ni prouvées.

**Ce qui existe.**

- **« Who's the Beatdown? »** (Flores, 1999). Dans chaque partie, un joueur doit attaquer et l'autre contrôler. Mal identifier son rôle fait perdre. C'est le concept stratégique le plus cité du jeu.
- **L'avantage de cartes.** Le terme est attribué à Brian Weissman et à son deck de contrôle, « The Deck », du milieu des années 1990 (Wizards of the Coast, 2014a). L'idée : échanger une carte contre deux, puis gagner à l'usure.
- **Le tempo.** L'avantage d'utiliser son mana et ses tours plus efficacement que l'adversaire. Le concept est central et flou à la fois ; Wizards of the Coast (2014b) le décrit comme en tension avec l'avantage de cartes, et Feldman propose même de l'abandonner.
- **Karsten et la loi hypergéométrique.** Frank Karsten applique la **loi hypergéométrique**, qui donne la probabilité de piocher $k$ cartes d'un type dans un paquet sans remise, au nombre de terrains (Karsten, 2017) et au nombre de sources de chaque couleur (Karsten, 2022). C'est la partie la plus rigoureuse de la théorie des joueurs : ses tables sont des calculs exacts, sous des hypothèses claires (un seuil de confiance, par exemple 90 %, et un tour cible).
- **Chapin et le « niveau suivant ».** *Next Level Magic* (Chapin, 2010) rassemble des principes de jeu et l'idée de raisonner un niveau au-dessus de l'adversaire : ce qu'il pense que vous pensez.

**Ce que ça a apporté.** Un langage commun. Des intuitions qui marchent dans la plupart des cas. Et, avec Karsten, la preuve qu'un calcul simple et correct change la façon dont tout le monde construit ses decks.

**Ce qui manque.** À part les calculs de Karsten, rien de cela n'est prouvé. « Avantage de cartes » ne dit pas combien vaut une carte par rapport à un point de vie ou à un tour. « Beatdown » ne dit pas comment calculer son rôle, ni quand il change. « Tempo » n'a pas de définition unique. Ces concepts sont vrais **en moyenne** et faux dans des cas précis que l'on ne sait pas toujours reconnaître. Le guide les reprend et leur donne une forme mesurable : un prix fictif pour l'avantage de cartes (chapitre 4), des horloges comparées pour le rôle (chapitre 9).

**Ce que ça apporte au joueur.** Gardez ces concepts, ils sont bons. Mais sachez qu'ils sont des raccourcis : quand « je prends l'avantage de cartes » et « je dois aller vite » se contredisent, c'est l'horloge qui tranche.

---

### 1.6 Mesurer qui est fort : les statistiques des jeux

**Ce qui existe.**

- **Elo** (Elo, 1978). Chaque joueur a une cote ; l'écart de cote donne la probabilité de victoire, et la cote bouge après chaque partie selon l'écart entre résultat et prévision.
- **Bradley-Terry** (Bradley et Terry, 1952). Le modèle statistique sous-jacent : la probabilité que A batte B ne dépend que de leurs forces, $P(A \succ B) = \frac{\beta_A}{\beta_A + \beta_B}$.
- **TrueSkill** (Herbrich, Minka et Graepel, 2007). Une version **bayésienne** : chaque joueur a une force estimée **et une incertitude**, qui diminue avec le nombre de parties. Il gère aussi les équipes.
- **Les taux de victoire de 17Lands.** GIH WR, taux en main de départ, gain quand la carte est piochée. Ils ont deux **biais** connus. Un **biais de sélection** : les utilisateurs de 17Lands sont volontaires et meilleurs que la moyenne, avec un taux de victoire moyen d'environ 56 % au lieu de 50 %. Et un **biais de confusion** : une carte jouée surtout dans les bons decks, ou dans des parties longues où l'on pioche plus, aura un bon taux sans être bonne elle-même. Une prépublication récente (Ramos, 2026) analyse ce problème avec les outils de l'inférence causale.
- **Les tests appariés.** Pour comparer deux versions d'un deck, on joue les deux avec **les mêmes mélanges**, contre les mêmes adversaires. C'est la technique des **nombres aléatoires communs** (Glasserman, 2004) : le hasard s'annule en grande partie dans la différence, et il faut beaucoup moins de parties pour conclure.

**Ce que ça a apporté.** Des classements fiables de joueurs. Des données de masse qui ont changé la façon dont la communauté évalue les cartes en Limité.

**Ce qui manque.** Elo, Bradley-Terry et TrueSkill supposent que la force est **transitive** : si A bat B et B bat C, alors A bat C. Les matchups de Magic ne le sont pas (pierre-feuille-ciseaux, chapitre 11). Ils classent des joueurs, pas des decks contre un méta. Les taux de 17Lands n'ont pas de version causale publiée qui corrige les biais. Et les tests appariés sont presque absents des analyses publiques de decks.

**Ce que ça apporte au joueur.** Une carte à 60 % de GIH WR n'est pas forcément meilleure qu'une carte à 57 % : regardez l'échantillon, l'archétype et la moyenne du site. Et pour comparer deux versions de votre deck, jouez les mêmes adversaires dans les mêmes conditions.

---

### 1.7 Décrire n'importe quel jeu : systèmes généraux et économie de jeu

**Ce qui existe.**

- **GDL** (Love et al., 2006 ; Genesereth, Love et Pell, 2005). Le **Game Description Language** décrit les règles d'un jeu en logique. Un **joueur général** lit ces règles et doit jouer un jeu qu'il n'a jamais vu. **GDL-II** (Thielscher, 2010) ajoute le hasard et l'information cachée.
- **Ludii** (Piette et al., 2020). Un système qui décrit plus de mille jeux à l'aide de **ludèmes**, des unités de règle réutilisables : « aligner trois pions », « capturer en sautant ». Chaque carte de Magic se lit comme un paquet de ludèmes (0.2).
- **Machinations** (Adams et Dormans, 2012). Un langage graphique pour l'**économie d'un jeu** : des sources, des réservoirs, des convertisseurs et des flux de ressources. Il sert aux concepteurs pour équilibrer un jeu avant de le coder.

**Ce que ça a apporté.** L'idée qu'on peut séparer **les règles** du **raisonnement** : un même moteur de recherche peut jouer n'importe quel jeu décrit dans le langage. Et une vision du jeu comme un réseau de flux de ressources, que le guide reprend (chapitre 4).

**Ce qui manque.** GDL et Ludii n'ont pas de description complète de Magic ; sa pile, ses couches et ses effets de remplacement débordent les langages actuels. Machinations décrit des flux, mais ne calcule pas de prix, ni de stratégie optimale. Aucun de ces outils n'explique au joueur pourquoi un coup est bon.

**Ce que ça apporte au joueur.** Pensez à vos cartes comme à des machines qui transforment une ressource en une autre : mana en cartes, cartes en dégâts, vie en temps. Un deck est bon quand ses machines s'enchaînent sans fuite.

---

### 1.8 Tableau récapitulatif

| Domaine | Travaux clés | Apport | Limite | Niveau du guide concerné |
|---|---|---|---|---|
| Complexité de Magic | Churchill et al. (2019) ; Biderman (2020) ; Chatterjee et Ibsen-Jensen (2016) | Magic est indécidable ; une seule action peut déjà être difficile | Positions artificielles ; rien sur la partie typique | 6 (jeu complet) |
| IA de Magic | Ward et Cowling (2009) ; Cowling et al. (2012) ; Forge ; Ward et al. (2021) ; Bertram et al. (2024) ; 17Lands | Monte Carlo et déterminisation marchent ; moteur libre ; données de draft | Pas d'IA experte ni explicable ; draft par imitation | 1 à 4 |
| Autres jeux de cartes | Dockhorn et Mostaghim (2019) ; Kowalski et Miernik (2020, 2023) ; García-Sánchez et al. (2016) ; Chen et al. (2018) ; Bjørke et Fludal (2017) | Bancs d'essai ; recherche + évaluation ; decks optimisés contre un méta | Jeux plus simples ; adversaire = IA du simulateur | 2, 3, 5 |
| Information imparfaite | Zinkevich et al. (2007) ; Moravčík et al. (2017) ; Brown et Sandholm (2018, 2019) ; Brown et al. (2020) ; Schmid et al. (2023) ; Cowling, Powley et Whitehouse (2012) ; Silver et al. (2018) ; Schrittwieser et al. (2020) | Stratégies peu exploitables ; croyances publiques | Règles fixes ; calcul énorme ; pas d'explication | 4, 6 |
| Théorie des joueurs | Flores (1999) ; Weissman (via WotC, 2014a) ; Karsten (2017, 2022) ; Chapin (2010) | Langage commun ; calculs de mana exacts | Concepts non définis ni prouvés, sauf Karsten | 1 (Karsten), 2 (beatdown, tempo), 3 (avantage de cartes) |
| Statistiques des jeux | Elo (1978) ; Bradley et Terry (1952) ; Herbrich et al. (2007) ; 17Lands ; Glasserman (2004) | Classements ; données de masse ; comparaisons efficaces | Transitivité supposée ; biais de sélection et de confusion | 5 (méta), méthode |
| Systèmes généraux et économie | Love et al. (2006) ; Genesereth et al. (2005) ; Thielscher (2010) ; Piette et al. (2020) ; Adams et Dormans (2012) | Règles séparées du raisonnement ; jeu comme réseau de flux | Magic non décrit ; pas de prix ni d'explication | 1 (flux), 6 (règles variables) |

---

### 1.9 Où se place ce guide

Aucun de ces domaines ne parle à la fois au chercheur et au joueur. Les preuves de complexité disent ce qui est impossible, pas ce qui est faisable. Les IA de poker jouent très bien, mais ne savent pas dire pourquoi. Les concepts des joueurs s'expliquent bien, mais ne se prouvent pas. Les statistiques mesurent beaucoup, mais confondent souvent association et cause. Le guide essaie de tenir les deux bouts, avec cinq choix.

1. **Des modèles locaux prouvés.** Plutôt qu'une théorie de tout Magic, impossible (1.1), le guide donne des modèles petits et exacts : la loi hypergéométrique pour la pioche, l'arrêt optimal pour le mulligan, les lois de Lanchester pour le combat. Chacun est valide sur une famille de positions, et on sait laquelle.
2. **Des hypothèses explicites.** Chaque modèle écrit ce qu'il suppose : un adversaire qui ne joue pas, une utilité égale à la probabilité de gagner la partie, une main tirée au hasard. Quand une hypothèse tombe, on sait quel modèle ne s'applique plus. C'est ce qui manque aux concepts des joueurs (1.5).
3. **Une échelle de complexité.** Les modèles sont rangés du plus simple au plus riche : le solitaire (niveau 1), la course (2), l'interaction visible (3), l'information cachée (4), le méta (5), le jeu complet (6). Les travaux de ce chapitre se placent sur cette échelle (tableau 1.8). On voit ainsi ce qui manque entre « une pioche » et « une machine de Turing ».
4. **Des mesures appariées et honnêtes.** Chaque prédiction est mesurée avec les mêmes mélanges et les mêmes adversaires (nombres aléatoires communs), avec un intervalle de confiance, et en distinguant association et cause. C'est ce qui manque aux taux de victoire publics (1.6) et aux decks évolués (1.3).
5. **Un pont entre le joueur et la science.** Chaque concept de joueur reçoit son nom scientifique, sa définition et sa preuve, ou l'aveu qu'il n'en a pas. Le tempo devient un prix fictif, le rôle de beatdown une comparaison d'horloges, le bluff une question de valeur de l'information.

Le guide n'invente pas de nouvelle IA pour battre les champions. Il fait autre chose : il rend lisible ce qu'une bonne décision calcule, pour qu'un joueur, ou un programme, puisse la refaire et la justifier.

---

## Références du chapitre

Complexité :
- Churchill, A., Biderman, S., & Herrick, A. (2019). *Magic: The Gathering is Turing complete*. arXiv:1904.09828.
- Biderman, S. (2020). *Magic: the Gathering is as hard as arithmetic*. arXiv:2003.05119.
- Chatterjee, K., & Ibsen-Jensen, R. (2016). *The complexity of deciding legality of a single step of Magic: The Gathering*. ECAI 2016, Frontiers in Artificial Intelligence and Applications 285, 1432–1439. IOS Press. DOI 10.3233/978-1-61499-672-9-1432.

IA pour Magic :
- Ward, C. D., & Cowling, P. I. (2009). *Monte Carlo search applied to card selection in Magic: The Gathering*. IEEE Symposium on Computational Intelligence and Games (CIG 2009), 9–16. DOI 10.1109/CIG.2009.5286501.
- Cowling, P. I., Ward, C. D., & Powley, E. J. (2012). *Ensemble determinization in Monte Carlo tree search for the imperfect information card game Magic: The Gathering*. IEEE Transactions on Computational Intelligence and AI in Games 4(4), 241–257.
- Ward, H. N., Brooks, D. J., Troha, D., Mills, B., & Khakhalin, A. S. (2021). *AI solutions for drafting in Magic: the Gathering*. IEEE Conference on Games (CoG 2021). DOI 10.1109/CoG52621.2021.9619100. arXiv:2009.00655.
- Bertram, T., Fürnkranz, J., & Müller, M. (2024). *Learning with generalised card representations for « Magic: The Gathering »*. IEEE Conference on Games (CoG 2024). arXiv:2407.05879.
- Forge (projet open source). *Forge: an unofficial rules engine for Magic: The Gathering*. https://github.com/Card-Forge/forge. Voir la page « AI » du wiki.
- 17Lands. Statistiques publiques de draft sur MTG Arena (GIH WR, OH WR, IWD). https://www.17lands.com

Autres jeux de cartes à collectionner :
- Dockhorn, A., & Mostaghim, S. (2019). *Introducing the Hearthstone-AI Competition*. arXiv:1906.04238.
- Kowalski, J., & Miernik, R. (2020). *Evolutionary approach to collectible card game arena deckbuilding using active genes*. IEEE Congress on Evolutionary Computation (CEC 2020). arXiv:2001.01326.
- Kowalski, J., & Miernik, R. (2023). *Summarizing strategy card game AI competition*. IEEE Conference on Games (CoG 2023), 1–8. DOI 10.1109/CoG57401.2023.10333181. arXiv:2305.11814.
- García-Sánchez, P., Tonda, A., Squillero, G., Mora, A., & Merelo, J. J. (2016). *Evolutionary deckbuilding in HearthStone*. IEEE Conference on Computational Intelligence and Games (CIG 2016), Santorin. DOI 10.1109/CIG.2016.7860426.
- Chen, Z., Amato, C., Nguyen, T.-H. D., Cooper, S., Sun, Y., & Seif El-Nasr, M. (2018). *Q-DeckRec: A fast deck recommendation system for collectible card games*. IEEE Conference on Computational Intelligence and Games (CIG 2018). DOI 10.1109/CIG.2018.8490446. arXiv:1806.09771.
- Bjørke, S. J., & Fludal, K. A. (2017). *Deckbuilding in Magic: The Gathering using a genetic algorithm*. Mémoire de master, NTNU (Norwegian University of Science and Technology). https://ntnuopen.ntnu.no/ntnu-xmlui/handle/11250/2462429
- Dockhorn, A., Schwensfeier, T., & Kruse, R. (2019). *Fuzzy multiset clustering for metagame analysis*. EUSFLAT 2019. Atlantis Press.
- Mora, A. M., et al. (2022). *Looking for archetypes: Applying game data mining to Hearthstone decks*. Entertainment Computing 43, 100498. DOI 10.1016/j.entcom.2022.100498.

Jeux à information imparfaite :
- Zinkevich, M., Johanson, M., Bowling, M., & Piccione, C. (2007). *Regret minimization in games with incomplete information*. NeurIPS 2007.
- Moravčík, M., Schmid, M., Burch, N., Lisý, V., Morrill, D., Bard, N., Davis, T., Waugh, K., Johanson, M., & Bowling, M. (2017). *DeepStack: Expert-level artificial intelligence in heads-up no-limit poker*. Science 356(6337), 508–513. DOI 10.1126/science.aam6960.
- Brown, N., & Sandholm, T. (2018). *Superhuman AI for heads-up no-limit poker: Libratus beats top professionals*. Science 359(6374), 418–424.
- Brown, N., & Sandholm, T. (2019). *Superhuman AI for multiplayer poker*. Science 365(6456), 885–890.
- Brown, N., Bakhtin, A., Lerer, A., & Gong, Q. (2020). *Combining deep reinforcement learning and search for imperfect-information games* (ReBeL). NeurIPS 2020.
- Schmid, M. et al. (2023). *Student of Games: A unified learning algorithm for both perfect and imperfect information games*. Science Advances 9(46).
- Cowling, P. I., Powley, E. J., & Whitehouse, D. (2012). *Information set Monte Carlo tree search*. IEEE Transactions on Computational Intelligence and AI in Games 4(2), 120–143.
- Silver, D., et al. (2018). *A general reinforcement learning algorithm that masters chess, shogi, and Go through self-play*. Science 362(6419), 1140–1144.
- Schrittwieser, J., Antonoglou, I., Hubert, T., et al. (2020). *Mastering Atari, Go, chess and shogi by planning with a learned model*. Nature 588(7839), 604–609. DOI 10.1038/s41586-020-03051-4.

Littérature de joueurs (non académique, citée comme précédent) :
- Flores, M. (1999). *Who's the Beatdown?* The Dojo. Repris et commenté sur StarCityGames.
- Wizards of the Coast (2014a). *Card Advantage*. Making Magic, magic.wizards.com, 10 février 2014. Attribue le terme « avantage de cartes » à Brian Weissman.
- Wizards of the Coast (2014b). *Tempo & Card Advantage: A Delicate Balance*. magic.wizards.com.
- Feldman, R. *Why We Need To Kill Tempo (And How to Replace It)*. StarCityGames.
- Karsten, F. (2017). *How Many Lands Do You Need to Consistently Hit Your Land Drops?* ChannelFireball, 30 mai 2017.
- Karsten, F. (2022). *How Many Sources Do You Need to Consistently Cast Your Spells? A 2022 Update*. TCGplayer / ChannelFireball. Vérifié par des copies et citations secondaires ; texte original non consulté.
- Chapin, P. (2010). *Next Level Magic*. Star City Games. Livre électronique ; rééditions en 2015 et 2018. Année de première édition non vérifiée sur source primaire.

Statistiques des jeux :
- Elo, A. E. (1978). *The Rating of Chessplayers, Past and Present*. Arco.
- Bradley, R. A., & Terry, M. E. (1952). *Rank analysis of incomplete block designs: I. The method of paired comparisons*. Biometrika 39(3/4), 324–345.
- Herbrich, R., Minka, T., & Graepel, T. (2007). *TrueSkill(TM): A Bayesian skill rating system*. Advances in Neural Information Processing Systems 19 (NIPS 2006), 569–576. MIT Press.
- Glasserman, P. (2004). *Monte Carlo Methods in Financial Engineering*. Springer. Voir les nombres aléatoires communs.
- Ramos, M. L. F. (2026). *Embarrassingly Causal: Causal use of associational data in Magic The Gathering drafts*. Prépublication, arXiv:2604.18314. Non évaluée par les pairs ; liste d'auteurs non entièrement vérifiée.

Systèmes généraux et économie de jeu :
- Genesereth, M., Love, N., & Pell, B. (2005). *General game playing: Overview of the AAAI competition*. AI Magazine 26(2), 62–72. DOI 10.1609/aimag.v26i2.1813.
- Love, N., Hinrichs, T., Haley, D., Schkufza, E., & Genesereth, M. (2006). *General Game Playing: Game Description Language Specification*. Rapport technique LG-2006-01, Stanford Logic Group.
- Thielscher, M. (2010). *A general game description language for incomplete information games*. AAAI 2010, 994–999.
- Piette, É., Soemers, D. J. N. J., Stephenson, M., Sironi, C. F., Winands, M. H. M., & Browne, C. (2020). *Ludii – The ludemic general game system*. ECAI 2020. arXiv:1905.05013.
- Adams, E., & Dormans, J. (2012). *Game Mechanics: Advanced Game Design*. New Riders.
