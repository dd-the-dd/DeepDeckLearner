# Game positions

A **position** is a game frozen at one moment: the cards in each zone, each
player's life, whose turn it is and the step. The Play tab can start a local
table from one, so you can play it yourself, or seat an agent and watch how it
plays it. A position is a study, not a match: its game is replayed and saved
like any table, but it does not count in the statistics.

The Learner ships with no position. You keep your position files in a folder
of your own and point the Learner at it:

1. Play tab → **Load a position** → **Browse…**, open the folder, then **Use
   this folder**. The browser shows how many position files each folder
   holds. In the packaged Player app, Browse opens the system's folder dialog.
2. The Learner lists the `.json` files directly inside the folder (not in its
   subfolders). A file that is not a valid position is listed with its error.
3. Choose a position, then who plays each seat (you or any agent), and start.
   The table shows the position's goal and turn limit, with **Replay** (the
   same position and seats again) and **Next** (the folder's next valid
   position, in list order). Both stay there when the game ends.
4. When seat 1 wins (within the turn limit, since the game stops there), the
   position counts as solved and gets a star in the list. The wins are counted
   by position file name, separately for you and for agents, in
   `.deepdeck/position-results.json` under the Learner's data folder: they
   never leave this computer.

The Learner only reads files directly inside that folder: a name containing a
path separator or `..`, or any other way out of the folder, is refused.

## The file

A position is one UTF-8 JSON file of at most 512 KB, named with letters,
digits, spaces and `_ . ( ) + -`, ending in `.json`.

```json
{
  "schemaVersion": "deepdeck-position/v1",
  "name": "Lethal on board",
  "goal": "Win this turn.",
  "turnLimit": 1,
  "turn": 5,
  "activePlayer": 1,
  "step": "precombatMain",
  "players": [
    {
      "name": "You",
      "life": 3,
      "hand": ["Lightning Bolt"],
      "library": ["Mountain", "Forest"],
      "battlefield": [
        "Mountain",
        { "card": "Grizzly Bears", "id": "bears", "counters": { "+1/+1": 1 } },
        { "card": "Rancor", "attachedTo": "bears" },
        { "token": { "name": "Goblin", "typeLine": "Creature — Goblin",
                     "power": "1", "toughness": "1" }, "summoningSick": true }
      ]
    },
    {
      "name": "Opponent",
      "life": 6,
      "battlefield": [{ "card": "Wall of Wood", "tapped": true }]
    }
  ]
}
```

### Top level

| Field | Required | Meaning |
| --- | --- | --- |
| `schemaVersion` | yes | Always `"deepdeck-position/v1"`. |
| `name` | yes | Shown in the list and at the table (at most 120 characters). |
| `description` | no | A longer note shown in the list. |
| `goal` | no | What the first player must do, shown at the table, such as "Win this turn." The Engine does not check it: the game ends as usual, or at the turn limit. |
| `turnLimit` | no, `1` | How many turns the game may last, this one included, counting both players' turns. `1` means "this turn". |
| `turn` | no, `1` | The current turn number. |
| `activePlayer` | no, `1` | Whose turn it is: `1` or `2`. |
| `step` | no, `precombatMain` | One of `untap`, `upkeep`, `draw`, `precombatMain`, `beginningOfCombat`, `declareAttackers`, `declareBlockers`, `postcombatMain`, `endStep`, `cleanup`. |
| `stepBegins` | no, `false` | `false`: the step has already begun (its draw or declarations are over) and the active player has priority. `true`: the step begins now, with its turn-based actions and triggers. |
| `players` | yes | Exactly two players. The first one is seat 1, the seat you take when you play the position yourself. |

### Players

| Field | Required | Meaning |
| --- | --- | --- |
| `name` | no | Shown at the table. |
| `life` | no, `20` | |
| `counters` | no | Player counters, such as `{ "poison": 3 }`. |
| `landsPlayedThisTurn` | no | Lands the active player already played this turn. |
| `manaPool` | no | Floating mana, such as `["R", "R"]` (W, U, B, R, G or C). |
| `hand`, `graveyard`, `exile`, `command` | no | Cards this player owns there. The graveyard is listed bottom to top. |
| `library` | no | Cards this player owns there, **top card first**. With an empty library the player loses at their next draw. |
| `battlefield` | no | Permanents this player controls. |

### Cards

A card is its exact English name (`"Lightning Bolt"`) or an object. Names are
resolved like deck cards (with Scryfall, then kept on this computer) and their
rules come from the running Engine, as for any deck.

| Field | Where | Meaning |
| --- | --- | --- |
| `card` | any zone | The card's exact name. |
| `token` | battlefield | A token, instead of `card`: `name`, `typeLine` and, when it has them, `power`, `toughness`, `oracleText` and `manaCost`. |
| `id` | any zone | A name other cards of the position use to refer to this one (letters, digits, `-`, `_`). |
| `tapped` | battlefield | |
| `summoningSick` | battlefield | Entered this turn: it cannot attack or tap for a cost yet. Without it, a creature can attack. |
| `counters` | battlefield | Such as `{ "+1/+1": 2, "loyalty": 3 }`. |
| `damage` | battlefield | Damage already marked this turn. |
| `attachedTo` | battlefield | The `id` of the permanent this Aura or Equipment is attached to. |
| `owner` | battlefield | `1` or `2`, when the owner is not the controller. |
| `transformed` | battlefield | Shows its back face (cards that transform). |
| `tokenCopy` | battlefield | A token copy of the named card. |
| `enterTriggers` | battlefield | `true`: the permanent enters as the game starts, so its "enters" abilities (and those that watch it) trigger. Default `false`: it is already there. |

Any other field is an error, so a typo does not go unnoticed.

## What the Learner sends the Engine

The Learner builds one setup deck per player from the named cards (one copy per
card that player owns in the position) and sends the Engine's `position` in a
`free` game of a single game: no shuffle, no opening hand, no mulligan. Each
seat is you or an agent; both seats can be agents, to watch one play the
position. The Engine's own reference for `position` is `docs/game-position.md`
in the Engine repository.

| Position file | Engine `position` |
| --- | --- |
| `turn` | `turnNumber` |
| `activePlayer` | `activePlayerId` |
| `step`, `stepBegins` | `step`, `beginStep` |
| `turnLimit` | the session's `maxTurns` = `turn + turnLimit - 1` |
| card name | `definitionId` of a setup deck card |
| `token` | an inline `definition` with `isToken` |
| `id`, `attachedTo`, `owner` | `localId`, `attachedTo`, `ownerId` |
| `summoningSick`, `tokenCopy` | `enteredThisTurn`, `isToken` |
| `enterTriggers: false` (default) | `noEnterTriggers: true` |

The Engine cannot yet represent some states, such as a spell on the stack,
face-down permanents or cards exiled "with" another card. Set up their result
instead.
