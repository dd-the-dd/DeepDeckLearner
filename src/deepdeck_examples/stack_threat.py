"""What an opposing stack object does if it resolves, and what a counter costs, from the Engine IR.

A counter is a card (two with a pitch cost, plus life) spent on one object. It is worth it
when the object matters: a pump that turns an attacker lethal, burn that kills us, a
reanimation. It is not worth it on a mana rock or a cantrip artifact (Lotus Petal,
Mishra's Bauble), which change nothing the counter could not answer later.

`stack_impact` reads only the IR of the object (its ability rule, or the card's spell
rules, or for a permanent spell what the permanent offers) and the visible board.
`None` means the IR says nothing decisive: the caller keeps its generic value.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from deepdeck_agent import Action, Card, Game

from .engine_targets import target_references

MINOR_EFFECTS = frozenset(
    {
        "addMana",
        "bind",
        "drawCards",
        "lookAtTopCards",
        "revealCards",
        "scry",
        "shuffleLibrary",
        "surveil",
    }
)
"""Effects that only make mana or move cards around the library: nothing to stop at once."""
WRAPPERS = frozenset(
    {"conditional", "installDelayedStepTrigger", "optionalEffects", "forEachPlayer"}
)
COMBAT_STEPS = (
    "upkeep",
    "draw",
    "precombat",
    "beginningofcombat",
    "declareattackers",
    "declareblockers",
)
"""Steps of its controller's turn from which a creature can still deal combat damage."""

MINOR_VALUE = 8.0
"""Interaction points for countering a mana-or-cantrip object."""
LETHAL_VALUE = 400.0
"""Interaction points for countering an object that can kill us this turn."""
PUMP_POINTS = 9.0
"""Points per power a pump adds (a creature's power is worth 9 in `permanent_value`)."""
DAMAGE_POINTS = 6.0
REANIMATION_VALUE = 90.0
"""A reanimation whose target is unknown: a large threat put into play for little mana."""
PITCH_CARD = 45.0
"""The extra card a pitch cost exiles (a 2-for-1)."""
LIFE_POINT = 3.0
"""One life paid, at 10 life or more; scaled up below."""


@dataclass(frozen=True)
class StackImpact:
    kind: str
    """"minor", "pump", "damage", "reanimation"."""
    value: float
    urgent: bool = False
    """It can win the game this turn, or puts a large threat into play: answer it now."""

    @property
    def minor(self) -> bool:
        return self.kind == "minor"


def _effects(nodes: Any) -> Iterator[Mapping[str, Any]]:
    """Every effect of a list of effects, through conditionals and delayed triggers."""
    if not isinstance(nodes, list):
        return
    for node in nodes:
        if not isinstance(node, Mapping):
            continue
        if node.get("kind") in WRAPPERS:
            for key in ("effects", "then", "else"):
                yield from _effects(node.get(key))
            continue
        yield node


def _rule_effects(rule: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return list(_effects(rule.get("effects")))


def _sacrifices_self(rule: Mapping[str, Any]) -> bool:
    return any(
        isinstance(cost, Mapping)
        and cost.get("kind") == "sacrificePermanent"
        and (cost.get("permanent") or {}).get("kind") == "self"
        for cost in rule.get("costs") or []
    )


def _is_type(card: Card, card_type: str) -> bool:
    return card_type.casefold() in card.type_line.casefold()


def _minor_permanent(card: Card) -> bool:
    """A noncreature permanent whose only abilities make mana or sacrifice it for a
    mana-or-cantrip effect: it gives nothing a counter must stop now."""
    rules = [rule for rule in card.rules if isinstance(rule, Mapping)]
    abilities = [rule for rule in rules if rule.get("kind") != "keywordAbility"]
    if not abilities:
        return False
    for rule in abilities:
        kind = rule.get("kind")
        effects = _rule_effects(rule)
        if not effects or any(effect.get("kind") not in MINOR_EFFECTS for effect in effects):
            return False
        if kind == "manaAbility":
            continue
        if kind == "activatedAbility" and _sacrifices_self(rule):
            continue
        return False
    return True


def _target_of(
    item: Mapping[str, Any], effect: Mapping[str, Any], key: str
) -> dict[str, Any] | None:
    reference = effect.get(key)
    if not isinstance(reference, Mapping) or reference.get("kind") not in {
        "chosenTarget",
        "chosenTargets",
    }:
        return None
    return target_references(item.get("targets")).get(str(reference.get("id", "")))


def _amount(value: Any, item: Mapping[str, Any]) -> int | None:
    """An integer amount, the object's announced X, or None when it is not known yet."""
    if not isinstance(value, Mapping):
        return None
    if value.get("kind") == "integer" and isinstance(value.get("value"), int):
        return int(value["value"])
    if value.get("kind") == "decisionResult":
        decisions = item.get("decisions")
        chosen = (
            decisions.get(str(value.get("decisionId", "")))
            if isinstance(decisions, Mapping)
            else None
        )
        return (
            int(chosen)
            if isinstance(chosen, (int, float)) and not isinstance(chosen, bool)
            else None
        )
    return None


def _power_to_damage(card: Card) -> bool:
    """The creature has a rule dealing damage equal to its own power (a fling on death)."""
    for rule in card.rules:
        if not isinstance(rule, Mapping):
            continue
        for effect in _rule_effects(rule):
            amount = effect.get("amount")
            if (
                effect.get("kind") == "dealDamage"
                and isinstance(amount, Mapping)
                and amount.get("kind") == "powerOf"
                and (amount.get("object") or {}).get("kind") == "self"
            ):
                return True
    return False


def _attacking(game: Game, creature: Card) -> bool:
    combat = game.raw.get("combat")
    attackers = combat.get("attackers", []) if isinstance(combat, Mapping) else []
    return any(
        isinstance(entry, Mapping) and entry.get("attackerId") == creature.id for entry in attackers
    )


def _can_hit_this_turn(game: Game, creature: Card) -> bool:
    if _attacking(game, creature):
        return True
    active = game.active_player
    step = game.step.casefold().replace("_", "")
    return (
        active is not None
        and active.id == creature.controller
        and not creature.tapped
        and not creature.raw.get("summoningSick", False)
        and any(step.startswith(name) for name in COMBAT_STEPS)
    )


def _pump(
    game: Game, me: str, item: Mapping[str, Any], effect: Mapping[str, Any]
) -> StackImpact | None:
    reference = _target_of(item, effect, "object")
    if reference is None or reference.get("kind") != "permanent":
        return None
    creature = game.permanent(str(reference.get("instanceId", "")))
    if creature is None or creature.controller == me or not _is_type(creature, "Creature"):
        return None
    amount = _amount(effect.get("power"), item)
    if amount is not None and amount <= 0:
        return None
    life = game.me.life
    if _can_hit_this_turn(game, creature):
        # An unknown X (a pitch-paid X, say) can be as large as their hand allows.
        damage = None if amount is None else max(0, creature.power) + amount
        if damage is not None and _power_to_damage(creature):
            damage *= 2
        if damage is None or damage >= life:
            return StackImpact("pump", LETHAL_VALUE, urgent=True)
    return StackImpact("pump", PUMP_POINTS * (amount if amount is not None else 3))


def _damage(
    game: Game, me: str, item: Mapping[str, Any], effect: Mapping[str, Any]
) -> StackImpact | None:
    recipient = effect.get("recipient")
    hits_me = False
    if isinstance(recipient, Mapping) and recipient.get("kind") == "opponentsOf":
        hits_me = True
    else:
        reference = _target_of(item, effect, "recipient")
        hits_me = (
            reference is not None
            and reference.get("kind") == "player"
            and reference.get("playerId") == me
        )
    if not hits_me:
        return None
    amount = _amount(effect.get("amount"), item)
    if amount is None:
        return None
    if amount >= game.me.life:
        return StackImpact("damage", LETHAL_VALUE, urgent=True)
    return StackImpact("damage", DAMAGE_POINTS * amount)


def _reanimation(
    game: Game, item: Mapping[str, Any], effect: Mapping[str, Any]
) -> StackImpact | None:
    from .strategic_graph import permanent_value

    destination = effect.get("to")
    if not isinstance(destination, Mapping) or destination.get("kind") != "battlefield":
        return None
    reference = _target_of(item, effect, "cards")
    if reference is None:
        return None
    card = game.card(str(reference.get("instanceId", "")))
    value = permanent_value(card) if card is not None else REANIMATION_VALUE
    return StackImpact("reanimation", value, urgent=value >= REANIMATION_VALUE)


def stack_impact(game: Game, me: str, item: Mapping[str, Any]) -> StackImpact | None:
    """What the opposing stack object `item` does when it resolves, or None when its IR has
    nothing this reads (the caller's generic value stands)."""
    raw = item.get("card")
    if not isinstance(raw, dict):
        return None
    card = Card(raw)
    ability = item.get("abilityRule")
    if isinstance(ability, Mapping):
        rules = [ability]
    elif _is_type(card, "Instant") or _is_type(card, "Sorcery"):
        rules = [
            r for r in card.rules if isinstance(r, Mapping) and r.get("kind") == "spellAbility"
        ]
    else:
        if _is_type(card, "Creature") or _is_type(card, "Planeswalker"):
            return None
        return StackImpact("minor", MINOR_VALUE) if _minor_permanent(card) else None
    effects = [effect for rule in rules for effect in _rule_effects(rule)]
    if not effects:
        return None
    found: list[StackImpact] = []
    for effect in effects:
        kind = effect.get("kind")
        impact = None
        if kind == "modifyPowerToughness":
            impact = _pump(game, me, item, effect)
        elif kind == "dealDamage":
            impact = _damage(game, me, item, effect)
        elif kind == "moveCards":
            impact = _reanimation(game, item, effect)
        if impact is not None:
            found.append(impact)
    if found:
        return max(found, key=lambda impact: (impact.urgent, impact.value))
    if all(effect.get("kind") in MINOR_EFFECTS for effect in effects):
        return StackImpact("minor", MINOR_VALUE)
    return None


BASIC_LAND_TYPES = ("Plains", "Island", "Swamp", "Mountain", "Forest")
"""A land with a basic land type taps for mana without a printed ability (CR 305.6)."""


def _mana_symbols(cost: str) -> int:
    total = 0
    for symbol in cost.replace("}", "").split("{")[1:]:
        if symbol.isdigit():
            total += int(symbol)
        elif symbol and symbol not in {"X", "Y", "Z"}:
            total += 1
    return total


def soft_counter_tax(card: Card) -> int | None:
    """The mana the target's controller may pay to keep a "counter unless its controller pays"
    spell (Daze, Spell Pierce, Mana Leak) from countering, read from the IR: a `tryPayCost`
    of mana by the controller of the chosen target, then a counter when it was not paid.
    None for a hard counter or anything else."""
    for rule in card.rules:
        if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
            continue
        effects = list(rule.get("effects") or [])
        counters = any(
            effect.get("kind") in {"counterStackObject", "counterSpell"}
            for effect in _effects(effects)
        )
        for effect in effects:
            if not isinstance(effect, Mapping) or effect.get("kind") != "tryPayCost":
                continue
            player = effect.get("player") or {}
            cost = effect.get("cost") or {}
            if (
                counters
                and player.get("kind") == "controllerOf"
                and (player.get("object") or {}).get("kind") == "chosenTarget"
                and cost.get("kind") == "payMana"
            ):
                return _mana_symbols(str(cost.get("manaCost") or ""))
    return None


def payable_mana(game: Game, player_id: str) -> int:
    """Mana `player_id` can still make at once: untapped lands with a basic land type or a
    mana ability, other untapped permanents with a mana ability, and the floating pool.
    A fetchland makes none (its ability finds a land; it does not add mana)."""
    player = game.player(player_id)
    if player is None:
        return 0
    count = 0
    for card in player.battlefield:
        if card.tapped:
            continue
        if _is_type(card, "Land") and any(t in card.type_line for t in BASIC_LAND_TYPES) or any(
            isinstance(rule, Mapping)
            and any(effect.get("kind") == "addMana" for effect in _rule_effects(rule))
            and not any(
                isinstance(c, Mapping) and c.get("kind") == "sacrificePermanent"
                for c in rule.get("costs") or []
            )
            for rule in card.rules
        ):
            count += 1
    pool = player.raw.get("manaPool", [])
    return count + (len(pool) if isinstance(pool, list) else 0)


def counter_cost(game: Game, action: Action) -> tuple[int, int]:
    """(cards, life) an action pays beyond its source card: a pitched card, life."""
    decisions = action.raw.get("decisions")
    if not isinstance(decisions, Mapping):
        return 0, 0
    cards: set[str] = set()
    for key, value in decisions.items():
        if "exile" not in key.casefold() and "discard" not in key.casefold():
            continue
        for entry in value if isinstance(value, list) else [value]:
            inner = entry.get("card", entry) if isinstance(entry, Mapping) else entry
            identifier = inner.get("instanceId") if isinstance(inner, Mapping) else inner
            if isinstance(identifier, str) and game.card(identifier) is not None:
                cards.add(identifier)
    life = 0
    alternative = decisions.get("effectiveAlternativeCost")
    if decisions.get("useAlternativeCost") and isinstance(alternative, Mapping):
        for cost in alternative.get("costs") or []:
            if isinstance(cost, Mapping) and cost.get("kind") == "payLife":
                life += _amount(cost.get("amount"), {}) or 0
    return len(cards), life


def counter_cost_points(game: Game, action: Action) -> float:
    cards, life = counter_cost(game, action)
    scale = max(1.0, 10.0 / max(1, game.me.life))
    return PITCH_CARD * cards + LIFE_POINT * life * scale
