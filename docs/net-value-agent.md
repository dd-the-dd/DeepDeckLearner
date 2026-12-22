# Playbook v3.2: the line with the best expected win share

Code: `src/deepdeck_examples/effect_graph/win_share.py` (the scale and the reading of a
position), `src/deepdeck_examples/effect_graph/scenarios.py` (my lines, weighed over the
opponent's scenarios) and `src/deepdeck_examples/net_value.py` (the agent). Tests:
`tests/test_effect_graph_win_share.py`, `tests/test_net_value.py`.

Seat variant `playbook: "v3.2"` ("Playbook v3.2"; `playbook-v3.2` in local batches). Nothing
selects it by default, and the web app does not list it yet.

The agent chooses its move from the Petri net of the position. Every candidate line gets one
number, **probability × value**, on one signed scale: positive is my share of the win, negative
is the opponent's.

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
out (256 by default), the best-first order of `block_order.py` picks which ones are played and
the result says `bounded`: a cheap summary orders and bounds, the net alone gives a result.

The value is antisymmetric: read from the other seat, the same position is worth the opposite.

## Lines

On my turn a line is up to two plays (a cast, a land, an activation, each resolved), then,
while my declare-attackers step is still ahead, one attack declaration: so many creatures of
each kind, holding back included. On the opponent's turn a line is a pass or one of my moves
that the net allows there; when I declare blocks, the block is the one the reading above found.
Every move comes from the net's own move generator, with its mana.

The horizon is short on purpose: the rest of my turn, then the opponent's next combat.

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
line worth +1 in every scenario is marked `sure`.

Example (from the tests): two 2/2s of mine at 4 life, the opponent at 4 with a tapped 5/5 and
one untapped land. Attacking with both is lethal (+1) unless they kill one in response; then the
5/5 swings back with nothing in its way (-1). With a 5% chance that they hold the removal the
attack is worth 0.95 × 1 + 0.05 × -1 = +0.9 and is played; with a 99% chance it is worth -0.97,
and holding back (0) is played.

- **Attackers, blockers:** the best line's declaration.
- **Priority:** Playbook v2 names its action first; it stands while the best line that starts
  with it is within the margin (one point of P(win)) of the best line of all. The horizon is
  short, so a land drop that changes neither combat is worth the same as a pass here, and
  Playbook v2 knows better. Otherwise the best line's first move is played.
- **A stack that is not empty:** Playbook v2 decides (the net has no stack).

## What a decision says

`NetValueAgent.explain()` returns a plain dict (JSON), also under `netPlan["winShare"]` of the
decision's explanation:

| Field | Meaning |
|---|---|
| `move`, `value`, `sure` | the line played and its expected value |
| `scenarios` | for that line: `scenario` (1, 2 or 3), `name`, `answer`, `holds` (the chance that they can make it), `probability` (its weight), `value`, `line` (what each side does) |
| `myLine`, `theirLine` | my best line and the opponent's best line with no intervention (given even when no answer exists) |
| `lines` | the other lines' values |
| `truncated`, `bounded` | a cap or the clock left something out |

## What it does not do yet

- One answer per scenario: never an instant in my turn and another move on theirs.
- The opponent's draw for its turn is not counted in the chance that it holds a card.
- My tricks after blocks, and the opponent's tricks after my blocks, are not lines.
- No plays after my combat when the decision is made before it.
- Nothing beyond the opponent's next combat: a creature that would win in three turns is worth
  what it blocks next turn. This is why Playbook v2 keeps the last word on equal lines.
- Unmeasured in games: the unit tests pin the values on small positions, no bench was run.
