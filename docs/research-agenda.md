# Research agenda: Magic: The Gathering as a science of game AI

Thirteen questions DeepDeck wants to answer. Each one is stated as a precise problem, with its measure, a pass
threshold and the closest literature, so a result can be checked and compared. Status says what exists in
the repositories today.

## Why Magic

Magic is an unusually hard test bed for game AI:

- Imperfect information: hidden hands and libraries.
- Chance: draws and shuffles.
- An adversary with instant-speed responses.
- More than 27,000 distinct cards whose rules come as text.
- Rules that are Turing complete: Churchill, Biderman and Herrick (2019) built a position that runs a
  universal Turing machine, so no algorithm predicts the outcome of every position.

Poker, Go and Stratego each have one or two of these properties; Magic has all of them. Published work on
Magic is thin. The main academic line is Ward and Cowling (2009) and Cowling, Ward and Powley (2012), with
determinized MCTS on a reduced card pool. The best general methods for this family of games come from
elsewhere: ISMCTS (Cowling, Powley and Whitehouse, 2012), ReBeL (Brown et al., 2020), DeepNash (Perolat et
al., 2022) and Student of Games (Schmid et al., 2023).

## What DeepDeck brings

- **An open rules engine whose cards compile to a structured IR.** Costs, effects, conditions and triggers
  come from the Oracle text. 2,942 of the 3,531 cards in an external puzzle set are fully supported
  (DeepDeckEngine PR #204).
- **Sessions that start from a position:** zones, library order, tapped state, counters, attachments and
  combat state (DeepDeckEngine PR #204). This gives fixed, replayable test positions.
- **The effect graph, and its v2: an executable Petri net read from the IR** (`docs/card-effect-graph.md`,
  PR #220).
  - Resources are places, card effects are transitions, and a phase net drives the turn.
  - Reset and transfer arcs model temporary resources: the mana pool, cleanup and the untap step.
  - Rule parameters such as land drops and the hand limit are places.
  - The game ends through `Alive`/`Victory` tokens. Losses are thresholds on counters that only grow, so
    delete relaxations stay admissible.
- **A relaxed heuristic h over the net** (hmax, FF-style). It runs in 3.75 ms median on real game states,
  against 160 ms for an Engine decision step over HTTP.
- **A paired-deal bench** (`scripts/science_bench.py`).
  - Games are deterministic per seed, and each deal is played with the agents in both seats, so luck cancels.
  - Shadow agents compare two policies on the same states.
- **A programmatic reference agent** that explains every choice (`src/deepdeck_examples/forge_reference.py`).

Conventions for every question below:

- A win rate comes with its Wilson 95% interval (Wilson, 1927) over paired deals.
- A claim of "better" means the lower bound of that interval is above 50%.
- Benchmarks start at 10 deals per pair and grow only when the effect needs it.

## The questions

### Q1. Can we solve puzzles automatically?

- **Problem.** A position s with full information and a goal G (usually `Victory(me)` this turn). Decide
  whether some sequence of our actions reaches G against every legal reply within horizon T, and return the
  sequence.
  - With no opponent choices, this is a planning problem: A* over cloned Engine states, with the Petri-net
    h as heuristic.
  - With opponent choices, it is an AND/OR search: AO* or proof-number search (Allis, 1994).
- **Measure.**
  - Share of the expressible, fully supported puzzles of an external puzzle set solved within a node budget: 38 today, plus 88
    more puzzles that each miss one card.
  - Nodes and time per solved puzzle.
  - The h gap: h compared with the true remaining action count on solved puzzles.
- **Threshold.** All 38 solved. The h gap measured on every solved puzzle (this also settles Q2's
  "learned h" question).
- **Literature.**
  - Delete-relaxation heuristics: Bonet and Geffner (2001), Hoffmann and Nebel (2001).
  - The state-equation (LP) heuristic: Bonet (2013); Pommerening et al. (2014).
- **Status.** Engine positions and the net with h exist. The puzzle reader (kept local) and the solver are next.

### Q2. Can we find the optimal move?

- **Problem.** In a two-player, zero-sum, imperfect-information stochastic game, "optimal" means a Nash
  equilibrium policy, which is out of reach for the whole game. We split the decision:
  - **Exactly solvable subgames.** Combat assignment given the board, lethal this turn, mana sequencing,
    storm chains and mulligans. Each has a closed form or a bounded search.
  - **The rest.** A search over chance and opponent nodes (expectimax/AO*, ISMCTS with determinization),
    cut at a horizon and valued by an estimate (see Q4).
- **Measure.**
  - **Regret on a position bank.** The value lost by the agent's move against the move of a deep reference
    search, on labelled positions built from known concepts (hold blockers because you have lethal; go off
    with storm when the opponent is tapped out). Each comes with a written rationale.
  - **Agreement rate** with the reference move.
- **Threshold.** Zero regret on the exactly solvable subgames. Regret falls as the search budget grows on
  the rest.
- **Literature.** ISMCTS (Cowling, Powley and Whitehouse, 2012); ReBeL (Brown et al., 2020); Student of Games
  (Schmid et al., 2023); expectimax pruning, Star1/Star2 (Ballard, 1983).
- **Status.** Exact combat planning is in the agent (`combat_game.py`, `combat_plan.py`); combat as net
  resources is in progress. There is no position bank yet.

### Q3. Can we value a card within a metagame?

- **Problem.** A metagame is a distribution p over opposing decks. A card c in deck D has value

  v(c) = Σ_j p_j · [WR(D, j) − WR(D − c + r, j)]

  where r is the best replacement. The value depends on the pilot, so it is always reported with the agent
  that produced it.
- **Measure.**
  - v(c) with its interval, on paired deals.
  - Rank correlation (Spearman) with expert card ratings, and with public play data where it exists.
- **Threshold.** The top and bottom cards of a decklist are separated: their intervals do not overlap.
- **Literature.** Marginal and Shapley values (Shapley, 1953). Card ratings from play data, such as
  games-in-hand win rate in community draft statistics.
- **Status.** Equity and zone values exist inside the agent (`equity.py`). There is no simulation-based
  card valuation yet.

### Q4. Can we estimate who will win?

- **Problem.** Learn P(win | observable state) and calibrate it.
- **Measure.**
  - Brier score (Brier, 1950) and log loss, by turn.
  - Reliability diagram.
  - Baselines: life totals; board power; the race model already in the agent (`race_equity`).
- **Threshold.** Beats the life-total baseline on Brier score at every turn, with good calibration (the
  points of the reliability diagram close to the diagonal).
- **Literature.** Value networks (Silver et al., 2016); win-probability models in sports analytics.
- **Status.** A race-based estimate exists. There is no calibrated model and no evaluation yet. The bench's
  game records give the labels.

### Q5. Can we find infinite combos?

- **Problem.** In the Petri net of a decklist, find sets of transitions whose cycle has a net effect ≥ 0 on
  every consumed resource and > 0 on a winning resource (damage, life lost, cards milled, tokens): a
  T-invariant with gain, an unbounded net. A shortcut (repeat n times) then turns the cycle into a win when
  an outlet exists.
- **Measure.** Precision and recall against a curated combo database (community databases such as Commander
  Spellbook), restricted to fully supported cards.
- **Threshold.** Recall high enough to be useful, with every reported combo checked in the Engine by
  replaying the loop.
- **Literature.** Karp and Miller (1969) coverability trees; T-invariants (Murata, 1989).
- **Status.** Loop and spell-loop detection exist on the v1 graph (`effect_graph/loops.py`,
  `spell_loops.py`). The net-based detection and the evaluation are next.

### Q6. Can we place a Commander deck in the right bracket?

- **Problem.** An ordinal classification of a 100-card deck into Wizards of the Coast's Commander Brackets
  (2025), from measurable features:
  - the distribution of the earliest win turn (goldfish and with interaction);
  - infinite combos (Q5) and how fast they assemble;
  - "Game Changer" cards;
  - mass land denial and extra turns;
  - tutor density.
- **Measure.** Accuracy and mean absolute bracket error on decks labelled by their owners; agreement with
  rule-based placement.
- **Threshold.** Mean absolute error below one bracket, and each placement explained by the features that
  drove it.
- **Literature.** Ordinal regression; the bracket rules themselves.
- **Status.** Earliest-win-turn analysis exists for 60-card decks (`effect_graph/lines.py`, `cast_report.py`).
  Commander-specific features and labels are missing.

### Q7. Can we build an agent stronger than established Magic AIs?

- **Problem.** Established rule-based Magic AIs run on their own engines, so a fair comparison needs a
  common ground. There are two ways:
  - **(a) Puzzles.** Both AIs play the same puzzle positions (Q1); compare solve rates.
  - **(b) Full games through a bridge.** The other AI drives one seat through the Engine's agent protocol.
  Until then, the in-engine proxy is our rule-based reference agent (`ForgeReferenceAgent`).
- **Measure.** Puzzle solve rate; paired-deal win rate on a panel of decks.
- **Threshold.** A higher solve rate on the shared puzzle set, and a win-rate lower bound above 50% on the
  panel.
- **Status.** The bench, the reference agent and the puzzle positions exist. The bridge does not.

### Q8. Can we suggest improvements to a deck?

- **Problem.** A local search over decklists: swaps of ±1 copy, ranked by the win-rate change against the
  metagame. Simulation budget is the limit, so this is best-arm identification, for example successive
  halving (Karnin, Koren and Somekh, 2013), over the candidate swaps.
- **Measure.** Win-rate change of the suggested list against the original, out of sample, on fresh deals.
- **Threshold.** The suggested list's lower bound is above the original's point estimate.
- **Literature.** Evolutionary deckbuilding in Hearthstone (García-Sánchez et al., 2016).
- **Status.** Structural hints exist (graph analysis, cuts, locks). The simulation-driven search is in the
  backlog.

### Q9. Can we draft?

- **Problem.** A sequential decision under uncertainty: at each pick, choose a card to maximize the expected
  win rate of the final deck. Hidden information comes from the other drafters' picks.
- **Measure.**
  - Pick agreement with strong human drafters (public data).
  - Win rate of the drafted decks in simulated games against decks drafted by baselines.
- **Literature.** Ward et al. (2021), AI solutions for drafting in Magic.
- **Status.** Not started. It needs a draft environment and Limited card pools.

### Q10. Can we optimize a deck for the metagame?

- **Problem.** Empirical game-theoretic analysis (Wellman, 2006).
  - Estimate the matchup matrix M(i, j) by simulation.
  - The metagame is a mixed strategy p.
  - The best response is argmax_d Σ_j p_j · M(d, j).
  - The metagame's equilibrium is the Nash equilibrium of the symmetric zero-sum deck-choice game.
- **Measure.**
  - The best response's expected win rate, with intervals propagated from M.
  - Exploitability of a given metagame: how much the best response gains against it.
- **Threshold.** A best response that beats the metagame average out of sample.
- **Status.** Matchup reports exist (`effect_graph/matchup_report.py`, `docs/science-matchups.md`). The matrix
  estimation and the equilibrium solve are next.

### Q11. Can we apply the strategy to Commander?

- **Problem.** Four-player free-for-all is an n-player, general-sum stochastic game.
  - Two-player equilibrium guarantees no longer hold.
  - Kingmaking, threat assessment and politics appear.
  - The `Alive`/`Victory` token design already generalizes the end of the game to n players.
- **Method.** Search rules for n players: max-n and paranoid (Sturtevant and Korf, 2000).
- **Measure.** Win share in 4-player pods against reference agents (25% is parity), by seat and bracket.
- **Threshold.** A win-share lower bound above 25%.
- **Status.** The net models n players. Agents and the bench are two-player only.

### Q12. Can we find synergies?

- **Problem.** Two definitions, checked against each other:
  - **Structural.** In the net, a producer→consumer path between two cards; a resource one card makes and
    the other needs.
  - **Statistical.** The interaction effect on win rate:

    syn(a, b) = WR(a, b) − WR(a) − WR(b) + WR(∅)

    Higher orders use the Shapley interaction index (Grabisch and Roubens, 1999).
- **Measure.** The share of structural synergies confirmed statistically, and the statistical ones the
  structure missed.
- **Threshold.** Most structural synergies of a test decklist confirmed with intervals.
- **Status.** Structural synergies exist in the v1 graph analysis (`effect_graph/analysis.py`,
  `docs/science-synergy-research.md`). The statistical check is next.

### Q13. Can we identify the biggest threats to our deck?

- **Problem.** For a deck D and a metagame, the threat of card c is the drop in D's win rate when c is in
  the opposing deck:

  t(c) = WR(D, j) − WR(D, j + c)

  Structurally, the cards that cut D's winning lines in the net are minimum cuts of its resource paths.
- **Measure.** Rank agreement between structural cuts and simulated t(c).
- **Threshold.** The top structural threats include the top simulated ones.
- **Status.** Line cuts and locks exist (`effect_graph/cuts.py`, `locks.py`). The simulated check is next.

## Dependencies

- **Q1 → Q2 → Q7.** Solving puzzles gives the search; the search gives the reference move and the
  agent.
- **Q4** gives the value used where the search stops in Q2.
- **Q3, Q8, Q10, Q12 and Q13** are the same machinery: paired simulation with intervals over decklist
  changes. They differ only in what is changed and what is compared.
- **Q5 and Q6.** Q5 feeds Q6.
- **Q9 and Q11** need new environments: drafting and four-player games.

## References

- Allis, L. V. (1994). Searching for solutions in games and artificial intelligence. PhD thesis.
- Ballard, B. W. (1983). The *-minimax search procedure for trees containing chance nodes. Artificial Intelligence.
- Bonet, B. (2013). An admissible heuristic for SAS+ planning obtained from the state equation. IJCAI.
- Bonet, B., and Geffner, H. (2001). Planning as heuristic search. Artificial Intelligence.
- Brier, G. W. (1950). Verification of forecasts expressed in terms of probability. Monthly Weather Review.
- Brown, N., et al. (2020). Combining deep reinforcement learning and search for imperfect-information games
  (ReBeL). NeurIPS.
- Churchill, A., Biderman, S., and Herrick, A. (2019). Magic: The Gathering is Turing complete. arXiv.
- Cowling, P. I., Powley, E. J., and Whitehouse, D. (2012). Information set Monte Carlo tree search. IEEE
  TCIAIG.
- Cowling, P. I., Ward, C. D., and Powley, E. J. (2012). Ensemble determinization in Monte Carlo tree search
  for the imperfect information card game Magic: The Gathering. IEEE TCIAIG.
- García-Sánchez, P., et al. (2016). Evolutionary deckbuilding in Hearthstone. IEEE CIG.
- Grabisch, M., and Roubens, M. (1999). An axiomatic approach to the concept of interaction among players in
  cooperative games. International Journal of Game Theory.
- Hoffmann, J., and Nebel, B. (2001). The FF planning system. JAIR.
- Karnin, Z., Koren, T., and Somekh, O. (2013). Almost optimal exploration in multi-armed bandits. ICML.
- Karp, R. M., and Miller, R. E. (1969). Parallel program schemata. Journal of Computer and System Sciences.
- Murata, T. (1989). Petri nets: properties, analysis and applications. Proceedings of the IEEE.
- Perolat, J., et al. (2022). Mastering the game of Stratego with model-free multiagent reinforcement learning
  (DeepNash). Science.
- Pommerening, F., Röger, G., Helmert, M., and Bonet, B. (2014). LP-based heuristics for cost-optimal planning.
  ICAPS.
- Schmid, M., et al. (2023). Student of Games: a unified learning algorithm for both perfect and imperfect
  information games. Science Advances.
- Shapley, L. S. (1953). A value for n-person games. Contributions to the Theory of Games II.
- Silver, D., et al. (2016). Mastering the game of Go with deep neural networks and tree search. Nature.
- Sturtevant, N. R., and Korf, R. E. (2000). On pruning techniques for multi-player games. AAAI.
- Ward, C. D., and Cowling, P. I. (2009). Monte Carlo search applied to card selection in Magic: The Gathering.
  IEEE CIG.
- Ward, H. N., et al. (2021). AI solutions for drafting in Magic: the Gathering. IEEE CoG.
- Wellman, M. P. (2006). Methods for empirical game-theoretic analysis. AAAI.
- Wilson, E. B. (1927). Probable inference, the law of succession, and statistical inference. JASA.
