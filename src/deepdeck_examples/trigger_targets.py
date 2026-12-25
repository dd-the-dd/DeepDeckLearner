"""The targets of a triggered ability, chosen by what the ability does to them (Engine IR).

When a triggered ability goes on the stack the Engine offers one option per legal set of targets
(`triggerTargets:<stack id>:<index>`), "no target" first for an "up to one" ability. Each option is
scored here by reading the ability's rule: what every effect does to the permanents, players and
cards the option names, in points of `strategic_graph.permanent_value`, positive when it is good
for us. Exile, destroy, damage, bounce, tap and shrink are worth the target's value on the
opponent's side and cost it on ours; counters, pumps and untaps the other way round. "No target" is
worth 0, so it is chosen only when every target is worse than nothing.

"Exile it, then return it" is read as such: the exile and the `moveCards` that brings the same
object back to the battlefield. The permanent is not lost; what counts is

- a permanent cast for warp (`flags.warped`) that would be exiled at the end step and stays instead;
- its enter triggers, which happen again: good for its controller, whoever that is;
- the turn without it when it returns at the end step only (a blocker, an attacker, a mana source);
- what does not come back: a token, counters, the X it was cast with, an Aura, a back face.

No card is named: everything comes from the rule, the board and the flags the Engine sets.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from deepdeck_agent import Action, Card, Decision

from .rule_language import matches_card
from .strategic_graph import combat_keywords, mana_value, permanent_value

PREFIX = "triggerTargets:"

CARD = 20.0
"""A card drawn, in `permanent_value` points (a one-mana permanent is worth 25)."""
TOKEN = 22.0
POWER = 9.0
TOUGHNESS = 5.0
"""A point of power or toughness that stays, as `strategic_graph._creature_value` counts them."""
COMBAT_POWER = 4.0
"""A point of power in this turn's combat only, and a point of damage to a player."""
BLOCKER = 6.0
"""A creature that cannot block this turn."""
LETHAL = 1_000.0
WARP_KEPT = 0.9
"""The share of its value a warped permanent keeps by staying (the card in exile could be cast
again later, for its full cost)."""

PERMANENTS = "permanent"
PLAYERS = "player"
CARDS = "card"
STACK = "stackObject"
_IDS = {PERMANENTS: "instanceId", PLAYERS: "playerId", CARDS: "instanceId", STACK: "stackId"}
_BEFORE_BLOCKS = ("upkeep", "draw", "precombat", "beginningofcombat", "begincombat", "declareattackers")
_BEFORE_ATTACKS = _BEFORE_BLOCKS[:-1]
_DRAWBACK_KEYWORDS = frozenset({"cantblock", "cantattack", "cantattackorblock", "defender", "decayed"})

Ref = tuple[str, str]


def chooses_trigger_targets(decision: Decision) -> bool:
    return decision.request_id.startswith(PREFIX)


@dataclass(frozen=True)
class TargetChoice:
    action: Action
    reason: str
    scores: dict[str, float]


def choose_trigger_targets(
    decision: Decision,
    *,
    opposing_value: Callable[[Card, Card | None], float | None] | None = None,
    card_value: Callable[[Card], float] | None = None,
) -> TargetChoice | None:
    """The best option of a `triggerTargets` decision, or None when the rule says nothing about
    its targets that this module reads. `opposing_value` is the matchup's value of an opposing
    permanent (None: `permanent_value`), `card_value` what a card of ours is worth in hand."""
    actions = decision.actions
    if len(actions) < 2 or not chooses_trigger_targets(decision):
        return None
    board = _Board(decision, opposing_value, card_value)
    choices = []
    for rule in _rules(decision, board.source, actions):
        choice = _best(board, rule, actions)
        if choice is None:
            return None
        choices.append(choice)
    # Without the rule on the stack several abilities of the source may fit: they must agree.
    if not choices or len({choice.action.id for choice in choices}) > 1:
        return None
    return choices[0]


def _best(board: _Board, rule: Mapping[str, Any], actions: Sequence[Action]) -> TargetChoice | None:
    scores: dict[str, float] = {}
    read = False
    for action in actions:
        reading = _Reading(board, action)
        scores[action.id] = round(reading.effects(rule.get("effects")), 3)
        read = read or reading.read
    if not read:
        return None
    # The Engine's order breaks ties, as the first legal option did before.
    best = max(actions, key=lambda action: scores[action.id])
    named = ", ".join(board.name(ref) for refs in _targets(best).values() for ref in refs) or "no target"
    return TargetChoice(
        best, f"The ability's effects are worth the most on {named} ({scores[best.id]:+.0f}).", scores
    )


# -- the decision ----------------------------------------------------------------------------------


def _source(decision: Decision) -> Card | None:
    raw = decision.raw.get("sourceCard")
    if isinstance(raw, dict):
        return Card(raw)
    return decision.game.card(str(decision.raw.get("sourceCardInstanceId") or ""))


def _nodes(value: Any) -> Iterator[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        yield value
        for child in value.values():
            yield from _nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from _nodes(child)


def _rules(
    decision: Decision, source: Card | None, actions: Sequence[Action]
) -> list[Mapping[str, Any]]:
    """The rule of the ability choosing its targets: the stack object's, else the source's
    abilities that declare the targets the options name."""
    stack_id = decision.request_id.removeprefix(PREFIX)
    for item in decision.game.stack:
        if item.get("id") == stack_id and isinstance(item.get("abilityRule"), Mapping):
            return [item["abilityRule"]]
    wanted = {key for action in actions for key in _targets(action)}
    found = []
    for rule in source.rules if source is not None else []:
        if not isinstance(rule, Mapping) or rule.get("kind") in {"spellAbility", "activatedAbility"}:
            continue
        declared = {
            node.get("id") for node in _nodes(rule.get("declaration")) if node.get("kind") == "chooseTargets"
        }
        if declared and wanted <= declared:
            found.append(rule)
    return found


def _targets(action: Action) -> dict[str, list[Ref]]:
    """The references each target declaration of the option holds."""
    decisions = action.raw.get("decisions")
    found: dict[str, list[Ref]] = {}
    for key, values in (decisions if isinstance(decisions, Mapping) else {}).items():
        if key.startswith("__") or not isinstance(values, list):
            continue
        refs = []
        for value in values:
            for kind, identifier in _IDS.items():
                inner = value.get(kind) if isinstance(value, Mapping) else None
                if isinstance(inner, Mapping) and inner.get(identifier):
                    refs.append((kind, str(inner[identifier])))
        if refs or not values:
            found[key] = refs
    return found


# -- the board -------------------------------------------------------------------------------------


@dataclass
class _Board:
    """What every option of one decision shares: the cards by id and their values."""

    decision: Decision
    opposing_value: Callable[[Card, Card | None], float | None] | None
    card_value: Callable[[Card], float] | None
    source: Card | None = None
    controller: str = ""
    permanents: dict[str, Card] = field(default_factory=dict)
    _values: dict[str, float] = field(default_factory=dict)
    _worth: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.game = self.decision.game
        self.me = self.decision.player_id
        self.source = _source(self.decision)
        self.permanents = {card.id: card for p in self.game.players for card in p.battlefield}
        stack_id = self.decision.request_id.removeprefix(PREFIX)
        item = next((i for i in self.game.stack if i.get("id") == stack_id), {})
        source_controller = self.source.controller if self.source is not None else ""
        self.controller = str(item.get("controller") or source_controller or self.me)
        self.step = self.game.step.casefold().replace("_", "")
        active = self.game.active_player
        self.active = active.id if active is not None else ""
        combat = self.game.raw.get("combat")
        entries = combat.get("attackers") if isinstance(combat, Mapping) else None
        self.attackers = {
            str(e.get("attackerId")) for e in entries or [] if isinstance(e, Mapping)
        }

    def side(self, player_id: str) -> float:
        return 1.0 if player_id == self.me else -1.0

    def name(self, ref: Ref) -> str:
        kind, identifier = ref
        if kind == PLAYERS:
            return "us" if identifier == self.me else "the opponent"
        card = self.game.card(identifier)
        return card.name if card is not None else identifier

    def _stat(self, card: Card, key: str, printed: int) -> int:
        stats = (self.game.raw.get("calculatedStats") or {}).get(card.id)
        value = stats.get(key) if isinstance(stats, Mapping) else None
        return int(value) if isinstance(value, (int, float)) else printed

    def power(self, card: Card) -> int:
        return self._stat(card, "currentPower", card.power)

    def toughness(self, card: Card) -> int:
        """The damage that kills it now."""
        marked = card.raw.get("damageMarked") or 0
        return self._stat(card, "currentToughness", card.toughness) - int(marked)

    def value(self, card: Card) -> float:
        if card.id not in self._values:
            value = None
            if self.opposing_value is not None and card.controller != self.me:
                value = self.opposing_value(card, self.source)
            if value is None:
                value = permanent_value(card)
            if card.is_type("Creature"):
                # what the printed numbers miss: "*", other permanents' bonuses
                value += POWER * (self.power(card) - card.power)
                value += TOUGHNESS * (self._stat(card, "currentToughness", card.toughness) - card.toughness)
            self._values[card.id] = max(1.0, value)
        return self._values[card.id]

    def worth(self, card: Card) -> float:
        """What a card of a hand, graveyard or library is worth to its owner once in hand."""
        if card.id not in self._worth:
            self._worth[card.id] = (
                CARD if self.card_value is None else max(1.0, 100.0 * self.card_value(card))
            )
        return self._worth[card.id]

    def adversaries(self, player_id: str) -> list[Any]:
        return [p for p in self.game.players if p.id != player_id and not p.has_lost]

    def sick(self, card: Card) -> bool:
        return bool(card.raw.get("summoningSick")) and "haste" not in combat_keywords(card)

    def fights(self, card: Card) -> bool:
        """The creature is in this turn's combat, or its controller can still attack with it."""
        if card.id in self.attackers:
            return True
        return (
            card.controller == self.active
            and not card.tapped
            and not self.sick(card)
            and self.step.startswith(_BEFORE_ATTACKS)
        )

    def combat(self, card: Card) -> float:
        """What the rest of this turn's combat loses when the creature is not there."""
        power = max(0, self.power(card))
        if self.fights(card):
            return COMBAT_POWER * max(1, power)
        if (
            card.controller != self.active
            and not card.tapped
            and self.step.startswith(_BEFORE_BLOCKS)
            and "cantblock" not in combat_keywords(card)
        ):
            return BLOCKER + power + (LETHAL if self._last_blocker(card) else 0.0)
        return 1.0

    def _last_blocker(self, card: Card) -> bool:
        """Every other creature of its controller is tapped, and the attackers kill."""
        defender = self.game.player(card.controller)
        if defender is None or not self.attackers:
            return False
        if any(
            c.is_type("Creature") and not c.tapped and c.id != card.id for c in defender.battlefield
        ):
            return False
        damage = sum(
            max(0, self.power(c)) for i in self.attackers if (c := self.permanents.get(i)) is not None
        )
        return damage >= defender.life


def _flag(card: Card, name: str) -> bool:
    flags = card.raw.get("flags")
    return isinstance(flags, Mapping) and bool(flags.get(name))


def _warped(card: Card) -> bool:
    """Cast for its warp cost: exiled at the beginning of the next end step unless it left."""
    return _flag(card, "warped")


def _is_token(card: Card) -> bool:
    definition = card.definition
    return bool(card.raw.get("isToken") or definition.get("isToken")) or str(
        definition.get("id") or card.raw.get("cardId") or ""
    ).startswith("token:")


def _passes(card: Card, where: Any) -> bool:
    if not isinstance(where, Mapping):
        return True
    try:
        return matches_card(card, where)
    except (KeyError, TypeError, ValueError):
        return False


def _graveyard_worth(card: Card) -> float:
    """What a card in a graveyard is worth to its owner: a little fuel, more when it works from
    there or can be brought back."""
    text = " ".join(str(node.get("kind", "")) for node in _nodes(card.rules)).casefold()
    value = 1.0 + (6.0 if any(k in text for k in ("flashback", "escape", "castingpermission")) else 0.0)
    return value + (permanent_value(card) / 20.0 if card.is_type("Creature") else 0.0)


# -- one option ------------------------------------------------------------------------------------


class _Reading:
    """The ability resolved on one option's targets, in points for us."""

    def __init__(self, board: _Board, action: Action):
        self.board = board
        self.targets = _targets(action)
        decisions = action.raw.get("decisions")
        self.decisions: Mapping[str, Any] = decisions if isinstance(decisions, Mapping) else {}
        self.names: dict[str, Any] = {}
        """What `bind` named so far: references or a number."""
        self.exiled: dict[str, float] = {}
        """Permanents this ability exiled, with the points counted for losing them."""
        self.controls: dict[str, str] = {}
        """Who controls the permanents this ability returned."""
        self.you = board.controller
        """The player the rule's "you" reads as (each player in turn under `forEachPlayer`)."""
        self.delayed = False
        self.read = False
        """Whether an effect on a chosen target was understood."""

    # -- references and numbers ----------------------------------------------------------------------

    def refs(self, node: Any) -> list[Ref] | None:
        """The objects or players a reference names; None when this module cannot tell."""
        if not isinstance(node, Mapping):
            return None
        kind = node.get("kind")
        if kind in {"chosenTarget", "chosenTargets"}:
            return self.targets.get(str(node.get("id")), [])
        if kind in {"boundValue", "boundObject", "boundObjects", "singleBoundObject"}:
            value = self.names.get(str(node.get("id") or node.get("binding")))
            return value if isinstance(value, list) else None
        if kind == "self":
            source = self.board.source
            return [(PERMANENTS, source.id)] if source is not None else None
        if kind in {"abilityController", "you"}:
            return [(PLAYERS, self.you)]
        if kind in {"controllerOf", "controllerOfObject", "ownerOf"}:
            inner = node.get("object")
            if isinstance(inner, Mapping) and inner.get("kind") == "self":
                return [(PLAYERS, self.you)]
            found = self.refs(inner)
            if found is None:
                return None
            cards = [c for ref in found if (c := self.card(ref)) is not None]
            return [
                (PLAYERS, c.owner if kind == "ownerOf" else self.controls.get(c.id) or c.controller or c.owner)
                for c in cards
            ]
        if kind in {"opponentsOf", "eachOpponent"}:
            return [(PLAYERS, p.id) for p in self.board.adversaries(self.you)]
        if kind == "eachPlayer":
            return [(PLAYERS, p.id) for p in self.board.game.players if not p.has_lost]
        if kind == "cardsInZone":
            zone = node.get("zone") or {}
            players = self.refs(zone.get("player"))
            if players is None or zone.get("kind") not in {"graveyard", "hand", "exile"}:
                return None
            return [
                (CARDS, card.id)
                for _, player_id in players
                if (player := self.board.game.player(player_id)) is not None
                for card in player.zone(str(zone["kind"]))
                if _passes(card, node.get("where"))
            ]
        return None

    def card(self, ref: Ref) -> Card | None:
        if ref[0] in {PLAYERS, STACK}:
            return None
        return self.board.permanents.get(ref[1]) or self.board.game.card(ref[1])

    def _permanents(self, node: Any) -> list[Card]:
        return [
            card for kind, i in self.refs(node) or []
            if kind == PERMANENTS and (card := self.board.permanents.get(i)) is not None
        ]

    def number(self, node: Any, default: float = 1.0) -> float:
        if isinstance(node, (int, float)) and not isinstance(node, bool):
            return float(node)
        if not isinstance(node, Mapping):
            return default
        kind = node.get("kind")
        if kind == "integer":
            return self.number(node.get("value"), default)
        if kind == "boundValue":
            value = self.names.get(str(node.get("id")))
            return float(value) if isinstance(value, (int, float)) else default
        if kind in {"powerOf", "toughnessOf", "manaValueOf", "counterCountOf"}:
            found = self._permanents(node.get("object"))
            card = found[0] if found else self.board.source
            if card is None:
                return default
            if kind == "powerOf":
                return float(self.board.power(card))
            if kind == "manaValueOf":
                return float(mana_value(card))
            if kind == "counterCountOf":
                return _count(card, str(node.get("counter", "")))
            return float(self.board.toughness(card))
        if kind == "countPermanents":
            players = self.board.game.players
            if not node.get("allPlayers"):
                ids = {i for _, i in self.refs(node.get("player")) or [(PLAYERS, self.you)]}
                players = [p for p in players if p.id in ids]
            return float(sum(_passes(c, node.get("where")) for p in players for c in p.battlefield))
        if kind in {"countCards", "countObjects"}:
            counted = self.refs(
                {**node, "kind": "cardsInZone"} if kind == "countCards" else node.get("objects")
            )
            return default if counted is None else float(len(counted))
        if kind == "subtract":
            return self.number(node.get("left"), 0.0) - self.number(node.get("right"), 0.0)
        values = [self.number(operand, default) for operand in node.get("operands") or []]
        if values and kind == "add":
            return sum(values)
        if values and kind in {"minimum", "maximum"}:
            return min(values) if kind == "minimum" else max(values)
        return default

    def holds(self, node: Any) -> bool | None:
        """A condition of the rule, or None when it cannot be told from here."""
        if not isinstance(node, Mapping):
            return None
        kind = node.get("kind")
        if kind == "selectionContains":
            chosen = self.decisions.get(str((node.get("selection") or {}).get("decisionId")))
            return node.get("value") in chosen if isinstance(chosen, list) else None
        if kind == "bindingNotEmpty":
            return bool(self.names.get(str(node.get("binding"))))
        if kind == "objectOnBattlefield":
            found = self.refs(node.get("object"))
            return None if found is None else any(i in self.board.permanents for _, i in found)
        if kind == "playersEqual":
            left, right = self.refs(node.get("left")), self.refs(node.get("right"))
            return None if left is None or right is None else bool(left) and left == right
        if kind == "not":
            inner = self.holds(node.get("operand"))
            return None if inner is None else not inner
        return None

    # -- effects -------------------------------------------------------------------------------------

    def effects(self, nodes: Any) -> float:
        return sum(self.effect(node) for node in nodes or [] if isinstance(node, Mapping))

    def effect(self, node: Mapping[str, Any]) -> float:
        kind = str(node.get("kind", ""))
        if kind in {"conditional", "conditionalEffect"}:
            return self._conditional(node)
        if kind == "optionalEffects":
            # The agent performs the optional effects of its own abilities (`_choose_option`), so
            # a target only bad effects apply to is not a free one.
            return self.effects(node.get("effects"))
        if kind == "chooseOneEffect":
            # "Tap or untap": the agent answers the first option when the ability resolves.
            options = [o for o in node.get("options") or [] if isinstance(o, Mapping)]
            return self.effects(options[0].get("effects")) if options else 0.0
        if kind == "forEachPlayer":
            return self._for_each_player(node)
        if kind == "installDelayedStepTrigger":
            before, self.delayed = self.delayed, True
            try:
                return self.effects(node.get("effects"))
            finally:
                self.delayed = before
        if kind == "bind":
            value = self.refs(node.get("value"))
            self.names[str(node.get("id"))] = value if value is not None else self.number(node.get("value"))
            return 0.0
        if kind in {"moveCards", "exileTargetCards"}:
            return self._move(node)
        if kind == "dealDividedDamage":
            return self._divided(node)
        handler = _PERMANENT_EFFECTS.get(kind)
        subject = node.get("permanent", node.get("object", node.get("objects")))
        if handler is not None and subject is not None:
            cards = self._permanents(subject)
            if cards and self._chosen(subject, cards):
                self.read = True
            total = sum(handler(self, node, card) for card in cards)
            if node.get("bind"):
                self.names[str(node["bind"])] = [(PERMANENTS, card.id) for card in cards]
            return total
        if kind == "grantAbility":
            return self._castable_cards(node.get("object"), free=False)
        if kind in {"castAnyNumber", "createCardCopy"}:
            subject = node.get("cards", node.get("card"))
            if kind == "createCardCopy":
                self.names[str(node.get("bind"))] = self.refs(subject)
                return 0.0
            return self._castable_cards(subject, free=bool(node.get("withoutPayingManaCost")))
        if kind in {"counterStackObject", "counterSpell", "copyStackItem"}:
            return self._stack(node, kind)
        if kind == "dealDamage":
            return self._damage(node)
        return self._player_effect(node, kind)

    def _chosen(self, node: Any, cards: Iterable[Card]) -> bool:
        targeted = {i for refs in self.targets.values() for _, i in refs}
        return any(card.id in targeted for card in cards)

    def _conditional(self, node: Mapping[str, Any]) -> float:
        then, other = node.get("then") or node.get("effects") or [], node.get("else") or []
        holds = self.holds(node.get("condition"))
        if holds is None and then and other:
            return (self.effects(then) + self.effects(other)) / 2
        return self.effects(other if holds is False else then)

    def _for_each_player(self, node: Mapping[str, Any]) -> float:
        players = self.refs(node.get("players"))
        if players is None:
            return 0.0
        before, total = self.you, 0.0
        for ref in players:
            self.you = ref[1]
            self.names[str(node.get("bind"))] = [ref]
            total += self.effects(node.get("effects"))
        self.you = before
        return total

    # -- effects on a permanent ------------------------------------------------------------------------

    def _loss(self, card: Card) -> float:
        """Points for the permanent leaving for good."""
        value = self.board.value(card)
        if _warped(card) and card.controller == self.board.me:
            value *= 1.0 - WARP_KEPT  # it leaves at the end step anyway
        return -self.board.side(card.controller) * value

    def _exile(self, node: Mapping[str, Any], card: Card) -> float:
        points = self._loss(card) * (0.9 if node.get("until") else 1.0)
        self.exiled[card.id] = points
        return points

    def _destroy(self, node: Mapping[str, Any], card: Card) -> float:
        return 0.0 if "indestructible" in combat_keywords(card) else self._loss(card)

    def _bounce(self, node: Mapping[str, Any], card: Card) -> float:
        if _is_token(card):
            return self._loss(card)
        if _warped(card):
            return self.board.side(card.controller) * CARD  # the card is back in hand, not exiled
        return -self.board.side(card.controller) * 0.5 * self.board.value(card)

    def _tap(self, node: Mapping[str, Any], card: Card) -> float:
        if card.tapped or card.id in self.board.attackers:
            return 0.0
        side = -self.board.side(card.controller)
        if card.is_type("Creature"):
            return side * self.board.combat(card)
        return side * (2.0 if card.is_type("Land") else 0.5)

    def _untap(self, node: Mapping[str, Any], card: Card) -> float:
        if not card.tapped:
            return 0.0
        worth = 5.0 + 2.0 * max(0, self.board.power(card)) if card.is_type("Creature") else 3.0
        return self.board.side(card.controller) * worth

    def _phase_out(self, node: Mapping[str, Any], card: Card) -> float:
        worth = self.board.combat(card) if card.is_type("Creature") else 1.5
        return -self.board.side(card.controller) * worth

    def _counters(self, node: Mapping[str, Any], card: Card) -> float:
        side, count = self.board.side(card.controller), self.number(node.get("count"))
        counter = str(node.get("counter", ""))
        if counter == "+1/+1":
            # the best carrier: one that attacks, better one that is hard to block
            keywords = combat_keywords(card)
            carrier = 2.0 * bool(keywords & {"flying", "cantbeblocked", "trample", "menace"})
            carrier += 1.0 * (not self.board.sick(card)) + 0.1 * max(0, self.board.power(card))
            points = (POWER + TOUGHNESS) * count + (carrier if count else 0.0)
            return side * points * (0.3 if _warped(card) else 1.0)  # it takes them along when it leaves
        if counter == "-1/-1":
            if self.board.toughness(card) <= count:
                return self._loss(card)
            return -side * (POWER + TOUGHNESS) * count
        if counter == "stun":
            return -side * (8.0 + 3.0 * max(0, self.board.power(card))) * min(count, 2.0)
        # A counter that only marks an effect of the same ability says nothing by itself.
        return side * 3.0 * count if counter in {"loyalty", "charge", "shield", "indestructible"} else 0.0

    def _power_toughness(self, node: Mapping[str, Any], card: Card) -> float:
        power, toughness = self.number(node.get("power"), 0.0), self.number(node.get("toughness"), 0.0)
        if toughness < 0 and self.board.toughness(card) + toughness <= 0:
            return self._loss(card)
        side = self.board.side(card.controller)
        power = max(power, -float(max(0, self.board.power(card))))
        if (node.get("duration") or {}).get("kind") == "untilEndOfCurrentTurn":
            fights = self.board.fights(card) or not card.tapped and self.board.combat(card) > 1.0
            return side * ((COMBAT_POWER if fights else 0.5) * power + 0.5 * toughness)
        return side * (POWER * power + TOUGHNESS * toughness) * (0.3 if _warped(card) else 1.0)

    def _base_power_toughness(self, node: Mapping[str, Any], card: Card) -> float:
        power = self.number(node.get("power"), 0.0) - self.board.power(card)
        toughness = self.number(node.get("toughness"), 0.0) - self.board.toughness(card)
        return self.board.side(card.controller) * (POWER * power + TOUGHNESS * toughness)

    def _keyword(self, node: Mapping[str, Any], card: Card) -> float:
        side = self.board.side(card.controller)
        keyword = "".join(c for c in str(node.get("keyword", "")).casefold() if c.isalpha())
        if keyword in _DRAWBACK_KEYWORDS:
            return -side * self.board.combat(card)
        if keyword in combat_keywords(card):
            return 0.0
        if keyword == "haste":
            return side * (COMBAT_POWER * max(0, self.board.power(card)) if self.board.sick(card) else 0.5)
        return side * (6.0 if self.board.fights(card) else 2.0)

    def _ability(self, node: Mapping[str, Any], card: Card) -> float:
        return self.board.side(card.controller) * (6.0 if self.board.fights(card) else 2.0)

    def _silence(self, node: Mapping[str, Any], card: Card) -> float:
        return -self.board.side(card.controller) * (8.0 if card.rules else 0.0)

    def _control(self, node: Mapping[str, Any], card: Card) -> float:
        return 0.0 if card.controller == self.you else 1.8 * self._loss(card)

    def _goad(self, node: Mapping[str, Any], card: Card) -> float:
        return -self.board.side(card.controller) * (3.0 + max(0, self.board.power(card)) / 2)

    def _subtypes(self, node: Mapping[str, Any], card: Card) -> float:
        """A land that becomes another land type loses what it did."""
        subtypes = [str(s).casefold() for s in node.get("subtypes") or []]
        line = card.type_line.casefold()
        if node.get("subtypeClass") != "land" or all(s in line for s in subtypes):
            return 0.0
        return -self.board.side(card.controller) * (4.0 if "basic" in line else 8.0)

    def _animate(self, node: Mapping[str, Any], card: Card) -> float:
        """A creature body; nothing new on a permanent that is a creature already. One that can
        attack is better than one already tapped."""
        if card.is_type("Creature"):
            return self._base_power_toughness(
                {"power": node.get("basePower"), "toughness": node.get("baseToughness")}, card
            )
        body = 12.0 - (3.0 if card.tapped else 0.0) - 0.1 * self.board.value(card)
        return self.board.side(card.controller) * body

    # -- damage ----------------------------------------------------------------------------------------

    def _damage(self, node: Mapping[str, Any]) -> float:
        amount = self.number(node.get("amount"), 2.0)
        recipients = self.refs(node.get("recipient")) or []
        return sum(self._damage_to(ref, amount) for ref in recipients)

    def _divided(self, node: Mapping[str, Any]) -> float:
        refs = self.targets.get(str(node.get("targetsDecisionId")), [])
        amounts = self.decisions.get(str(node.get("divisionDecisionId")))
        if not isinstance(amounts, list) or len(amounts) != len(refs):
            return 0.0
        return sum(self._damage_to(ref, self.number(n)) for ref, n in zip(refs, amounts, strict=True))

    def _damage_to(self, ref: Ref, amount: float) -> float:
        self.read = self.read or any(ref in refs for refs in self.targets.values())
        board = self.board
        if ref[0] == PLAYERS:
            player = board.game.player(ref[1])
            lethal = player is not None and amount >= player.life
            return -board.side(ref[1]) * (LETHAL if lethal else COMBAT_POWER * amount)
        card = board.permanents.get(ref[1])
        if card is None or amount <= 0:
            return 0.0
        side = -board.side(card.controller)
        if card.is_type("Creature"):
            deadly = board.source is not None and "deathtouch" in combat_keywords(board.source)
            if "indestructible" in combat_keywords(card):
                return 0.0
            if amount >= board.toughness(card) or deadly:
                return self._loss(card)
            return side * amount  # it heals at the end of the turn
        loyalty = _count(card, "loyalty")
        if loyalty:
            return self._loss(card) * min(1.0, amount / loyalty)
        return side * 0.5

    # -- cards that move -------------------------------------------------------------------------------

    def _move(self, node: Mapping[str, Any]) -> float:
        before = self.you
        performer = self.refs(node.get("performer"))
        if performer and performer[0][0] == PLAYERS:
            self.you = performer[0][1]  # "that player puts the cards from their graveyard"
        try:
            refs = self.refs(node.get("cards"))
            to = node.get("to") or {"kind": "exile"}
            place = to if isinstance(to, Mapping) else {"kind": to}
            players = self.refs(place.get("player"))
            total, returned = 0.0, []
            for ref in refs or []:
                card = self.card(ref)
                if card is None:
                    continue
                targeted = any(ref in chosen for chosen in self.targets.values())
                graveyard = (node.get("cards") or {}).get("kind") == "cardsInZone"
                self.read = self.read or targeted or graveyard
                if card.id in self.exiled:
                    if place.get("kind") != "battlefield" or _is_token(card):
                        continue
                    controller = players[0][1] if players else card.owner
                    total += self._return(card, controller)
                    self.controls[card.id] = controller
                    returned.append((PERMANENTS, card.id))
                else:
                    total += self._card_moves(card, str(place.get("kind")), players)
                    returned.append(ref)
            if node.get("bind"):
                self.names[str(node["bind"])] = returned if refs is not None else None
            return total
        finally:
            self.you = before

    def _card_moves(self, card: Card, place: str, players: list[Ref] | None) -> float:
        side = self.board.side(card.owner)
        if card.id in self.board.permanents:
            return self._loss(card)
        if place == "battlefield":
            controller = players[0][1] if players else card.owner
            return self.board.side(controller) * (
                permanent_value(card) + self._enters_again(card, controller)
            )
        if place == "hand":
            return side * (CARD + self.board.worth(card) / 10)
        if place == "library" and card.owner == self.board.me and self.you == self.board.me and \
                any(card.id == i for refs in self.targets.values() for _, i in refs):
            # one card put back to be drawn again: a miracle card is waiting for exactly that
            miracle = any(n.get("kind") == "miracle" for n in _nodes(card.rules))
            return 0.5 * self.board.worth(card) + (3.0 * CARD if miracle else 0.0)
        return -side * _graveyard_worth(card)

    def _castable_cards(self, node: Any, *, free: bool) -> float:
        """A card we may cast from where it is (flashback granted, a free cast)."""
        total = 0.0
        for ref in self.refs(node) or []:
            card = self.card(ref)
            if card is None:
                continue
            self.read = True
            if card.id in self.board.permanents:
                total += self._ability({}, card)
                continue
            if free:
                total += 10.0 + 8.0 * mana_value(card)
                continue
            payable = mana_value(card) <= self.board.game.me.available_mana_count
            total += self.board.worth(card) * (1.0 if payable else 0.3)
        return total

    def _stack(self, node: Mapping[str, Any], kind: str) -> float:
        total = 0.0
        for ref in self.refs(node.get("object", node.get("spell"))) or []:
            item = next((i for i in self.board.game.stack if i.get("id") == ref[1]), None)
            if item is None:
                continue
            self.read = True
            raw = item.get("card")
            value = 30.0 + (permanent_value(Card(raw)) / 2 if isinstance(raw, dict) else 0.0)
            side = self.board.side(str(item.get("controller")))
            total += value * (0.5 if kind == "copyStackItem" else -side)
        return total

    # -- exiled, then returned -------------------------------------------------------------------------

    def _return(self, card: Card, controller: str) -> float:
        """A permanent this ability exiled comes back under `controller`: the exile's points are
        taken back, and what the round trip changes is counted."""
        board = self.board
        points = -self.exiled.pop(card.id)
        side, value = board.side(controller), board.value(card)
        if "{X}" in card.mana_cost.upper() or "aura" in card.type_line.casefold().partition("—")[2]:
            return points - board.side(card.controller) * 0.7 * value  # it returns with X = 0, or alone
        if controller != card.controller:
            points += (side - board.side(card.controller)) * value  # back to its owner
        if _warped(card):
            points += side * WARP_KEPT * value
        if _flag(card, "transformed"):
            points -= side * 0.6 * value  # it returns as its front face
        points += side * self._enters_again(card, controller)
        points += side * self._new_counters(card)
        if card.is_type("Planeswalker"):  # it returns with its printed loyalty
            loyalty = _count(card, "loyalty")
            points += side * 4.0 * (self.number(_integer(card.definition.get("loyalty")), loyalty) - loyalty)
        if any("linkedexiled" in str(n.get("kind", "")).casefold() for n in _nodes(card.rules)):
            points -= side * CARD  # it used a card it exiled as it entered
        absent = -board.side(card.controller)
        if self.delayed:
            points += absent * (board.combat(card) if card.is_type("Creature") else 1.5)
            if not card.tapped and any(n.get("kind") == "addMana" for n in _nodes(card.rules)):
                points += absent * 2.0
        elif card.id in board.attackers:
            points += absent * board.combat(card)
        elif card.tapped:
            points -= absent * 3.0  # it returns untapped
        return points

    def _new_counters(self, card: Card) -> float:
        """What changes when the counters stay behind and the ones it enters with are put again
        (a number read from its cast, X or delve, is none)."""
        counters = card.raw.get("counters")
        change = {
            str(name): -_count(card, name) for name in (counters if isinstance(counters, Mapping) else {})
            if name != "loyalty"
        }
        for rule in card.rules:
            for node in _nodes(rule.get("replacement") if isinstance(rule, Mapping) else None):
                if node.get("kind") == "putEnteringCounters" and not rule.get("condition"):
                    name = str(node.get("counter", ""))
                    change[name] = change.get(name, 0.0) + self.number(node.get("count"), 0.0)
        return sum(_COUNTER_WORTH.get(name, 4.0) * count for name, count in change.items())

    def _enters_again(self, card: Card, controller: str) -> float:
        """What the permanent's own enter triggers give `controller` (negative: they cost it)."""
        total = 0.0
        for rule in card.rules:
            if not isinstance(rule, Mapping) or rule.get("kind") != "triggeredAbility":
                continue
            if rule.get("activeFaceIndex") not in (0, None):
                continue
            event = rule.get("event") or {}
            events = event.get("events") or [event]
            if not any(
                isinstance(e, Mapping)
                and e.get("kind") == "enterBattlefield"
                and (e.get("object") or {}).get("kind") == "self"
                for e in events
            ):
                continue
            if any(n.get("kind") == "sourceLeavesBattlefield" for n in _nodes(rule.get("effects"))):
                continue  # "until it leaves": what it held returns as it takes something again
            worth = sum(
                self._enter_effect(rule, node, card, controller) for node in _nodes(rule.get("effects"))
            )
            # A condition (cast from hand, kicked) may not hold when it returns.
            total += worth * (0.5 if rule.get("condition") else 1.0)
        return total

    def _enter_effect(
        self, rule: Mapping[str, Any], node: Mapping[str, Any], card: Card, controller: str
    ) -> float:
        kind = str(node.get("kind", ""))
        amount = self.number(node.get("count", node.get("amount", node.get("quantity"))))
        subject = node.get("permanent", node.get("object", node.get("recipient")))
        chosen = isinstance(subject, Mapping) and subject.get("kind") in {"chosenTarget", "chosenTargets"}
        if kind == "sacrificePermanent" and isinstance(subject, Mapping) and subject.get("kind") == "self":
            return -self.board.value(card)
        if kind in {"takeInitiative", "becomeMonarch"}:
            return 1.75 * CARD
        if kind == "createTokens":
            return TOKEN * min(amount, 4.0)
        if kind == "putCounters":
            return (POWER + TOUGHNESS) * min(amount, 4.0) if node.get("counter") == "+1/+1" else 0.0
        if kind in {"exilePermanent", "destroyPermanent", "returnToOwnersHand"} and chosen:
            share = 0.4 if kind == "returnToOwnersHand" else 0.8
            return share * self._best_prey(rule, card, controller, None)
        if kind in {"dealDamage", "dealDividedDamage"}:
            if kind == "dealDividedDamage":
                amount = next(
                    (self.number(n.get("quantity")) for n in _nodes(rule.get("declaration"))
                     if n.get("kind") == "divideQuantityAmongTargets"), 1.0,
                )
            face = COMBAT_POWER * amount if kind == "dealDamage" else 0.0
            return max(face, 0.8 * self._best_prey(rule, card, controller, amount)) if chosen or not face else face
        if kind == "moveCards":
            # a card found, taken from the top cards or brought back (not one put back or exiled)
            place = (node.get("to") or {}).get("kind") if isinstance(node.get("to"), Mapping) else None
            return {"hand": CARD, "battlefield": 1.5 * CARD}.get(str(place), 0.0)
        worth = _PLAYER_EFFECTS.get(kind)
        if worth is None:
            return 0.0
        player = node.get("player") or {}
        theirs = player.get("kind") in {"chosenTarget", "chosenTargets", "opponentsOf"}
        if player.get("kind") == "eachPlayer":
            return 0.0
        points = worth * amount
        if player.get("kind") in {"chosenTarget", "chosenTargets"}:
            return abs(points)  # its controller picks the player it suits
        return -points if theirs else points

    def _best_prey(
        self, rule: Mapping[str, Any], card: Card, controller: str, damage: float | None
    ) -> float:
        """The best permanent an adversary of `controller` has for this enter trigger."""
        where = next(
            ((n.get("candidates") or {}).get("where") for n in _nodes(rule.get("declaration"))
             if n.get("kind") == "chooseTargets"), None,
        )
        values = [
            self.board.value(prey)
            for player in self.board.adversaries(controller)
            for prey in player.battlefield
            if prey.id != card.id and _passes(prey, where)
            and (damage is None or prey.is_type("Creature") and self.board.toughness(prey) <= damage)
        ]
        return max(values, default=0.0)

    # -- effects on a player ---------------------------------------------------------------------------

    def _player_effect(self, node: Mapping[str, Any], kind: str) -> float:
        worth = _PLAYER_EFFECTS.get(kind)
        holder = node.get("player") or node.get("controller") or (node.get("zone") or {}).get("player")
        players = self.refs(holder)
        if worth is None or not players:
            return 0.0
        if any(ref in refs for ref in players for refs in self.targets.values()):
            self.read = True
        amount = self.number(node.get("amount", node.get("count", node.get("quantity"))))
        total = 0.0
        for kind_, player_id in players:
            player = self.board.game.player(player_id) if kind_ == PLAYERS else None
            if player is None:
                continue
            points = worth * amount
            if kind == "loseLife" and amount >= player.life:
                points = -LETHAL
            elif kind in {"discardCards", "discardCard"}:
                points = worth * min(amount, len(player.hand) or _hidden_hand(player))
            elif kind == "addPlayerCounters":
                points = amount * (-30.0 if node.get("counter") in {"poison", "rad"} else 3.0)
            total += self.board.side(player_id) * points
        return total


def _hidden_hand(player: Any) -> int:
    hand = player.raw.get("hand")
    return len(hand) if isinstance(hand, list) else int(player.raw.get("handCount") or 0)


def _count(card: Card, counter: str) -> float:
    counters = card.raw.get("counters")
    value = counters.get(counter, 0) if isinstance(counters, Mapping) else 0
    return float(value) if isinstance(value, (int, float)) else 0.0


_COUNTER_WORTH = {
    "+1/+1": POWER + TOUGHNESS, "-1/-1": -(POWER + TOUGHNESS), "stun": -8.0,
    # what a permanent waits to lose: impending creatures, a thawing land
    "time": -6.0, "ice": -4.0,
}
"""A counter's worth to the permanent's controller (any other kind: 4)."""


def _integer(value: Any) -> int | None:
    text = str(value)
    return int(text) if text.isdecimal() else None


_PLAYER_EFFECTS: dict[str, float] = {
    "gainLife": 2.0,
    "loseLife": -3.0,
    "drawCards": CARD,
    "drawCard": CARD,
    "discardCards": -15.0,
    "discardCard": -15.0,
    "discardHand": -30.0,
    "mill": -1.0,
    "sacrificePermanents": -20.0,
    "addPlayerCounters": 3.0,
    "lookAtTopCards": 3.0,
    "createTokens": TOKEN,
    "investigate": CARD / 2,
    "revealHand": -2.0,
}
"""Points per unit for the player an effect applies to."""

_PERMANENT_EFFECTS: dict[str, Callable[[_Reading, Mapping[str, Any], Card], float]] = {
    "exilePermanent": _Reading._exile,
    "destroyPermanent": _Reading._destroy,
    "sacrificePermanent": lambda reading, node, card: reading._loss(card),
    "returnToOwnersHand": _Reading._bounce,
    "tapPermanent": _Reading._tap,
    "untapPermanent": _Reading._untap,
    "phaseOutPermanent": _Reading._phase_out,
    "putCounters": _Reading._counters,
    "modifyPowerToughness": _Reading._power_toughness,
    "setBasePowerToughness": _Reading._base_power_toughness,
    "grantKeyword": _Reading._keyword,
    "installLoseAllAbilities": _Reading._silence,
    "gainControlPermanent": _Reading._control,
    "goadPermanents": _Reading._goad,
    "modifySubtypeSet": _Reading._subtypes,
    "becomeCreature": _Reading._animate,
}


__all__ = ("PREFIX", "TargetChoice", "choose_trigger_targets", "chooses_trigger_targets")
