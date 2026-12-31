"""Blocks read from the creatures the Engine shows, one by one.

The net counts creatures by kind: two copies of a card, or every creature it cannot name, are one kind with
one size, their average. This module gives what the declaration needs beside it: a creature's own size
(`size`), which copy a block is best made with (`block_rank`), and a block that keeps the defender alive
when finishing would lose the game (`saving_block`)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping

from deepdeck_agent import Action, Card, Decision, Game

from .strategic_graph import _engine_keywords, block_cannot_complete, combat_keywords


def size(game: Game, card: Card) -> tuple[float, float]:
    """A creature's power and toughness now: the ones the Engine computes (a static, a pump) when it shows
    them, else the printed ones with its counters and modifiers."""
    stats = (game.raw.get("calculatedStats") or {}).get(card.id)
    if isinstance(stats, Mapping) and "currentPower" in stats and "currentToughness" in stats:
        return float(stats["currentPower"] or 0), float(stats["currentToughness"] or 0)
    return float(card.power), float(card.toughness)


def block_rank(decision: Decision, action: Action) -> tuple[int, float]:
    """How good a creature is for this block, the least first: it kills the attacker and lives, it lives, it
    kills it, it does neither; among equals the smallest, so the larger copy stays free."""
    game = decision.game
    blocker, attacker = game.permanent(action.blocker_id or action.card_instance_id), game.permanent(action.attacker_id)
    if blocker is None or attacker is None:
        return 3, 0.0
    (power, toughness), (against, life) = size(game, blocker), size(game, attacker)
    lives = toughness - _marked(blocker) > against and "deathtouch" not in _keywords(game, attacker)
    kills = power >= life - _marked(attacker) or power > 0 and "deathtouch" in _keywords(game, blocker)
    return 3 - 2 * int(lives) - int(kills), power + toughness


def saving_block(decision: Decision) -> Action | None:
    """A legal block to make now when the damage the attackers in sight deal me as they stand is lethal and
    single blocks still on offer bring it under my life; None when it is not lethal, or when no such blocks
    are enough. Only what the Engine offers is used, so evasion is its own; trample goes through for what is
    past the blocker's toughness; an attacker with menace, which one creature cannot block, is not counted as
    stopped. Life gained or damage prevented during the combat is not known here."""
    game = decision.game
    blockers: dict[str, list[Card]] = defaultdict(list)
    combat = game.raw.get("combat") or {}
    for entry in combat.get("blockers") or []:
        card = game.permanent(str(entry.get("blockerId")))
        if card is not None:
            blockers[str(entry.get("attackerId"))].append(card)
    attackers = [card for entry in combat.get("attackers") or []
                 if str(entry.get("defendingPlayerId") or decision.player_id) == decision.player_id
                 and "planeswalker" not in str(entry.get("defender"))
                 and (card := game.permanent(str(entry.get("attackerId")))) is not None]
    needed = sum(_through(game, card, blockers[card.id]) for card in attackers) - game.me.life + 1
    if needed <= 0:
        return None
    offers: dict[str, list[tuple[Action, float]]] = {}
    for attacker in attackers:
        if blockers[attacker.id] or "menace" in _keywords(game, attacker):
            continue
        whole = _through(game, attacker, [])
        for action in decision.actions_of("declareBlocker"):
            blocker = game.permanent(action.blocker_id or action.card_instance_id)
            if action.attacker_id != attacker.id or blocker is None or block_cannot_complete(decision, action):
                continue
            stopped = whole - _through(game, attacker, [blocker])
            if stopped > 0:
                offers.setdefault(attacker.id, []).append((action, stopped))
    for found in offers.values():
        found.sort(key=lambda offer: (-offer[1], block_rank(decision, offer[0])))
    taken: dict[str, tuple[str, Action, float]] = {}  # blocker -> (attacker, the block, what it stops)

    def assign(attacker: str, tried: set[str]) -> bool:
        """`attacker` blocked, the blockers taken already moved to other attackers of theirs when needed."""
        for action, stopped in offers[attacker]:
            blocker = str(action.blocker_id or action.card_instance_id)
            if blocker in tried:
                continue
            tried.add(blocker)
            if blocker not in taken or assign(taken[blocker][0], tried):
                taken[blocker] = (attacker, action, stopped)
                return True
        return False

    for attacker_id in sorted(offers, key=lambda a: -offers[a][0][1]):
        if assign(attacker_id, set()) and sum(stopped for _, _, stopped in taken.values()) >= needed:
            return max(taken.values(), key=lambda block: block[2])[1]
    return None


def _through(game: Game, attacker: Card, blockers: list[Card]) -> float:
    """The combat damage an attacker deals the player it attacks."""
    keywords = _keywords(game, attacker)
    if "infect" in keywords:
        return 0.0  # (poison, not life)
    dealt = max(0.0, size(game, attacker)[0]) * (2 if "doublestrike" in keywords else 1)
    if not blockers:
        return dealt
    if "trample" not in keywords:
        return 0.0
    lethal = sum(1.0 if "deathtouch" in keywords else max(0.0, size(game, b)[1] - _marked(b)) for b in blockers)
    return max(0.0, dealt - lethal)


def _marked(card: Card) -> float:
    return float(card.raw.get("damageMarked") or 0)


def _keywords(game: Game, card: Card) -> frozenset[str]:
    return _engine_keywords(game, card.id) | combat_keywords(card)
