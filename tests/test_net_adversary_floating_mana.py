"""The search taps more than a move needs when a later card needs the mana left over: a land
making two colours at once whose second colour a known draw needs floats it (CR 106.4), and a
land a bounce land or an ability returns is tapped for mana first (the `@tapped` move). From
hand-built IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Mover
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}


def _bolt(name: str, cost: str, draws: bool = False) -> dict[str, Any]:
    draw = [{"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": YOU}] if draws else []
    return {"name": name, "typeLine": "Instant", "manaCost": cost, "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "candidates": {"kind": "anyTarget"}, "minimum": 1, "maximum": 1}]},
        "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 3},
                     "recipient": {"kind": "chosenTarget", "id": "target"}, "source": SELF}, *draw]}]}


def _land(name: str, mana: str, *, bounce: bool = False) -> dict[str, Any]:
    rules: list[dict[str, Any]] = [{"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
                                    "effects": [{"kind": "addMana", "mana": mana, "player": YOU}]}]
    if bounce:  # enters tapped; when it enters, return a land you control to its owner's hand
        rules += [
            {"kind": "replacementEffect", "source": SELF, "event": {"kind": "wouldEnterBattlefield", "object": SELF},
             "replacement": [{"kind": "setEnteringState", "object": SELF, "tapped": True}]},
            {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
             "effects": [{"kind": "choosePermanents", "id": "land", "player": YOU,
                          "minimum": {"kind": "integer", "value": 1}, "maximum": {"kind": "integer", "value": 1},
                          "candidates": {"kind": "permanents", "controller": YOU,
                                         "where": {"kind": "cardTypeContains", "value": "Land"}}},
                         {"kind": "returnToOwnersHand", "object": {"kind": "decisionResult", "decisionId": "land"}}]}]
    return {"name": name, "typeLine": "Land", "manaCost": "", "rules": rules}


BIG, BLUE = _bolt("Big Bolt", "{2}{R}", draws=True), _bolt("Blue Bolt", "{U}")
TWIN, PLAIN = _land("Twin", "{U}{R}"), _land("Plain", "{W}")
BOUNCE, SHORE = _land("Bounce", "{U}{R}", bounce=True), _land("Shore", "{U}")
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}", "power": "2", "toughness": "2", "rules": []}


def _floating(their_life: int) -> tuple[Any, dict[str, float]]:
    # Twin ({U}{R}) and two Plains untapped; the blue Bolt known on top of the library. Big Bolt
    # paid minimally (Twin and a Plain) spends the U on its generic; with both Plains tapped too,
    # the generic takes the two W and the U floats for the blue Bolt it draws
    net = build_petri_net([BIG, BLUE, TWIN, PLAIN], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"hand:me": 1, "hand:me:Big Bolt": 1, "bf:me:Twin": 1, "bf:me:Plain": 2, "lands:me": 3,
                    "perms:me": 3, "lib:me": 1, "lib:me:Blue Bolt": 1, "top:me:1:Blue Bolt": 1, "known:me": 1,
                    "startLife:opponent": their_life})
    return net, marking


def test_a_payment_floats_the_colour_a_known_draw_needs() -> None:
    net, marking = _floating(6)
    search = AndOrSearch(net, "me")
    big = next(t for t in net.transitions.values() if t.id == "cast:me:Big Bolt")
    settled = search.my_moves.settle(marking)
    payments = search.my_moves.payments(settled, big)
    taps = [sorted(s.transition.split(":")[2] for s in steps) for steps in payments]
    assert ["Plain", "Twin"] in taps and ["Plain", "Plain", "Twin"] in taps
    paid: Any = settled
    for step in payments[taps.index(["Plain", "Plain", "Twin"])]:
        paid = net.fire(paid, step.transition)
    assert net.fire(paid, big).get("mana:me:U") == 1


def test_the_search_proves_the_win_through_the_floating_mana(monkeypatch: Any) -> None:
    net, marking = _floating(6)
    result = AndOrSearch(net, "me").prove(marking, max_nodes=5000, max_seconds=20)
    assert result.status == "proven"
    monkeypatch.setattr(Mover, "floats", lambda *args: [])  # only minimal payments: no win
    assert AndOrSearch(net, "me").prove(marking, max_nodes=5000, max_seconds=20).status != "proven"


def test_no_floating_payment_when_nothing_needs_the_mana() -> None:
    net, marking = _floating(6)
    marking.update({"lib:me:Blue Bolt": 0, "top:me:1:Blue Bolt": 0, "known:me": 0, "lib:me:Plain": 1})
    search = AndOrSearch(net, "me")
    big = next(t for t in net.transitions.values() if t.id == "cast:me:Big Bolt")
    payments = search.my_moves.payments(search.my_moves.settle(marking), big)
    assert all(len(steps) == 2 for steps in payments)


def test_no_floating_payment_when_tapping_after_the_move_keeps_as_much(monkeypatch: Any) -> None:
    # Single-colour lands only (two Plains, two Shores), a {1}{W} Bolt and the blue Bolt in hand:
    # any extra tap before the white Bolt keeps no more U than the same tap after it, so no float
    white = _bolt("White Bolt", "{1}{W}")
    net = build_petri_net([white, BLUE, PLAIN, SHORE], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"hand:me": 2, "hand:me:White Bolt": 1, "hand:me:Blue Bolt": 1, "bf:me:Plain": 2,
                    "bf:me:Shore": 2, "lands:me": 4, "perms:me": 4, "lib:me": 5, "lib:me:Plain": 5,
                    "startLife:opponent": 20})
    search = AndOrSearch(net, "me")
    settled = search.my_moves.settle(marking)
    cast = net.transitions["cast:me:White Bolt"]
    payments = search.my_moves.payments(settled, cast)
    assert payments and all(len(steps) == 2 for steps in payments)
    count = len(search.my_moves.moves(settled))
    monkeypatch.setattr(Mover, "floats", lambda *args: [])
    stubbed = AndOrSearch(net, "me")
    assert count == len(stubbed.my_moves.moves(stubbed.my_moves.settle(marking)))


def test_a_land_is_tapped_before_a_bounce_land_returns_it() -> None:
    # Shore ({U}) untapped, Bounce in hand, two land drops, a {U}{U} Bolt: Shore tapped, then
    # Bounce returns it tapped (the U still in the pool), Shore played again and tapped. Without
    # the tap first, one U at most
    double = _bolt("Double Bolt", "{U}{U}")
    net = build_petri_net([BOUNCE, SHORE, double], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"hand:me": 2, "hand:me:Bounce": 1, "hand:me:Double Bolt": 1, "bf:me:Shore": 1, "lands:me": 1,
                    "perms:me": 1, "landDrops:me": 2, "lib:me": 5, "lib:me:Shore": 5, "startLife:opponent": 3})
    search = AndOrSearch(net, "me")
    settled = search.my_moves.settle(marking)
    plays = [[s.transition for s in steps] for steps, _ in search.my_moves.moves(settled)]
    assert ["mana:me:Shore:0", "play:me:Bounce^Shore@tapped"] in plays
    result = search.prove(marking, max_nodes=5000, max_seconds=20)
    assert result.status == "proven"
    assert any(s.transition == "play:me:Bounce^Shore@tapped" for steps, side in result.line if side == "me" for s in steps)
    without = AndOrSearch(net, "me")  # the tap first left out: no win
    for mover in (without.my_moves, without.all_my_moves):
        mover.tap_first.clear()
    assert without.prove(marking, max_nodes=5000, max_seconds=20).status != "proven"


def test_the_follower_taps_the_land_then_plays_the_bounce_land() -> None:
    from deepdeck_agent import Agent, Decision, Game

    from deepdeck_examples.effect_graph.search import Step
    from deepdeck_examples.net_adversary import AdversarialPlannerAgent

    class Stub(Agent):
        async def choose_priority(self, decision: Any) -> Any:  # pragma: no cover - never asked here
            return decision.actions[0]

    me, them = "seat-1", "seat-2"
    net = build_petri_net([BOUNCE, SHORE, BLUE], [BEAR])
    raw = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0,
           "players": [{"id": me, "life": 20, "library": [], "hand": [{"instanceId": "b1", "definition": BOUNCE}],
                        "battlefield": [{"instanceId": "s1", "controller": me, "owner": me, "definition": SHORE}],
                        "graveyard": [], "landPlaysRemaining": 1},
                       {"id": them, "life": 20, "libraryCount": 40, "handCount": 3, "battlefield": [],
                        "graveyard": []}]}
    options = [{"id": "mana-s1", "kind": "activateAbility", "cardInstanceId": "s1", "label": "Tap Shore",
                "decisions": {"manaAbility": True, "manaProduced": ["U"]}},
               {"id": "play-b1", "kind": "playLand", "cardInstanceId": "b1", "label": "Play Bounce", "decisions": {}}]
    decision = Decision("d", me, {"id": "d", "kind": "priority", "options": options, "playerId": me}, Game(raw, me))
    agent = AdversarialPlannerAgent(Stub())
    plan = [Step("mana:me:Shore:0"), Step("play:me:Bounce^Shore@tapped")]
    agent._pay(decision, net, plan)
    assert agent._first_action(net, plan) == plan[0]
    assert {a.id for a in agent._matching(decision, net, plan[0])} == {"mana-s1"}
    _, result = agent._search(decision)
    assert result.plan == plan[1:] and {a.id for a in agent._matching(decision, net, plan[1])} == {"play-b1"}


def test_the_taps_whose_mana_floats_are_made_last() -> None:
    # the Engine spends the pool in the order it was made: Twin's U first in it would pay Big
    # Bolt's generic, where the plan keeps it for the blue Bolt it draws
    from deepdeck_examples.effect_graph.search import Step
    from deepdeck_examples.net_adversary import _floating_taps_last

    net, marking = _floating(6)
    twin = next(t for t in net.transitions if t.startswith("mana:me:Twin"))
    plain = next(t for t in net.transitions if t.startswith("mana:me:Plain"))
    after = [Step("cast:me:Big Bolt"), Step("draw:me:Blue Bolt@top"), Step("cast:me:Blue Bolt")]
    plan = [Step(twin), Step(plain), Step(plain), *after]
    ordered = _floating_taps_last(net, net.settle(marking), plan)
    assert ordered == [Step(plain), Step(plain), Step(twin), *after]
    # a payment that keeps nothing stays in the plan's order
    minimal = [Step(twin), Step(plain), *after[:1]]
    assert _floating_taps_last(net, net.settle(marking), minimal) == minimal


ADEPT = {"name": "Tide Adept", "typeLine": "Creature — Wizard", "manaCost": "{1}{U}", "power": "1", "toughness": "2",
         "rules": [{"kind": "activatedAbility", "source": SELF,
                    "costs": [{"kind": "payMana", "manaCost": "{U}"}, {"kind": "tap", "object": SELF}],
                    "declaration": {"kind": "castingDeclaration", "decisions": [
                        {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                         "candidates": {"kind": "permanents", "controller": YOU, "where": None}}]},
                    "effects": [{"kind": "returnToOwnersHand", "object": {"kind": "chosenTarget", "id": "target"}}]}]}
VAULT, GREY = _land("Vault", "{C}{C}"), _bolt("Grey Bolt", "{4}")


def _returning() -> tuple[Any, dict[str, float]]:
    # Shore ({U}), Vault ({C}{C}), an Adept that returns a permanent for {U}, one land drop, a {4} Bolt
    net = build_petri_net([ADEPT, SHORE, VAULT, GREY], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"hand:me": 1, "hand:me:Grey Bolt": 1, "bf:me:Shore": 1, "bf:me:Vault": 1, "lands:me": 2,
                    "bf:me:Tide Adept": 1, "creatures:me": 1, "perms:me": 3, "landDrops:me": 1, "lib:me": 5,
                    "lib:me:Shore": 5, "startLife:opponent": 3})
    return net, marking


def test_a_source_is_tapped_before_an_ability_returns_it() -> None:
    # Vault tapped ({C}{C} stays in the pool), Shore pays the Adept, Vault is returned, played again and
    # tapped again: four mana for the Bolt. Without the tap first there are three at most
    net, marking = _returning()
    search = AndOrSearch(net, "me")
    settled = search.my_moves.settle(marking)
    move = next(steps for steps, _ in search.my_moves.moves(settled)
                if "Vault@tapped" in steps[-1].transition and "Tide Adept" in steps[-1].transition)
    assert sorted(s.transition.split(":")[2] for s in move[:-1]) == ["Shore", "Vault"]
    assert net.transitions[move[-1].transition] in search.my_moves.payable(settled)
    result = search.prove(marking, max_nodes=5000, max_seconds=20)
    assert result.status == "proven" and result.verified is True
    without = AndOrSearch(net, "me")
    for mover in (without.my_moves, without.all_my_moves):
        mover.tap_first.clear()
    assert without.prove(marking, max_nodes=5000, max_seconds=20).status != "proven"


def test_a_source_already_tapped_is_not_tapped_again() -> None:
    net, marking = _returning()
    marking.update({"bf:me:Vault": 0, "tapped:me:Vault": 1})
    mover = AndOrSearch(net, "me").my_moves
    moves = [steps for steps, _ in mover.moves(mover.settle(marking)) if "Vault@tapped" in steps[-1].transition]
    assert [[s.transition.split(":")[2] for s in steps[:-1]] for steps in moves] == [["Shore"]]
