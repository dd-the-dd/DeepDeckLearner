"""The cast scorer values casting a card now in equity, against holding it."""

from __future__ import annotations

import pytest
from deepdeck_agent import Decision, Game

from deepdeck_examples import ForgeReferenceAgent
from deepdeck_examples.cast_scorer import CastScorer
from deepdeck_examples.equity import DeckPlan, ZoneValuer


def card(instance_id: str, name: str, type_line: str, owner: str = "p1", **definition) -> dict:
    return {
        "instanceId": instance_id,
        "owner": owner,
        "controller": owner,
        "definition": {"id": name, "name": name, "typeLine": type_line, "rules": [], **definition},
        "tapped": False,
        "counters": {},
    }


def land(index: int, name: str = "Island", owner: str = "p1", tapped: bool = False) -> dict:
    value = card(f"{owner}-{name}-{index}", name, f"Basic Land — {name}", owner)
    value["tapped"] = tapped
    return value


def creature(instance_id: str, power: int, owner: str = "p2", text: str = "") -> dict:
    return card(
        instance_id,
        f"Creature {instance_id}",
        "Creature — Bear",
        owner,
        manaCost="{1}{G}",
        power=str(power),
        toughness=str(power),
        oracleText=text,
    )


def game(
    *,
    hand=(),
    battlefield=(),
    graveyard=(),
    opponent_battlefield=(),
    opponent_hand: int = 0,
    step: str = "precombatMain",
) -> Game:
    def player(pid: str, **zones: object) -> dict:
        base = {
            "id": pid,
            "life": 20,
            "hand": [],
            "battlefield": [],
            "library": [],
            "graveyard": [],
            "exile": [],
            "sideboard": [],
            "commandZone": [],
            "manaPool": [],
        }
        return {**base, **zones}

    hidden = [card(f"hidden-{i}", "", "", "p2") for i in range(opponent_hand)]
    return Game(
        {
            "turnNumber": 3,
            "activePlayer": 0,
            "step": step,
            "players": [
                player(
                    "p1",
                    hand=list(hand),
                    battlefield=list(battlefield),
                    graveyard=list(graveyard),
                ),
                player("p2", battlefield=list(opponent_battlefield), hand=hidden),
            ],
            "stack": [],
        },
        "p1",
    )


def priority(current: Game, options: list[dict]) -> Decision:
    return Decision("priority:1", "p1", {"kind": "priority", "options": options}, current)


def cast(card_id: str, target: str | None = None) -> dict:
    option: dict = {"id": f"cast-{card_id}", "kind": "castSpell", "cardInstanceId": card_id}
    if target:
        option["targets"] = {"t": {"kind": "permanent", "instanceId": target}}
    return option


PASS = {"id": "pass", "kind": "passPriority"}


def scores(current: Game, options: list[dict], plan: DeckPlan | None = None) -> dict:
    decision = priority(current, options)
    scorer = CastScorer(decision, ZoneValuer(current, plan))
    return {a.id: scorer.score(a) for a in decision.actions}


def test_a_hasty_threat_beats_the_same_threat_without_haste() -> None:
    hasty = creature("hasty", 3, "p1", "Haste")
    plain = creature("plain", 3, "p1")
    current = game(hand=[hasty, plain], battlefield=[land(0, "Mountain"), land(1, "Mountain")])

    result = scores(current, [cast("hasty"), cast("plain"), PASS])

    assert result["cast-hasty"].advance > result["cast-plain"].advance > 0
    assert result["cast-hasty"].equity > result["cast-plain"].equity > result["pass"].equity


def test_removal_on_their_only_clock_is_worth_far_more_than_on_one_of_three() -> None:
    swords = card(
        "swords",
        "Swords to Plowshares",
        "Instant",
        manaCost="{W}",
        oracleText="Exile target creature.",
    )
    alone = game(
        hand=[swords], battlefield=[land(0, "Plains")], opponent_battlefield=[creature("a", 3)]
    )
    crowd = game(
        hand=[swords],
        battlefield=[land(0, "Plains")],
        opponent_battlefield=[creature("a", 3), creature("b", 3), creature("c", 3)],
    )

    only = scores(alone, [cast("swords", "a"), PASS])["cast-swords"]
    one_of_three = scores(crowd, [cast("swords", "a"), PASS])["cast-swords"]

    assert only.slow > 0.1
    assert one_of_three.slow < 0.1
    assert only.equity > one_of_three.equity
    assert only.timing == 0  # their only clock: answer it now


def test_removal_waits_for_a_bigger_threat_than_a_lone_one_one() -> None:
    swords = card(
        "swords",
        "Swords to Plowshares",
        "Instant",
        manaCost="{W}",
        oracleText="Exile target creature.",
    )
    current = game(
        hand=[swords], battlefield=[land(0, "Plains")], opponent_battlefield=[creature("a", 1)]
    )

    small = scores(current, [cast("swords", "a"), PASS])["cast-swords"]

    assert small.equity < 0 and "bigger threat" in " ".join(small.notes)


def test_a_threat_into_an_untapped_island_waits_to_keep_a_counter_up() -> None:
    threat = creature("threat", 3, "p1")
    counter = card(
        "pierce",
        "Spell Pierce",
        "Instant",
        manaCost="{U}",
        oracleText="Counter target noncreature spell.",
    )
    hand = [threat, counter, land(9)]
    mine = [land(0), land(1)]
    exposed = game(
        hand=hand, battlefield=mine, opponent_battlefield=[land(0, "Island", "p2")], opponent_hand=5
    )
    tapped = game(
        hand=hand,
        battlefield=mine,
        opponent_battlefield=[land(0, "Island", "p2", tapped=True)],
        opponent_hand=5,
    )
    safe = game(
        hand=hand,
        battlefield=mine,
        opponent_battlefield=[land(0, "Mountain", "p2")],
        opponent_hand=5,
    )

    into_blue = scores(exposed, [cast("threat"), PASS])["cast-threat"]
    into_daze = scores(tapped, [cast("threat"), PASS])["cast-threat"]
    no_blue = scores(safe, [cast("threat"), PASS])["cast-threat"]

    assert no_blue.resilience == 0 and no_blue.equity > 0
    assert into_blue.resilience < into_daze.resilience < 0  # open mana, then Daze only
    assert into_blue.timing < 0  # tapping out loses Spell Pierce and waiting is safer
    assert into_blue.equity < 0 < no_blue.equity


def test_the_land_comes_first_unless_a_cantrip_could_change_it() -> None:
    ponder = card(
        "ponder",
        "Ponder",
        "Sorcery",
        manaCost="{U}",
        oracleText="Look at the top three cards. Draw a card.",
    )
    island = land(5)
    options = [
        cast("ponder"),
        {"id": "land", "kind": "playLand", "cardInstanceId": island["instanceId"]},
        PASS,
    ]
    with_mana = game(hand=[ponder, island], battlefield=[land(0)])
    single = scores(with_mana, options)["land"]
    two_lands = scores(
        game(hand=[ponder, island, land(6, "Swamp")], battlefield=[land(0)]), options
    )["land"]

    assert single.defer_land and not two_lands.defer_land


@pytest.mark.asyncio
async def test_agent_casts_the_cantrip_before_its_only_land() -> None:
    ponder = card(
        "ponder",
        "Ponder",
        "Sorcery",
        manaCost="{U}",
        oracleText="Look at the top three cards. Draw a card.",
    )
    island = land(5)
    options = [
        cast("ponder"),
        {"id": "land", "kind": "playLand", "cardInstanceId": island["instanceId"]},
        PASS,
    ]
    agent = ForgeReferenceAgent()

    first = await agent.make_decision(
        priority(game(hand=[ponder, island], battlefield=[land(0)]), options)
    )
    no_mana = await agent.make_decision(
        priority(game(hand=[ponder, island], battlefield=[land(0, tapped=True)]), options[1:])
    )

    assert first.action_id == "cast-ponder"
    assert no_mana.action_id == "land"
    explanation = agent.last_decision_explanation or {}
    assert explanation["valueModel"] == "equity/v1"
    assert {item["kind"] for item in explanation["castEquity"]} == {"playLand", "passPriority"}


def test_reanimating_griselbrand_is_worth_its_battlefield_value() -> None:
    griselbrand = card(
        "gris",
        "Griselbrand",
        "Legendary Creature — Demon",
        manaCost="{4}{B}{B}{B}{B}",
        power="7",
        toughness="7",
        oracleText="Flying, lifelink. Pay 7 life: Draw seven cards.",
    )
    reanimate = card(
        "reanimate",
        "Reanimate",
        "Sorcery",
        manaCost="{B}",
        oracleText="Put target creature card from a graveyard onto the battlefield under your control.",
    )
    option = cast("reanimate")
    option["targets"] = {"t": {"kind": "card", "instanceId": "gris"}}
    with_target = game(hand=[reanimate], battlefield=[land(0, "Swamp")], graveyard=[griselbrand])
    empty = game(hand=[reanimate], battlefield=[land(0, "Swamp")])

    score = scores(with_target, [option, PASS])["cast-reanimate"]
    nothing = scores(empty, [option, PASS])["cast-reanimate"]

    assert score.advance > 0.5 and "Reanimates Griselbrand." in score.notes
    assert nothing.advance < 0.05


def test_a_third_copy_of_the_same_effect_is_worth_less() -> None:
    def chalice(index: int) -> dict:
        return card(
            f"chalice-{index}",
            "Chalice of the Void",
            "Artifact",
            manaCost="{X}{X}",
            oracleText="Each spell with mana value equal to the number of charge counters costs more to cast.",
        )

    def tax_value(in_play: int) -> float:
        current = game(
            hand=[chalice(9)],
            battlefield=[land(0), land(1), *(chalice(i) for i in range(in_play))],
            opponent_hand=5,
        )
        return scores(current, [cast("chalice-9"), PASS])["cast-chalice-9"].equity

    assert tax_value(0) > tax_value(1) > tax_value(2) > 0


def test_tapping_the_mana_of_three_redundant_answers_costs_less_than_of_the_only_one() -> None:
    def bolt(index: int) -> dict:
        return card(
            f"bolt-{index}",
            "Lightning Bolt",
            "Instant",
            manaCost="{R}",
            oracleText="Lightning Bolt deals 3 damage to any target.",
            rules=[{"kind": "dealDamage", "amount": 3}],
        )

    threat = creature("threat", 2, "p1")

    def timing(copies: int) -> float:
        current = game(
            hand=[threat, *(bolt(i) for i in range(copies))],
            battlefield=[land(0, "Mountain"), land(1, "Mountain")],
        )
        return scores(current, [cast("threat"), PASS])["cast-threat"].timing

    assert timing(1) < timing(3) < 0


def test_a_cast_role_holds_a_card() -> None:
    from deepdeck_examples.rule_language import normalize_card_roles

    swords = card(
        "swords",
        "Swords to Plowshares",
        "Instant",
        manaCost="{W}",
        oracleText="Exile target creature.",
    )
    current = game(
        hand=[swords], battlefield=[land(0, "Plains")], opponent_battlefield=[creature("a", 2)]
    )
    roles = normalize_card_roles(
        [
            {
                "id": "hold",
                "card": {"kind": "nameEquals", "value": "Swords to Plowshares"},
                "zoneValue": {"cast": -0.6},
            }
        ]
    )
    decision = priority(current, [cast("swords", "a"), PASS])
    valuer = ZoneValuer(current, roles=roles)
    held = CastScorer(decision, valuer).score(decision.actions[0])

    assert held is not None and held.role == pytest.approx(-0.6)
    assert held.equity < 0
    assert valuer.applied_roles == {"hold"}


TREASURE_HUNT = dict(
    manaCost="{1}{U}",
    oracleText=(
        "Reveal cards from the top of your library until you reveal a nonland card, then put"
        " all cards revealed this way into your hand."
    ),
)
MANABOND = dict(
    manaCost="{G}",
    oracleText=(
        "At the beginning of your end step, you may reveal your hand and put all land cards"
        " from it onto the battlefield. If you do, discard your hand."
    ),
)
FIELD = dict(
    oracleText=(
        "{T}: Add {C}. Whenever Field of the Dead or another land you control enters, if you"
        " control seven or more lands with different names, create a 2/2 black Zombie"
        " creature token."
    ),
)


def deck_of(lands: int, size: int = 60) -> DeckPlan:
    cards = [land(i, "Forest")["definition"] for i in range(lands)]
    cards += [creature(f"s{i}", 2, "p1")["definition"] for i in range(size - lands - 1)]
    cards.append(card("hunt", "Treasure Hunt", "Sorcery", **TREASURE_HUNT)["definition"])
    return DeckPlan(library=tuple(cards))


def test_treasure_hunt_finds_more_cards_in_a_land_heavy_deck() -> None:
    hunt = card("hunt", "Treasure Hunt", "Sorcery", **TREASURE_HUNT)
    current = game(hand=[hunt], battlefield=[land(0), land(1)])

    heavy = ZoneValuer(current, deck_of(40)).expected_cards(hunt)
    light = ZoneValuer(current, deck_of(20)).expected_cards(hunt)

    assert heavy == pytest.approx((40 / 20 + 1, 40 / 20))
    assert light == pytest.approx((20 / 40 + 1, 20 / 40))
    hunt_heavy = scores(current, [cast("hunt"), PASS], deck_of(40))["cast-hunt"]
    hunt_light = scores(current, [cast("hunt"), PASS], deck_of(20))["cast-hunt"]
    assert hunt_heavy.advance > hunt_light.advance
    assert any("expected 3.0 cards" in note for note in hunt_heavy.notes)


def full_hand_hunt_value(*extra: dict) -> tuple[float, list[str]]:
    hunt = card("hunt", "Treasure Hunt", "Sorcery", **TREASURE_HUNT)
    others = [creature(f"h{i}", 2, "p1") for i in range(6)]
    current = game(hand=[hunt, *others], battlefield=[land(0), land(1), *extra])
    valuer = ZoneValuer(current, deck_of(50))
    cards, lands = valuer.expected_cards(hunt)
    return valuer.cards_value(cards, lands)


def test_cards_above_hand_size_are_lost_without_a_converter() -> None:
    tower = card("tower", "Reliquary Tower", "Land", oracleText="You have no maximum hand size.")
    manabond = card("bond", "Manabond", "Enchantment", **MANABOND)

    lost, lost_notes = full_hand_hunt_value()
    kept, _ = full_hand_hunt_value(tower)
    dumped, dumped_notes = full_hand_hunt_value(manabond)

    assert lost < kept and lost < dumped
    assert any("above hand size" in note for note in lost_notes)
    assert any("via Manabond" in note for note in dumped_notes)


def test_field_of_the_dead_turns_lands_into_zombies_past_seven_names() -> None:
    field = card("field", "Field of the Dead", "Land", **FIELD)
    manabond = card("bond", "Manabond", "Enchantment", **MANABOND)

    def landfall(names: int) -> tuple[float, str]:
        lands = [field, *(land(i, f"Land {i}") for i in range(names - 1))]
        valuer = ZoneValuer(game(battlefield=[manabond, *lands]), deck_of(40))
        return valuer._landfall_value(3)

    below, below_note = landfall(2)
    above, above_note = landfall(6)

    assert below == 0 and "2/7" in below_note
    assert above > 0.1 and "6/7" in above_note and "3.0 zombies" in above_note


def test_a_card_role_declares_a_converter_the_detector_misses() -> None:
    from deepdeck_examples.rule_language import normalize_card_roles

    totem = card("totem", "Odd Totem", "Artifact", oracleText="Whatever it does.")
    roles = normalize_card_roles(
        [
            {
                "id": "big-hand",
                "card": {"kind": "nameEquals", "value": "Odd Totem"},
                "converts": ["noMaxHandSize"],
            }
        ]
    )
    current = game(battlefield=[totem])

    assert "noMaxHandSize" in ZoneValuer(current, roles=roles).converters()
    assert "noMaxHandSize" not in ZoneValuer(current).converters()
