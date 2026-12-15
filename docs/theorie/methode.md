# Méthode : comment un principe devient théorie

## Les quatre natures d'énoncé

Chaque fiche dit de quelle nature est son énoncé. On ne les mélange pas.

| Nature | Ce que c'est | Comment on le vérifie |
|---|---|---|
| **Axiome de règle** | Vrai par les règles du jeu | On cite la règle (CR xxx.y) |
| **Définition** | Une convention : on nomme un objet | Elle n'est ni vraie ni fausse ; elle est utile ou non |
| **Théorème** | Une conséquence logique des axiomes et des définitions | Par une preuve, même courte |
| **Hypothèse** | Une affirmation sur le jeu réel, par exemple « Moonshadow est fort si… » | Par une mesure : elle peut être réfutée |

Une hypothèse prend l'un des **statuts** suivants : *à mesurer*, *mesurée* (avec la valeur, l'intervalle de confiance et les versions), *raffinée* (son domaine de validité a été corrigé) ou *réfutée*. Une hypothèse réfutée reste écrite, avec la raison du rejet.

## Modèle de fiche

```markdown
### <numéro> <titre>

**Nature :** axiome de règle | définition | théorème | hypothèse
**Énoncé (joueur) :** une ou deux phrases, dans les mots d'un joueur.
**Modèle local :** les variables, la formule et sa justification.
**Domaine de validité :** les hypothèses du modèle et les cas où il cesse d'être vrai.
**Prédiction testable :** ce qu'on doit observer si l'énoncé est juste (hypothèses seulement).
**Protocole :** l'outil, le nombre de parties, les graines, les versions de politique, de moteur et d'IR.
**Statut :** à mesurer | mesurée → [mesures/<fichier>](mesures/) | raffinée | réfutée (pourquoi).
**Dans le code :** le module ou la primitive IR qui calcule le modèle.
**Liens :** les concepts parents et enfants dans la carte.
```

## Règles de rigueur

1. **Aucun chiffre mesuré n'est écrit à la main.** Les résultats sont générés dans [`mesures/`](mesures/) par les outils du chapitre 24, et les fiches y renvoient.
2. **Chaque mesure dit sous quelle politique elle a été obtenue.** Une valeur $W$ ou un taux de victoire dépend des agents ; on écrit « sous $\pi_k$ ».
3. **On cherche l'effet causal, pas la corrélation.** Un argument est classé par l'effet qu'a l'intervention sur ce seul facteur, mesuré par des contrefactuels appariés, et non par sa corrélation avec la victoire (Pearl, 2009).
4. **On réduit la variance avant d'augmenter le nombre de parties.** Les mesures utilisent des nombres aléatoires communs (Glasserman, 2004). Les intervalles de confiance se calculent par bootstrap (Efron, 1979).
5. **Une prédiction de probabilité est jugée par une règle de score propre.** On utilise la log-loss et le score de Brier (Brier, 1950 ; Gneiting et Raftery, 2007), avec des courbes de calibration.
6. **Tout est lu dans l'IR du moteur.** Un modèle ne dépend jamais d'un nom de carte ; les cartes de référence ne servent qu'aux tests.

## Références

La liste complète, triée par auteur, est dans [bibliographie.md](bibliographie.md). Chaque chapitre liste aussi ses propres références à la fin.

Théorie des jeux et prise de décision :
- Kuhn, H. W. (1953). *Extensive games and the problem of information*. In Contributions to the Theory of Games II, Annals of Mathematics Studies 28, 193–216.
- Shapley, L. S. (1953). *Stochastic games*. PNAS 39(10), 1095–1100.
- Shapley, L. S. (1953). *A value for n-person games*. In Contributions to the Theory of Games II, 307–317.
- Howard, R. A. (1966). *Information value theory*. IEEE Transactions on Systems Science and Cybernetics 2(1), 22–26.
- Hansen, E. A., Bernstein, D. S., & Zilberstein, S. (2004). *Dynamic programming for partially observable stochastic games*. AAAI 2004.
- Zinkevich, M., Johanson, M., Bowling, M., & Piccione, C. (2007). *Regret minimization in games with incomplete information*. NeurIPS 2007.
- Brown, N., Bakhtin, A., Lerer, A., & Gong, Q. (2020). *Combining deep reinforcement learning and search for imperfect-information games* (ReBeL). NeurIPS 2020.
- Schmid, M. et al. (2023). *Student of Games: A unified learning algorithm for both perfect and imperfect information games*. Science Advances 9(46).

Recherche, planification et apprentissage :
- Hart, P. E., Nilsson, N. J., & Raphael, B. (1968). *A formal basis for the heuristic determination of minimum cost paths*. IEEE Transactions on Systems Science and Cybernetics 4(2), 100–107.
- Bellman, R. (1957). *Dynamic Programming*. Princeton University Press.
- Sutton, R. S., & Barto, A. G. (2018). *Reinforcement Learning: An Introduction* (2nd ed.). MIT Press.
- Cowling, P. I., Powley, E. J., & Whitehouse, D. (2012). *Information set Monte Carlo tree search*. IEEE Transactions on Computational Intelligence and AI in Games 4(2), 120–143.
- Silver, D. et al. (2018). *A general reinforcement learning algorithm that masters chess, shogi, and Go through self-play*. Science 362(6419), 1140–1144.

Représentation de l'état et des règles :
- Boutilier, C., Dearden, R., & Goldszmidt, M. (2000). *Stochastic dynamic programming with factored representations*. Artificial Intelligence 121(1–2), 49–107.
- Diuk, C., Cohen, A., & Littman, M. L. (2008). *An object-oriented representation for efficient reinforcement learning*. ICML 2008.
- Reiter, R. (1980). *A logic for default reasoning*. Artificial Intelligence 13(1–2), 81–132. DOI 10.1016/0004-3702(80)90014-4.
- Cardelli, L., & Wegner, P. (1985). *On understanding types, data abstraction, and polymorphism*. ACM Computing Surveys 17(4), 471–523.
- Paton, N. W., & Díaz, O. (1999). *Active database systems*. ACM Computing Surveys 31(1), 63–103.
- Forgy, C. L. (1982). *Rete: A fast algorithm for the many pattern/many object pattern match problem*. Artificial Intelligence 19(1), 17–37.
- Fisher, R. A. (1922). *On the mathematical foundations of theoretical statistics*. Philosophical Transactions of the Royal Society A 222, 309–368.

Description formelle des jeux :
- Thielscher, M. (2010). *A general game description language for incomplete information games*. AAAI 2010, 994–999.
- Piette, É., Soemers, D. J. N. J., Stephenson, M., Sironi, C. F., Winands, M. H. M., & Browne, C. (2020). *Ludii – The ludemic general game system*. ECAI 2020. arXiv:1905.05013.
- Stiegler, A., Dahal, K., Maucher, J., & Livingstone, D. (2017). *Symbolic reasoning for Hearthstone*. IEEE Transactions on Games 10(2), 113–127.

Économie interne des jeux :
- Dormans, J. (2011). *Simulating mechanics to study emergence in games*. AIIDE 2011 Workshop.
- Adams, E., & Dormans, J. (2012). *Game Mechanics: Advanced Game Design*. New Riders.

Jeux résolus par l'IA (comparaison) :
- Silver, D., et al. (2016). *Mastering the game of Go with deep neural networks and tree search*. Nature 529, 484–489.
- Brown, N., & Sandholm, T. (2018). *Superhuman AI for heads-up no-limit poker: Libratus beats top professionals*. Science 359(6374), 418–424.
- Brown, N., & Sandholm, T. (2019). *Superhuman AI for multiplayer poker*. Science 365(6456), 885–890.

Le jeu et ses joueurs :
- Suits, B. (1978). *The Grasshopper: Games, Life and Utopia*. University of Toronto Press.
- Fehr, E., & Schmidt, K. M. (1999). *A theory of fairness, competition, and cooperation*. Quarterly Journal of Economics 114(3), 817–868.
- Wizards of the Coast (2025). *Introducing Commander Brackets Beta*. magic.wizards.com.
- Wizards of the Coast. *Magic: The Gathering Tournament Rules* (MTR). Points de match et nulles convenues.
- Rosewater, M. (2002). *Timmy, Johnny, and Spike*. Making Magic, magic.wizards.com. Mis à jour en 2013.

Règles modifiables et méta :
- Suber, P. (1990). *The Paradox of Self-Amendment: A Study of Logic, Law, Omnipotence, and Change*. Peter Lang. Nomic en annexe 3 ; le jeu paraît d'abord dans la chronique « Metamagical Themas » de D. Hofstadter, Scientific American, juin 1982.
- HSReplay (2020). *Game Theory and Deck Choice*. articles.hsreplay.net.
- Ramos, A. F., & Soria, T. (2026). *From Rules to Nash Equilibria: A Lean 4 Case Study in Game-Theoretic Analysis of a Competitive Trading Card Game*. arXiv:2607.08692. Non évaluée par les pairs.

Contrôle optimal et prix fictifs :
- Milgrom, P., & Segal, I. (2002). *Envelope theorems for arbitrary choice sets*. Econometrica 70(2), 583–601.
- Dorfman, R. (1969). *An economic interpretation of optimal control theory*. American Economic Review 59(5), 817–831.

Ressources, stocks et variables exogènes :
- Leontief, W. (1936). *Quantitative input and output relations in the economic systems of the United States*. The Review of Economic Statistics 18(3), 105–125.
- Miller, R. E., & Blair, P. D. (2009). *Input-Output Analysis: Foundations and Extensions* (2e éd.). Cambridge University Press.
- Sterman, J. D. (2000). *Business Dynamics: Systems Thinking and Modeling for a Complex World*. McGraw-Hill.
- Nahmias, S. (1982). *Perishable inventory theory: A review*. Operations Research 30(4), 680–708.

Modèles de flux et de ressources :
- Petri, C. A. (1962). *Kommunikation mit Automaten*. Thèse, Universität Bonn.
- Jensen, K. (1997). *Coloured Petri Nets: Basic Concepts, Analysis Methods and Practical Use*. Springer.
- Araújo, M., & Roque, L. (2009). *Modeling games with Petri nets*. DiGRA 2009.
- Murata, T. (1989). *Petri nets: Properties, analysis and applications*. Proceedings of the IEEE 77(4), 541–580.
- Li, L., Walsh, T. J., & Littman, M. L. (2006). *Towards a unified theory of state abstraction for MDPs*. International Symposium on Artificial Intelligence and Mathematics (ISAIM 2006).
- McCarthy, J., & Hayes, P. J. (1969). *Some philosophical problems from the standpoint of artificial intelligence*. In B. Meltzer & D. Michie (éd.), Machine Intelligence 4, 463–502. Edinburgh University Press.
- Aho, A. V., Lam, M. S., Sethi, R., & Ullman, J. D. (2006). *Compilers: Principles, Techniques, and Tools* (2e éd.). Addison-Wesley.
- Luenberger, D. G., & Ye, Y. (2008). *Linear and Nonlinear Programming* (3rd ed.). Springer. Voir la dualité et les prix fictifs.

Probabilités et statistiques :
- Feller, W. (1968). *An Introduction to Probability Theory and Its Applications*, Vol. 1 (3rd ed.). Wiley. Voir la loi hypergéométrique et le collectionneur de coupons.
- Ferrante, M., & Frigo, N. (2012). *A note on the coupon-collector's problem with multiple arrivals and the random sampling*. arXiv:1209.2667.
- Fu, M. C. (2006). *Gradient estimation*. Dans S. G. Henderson & B. L. Nelson (dir.), *Handbooks in Operations Research and Management Science*, vol. 13 : *Simulation*. Elsevier.
- Kemeny, J. G., & Snell, J. L. (1960). *Finite Markov Chains*. Van Nostrand.
- Hall, P. (1935). *On representatives of subsets*. Journal of the London Mathematical Society 10(1), 26–30.
- Allis, L. V. (1988). *A knowledge-based approach of Connect-Four*. Mémoire de master, Vrije Universiteit Amsterdam.
- Lieberman, M. B., & Montgomery, D. B. (1988). *First-mover advantages*. Strategic Management Journal 9(S1), 41–58.
- von Neumann, J., & Morgenstern, O. (1944). *Theory of Games and Economic Behavior*. Princeton University Press.
- Knuth, D. E. (1997). *The Art of Computer Programming*, vol. 1 (3e éd.). Addison-Wesley.
- von Stackelberg, H. (1934). *Marktform und Gleichgewicht*. Springer.
- Karamata, J. (1932). *Sur une inégalité relative aux fonctions convexes*. Publications mathématiques de l'Université de Belgrade 1, 145–148.
- Marshall, A. W., Olkin, I., & Arnold, B. C. (2011). *Inequalities: Theory of Majorization and Its Applications* (2e éd.). Springer.
- Ross, S. M. (1996). *Stochastic Processes* (2e éd.). Wiley.
- Efron, B. (1979). *Bootstrap methods: Another look at the jackknife*. Annals of Statistics 7(1), 1–26.
- Glasserman, P. (2004). *Monte Carlo Methods in Financial Engineering*. Springer. Voir les nombres aléatoires communs.
- Brier, G. W. (1950). *Verification of forecasts expressed in terms of probability*. Monthly Weather Review 78(1), 1–3.
- Gneiting, T., & Raftery, A. E. (2007). *Strictly proper scoring rules, prediction, and estimation*. JASA 102(477), 359–378.
- Pearl, J. (2009). *Causality* (2nd ed.). Cambridge University Press.
- Lundberg, S. M., & Lee, S.-I. (2017). *A unified approach to interpreting model predictions*. NeurIPS 2017.

Magic :
- Cowling, P. I., Ward, C. D., & Powley, E. J. (2012). *Ensemble determinization in Monte Carlo tree search for the imperfect information card game Magic: The Gathering*. IEEE Transactions on Computational Intelligence and AI in Games 4(4), 241–257.
- Churchill, A., Biderman, S., & Herrick, A. (2019). *Magic: The Gathering is Turing complete*. arXiv:1904.09828.
- Wizards of the Coast. *Magic: The Gathering Comprehensive Rules* (CR). Les numéros de règle cités renvoient à la version en vigueur.

Littérature de joueurs (non académique, citée comme précédent) :
- Wizards of the Coast (2014). *Tempo & Card Advantage: A Delicate Balance*. magic.wizards.com.
- Feldman, R. *Why We Need To Kill Tempo (And How to Replace It)*. StarCityGames.
- Karsten, F. *An Introduction to the Hypergeometric Distribution* et ses articles sur le nombre de terrains et de sources de couleur. ChannelFireball / TCGplayer.
