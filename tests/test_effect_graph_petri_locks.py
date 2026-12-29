"""What a permanent forbids or taxes while it is on the battlefield, for both players (rules as compiled)."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.proof_search import AndOrSearch
from deepdeck_examples.effect_graph.turn_tree import TurnTree
from deepdeck_examples.effect_graph.win_share import WinShare

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "locks_ir.json").read_text(encoding="utf-8"))["cards"]


def plain(name: str, line: str, cost: str = "", **more: str) -> dict[str, Any]:
    return {"name": name, "typeLine": line, "manaCost": cost, "rules": [], **more}


FOREST = plain("Forest", "Basic Land — Forest")
BEAR = plain("Bear", "Creature — Bear", "{1}{G}", power="2", toughness="2")
ALL = {**CARDS, "Forest": FOREST, "Bear": BEAR}
SIDES = ["me", "opponent"]


def across(side: str) -> str:
    return "opponent" if side == "me" else "me"


class Table:
    """`lock` in play under `keeper`, and `side` with cards in hand, in play and in its graveyard."""

    def __init__(self, lock: str, keeper: str, side: str, hand: Sequence[str] = (), play: Sequence[str] = (),
                 grave: Sequence[str] = (), turn: str | None = None, step: str = "main1", mana: Mapping[str, int] | None = None,
                 copies: int = 1, zone: str = "bf", also: Sequence[str] = ()) -> None:
        decks: dict[str, list[dict[str, Any]]] = {q: [FOREST] * 8 for q in SIDES}
        decks[keeper] += [ALL[lock]] * 4
        decks[side] += [ALL[c] for c in {*hand, *play, *grave, *also} for _ in range(2)]
        self.side, self.net = side, build_petri_net(decks["me"], decks["opponent"])
        m = initial_marking(self.net, active=turn or side, step=step, life=20)
        self.put(m, side, hand, "hand")
        self.put(m, side, grave, "gy")
        self.put(m, side, play, "bf")
        self.put(m, keeper, [lock] * copies, zone)
        for color, n in (mana or {"W": 3, "U": 3, "B": 3, "R": 3, "G": 3}).items():
            m[f"mana:{side}:{color}"] = n
            m[f"mana:{side}"] = m.get(f"mana:{side}", 0) + n
        self.marking = self.net.settle(m)

    def put(self, m: dict[str, float], side: str, cards: Sequence[str], zone: str) -> None:
        for c in cards:
            m[f"{zone}:{side}:{c}"] = m.get(f"{zone}:{side}:{c}", 0) + 1
            if zone in {"hand", "gy"}:
                m[f"{zone}:{side}"] = m.get(f"{zone}:{side}", 0) + 1
                continue
            m[f"perms:{side}"] = m.get(f"perms:{side}", 0) + 1
            for word in ("Creature", "Artifact", "Enchantment", "Planeswalker"):
                if word in ALL[c]["typeLine"] and (counted := f"{word.lower()}s:{side}") in self.net.places:
                    m[counted] = m.get(counted, 0) + 1
            for place, weight in self.net.cards[f"{side}:{c}"]["presence"]:
                m[place] = m.get(place, 0) + weight.value(m)

    def moves(self, card: str, kind: str = "cast", marking: dict[str, float] | None = None) -> list[Any]:
        return [t for t in self.net.enabled_transitions(self.marking if marking is None else marking)
                if t.side == self.side and t.card == card and t.kind == kind]

    def may(self, card: str, kind: str = "cast", marking: dict[str, float] | None = None) -> bool:
        return bool(self.moves(card, kind, marking))

    def after(self, card: str, kind: str = "cast") -> dict[str, float]:
        """The position once the first such move was made and what it put on the stack resolved."""
        m = self.net.settle(self.net.fire(self.marking, self.moves(card, kind)[0]))
        return self.net.settle(self.net.resolve_held(m)) if self.net.waiting(m) else m

    def costs(self, card: str) -> float:
        """The mana the cheapest cast takes."""
        pool = f"mana:{self.side}"
        return min(self.marking[pool] - self.net.fire(self.marking, t).get(pool, 0) for t in self.moves(card))


def counts(table: Table) -> set[str]:
    """The places that count the spells cast this turn."""
    return {*table.net.cast_counts, *(p for p in table.net.places if p.startswith("storm:"))}


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("keeper", SIDES)
def test_one_spell_each_turn(side: str, keeper: str) -> None:
    for copies in (1, 2):
        table = Table("Rule of Law", keeper, side, hand=["Lightning Bolt", "Bear"], copies=copies)
        assert table.may("Lightning Bolt") and table.may("Bear")
        after = table.after("Bear")
        assert not table.may("Lightning Bolt", marking=after)
        # the count starts again with the turn, and nothing holds once the enchantment is gone
        fresh = {p: n for p, n in after.items() if p not in counts(table)}
        assert table.may("Lightning Bolt", marking=fresh)
        gone = {p: n for p, n in after.items() if p != f"bf:{keeper}:Rule of Law"}
        assert table.may("Lightning Bolt", marking=gone)


def test_the_count_starts_again_as_the_turn_does() -> None:
    table = Table("Rule of Law", "opponent", "me", hand=["Lightning Bolt", "Bear"])
    cast = [p for p in counts(table) if table.after("Bear").get(p)]
    assert cast and all(any(p in t.resets for t in table.net.transitions.values()) for p in cast)


@pytest.mark.parametrize("side", SIDES)
def test_one_noncreature_spell_each_turn(side: str) -> None:
    table = Table("Deafening Silence", across(side), side, hand=["Lightning Bolt", "Bear", "Boomerang"])
    assert table.may("Lightning Bolt", marking=table.after("Bear"))
    spent = table.after("Lightning Bolt")
    assert not table.may("Boomerang", marking=spent) and table.may("Bear", marking=spent)


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("lock", ["Null Rod", "Collector Ouphe", "Karn, the Great Creator"])
def test_no_activated_ability_of_an_artifact(lock: str, side: str) -> None:
    for keeper in SIDES:
        table = Table(lock, keeper, side, play=["Sol Ring", "Mother of Runes"])
        free = lock.startswith("Karn") and keeper == side  # "artifacts your opponents control"
        assert table.may("Sol Ring", "mana") is free
        assert table.may("Mother of Runes", "activate")


@pytest.mark.parametrize("side", SIDES)
def test_no_spell_from_anywhere_other_than_the_hand(side: str) -> None:
    table = Table("Drannith Magistrate", across(side), side, hand=["Lightning Bolt"], grave=["Faithless Looting"])
    assert table.may("Lightning Bolt") and not table.may("Faithless Looting")
    own = Table("Drannith Magistrate", side, side, hand=["Lightning Bolt"], grave=["Faithless Looting"])
    assert own.may("Lightning Bolt") and own.may("Faithless Looting")


@pytest.mark.parametrize("side", SIDES)
def test_nothing_enters_nor_is_cast_from_a_graveyard(side: str) -> None:
    for keeper in SIDES:
        table = Table("Grafdigger's Cage", keeper, side, hand=["Reanimate"], grave=["Faithless Looting", "Bear"])
        assert not table.may("Faithless Looting")
        if table.may("Reanimate"):
            after = table.after("Reanimate")
            assert not any(n for p, n in after.items() if p.startswith(("bf:", "new:")) and p.endswith(":Bear"))


@pytest.mark.parametrize("side", SIDES)
def test_only_when_a_sorcery_could_be_cast(side: str) -> None:
    keeper = across(side)
    hand = ["Lightning Bolt", "Counterspell", "Bear"]
    own = Table("Teferi, Time Raveler", keeper, side, hand=hand)
    assert own.may("Lightning Bolt") and own.may("Bear")
    for step in ("main1", "end"):
        other_turn = Table("Teferi, Time Raveler", keeper, side, hand=hand, turn=keeper, step=step)
        assert not other_turn.may("Lightning Bolt")
        gone = {p: n for p, n in other_turn.marking.items() if p != f"bf:{keeper}:Teferi, Time Raveler"}
        assert other_turn.may("Lightning Bolt", marking=gone)
    mine = Table("Teferi, Time Raveler", side, side, hand=hand, turn=keeper)
    assert mine.may("Lightning Bolt")


def test_a_counterspell_is_closed_on_the_turn_of_its_controller() -> None:
    """A spell of mine that would wait for an answer: the opponent's Counterspell cannot be cast at it."""
    table = Table("Teferi, Time Raveler", "me", "opponent", hand=["Counterspell"], turn="me")
    counters = [t for t in table.net.transitions.values() if t.side == "opponent" and t.card == "Counterspell" and t.kind == "cast"]
    assert counters
    holds = "bf:me:Teferi, Time Raveler"
    for t in counters:
        assert any(g.family == "prohibition" and g.place == holds and not g.holds(table.marking) for g in t.guards)


@pytest.mark.parametrize("side", SIDES)
def test_a_spell_dearer_than_the_lands_of_its_caster(side: str) -> None:
    keeper = across(side)
    for lands, cast in ((1, False), (2, True)):
        table = Table("Lavinia, Azorius Renegade", keeper, side, hand=["Counterspell", "Boomerang", "Bear"])
        table.marking[f"lands:{side}"] = lands
        assert table.may("Boomerang") is cast and table.may("Bear")


@pytest.mark.parametrize("side", SIDES)
def test_a_tax_is_paid_whatever_its_source_does(side: str) -> None:
    keeper, lock = across(side), "Thalia, Guardian of Thraben"
    assert Table(lock, keeper, side, hand=["Lightning Bolt"], copies=0).costs("Lightning Bolt") == 1
    for zone in ("bf", "new", "tapped", "atk"):
        table = Table(lock, keeper, side, hand=["Lightning Bolt", "Bear"], zone=zone, turn=keeper if zone == "atk" else side,
                      step="attack" if zone == "atk" else "main1")
        if table.moves("Lightning Bolt"):
            assert table.costs("Lightning Bolt") == 2, zone
        else:
            assert zone == "atk"
        assert not table.moves("Bear") or table.costs("Bear") == 2
    for keeper in SIDES:  # two taxes add up, one lost with its source
        table = Table("Sphere of Resistance", keeper, side, hand=["Lightning Bolt"], copies=2)
        assert table.costs("Lightning Bolt") == 3
        table.marking[f"bf:{keeper}:Sphere of Resistance"] = 1
        assert table.costs("Lightning Bolt") == 2
    one_each = Table(lock, across(side), side, hand=["Lightning Bolt"], play=[lock])
    assert one_each.costs("Lightning Bolt") == 3


@pytest.mark.parametrize("side", SIDES)
def test_at_least_three_mana_while_untapped(side: str) -> None:
    for keeper in SIDES:
        for copies in (1, 2):
            table = Table("Trinisphere", keeper, side, hand=["Lightning Bolt", "Bear", "Drannith Magistrate"], copies=copies)
            assert table.costs("Lightning Bolt") == table.costs("Bear") == 3
        tapped = Table("Trinisphere", keeper, side, hand=["Lightning Bolt", "Bear"], zone="tapped")
        assert tapped.costs("Lightning Bolt") == 1 and tapped.costs("Bear") == 2


def test_the_three_mana_are_counted_after_taxes_and_discounts() -> None:
    for more, cost in (("Thalia, Guardian of Thraben", 3), ("Ruby Medallion", 3)):
        table = Table("Trinisphere", "me", "me", hand=["Lightning Bolt", "Boomerang"], play=[more])
        assert table.costs("Lightning Bolt") == cost
    taxed = Table("Trinisphere", "me", "me", hand=["Bear"], play=["Sphere of Resistance"] * 2)
    assert taxed.costs("Bear") == 4  # {1}{G} and two taxes: over three already


@pytest.mark.parametrize("side", SIDES)
def test_a_tax_except_during_its_casters_turn(side: str) -> None:
    for keeper in SIDES:
        own = Table("Defense Grid", keeper, side, hand=["Lightning Bolt"])
        assert own.costs("Lightning Bolt") == 1
        abroad = Table("Defense Grid", keeper, side, hand=["Lightning Bolt"], turn=across(side))
        assert abroad.costs("Lightning Bolt") == 4


def test_what_a_permanent_gives_leaves_with_it() -> None:
    for lock, place, holder in (("Exploration", "extraLand:me", "me"), ("Leyline of the Void", "gyExile:opponent", "me")):
        net = build_petri_net([CARDS[lock], CARDS["Boomerang"], FOREST] * 4, [FOREST] * 12)
        given = {p for p, _ in net.cards[f"{holder}:{lock}"]["presence"]}
        assert place in given
        leaves = [t for t in net.transitions.values() if t.kind in {"cast", "resolve"} and t.card == "Boomerang" and
                  any(p == f"bf:me:{lock}" for p, _ in t.inputs)]
        assert leaves
        for t in leaves:
            assert any(p == place for p, _ in t.inputs), t.id


@pytest.mark.parametrize("side", SIDES)
def test_a_source_that_lost_its_abilities_asks_for_nothing(side: str) -> None:
    lock = "Thalia, Guardian of Thraben"
    table = Table(lock, across(side), side, hand=["Turn to Frog", "Lightning Bolt"])
    assert table.costs("Lightning Bolt") == 2
    frog = next(t for t in table.moves("Turn to Frog") if (f"bf:{across(side)}:{lock}") in {p for p, _ in t.inputs})
    after = table.net.settle(table.net.fire(table.marking, frog))
    if table.net.waiting(after):
        after = table.net.settle(table.net.resolve_held(after))
    table.marking = after
    assert table.costs("Lightning Bolt") == 1


def test_the_tree_takes_the_lock_away_first() -> None:
    """Three damage to win, the red mana in an artifact Null Rod keeps closed: Null Rod goes back to its owner's hand."""
    table = Table("Null Rod", "opponent", "me", hand=["Boomerang", "Lightning Bolt"], play=["Mox Ruby"], mana={"U": 2})
    net, marking = table.net, {**table.marking, "lifeLost:opponent": 17.0}
    proof = AndOrSearch(net, "me").prove(marking, max_nodes=3000, max_seconds=60)
    assert proof.status == "proven" and proof.line[0][0][0].transition == "cast:me:Boomerang@Null Rod"
    tree = TurnTree(WinShare(AndOrSearch(net, "me")), Counter(),
                    [CARDS[c] for c in ("Boomerang", "Lightning Bolt", "Mox Ruby")] + [FOREST], [CARDS["Null Rod"], FOREST])
    tree.compte(marking)
    tree.root, tree.base = marking, tree.anonymes(marking)
    after = tree.tour("me", marking, marking, {q: ["Forest"] * 20 for q in SIDES})
    assert after["lifeLost:opponent"] == 20 and after["hand:opponent:Null Rod"] == 1


def test_a_lock_no_move_reads_is_reported() -> None:
    net = build_petri_net([CARDS["Meekstone"], FOREST] * 4, [FOREST] * 8)
    assert net.unclassified["prohibition:doesNotUntap"]
    net = build_petri_net([CARDS["Spirit of the Labyrinth"], FOREST] * 4, [FOREST] * 8)
    assert net.unclassified["prohibition:drawLimitPerTurn"]
    net = build_petri_net([CARDS["Suppression Field"], CARDS["Mother of Runes"], FOREST] * 4, [CARDS["Lightning Bolt"], FOREST] * 4)
    assert net.unclassified["cost:modifyActivationCost"]
