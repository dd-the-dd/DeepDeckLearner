# Playbook v3.2: the line with the best expected win share

Code: `src/deepdeck_examples/effect_graph/win_share.py` (the scale and the reading of a
position), `src/deepdeck_examples/effect_graph/scenarios.py` (my lines, weighed over the
opponent's scenarios), `src/deepdeck_examples/effect_graph/deck_lines.py` (what my deck's lines
are still worth), `src/deepdeck_examples/effect_graph/premove.py` (the plan) and
`src/deepdeck_examples/net_value.py` (the agent), with `src/deepdeck_examples/net_ahead.py` (its work
beside the decisions). Tests: `tests/test_effect_graph_win_share.py`,
`tests/test_effect_graph_deck_lines.py`, `tests/test_net_value.py`, `tests/test_net_ahead.py`.

Seat variant `playbook: "v3.2"` ("Playbook v3.2"; `playbook-v3.2` in local batches). Nothing
selects it by default, and the web app does not list it yet.

The agent chooses its move from the Petri net of the position. Every candidate line gets one
number, **probability × value**, on one signed scale: positive is my share of the win, negative
is the opponent's.

## Playbook v4: the same search, valued by who wins first

Seat variant `playbook: "v4"` (`playbook-v4` in local batches, `main-pilot-v4` in the science bench;
`FirstToWinAgent`), an experiment: nothing selects it and the web app does not list it. It plays the lines
out as v3.2 does and replaces the number at their end (`effect_graph/first_to_win.py`,
tests in `tests/test_effect_graph_first_to_win.py`):

- **value = my chance to win first - the opponent's**, turn by turn over 8 turns of each side; nobody: 0;
- both sides' threats, answers and mana go through the same count; the opponent's hidden cards are read as
  a deck like mine with an unknown hand, so an even position is worth about 0;
- a card in either hand, a land or a creature is worth what it changes in the race. v3.2's flat price for a
  card spent for nothing (`Potential.card_lost`) is gone, since the hand is already counted;
- a land that is or makes a creature is a threat once in play, not before: counted in hand, playing it
  would look like losing a threat;
- creatures still to come attack and block like the ones in play, from the turn they arrive.

Estimates it rests on: threats are independent, one creature blocks one attacker, a side stops attackers
only with creatures that survive or kill, and keeps them home for the whole race or not at all, and the
opponent's deck is not really mine. As in v3.2, Playbook v2 decides while a spell of the opponent's is on the stack.

## The scale

A player's **share of the win** is how far it has pushed the other player toward a loss, from 0
to 1 (capped):

| Route | Share | Example |
|---|---|---|
| damage | damage ÷ the defender's life | 10 damage on 20 life = 0.5; 12 on 10 life = 1 |
| poison | counters ÷ what is left to ten | 5 counters = 0.5 |
| library | cards out ÷ the library | 10 of 40 cards = 0.25 |

The **value** of a position is my share less the opponent's, in [-1, +1]. A game that is over is
worth exactly +1 or -1, whatever was dealt before: an attack that takes 90% of their life and
leaves me dead on the swing back is worth -1, not -0.1. That is what makes "do not die first"
come out of the score.

The routes are not written in the code. Each loss of a player is a `lose` transition of the net
with a threshold guard (`lifeLost >= startLife + lifeGained`, `poison >= 10`,
`libOut >= libSize`); the share on a route is the part of the gap to that threshold that was
closed since the position the decision is made in. A player's share is its best route (they are
not added). A route the net gains later is read the same way. A turn's own draw is nobody's
doing and counts in no share.

As an `Evaluator` (`components.EVALUATORS["win-share-v1"]`, not a default) the value is given as
P(win) = (1 + value) / 2.

## Only stable positions are valued

A line ends at the end of the second player's turn, after its cleanup: the stack is empty, combat
is resolved, the mana pools have emptied and "until end of turn" is over. The net walks there by
its own passes. So mana made and not used is worth nothing, a pump is worth the combat it changes,
and a line that keeps mana open is worth the answer it pays for, on the same scale as a line that
spends it. A line's `gain` is its value less the value of the position it started from.

A card I draw on the way counts as one unknown card: a reading never knows which one it is.

## What is still coming

Damage alone says nothing of a permanent that has not dealt any yet. Each side's share of the win
is therefore `1 - (1 - dealt) x (1 - coming)`: the damage dealt and what is still coming, as
independent ways to win, never above 1. `coming` combines the same way (then counts for half,
`Potential.weight`: damage dealt is certain, this is not):

- **The permanents in play, on both sides:** the impact `win.py` gives them, against the life the
  other side has left.
- **The lines of my deck:** the effect graph finds them once per list, before the game
  (`DeckLines.of_deck`). A line is worth its impact × the mean, over this turn and the next three,
  of the probability that it is assembled by then.

A combo's piece alone in play is not its payoff (Dark Depths without what copies it): it counts for what
it adds to the line's odds. Counted as won, it would leave nothing for any other play to add.

What a piece is worth is written nowhere: it is how much this drops without the piece. A creature
that a line needs beside its key card is not traded for a creature of the same size, and three
damage count for less when the deck wins sooner another way.

**The probabilities are exact.** My library is my list less what I have seen, so "the missing
pieces, and the lands that pay for them, are among the next n cards" is a multivariate
hypergeometric sum, with no sampling. A tutor in play (an activated ability, a Saga chapter) makes
the piece certain at the turn it finds it, while a copy is left. A tutor in hand or in the library
is another way to get the piece, at its own cost, while the library holds a copy.

Two kinds of line win without developing anything, so only their odds speak for them
(`effect_graph/line_combos.py`, read from the cards, never from their names):

- **One event frees every copy.** A spell that costs nothing once an opponent has searched their library
  (Archive Trap) is one line per number of copies cast that turn: a card that makes them search (Scheming
  Symmetry, Field of Ruin), the copies in hand, one more put on top of the library and drawn at once. A
  search the opponent makes on its own (a fetch land) is not in the odds; the net sees it when it happens.
- **A hand of lands put into play at once** (Manabond) after a spell that digs for lands (Treasure Hunt).
  Its impact is the mean over 400 shuffles of the list (always the same ones): the lands that enter, the
  different names in play, what the deck's own lands do with them.

The opponent's hidden cards are not in this term. What it may answer with is `Holdings`, the flat
probability over its unseen cards: a model of how it plays would replace that object and nothing
else.

`line_values=False` turns the term off: the damage alone, as in the examples of this page.

**How long is left** (`clock`). The impact of a permanent is three attacks (`win.CLOCK_HITS`) and the
odds of a line are averaged over four turns (`TURNS`), whatever the position. With `clock` on, a side
counts only the attacks it still makes before the other's board, unblocked, kills it (one at least,
three at most; the player whose turn it is attacks first), a line's odds stop at the same turn, and
both are read against the life left at the **end** of the line: damage dealt brings the rest of the win
closer instead of being discounted by it. The weight of one half stays a guess.

**Cards, mana and development** (`development`; on for Playbook v5, off by default for v3.2). Read from the
net's own tokens (`effect_graph/resources.py`), the same way for both sides, a deck with no winning line
found included. The next turns are played as a flow: a turn has the mana its sources make, and what it does
not spend is lost (unless a permanent keeps it, as Omnath, Locus of Mana does: the net says so with
`keep:side:symbol`, and the mana then adds up); a land or a mana artifact adds to every turn after; a card counts from the turn it is
played, a permanent in play for the whole time. One card played is worth 8 % of a win (`CARD`), a guess, not
a fit. Colours are left out, an X is 0, and every card played counts the same.

A card asks for more than mana, and the flow reads all of it: Force of Will takes a blue card of the hand with it,
Daze needs an Island in play and puts it back in the hand, Archive Trap waits for a search, delve for a graveyard.
The cards still to come are the library's own tokens.

A land is worth the mana the net says it makes from the turn it is played. One that leaves play to find a land is
worth the best land left for it to find, and one whose ability comes with a Saga's chapter makes its mana from that
chapter on. A land drop not used is lost with the turn, so keeping a land must be worth something by itself: a land
that costs another one (City of Traitors), a card that is also a spell, an attack that wins first.

**What does not last** has no worth of its own: floating mana, cards that may be played from exile until a set
time. It counts for what it can still do before its own deadline, with the mana there is until then, and nothing
after. A spell that only makes mana (a ritual) is not a card worth playing: it counts when its mana pays for a card.
A card exiled until the end of the next turn keeps its worth through that turn, with that turn's mana; the
same card "this turn only" is worth what the mana left can still cast. A permanent that keeps mana changes this through
the net's own `keep:side:symbol`.

A move that leaves nothing but cards spent is compared with keeping them on the same deals: the game goes on the same way
(`turn_tree.Depense`) until a spent card is missed, or until what the move did changes what another card can do: a
threshold, a cost, a target, the storm count. So the chance of the deal is not credited to the move. Mana left over costs nothing by
itself and forbids nothing: a ritual cast for the storm count of a lethal spell is the best line though its mana
is not used. When the follow-up depends on a draw, it weighs what the library holds (`TurnTree.espere`). Between equal
scores, the card is kept.

**The opening hand** is weighed on the same net (`net_mulligan.py`): once for the player who starts,
who has no first draw, and once for the other. Its first turn is played out on several orders of
the library, the turns after it are read from the tokens left, and a mulligan is taken when random hands of one card
fewer are clearly worth more. No rule names a land: a hand without one is worth little because its cards wait for
mana that the library gives late, and a deck that plays off its artifacts keeps such a hand.

## What I spend is not what they deal

Life I pay and cards I draw move my own loss thresholds. With `investment` on (the default) they are
not counted as the opponent's progress: a line's shares count from the position after its plays' own
costs (`WinShare.invested`), as a turn's own draw already did. The price is still there, where it
matters: the opponent's board and the swing back are read against the life that is left. A land of
mine that makes no mana but finds a land counts as that land's mana. Not covered: what I pay for an
answer inside a scenario still counts as their damage.

## Combat is read in two steps

Both are played out on the net, with the proof search's own building blocks
(`effect_graph/block_order.py`, `block_answers.py`):

1. **My attack against their best block.** Every block declaration the net allows is played to
   the end of combat (no block included).
2. **Their swing back against the blockers I kept.** On their turn they attack with everything
   they can, against my best block. The net untaps their permanents, leaves my attackers
   tapped, keeps a vigilant attacker untapped, removes the creatures that died: none of that is
   written in the agent.

"Best block" means best by this same value at the end of the second combat; among equal values
the defender keeps the most material. So an attack that does not kill has a cost (the attackers
are not there to block), a flier is chumped when that keeps the defender alive, and nobody puts
every blocker on a 1/1 while a 5/5 gets through. Where there are too many declarations to play
out, some of them are and the result says `bounded`: all the lines are read against the natural
blocks first, then, while there is time, against the first 8, 32 and 256 of the best-first order of
`block_order.py` (`width`). Lines are only ever compared at the same width.

The value is antisymmetric: read from the other seat, the same position is worth the opposite.

## Lines

On my turn a line is up to two plays (a cast, a land, an activation, each resolved), then,
while my declare-attackers step is still ahead, one attack declaration: so many creatures of
each kind, holding back included. On the opponent's turn a line is a pass or one of my moves
that the net allows there; when I declare blocks, the block is the one the reading above found.
Every move comes from the net's own move generator, with its mana.
A spell that must have a target and has none is no line and no answer (`PetriNet.aimless`, read from the
card's rules): one that counters a spell while the stack is empty, a removal with nothing it can hit. When
Playbook v2 wants such a spell for a target the net does not read, its action stands (`kept.unvalued`).

**A sacrifice costs what the plan loses without the permanent.** The net offers every permanent a cost
accepts, creatures and noncreature cards alike, and two moves that differ in the sacrifice are two lines.
Playbook v2's action is the line that sacrifices the same card. When no line starts with it and it pays a
permanent, what my plan loses without that permanent is counted (its attacks, its mana, the lines that need
it: `Potential.pieces_value`): above the margin, the best line is played instead (`unvalued.paid`). What the
action gives is not known there, so it counts for nothing.

Among lines of equal value, the one that has dealt the most is played.

The horizon is short on purpose: the rest of my turn, then the opponent's next combat.

A win now is worth more than the same win later: each turn of waiting takes 0.001 off a win, and
off a loss (`put_off`). The value of a game that goes on is capped below any win read ahead
(`OPEN`), so a lead, however large, never passes for a win.

## Scenarios, in this order

For each line:

1. **No intervention.** The two combats as they stand.
2. **An instant-speed answer.** The opponent makes one move once my attackers are declared,
   before its blocks.
3. **An answer on its turn.** The opponent makes one move in its main phase, before it attacks
   (what takes my last blocker away).

An answer is a card the position shows in its hand or an ability of a permanent it controls
(probability 1), or a card it may hold: the hypergeometric probability of `Holdings` (its
unseen copies, its hidden hand). The net decides where each is legal and whether its open mana
pays for it: a card it cannot pay for is no scenario. A card usable at both windows is one
scenario, at the window that is worse for me. In every scenario I may answer their attack with
one move of mine that the position shows (a card in my hand, an ability), when that is better
for me.

## The decision

The scenarios of a line are sorted worst for me first. Each gets the probability that the
opponent holds it and none of the worse ones; "no intervention" is always available, so it takes
what is left. The line's value is the sum of probability × value, and the best line is played. A
line that wins in every scenario is marked `sure`.

Example (from the tests): two 2/2s of mine at 4 life, the opponent at 4 with a tapped 5/5 and
one untapped land. Attacking with both is lethal (+1) unless they kill one in response; then the
5/5 swings back with nothing in its way (-1). With a 5% chance that they hold the removal the
attack is worth 0.95 × 1 + 0.05 × -1 = +0.9 and is played; with a 99% chance it is worth -0.97,
and holding back (0) is played.

## The plan

The line played is kept as a plan: my moves up to my next draw, and the position each one expects
(their attack and my block included, as the line's reading with no intervention has them). At the
next decisions, while the Engine's position is the expected one (`comparator.compare`, the check
the v3.1 line follower uses), the plan's next move is played and nothing is searched. The position
is weighed again when something unexpected shows, and `replan.<reason>` counts why:

| Reason | What happened |
|---|---|
| `cards` | my hand is not the one expected (a card drawn or found) |
| `opponent` | its permanents, its cards or its declaration are not the ones expected |
| `result` | a move did not do what the net said |
| `net` | another net: a card the last one did not have, or its own net after a stand-in (`stale`) |
| `stack` | an opponent's object on the stack (Playbook v2 answers it) |
| `ended`, `horizon` | the plan reached my next draw; its line made all the plays a line may make |
| `policy` | Playbook v2 wants a move the plan was not weighed against (asked at a planned pass, once per move) |
| `main` | my main phase is here and v5 has not weighed it yet: a plan made before it only stands in until then |
| `noPlan`, `unmapped` | there was no plan; the Engine does not offer the planned move |

**v5 searches its turn as a whole** (`net_tree.py`, `_every_move`): a land, then the creature it pays
for, then the next play, the most promising position first, for a third of the time left. Each position
is worth what it is once the turn is over (`TurnTree.acquis`): a land kept in hand and mana not spent are
lost. Without that, doing nothing had the credit of everything that could still be played, and a land was
worth nothing. No rule says to play lands or creatures: the net does. The moves are read and scored one by
one (`TurnTree.au_fur`), one way to play each card first, so the search may stop at any of them and what it
read stands. The playouts choose their own turns the same way.

**A turn played to its end** (`TurnTree.fougue`, `TurnTreeAgent._all_in`): the first spells of a long chain
are worth little by themselves, and no two of them win. Part of the clock plays my whole turn without
scoring its positions: a move that wins, else the one that leaves the most mana for the rest (the mana kept or
made, and the mean mana of the cards it draws), then the attack. Each game has its own deal of the library and a
way to play the turn (`Bras`): a random preference per move, and one time in two a spell of the hand or the exile its mana
is saved for (a big finisher is never the cheapest move). A way that won is played again, the more often the better
its odds, on other deals. The same is played for my next turn. A first move is then worth its best way when that is
more than what it does alone, read with the games of the other ways as long as it has few, and going now is
compared with waiting. A win in which nothing is drawn is a line like another, weighed by the playouts. A game of the
last decision that came through this position is kept. When no game is won, nothing changes. A turn's other
playouts have no cap on the plays they make.

**Playouts and first scores.** How much the first scores weigh against the playouts is read from the
playouts (`net_playouts.trust`): the chance left in them once what each deal is worth to every move is taken
out, against what sets the moves apart. Three lucky deals do not undo a clear difference.

**No playout is thrown away.** A playout goes a turn at a time (`turn_tree.Partie`); one the clock cuts is
read at its last complete turn. The moves go through the same deals in step, so they are compared at the same
depth from the first turns on. `net_playouts.scores` puts together moves with more or fewer playouts, whole or
cut: a cut one is brought to the end by what the turns it missed changed in the others, what a deal is worth to
every move is fitted apart, and each move keeps its first score as a start. The next decision takes up the
playouts that still hold: the same position, or one they reached by the moves that were made
(`TurnTreeAgent._followed_on`), on a deal the cards seen since allow.

**Nets on disk** (`net_store.py`). A net and its tables are kept in `.deepdeck/nets` (`DEEPDECK_NET_STORE`:
another folder, or `0`), named by the cards with their rules and by the code that makes nets: a card whose
rules changed or a new version makes a new one. The folder keeps 512 MB, the least lately used go first.

**Nets on disk** (`net_store.py`). A net and its tables are kept in `.deepdeck/nets` (`DEEPDECK_NET_STORE`:
another folder, or `0`), named by the cards with their rules and by the code that makes nets: a card whose
rules changed or a new version makes a new one. The folder keeps 512 MB, the least lately used go first.

**Several threats.** For v5 the doubt (blocked, removed, too late) is on each threat and not on their
total (`Potential.share`), so a second threat counts beside a board that would win alone.

What was read stays in the evaluator's tables, by position: a plan taken up again at its horizon
goes on in the same tree, with values that count from the same start.

`premove=False` weighs every decision.

## The budget

`max_ms` (400) is the whole decision's. A line the clock stops is left out: it is never judged on
half a reading. With nothing read in time Playbook v2's move is played.

**What is read first** (`early`). In my main phase, before the lines of two plays are listed, Playbook
v2's own line, holding back and attacking with everything are read against the natural blocks. If the
clock stops the rest, those are compared. A reading always has 100 ms (`EARLY_MS`; a quarter of the
budget when that is less), whatever was spent before it.

**What the clock leaves is compared like with like.** The full reading keeps the same order: Playbook
v2's line and its simplest rivals before the other lines that start with v2's move. Then the lines are
weighed over the opponent's answers, which can only lower a value. When the clock stops that before v2's
line and a rival of it are both weighed, all the lines are compared with no intervention, the last
reading they all have. When one line was read and its rivals were not, nothing is chosen and Playbook v2
decides (`lone` counts these).

**The Engine's deadline comes first.** The Engine plays a random legal move for an agent that is late.

- The deadline of each request reaches the agent through the runner (`deadlines.pass_deadlines`,
  `answer_by`): the SDK does not give it. A decision has `max_ms`, or what is left until 100 ms before the
  deadline when that is less. Requests are answered one after another, so without it one late answer made
  the next ones late too.
- A request that is late already is Playbook v2's, with no net (`fallback.late`), so the agent catches up.
- A net that must be pruned again for a position, with its tables, is made by the thread like a new net.
  When it is not ready in half the time left, Playbook v2 decides (`net.unfit`).
- The loops over moves, payments and the deck's lines look at the clock (`Mover.tick`, `Potential.tick`).
- When the best line is found with no time left to ask how to play it, Playbook v2's action, already in
  hand, goes out (`kept.late`).

What nothing here can cut: Playbook v2's own time, one step of Python's memory collector, and a machine that
gives the process no time.

## Beside the decisions

A net and its search tables take from half a second to several seconds to build, and cannot be
interrupted. A new one is needed when an opposing card shows in play, in a graveyard or in exile for the
first time, when a new kind of token of mine comes into play, or when more cards on top of a library are
known than the net keeps. One thread of the agent (`net_ahead.Ahead`) makes them outside the decisions.

- **`background`.** The first net is begun when the deck is known, before the first decision. A later
  one is begun when an opposing card is seen on the stack, before it resolves. What the thread makes is
  what a decision would have made: the net, the net pruned for the position, both seats' tables.
- **A decision that needs a net still being made** waits for it when, judging by the last build, it will
  be ready within half the time left (`WAITING`); with a budget long enough it always is.
- **`stale`.** Otherwise the position is weighed on the net made so far that knows most of the cards
  seen, where the new card is one the net does not know: a creature counts with its body, anything else is not seen. With no earlier net,
  it is weighed on a net of the cards that are there (`net.atHand`), in three sizes. The widest has mine in every
  zone but the library, all my deck's lands and what the opponent showed; the next has my hand, both sides' cards in
  play and the lands a fetch finds. Both are made by a thread of their own (`near`), the smaller first, and go on
  from one decision to the next. The smallest has my cards in play, my lands in hand and what the mana in sight
  could cast: when no net made so far has all of those, the decision makes it itself, however long that takes. So
  a decision passes for want of a net (`fallback.noNet`) only with `stale` off, past the Engine's deadline, or when
  those cards cannot be read.
- **`ponder`.** After the answer, a reading the clock cut goes on for up to two seconds, until the next
  decision. It changes no answer already given: the positions it reads are in the tables when a later
  decision meets them.

The cost is at most one core for each agent, and the thread only exists while it has work. Python runs
one thread of a process at a time: while another agent of the same process computes, the two share
one core and both are slower. Time spent waiting for the Engine is where the thread gains.

**A decision goes first** (`Ahead.held`). While a decision is made, a net being built stands still
(`effect_graph/pace.py`: the building loops look once per transition), but for the time the decision waits
for it. Beside a build, a reading took more than twice as long. The build ends later by the time it lost.

`summary()` has `aheadMs` (the builds) and `ponderMs`; `netValue` counts `net.ahead` (nets taken from the
thread), `net.waited`, `net.stale` and `net.failed` (made again on the decision's time).

`summary()["netValue"]` counts `planned`, `premoved`, `forced` (nothing but a pass to choose),
`resolving`, `replan.*`, `truncated` (of which `outOfTime`, `atCap`: a reading may be both), `noTime`, `overBudget`; `valueMs` has the time per decision,
planned and not.

## Which decision does what

- **Attackers, blockers:** the plan's declaration, else the best line's. Playbook v5 never takes them from a plan: it
  reads the declaration afresh with all of its time (`effect_graph/combat_search.py`). Sets of attackers or of blocks
  are read a move away from the best one known, until the clock stops it or every set was read. Nobody, everybody and
  the usual blocks are read whatever the clock says; when those blocks all lose, so are blocks that aim at staying
  alive (one creature for each attacker, those that would bring me the lowest first). A set is worth where
  the combat leads against the defender's best block, then the other side's next attack; blocks that end the same are
  told apart by what is lost. An attacker blocked by several creatures divides its damage the way that serves it best.
- **Priority:** a planned move is played as above. With no plan, Playbook v2 names its action first; it stands while the best line that starts
  with it is within the margin (one point of P(win)) of the best line of all. The horizon is
  short, so a move that changes neither combat nor a line is worth the same as a pass here, and
  Playbook v2 knows better. Otherwise the best line's first move is played.
- **A stack that is not empty:** a pass when only my own objects are on it and a plan is under way
  (they resolve), else Playbook v2 decides (the net has no stack).

## The switches

Constructor options of `NetValueAgent`; one left at None takes the environment's
`DEEPDECK_NET_VALUE_<NAME>` (0 or 1), so a bench turns one off without editing code.

| Option | Default | Off |
|---|---|---|
| `premove` | on | every decision is weighed |
| `line_values` | on | damage alone is valued |
| `investment` | on | life paid and cards drawn count as the opponent's damage |
| `clock` | on | three attacks and four turns, whatever the position |
| `background` | on | a net is made on the time of the decision that needs it |
| `stale` | on | Playbook v2 decides while a net is being made |
| `ponder` | on | a reading the clock cut stops there |
| `early` | on | nothing is read before every line is listed, and a late net leaves no time to read |
| `development` | off (v5: on) | a card no line needs is worth nothing |
| `fast` | on | the tables of the relaxed heuristic are built (nothing here reads them), the position is read twice, and the compiled kernel waits for `DEEPDECK_NET_KERNEL` |

**Time by the turn** (`turn_ms`, `DEEPDECK_NET_VALUE_TURN_MS`, in ms; off by default). The decisions of a turn
share that time. Each may take half of what is left, and `max_ms` at least: nobody knows how many of them
will bring something new, so as much is kept for the later ones as this one may take. A decision that
follows the plan costs next to nothing. The Engine's deadline still bounds each decision, so a turn of
10 seconds needs a time control that allows it. A decision reads first what `max_ms` has time for, then goes
on. `decision_record()["quick"]` keeps that first choice (its best line, how much it read, what limited it) and
`changed`: whether the added time changed what is played.

`limits`, in the record, names what left something out of a reading: `clock`, or a cap:
`lines` (64), `attacks` (32 per position), `answers` (6 cards a side), `blocks` (more declarations than `width`).

**Wider when time is left.** With `turn_ms`, a reading that has read everything under the caps goes on, a step at
a time: twice the answers while some are left out, then twice the lines and the attacks, then a third play before
the attack. Each step reads all the lines again (the tables have what was read) and begins only when three times
the last one's time is left. The last complete pass is the answer: one the clock cuts replaces nothing. `passes`
counts the complete ones and `reach` says what the one that gave the choice was allowed (`width`, `moves`,
`answers`, `lines`, `attacks`). Without `turn_ms` the caps are never raised.

`decision_record()` says what the last decision did (the counters it moved, the two best lines and
Playbook v2's with their values, the time by phase). `scripts/science_bench.py` keeps it per game
(`weighed`, variant `main-pilot-v32`) and its report counts the overrides.

## What a decision says

`NetValueAgent.explain()` returns a plain dict (JSON), also under `netPlan["winShare"]` of the
decision's explanation:

| Field | Meaning |
|---|---|
| `move`, `value`, `sure` | the line played and its expected value |
| `scenarios` | for that line: `scenario` (1, 2 or 3), `name`, `answer`, `holds` (the chance that they can make it), `probability` (its weight), `value`, `line` (what each side does) |
| `myLine`, `theirLine` | my best line and the opponent's best line with no intervention (given even when no answer exists) |
| `lines` | the other lines' values |
| `truncated`, `bounded` | a cap or the clock left something out: `atCap`, `outOfTime` |
| `passes`, `reach` | the complete passes over the lines, and what the last one was allowed |

## What it does not do yet

- One answer per scenario: never an instant in my turn and another move on theirs.
- The opponent's draw for its turn is not counted in the chance that it holds a card.
- My tricks after blocks, and the opponent's tricks after my blocks, are weighed by Playbook v5 only, when it declares.
  They are cards really held, or that the opponent holds by their odds; attacking to make it fear one I do not hold
  (a bluff) is not weighed. It would be: the defender picks its block before the `BLOCKED` window.
- In a plan made in the main phase and in the playouts, the attack is still nobody or everybody.
- No plays after my combat when the decision is made before it.
- A card spent for nothing is worth the same as a pass unless `development` is on.
- A line's odds count mana without its colours; a condition on another permanent ("as long as you
  control ...") is not a line, so what supports it is not valued yet. A loop's pieces are.
- The opponent's own lines: only its permanents in play count.
- The opponent's hidden cards are drawn flat: a turn without a land drop changes nothing in `Holdings`.
- Before the switches above, 40 paired games against Playbook v2 gave 16 wins each (6 and 4 draws).
  The switches are unmeasured in games.
