"""The turn structure and the end of the game: the rules net no card changes.

Owns each player's places, the control net (the phase token and its passes, the mana pool
emptying, the casting windows), the draws, the state-based losses and the victory, and the
marking a game starts from.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from .petri_combat import (
    FIRST_STRIKE_PASS,
    add_combat,
    block_requirements,
    combat_pass_arcs,
    first_strikers_in_combat,
    lasting_counters,
)
from .petri_net import (
    BIG_GUARD,
    ORDER,
    Expr,
    Guard,
    Lin,
    PetriNet,
    Transition,
    Unless,
    const,
    tokens,
)
from .petri_zones import (
    COLORS,
    IDLE_ZONES,
    PRIORITY_STEPS,
    SORCERY_STEPS,
    STEPS,
    instant_window,
    phase_place,
    sorcery_window,
)

POISON = 10


def add_player_places(net: PetriNet, player: str) -> None:
    """Rule parameters and counters of one player."""
    places = {
        f"landDrops:{player}": ("rule", True),
        f"extraLand:{player}": ("permission", False),
        f"handLimit:{player}": ("rule", False),
        f"noMaxHand:{player}": ("permission", False),
        f"attacks:{player}": ("rule", True),
        f"drawReq:{player}": ("rule", True),
        f"hand:{player}": ("zone", True),
        f"lib:{player}": ("zone", True),
        f"gy:{player}": ("zone", True),
        f"exile:{player}": ("zone", True),
        f"lands:{player}": ("zone", True),
        f"creatures:{player}": ("zone", True),
        f"artifacts:{player}": ("zone", True),
        f"perms:{player}": ("zone", True),
        f"leftThisTurn:{player}": ("counter", False),
        f"creaturesDied:{player}": ("counter", False),
        f"powerEot:{player}": ("clock", True),
        f"anthem:{player}": ("clock", False),
        f"unblockedHits:{player}": ("combat", True),
        f"storm:{player}": ("counter", False),
        f"counters:{player}": ("counter", True),
        f"lifeLost:{player}": ("counter", False),
        f"lifeGained:{player}": ("counter", False),
        f"startLife:{player}": ("rule", False),
        f"poison:{player}": ("counter", False),
        f"libOut:{player}": ("counter", False),
        f"discarded:{player}": ("counter", False),
        f"libSeen:{player}": ("rule", False),
        f"libSize:{player}": ("rule", False),
        f"wins:{player}": ("counter", False),
        f"Alive:{player}": ("victory", True),
        f"Lost:{player}": ("victory", False),
        f"Victory:{player}": ("victory", False),
        f"mana:{player}": ("mana", True),
        sorcery_window(player): ("window", False),
        instant_window(player): ("window", False),
    }
    for color in COLORS:
        places[f"mana:{player}:{color}"] = ("mana", True)
    for place_id, (kind, conserved) in places.items():
        net.place(place_id, kind, player, conserved=conserved)
    for step in STEPS:
        net.place(phase_place(player, step), "phase", player)


def add_control_net(net: PetriNet) -> None:
    """One phase token runs through every player's steps. `pass` moves it; on its way it empties
    the mana pools (every step), untaps and ends summoning sickness (turn start), resets the land
    drops to 1 + the extra-land permissions and the attack, draws (draw step), and in cleanup
    discards down to the hand limit, ends "until end of turn" effects and the storm count.
    Combat (`add_combat`) is added first: the passes also carry its arcs.

    The first-strike combat damage step happens only when an attacking or blocking creature has
    first strike or double strike as the combat damage step begins (CR 510.4); else the Engine
    goes from declare blockers straight to the combat damage step, and nobody gets priority in
    between. So the pass out of declare blockers is two moves: `pass:{p}:declareBlockers` into the
    combat damage step while no first or double striker is in combat, and
    `pass:{p}:declareBlockers#firstStrike` into the first-strike step while one is (only in a net
    with such a kind: else the first is the only one, unguarded)."""
    add_combat(net)
    players = net.players
    cycle = [(p, s) for p in players for s in STEPS]
    early = first_strikers_in_combat(net)
    for index, (player, step) in enumerate(cycle):
        nxt_player, nxt_step = cycle[(index + 1) % len(cycle)]
        if step != "declareBlockers":
            net.add(_step_pass(net, player, step, nxt_player, nxt_step, f"pass:{player}:{step}"))
            continue
        direct = _step_pass(net, player, step, player, "combatDamage", f"pass:{player}:{step}")
        if early:
            # some first or double striker in combat (their count >= 1), or none (<= 0)
            rest = tuple((-1.0, place, False) for place in early[1:])
            first = _step_pass(net, player, step, nxt_player, nxt_step, f"pass:{player}:{step}{FIRST_STRIKE_PASS}")
            first.guards.append(Guard(early[0], ">=", Lin(1.0, rest, floor=-1e9), ORDER))
            direct.guards.append(Guard(early[0], "<=", Lin(0.0, rest, floor=-1e9), ORDER))
            net.add(direct)
            net.add(first)
        else:
            net.add(direct)
    lasting_counters(net)


def _step_pass(net: PetriNet, player: str, step: str, nxt_player: str, nxt_step: str, tid: str) -> Transition:
    """The pass of `player`'s `step` into `nxt_player`'s `nxt_step` with its arcs (`add_control_net`)."""
    players = net.players
    t = Transition(
        tid, "pass", player, label=f"pass {player} {step} -> {nxt_player} {nxt_step}",
        inputs=[(phase_place(player, step), const(1))],
        outputs=[(phase_place(nxt_player, nxt_step), const(1))],
    )
    # mana empties at the end of each step
    t.resets += [f"mana:{q}" for q in players] + [f"mana:{q}:{c}" for q in players for c in COLORS]
    # windows: sorcery speed in the active player's main phases, instant speed with priority
    if step in SORCERY_STEPS:
        t.inputs.append((sorcery_window(player), const(1)))
    if nxt_step in SORCERY_STEPS:
        t.outputs.append((sorcery_window(nxt_player), const(1)))
    if step in PRIORITY_STEPS and nxt_step not in PRIORITY_STEPS:
        t.inputs += [(instant_window(q), const(1)) for q in players]
    if step not in PRIORITY_STEPS and nxt_step in PRIORITY_STEPS:
        t.outputs += [(instant_window(q), const(1)) for q in players]
    if nxt_step == "untap":
        # turn start: land drops back to 1 + extra-land permissions, one attack
        p = nxt_player
        t.resets.append(f"landDrops:{p}")
        t.resets += [f"attacked:{q}" for q in players]  # "this turn" counts start again
        t.resets += [f"leftThisTurn:{q}" for q in players]
        t.resets += [place for place in net.places if place.startswith(f"playableNext:{p}:")]  # their last turn (`play_exiled`)
        t.resets += [f"creaturesDied:{q}" for q in players]
        t.resets += [p for p in ("exiledThisTurn", *(f"{count}:{q}" for count in ("creaturesLeft", "drawnThisTurn", "damaged") for q in players)) if p in net.places]
        for q in players:
            if f"gainedAtTurn:{q}" in net.places:
                # the life gained so far, as `lostAtTurn` for the life lost
                t.resets.append(f"gainedAtTurn:{q}")
                t.outputs.append((f"gainedAtTurn:{q}", tokens(f"lifeGained:{q}")))
        t.resets += [place for place in net.places if place.startswith("fired:")]  # "once each turn" triggers
        # the life each player has lost so far: "life lost this turn" counts from here
        # (`lifeLost` less this snapshot; outputs read the marking before the resets)
        t.resets += [f"lostAtTurn:{q}" for q in players]
        t.outputs += [(f"lostAtTurn:{q}", tokens(f"lifeLost:{q}")) for q in players]
        t.outputs.append((f"landDrops:{p}", Lin(1.0, ((1.0, f"extraLand:{p}", False),))))
        for place in list(net.places):
            if place.startswith((f"tapped:{p}:", f"new:{p}:")):
                t.transfers.append((place, f"bf:{p}:{place.split(':', 2)[2]}"))
            elif place.startswith(f"once:{p}:"):
                t.resets.append(place)
                t.outputs.append((place, const(1)))
            elif place.startswith(f"fresh:{p}:"):
                t.resets.append(place)  # its lands entered before this turn (`animated_variants`)
    if nxt_step == "declareBlockers":
        # summoning sickness keeps a creature from attacking and from {T}, not from blocking
        # (CR 302.6): the defending player's creatures that entered this turn (an undying
        # return, a flash creature) block as the others do
        for q in players:
            if q != nxt_player:
                t.transfers += [(place, f"bf:{q}:{place.split(':', 2)[2]}") for place in list(net.places)
                                if place.startswith(f"new:{q}:")]
    if nxt_step == "draw":
        t.outputs.append((f"drawReq:{nxt_player}", const(1)))
    if step == "cleanup":
        # discard down to the hand limit (no limit with the permission), end of turn
        hand = f"hand:{player}"
        excess = Unless(f"noMaxHand:{player}",
                        Lin(0.0, ((1.0, hand, False), (-1.0, f"handLimit:{player}", False))))
        t.inputs.append((hand, excess))
        t.outputs.append((f"gy:{player}", excess))
        # the cards that may no longer be played from exile (`play_exiled`)
        t.inputs += [(place, Lin(0.0, ((1.0, place, False), (-1.0, place.replace("playable:", "playableNext:", 1), False)), floor=0.0))
                     for place in net.places if place.startswith("playable:")]
        t.resets += [f"powerEot:{q}" for q in players] + [f"storm:{q}" for q in players] + [
            place for place, (_, game, _) in net.cast_counts.items() if not game]
        # damage wears off, like the mana pool
        t.resets += [f"{zone}:{side}:{kind}" for side, kind in net.kinds for zone in ("dmg", "dmgEach")]
        t.resets += [f"{zone}:{side}:{kind}" for side, kind in net.kinds for zone in ("boostEot", "toughEot")]
        t.resets += [place for place in net.places if place.startswith(("shield:", "flash:", "mayCast:"))]  # regeneration shields, casts given from the graveyard
        # what a team, or a creature, has until end of turn (`read_flags`)
        t.resets += [place for place in net.places if place.startswith(("team:", "indestEot:"))]
        t.resets += [place for place in net.places
                     if place.startswith(("untapLands:", "granted:", "equipped:", "installed:"))]
        # a keyword granted until end of turn ends: the creature is its base kind again
        for (side, kind), info in net.kinds.items():
            if info.get("base"):
                # (a permanent that was a creature is no summoning-sick one: it is ready again)
                t.transfers += [(f"{zone}:{side}:{kind}",
                                 f"{'bf' if zone == 'new' and info.get('animated') else zone}:{side}:{info['base']}")
                                for zone in ("bf", "tapped", "new")]
            if info.get("animated"):
                # and it is no creature any more
                t.inputs.append((f"creatures:{side}", Lin(0.0, tuple((1.0, f"{zone}:{side}:{kind}", False)
                                                                    for zone in ("bf", "tapped", "new")))))
    if step == "declareBlockers":
        t.guards += block_requirements(net, player)
    combat_pass_arcs(net, t, player, step, nxt_step)
    for q in players:
        for event_place in list(net.places):
            heard = net.places[event_place].label if event_place.startswith(f"trig:{q}:") else None
            if heard in {f"step:{nxt_step}", f"step:{nxt_step}@{nxt_player}"}:
                owner = event_place.split(":")[1]
                if owner == nxt_player or heard == f"step:{nxt_step}@{nxt_player}":
                    card = event_place.split(":")[2]
                    # tapped or just arrived, it triggers too (CR 603.2)
                    there = [z for z in IDLE_ZONES if z == "bf" or f"{z}:{owner}:{card}" in net.places]
                    t.outputs.append((event_place, Lin(0.0, tuple((1.0, f"{z}:{owner}:{card}", False) for z in there))))
    return t


def life_payable(side: str, amounts: Iterable[Expr]) -> list[Guard]:
    """A cost that pays life is paid only with that much life (CR 119.4: a player may pay life
    equal to their life total, not more; CR 601.2h): life, `startLife + lifeGained - lifeLost`,
    at least the total paid, as a guard on `lifeLost`. A payment that is no plain count (none here
    is) adds no guard."""
    paid = [a for a in amounts if isinstance(a, Lin)]
    if not paid:
        return []
    total = sum(a.const for a in paid)
    terms = tuple((-c, p, h) for a in paid for c, p, h in a.terms)
    return [Guard(f"lifeLost:{side}", "<=", Lin(-total, ((1.0, f"startLife:{side}", False),
                                                         (1.0, f"lifeGained:{side}", False), *terms),
                                                 floor=-BIG_GUARD))]


def add_draws(net: PetriNet, libraries: Mapping[str, Mapping[str, int]] | None = None) -> None:
    """A draw spends a draw request and a card of the library (by name when the library is known,
    all outcomes kept) and counts a card removed from it; with no card left, the request is a loss."""
    for player in net.players:
        common_in: list[tuple[str, Expr]] = [(f"drawReq:{player}", const(1)), (f"lib:{player}", const(1))]
        common_out: list[tuple[str, Expr]] = [(f"hand:{player}", const(1)), (f"libOut:{player}", const(1))]
        names = sorted((libraries or {}).get(player, {}))
        if names:
            for name in names:
                net.add(Transition(
                    f"draw:{player}:{name}", "draw", player, card=name, label=f"{player} draws {name}",
                    inputs=[*common_in, (f"lib:{player}:{name}", const(1))],
                    outputs=[*common_out, (f"hand:{player}:{name}", const(1))],
                ))
        else:
            net.add(Transition(f"draw:{player}", "draw", player, label=f"{player} draws",
                               inputs=common_in, outputs=common_out))


def add_end_of_game(net: PetriNet, *, zero_test_library: bool = False) -> None:
    """Loss thresholds (urgent, once), the `Alive` cascade and the `Victory` claim."""
    players = net.players
    n = len(players)
    for player in players:
        alive = [(f"Alive:{q}", Unless(f"Lost:{q}", const(1))) for q in players if q != player]
        not_lost = Guard(f"Lost:{player}", "<=", const(0))
        losses = {
            "life": [Guard(f"lifeLost:{player}", ">=",
                           Lin(0.0, ((1.0, f"startLife:{player}", False), (1.0, f"lifeGained:{player}", False)),
                               floor=1.0))],
            "poison": [Guard(f"poison:{player}", ">=", const(POISON))],
            "opponentWon": [Guard(f"wins:{q}", ">=", const(1)) for q in players if q != player][:1],
        }
        for reason, guards in losses.items():
            for i, guard in enumerate(guards):
                net.add(Transition(
                    f"lose:{player}:{reason}{'' if i == 0 else i}", "lose", player, label=f"{player} loses ({reason})",
                    guards=[guard, not_lost], resets=[f"Alive:{player}"],
                    outputs=[(f"Lost:{player}", const(1)), *alive], max_fires=1, urgent=True,
                ))
        for q in players:
            if q != player and len(players) > 2:
                net.add(Transition(
                    f"lose:{player}:wonBy:{q}", "lose", player, label=f"{player} loses ({q} won)",
                    guards=[Guard(f"wins:{q}", ">=", const(1)), not_lost], resets=[f"Alive:{player}"],
                    outputs=[(f"Lost:{player}", const(1)), *alive], max_fires=1, urgent=True,
                ))
        # an empty library: the growing counter, then a draw (or the zero test, to compare)
        deck_guard = (Guard(f"lib:{player}", "<=", const(0)) if zero_test_library
                      else Guard(f"libOut:{player}", ">=", tokens(f"libSize:{player}")))
        net.add(Transition(
            f"lose:{player}:library", "lose", player, label=f"{player} loses (draws from an empty library)",
            inputs=[(f"drawReq:{player}", const(1))], guards=[deck_guard, not_lost],
            resets=[f"Alive:{player}"], outputs=[(f"Lost:{player}", const(1)), *alive], max_fires=1, urgent=True,
        ))
        net.add(Transition(
            f"claim:{player}", "claim", player, label=f"{player} claims victory",
            inputs=[(f"Alive:{player}", const(n))], outputs=[(f"Victory:{player}", const(1))], max_fires=1,
        ))


def rules_net(players: Sequence[str], *, libraries: Mapping[str, Mapping[str, int]] | None = None,
              zero_test_library: bool = False) -> PetriNet:
    """The net of the rules alone: players' places, draws, combat, the end of the game. Card
    transitions are added next; the control net is added last (it reads the card places)."""
    net = PetriNet(players)
    for player in players:
        add_player_places(net, player)
    add_draws(net, libraries)
    add_end_of_game(net, zero_test_library=zero_test_library)
    return net


def initial_marking(net: PetriNet, *, active: str | None = None, step: str = "main1", life: int = 20,
                    library: int = 53, hand_limit: int = 7) -> dict[str, float]:
    """A plain marking for hand-built nets: every player alive at `life`, the phase token at
    `active`'s `step`, its land drop and attack unused."""
    active = active or net.players[0]
    marking: dict[str, float] = {}
    for player in net.players:
        marking.update({f"Alive:{player}": 1, f"startLife:{player}": life, f"libSize:{player}": library,
                        f"lib:{player}": library, f"handLimit:{player}": hand_limit})
        if f"startTotal:{player}" in net.places:
            marking[f"startTotal:{player}"] = life
    _set_phase(marking, net.players, active, step)
    marking[f"landDrops:{active}"] = 1
    marking.update(net.wished)
    return marking


def _set_phase(marking: dict[str, float], players: Sequence[str], active: str, step: str) -> None:
    marking[phase_place(active, step)] = 1
    if step in SORCERY_STEPS:
        marking[sorcery_window(active)] = 1
    if step in PRIORITY_STEPS:
        for q in players:
            marking[instant_window(q)] = 1
