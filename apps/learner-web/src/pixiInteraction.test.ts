import { describe, expect, test } from "vitest";
import * as DeepDeckPixi from '@deepdeck/pixi';

// The package currently declares its Vue component, not its JSON projection helpers.
const {projectGameSessionView} = DeepDeckPixi as unknown as {
  projectGameSessionView: (view: unknown) => {resolutionTargetChoice: {actions: unknown[]; targetKey: string}};
};

import {
  cardOrderLegend,
  candidateTargetIds,
  castingPaymentPresentations,
  castingXNumberChoice,
  decisionPanelActions,
  paymentLifeCost,
  paymentLifeWarning,
  selectOnlyAttackDefender,
  selectPlanTarget,
  sameLabelCardPresentations,
  tableChoiceCardIds,
  targetPlanFromAction,
} from "./pixiInteraction";

describe("visual Pixi targeting", () => {
  test("Glaring Aegis: the Engine says the Aura enchants and the trigger taps an opponent's creature", () => {
    const enchant = ["own-bear", "opposing-dragon"].map((id) => ({
      id: `cast:aegis:${id}`,
      kind: "castSpell",
      label: "Cast Glaring Aegis from hand",
      cardInstanceId: "aegis",
      targetOrder: ["enchantTarget"],
      targets: { enchantTarget: { permanent: { instanceId: id } } },
    }));
    const castPlan = targetPlanFromAction(
      { ...enchant[0], engineTargetActions: enchant, engineTargetKeys: ["enchantTarget"] },
      undefined,
      Object.fromEntries(enchant.map((action) => [action.id, { enchantTarget: "Enchant: choose a creature" }])),
    );
    expect(castPlan!.prompt).toBe("Cast Glaring Aegis from hand · Enchant: choose a creature");
    expect([...candidateTargetIds(castPlan)].sort()).toEqual(["opposing-dragon", "own-bear"]);

    const tap = {
      id: "triggerTargets:stack:5:0",
      kind: "chooseResolution",
      label: "Choose targets for Glaring Aegis",
      cardInstanceId: "aegis",
      targetOrder: ["targetPermanent"],
      targets: { targetPermanent: { permanent: { instanceId: "opposing-dragon" } } },
    };
    const tapPlan = targetPlanFromAction(tap, undefined, {
      [tap.id]: { targetPermanent: "Tap: choose a creature an opponent controls" },
    });
    expect(tapPlan!.prompt).toBe("Choose targets for Glaring Aegis · Tap: choose a creature an opponent controls");
    expect([...candidateTargetIds(tapPlan)]).toEqual(["opposing-dragon"]);
    // Without Engine prompts the table keeps its own wording.
    expect(targetPlanFromAction(tap)!.prompt).toBe("Choose a highlighted permanent.");
  });

  test("a second target step reads the Engine prompt of its own key", () => {
    const actions = [{
      id: "cast:mutiny:a-b",
      kind: "castSpell",
      label: "Cast Mutiny from hand",
      targetOrder: ["targetPermanent1", "targetPermanent2"],
      targets: {
        targetPermanent1: { permanent: { instanceId: "a" } },
        targetPermanent2: { permanent: { instanceId: "b" } },
      },
    }];
    const plan = targetPlanFromAction(
      { ...actions[0], engineTargetActions: actions, engineTargetKeys: ["targetPermanent1", "targetPermanent2"] },
      undefined,
      { "cast:mutiny:a-b": {
        targetPermanent1: "Deal damage: choose a creature an opponent controls",
        targetPermanent2: "Target: choose a creature",
      } },
    );
    expect(plan!.prompt).toBe("Cast Mutiny from hand · Deal damage: choose a creature an opponent controls");
    expect(selectPlanTarget(plan!, ["a"])!.plan!.prompt).toBe("Cast Mutiny from hand · Target: choose a creature");
  });

  test('a copied Bolt maps direct player/card clicks to the exact Engine retarget action', () => {
    const decisionId='chooseOption:stack:bolt-copy:0';
    const creature={instanceId:'p2:bear:9',owner:'p2',controller:'p2',definition:{id:'bear',name:'Bear',typeLine:'Creature',rules:[]}};
    const player=(id:string)=>({id,name:id,life:20,hand:[],battlefield:id==='p2'?[creature]:[],library:[],graveyard:[],exile:[],commandZone:[],manaPool:[]});
    const options=['player:p1','player:p2','permanent:p2:bear:9'].map((selected,index)=>({id:`retarget:${index}`,kind:'chooseResolution',playerId:'p1',decisions:{[decisionId]:[selected]}}));
    const projected=projectGameSessionView({schemaVersion:'mtg-game-session/v1',sessionId:'copy-test',revision:1,
      state:{players:[player('p1'),player('p2')],stack:[],events:[],activePlayer:0,priorityPlayer:0,turnNumber:1,step:'precombatMain'},
      decision:{id:'copy',kind:'resolutionChoice',playerId:'p1',choice:{kind:'optionSelection',decisionId,prompt:'Choose a legal target.'},options},
    });
    const choice=projected.resolutionTargetChoice;
    const plan=targetPlanFromAction({engineTargetActions:choice.actions,engineTargetKeys:[choice.targetKey]});
    expect([...candidateTargetIds(plan)]).toEqual(['p1','p2','p2:bear:9']);
    expect(selectPlanTarget(plan!,['p2'])).toEqual({actionId:'retarget:1'});
    expect(selectPlanTarget(plan!,['p2:bear:9'])).toEqual({actionId:'retarget:2'});
    expect(selectPlanTarget(plan!,['p2:not-a-legal-target'])).toBeNull();
    expect(options[2].decisions[decisionId]).toEqual(['permanent:p2:bear:9']);
  });
  test("turns repeated variable-cost casts into one bounded integer choice", () => {
    const actions = [0, 1, 2].map((xValue) => ({
      id: `cast:chalice:${xValue}`,
      kind: "castSpell",
      label: `Cast Chalice of the Void (X = ${xValue})`,
      decisions: { xValue },
    }));

    const choice = castingXNumberChoice(actions);

    expect(choice?.minimum).toBe(0);
    expect(choice?.maximum).toBe(2);
    expect(choice?.options.get(2)?.id).toBe("cast:chalice:2");
  });

  test("explains both ends of a library ordering decision", () => {
    expect(cardOrderLegend({
      kind: "cardOrder",
      maximum: 4,
      prompt: "Order the remaining cards for the bottom of the library, bottommost first.",
    })).toBe("1 = bottommost card · 4 = topmost of these cards");
    expect(cardOrderLegend({
      kind: "cardOrder",
      maximum: 3,
      prompt: "Order the cards for the top of the library, topmost first.",
    })).toBe("1 = topmost card · 3 = deepest of these cards");
  });

  test("chooses mana or hand exile before highlighting the exact alternative card", () => {
    const target = (playerId: string) => ({
      targetPlayer: { player: { playerId } },
    });
    const exact = (id: string, playerId: string, decisions: Record<string, unknown>) => ({
      id,
      kind: "castSpell",
      label: decisions.useAlternativeCost
        ? `Cast Unmask from hand — exile ${decisions.alternativeExileCard} from hand`
        : "Cast Unmask from hand — pay {3}{B}",
      decisions,
      targetOrder: ["targetPlayer"],
      targets: target(playerId),
    });
    const manaActions = [
      exact("mana:p1", "player-1", { useAlternativeCost: false }),
      exact("mana:p2", "player-2", { useAlternativeCost: false }),
    ];
    const griefActions = [
      exact("grief:p1", "player-1", {
        useAlternativeCost: true,
        alternativeExileCard: "hand:grief",
      }),
      exact("grief:p2", "player-2", {
        useAlternativeCost: true,
        alternativeExileCard: "hand:grief",
      }),
    ];
    const thoughtseizeActions = [
      exact("thoughtseize:p1", "player-1", {
        useAlternativeCost: true,
        alternativeExileCard: "hand:thoughtseize",
      }),
      exact("thoughtseize:p2", "player-2", {
        useAlternativeCost: true,
        alternativeExileCard: "hand:thoughtseize",
      }),
    ];
    const presentations = castingPaymentPresentations([
      {
        ...manaActions[0],
        engineTargetActions: manaActions,
        engineTargetKeys: ["targetPlayer"],
        targets: {},
      },
      {
        ...griefActions[0],
        engineTargetActions: griefActions,
        engineTargetKeys: ["targetPlayer"],
        targets: {},
      },
      {
        ...thoughtseizeActions[0],
        engineTargetActions: thoughtseizeActions,
        engineTargetKeys: ["targetPlayer"],
        targets: {},
      },
    ]);

    expect(presentations).toHaveLength(2);
    expect(presentations.map((action) => action.label)).toEqual([
      "Pay {3}{B}",
      "Exile a card from hand",
    ]);

    const manaPlan = targetPlanFromAction(presentations[0]);
    expect(candidateTargetIds(manaPlan)).toEqual(new Set(["player-1", "player-2"]));

    const exilePlan = targetPlanFromAction(presentations[1]);
    expect(exilePlan?.prompt).toBe("Choose a highlighted card to exile from your hand.");
    expect(candidateTargetIds(exilePlan)).toEqual(
      new Set(["hand:grief", "hand:thoughtseize"]),
    );
    const playerStep = selectPlanTarget(exilePlan!, ["hand:thoughtseize"]);
    expect(playerStep?.plan?.prompt).toBe("Choose a highlighted player.");
    expect(candidateTargetIds(playerStep?.plan ?? null)).toEqual(
      new Set(["player-1", "player-2"]),
    );
    expect(selectPlanTarget(playerStep!.plan!, ["player-2"])).toEqual({
      actionId: "thoughtseize:p2",
    });
  });

  test("turns one cast per graveyard target into a single table target choice", () => {
    const cast = (id: string, card: string, decisions: object = {}) => ({
      id,
      kind: "castSpell",
      cardInstanceId: "revival",
      label: "Cast Noxious Revival from hand",
      decisions,
      targets: { target: { card: { instanceId: card } } },
    });
    const presentations = castingPaymentPresentations([
      cast("cast:1", "grave-a"),
      cast("cast:2", "grave-b"),
      cast("cast:3", "grave-c"),
    ]);

    expect(presentations).toHaveLength(1);
    const plan = targetPlanFromAction(presentations[0]);
    expect(candidateTargetIds(plan)).toEqual(new Set(["grave-a", "grave-b", "grave-c"]));
    expect(selectPlanTarget(plan!, ["grave-b"])).toEqual({ actionId: "cast:2" });

    const byPayment = castingPaymentPresentations([
      cast("mana:1", "grave-a", { payLife: false }),
      cast("mana:2", "grave-b", { payLife: false }),
      { ...cast("life:1", "grave-a", { payLife: true }), label: "Cast Noxious Revival from hand — pay 2 life" },
      { ...cast("life:2", "grave-b", { payLife: true }), label: "Cast Noxious Revival from hand — pay 2 life" },
    ]);
    expect(byPayment.map((action) => action.label)).toEqual([
      "Cast Noxious Revival from hand",
      "Cast Noxious Revival from hand — pay 2 life",
    ]);
    expect(selectPlanTarget(targetPlanFromAction(byPayment[1])!, ["grave-a"])).toEqual({
      actionId: "life:1",
    });
  });

  test("leaves untargeted and variable-cost alternatives as separate choices", () => {
    const untargeted = [
      { id: "a", kind: "castSpell", cardInstanceId: "c", decisions: {} },
      { id: "b", kind: "castSpell", cardInstanceId: "c", decisions: {} },
    ];
    expect(castingPaymentPresentations(untargeted)).toEqual(untargeted);

    const xCasts = [1, 2, 3].map((xValue) => ({
      id: `x:${xValue}`,
      kind: "castSpell",
      cardInstanceId: "fireball",
      decisions: { xValue },
    }));
    expect(castingXNumberChoice(castingPaymentPresentations(xCasts))?.maximum).toBe(3);
  });

  test("groups exact Engine combinations into successive visual targets", () => {
    const action = {
      engineTargetKeys: ["targetPlayer", "targetPermanent"],
      engineTargetActions: [
        {
          id: "cast:p1:c1",
          targets: {
            targetPlayer: { player: { playerId: "player-1" } },
            targetPermanent: { permanent: { instanceId: "creature-1" } },
          },
        },
        {
          id: "cast:p2:c2",
          targets: {
            targetPlayer: { player: { playerId: "player-2" } },
            targetPermanent: { permanent: { instanceId: "creature-2" } },
          },
        },
      ],
      label: "Cast spell",
    };
    const first = targetPlanFromAction(action);

    expect(candidateTargetIds(first)).toEqual(new Set(["player-1", "player-2"]));
    const second = selectPlanTarget(first!, ["player-2"]);
    expect(candidateTargetIds(second?.plan ?? null)).toEqual(new Set(["creature-2"]));
    expect(selectPlanTarget(second!.plan!, ["creature-2"])).toEqual({
      actionId: "cast:p2:c2",
    });
  });

  test("keeps hand, battlefield, command-zone, and stack choices on the table", () => {
    const ids = tableChoiceCardIds({
      players: [{
        zones: {
          battlefield: {
            creatures: [{ id: "creature" }],
            lands: [{ id: "land" }],
            nonCreaturePermanents: [{ id: "artifact" }],
          },
          commandZone: { cards: [{ id: "commander" }] },
          exile: { cards: [{ id: "exiled" }] },
          graveyard: { cards: [{ id: "dead" }] },
          hand: [{ id: "hand" }],
          sideboard: { cards: [{ id: "sideboard" }] },
        },
      }],
      stack: [{ card: { id: "spell" } }],
    });

    expect(ids).toEqual(new Set([
      "hand",
      "land",
      "creature",
      "artifact",
      "commander",
      "spell",
    ]));
  });

  test("automatically uses the only legal attack defender", () => {
    const onlyAction = {
      id: "attack:creature:opponent",
      kind: "declareAttacker",
      targetOrder: ["defender"],
      targets: {
        defender: { player: { playerId: "opponent" } },
      },
    };
    const onlyPlan = targetPlanFromAction(onlyAction);

    expect(selectOnlyAttackDefender(onlyAction, onlyPlan)).toEqual({
      actionId: "attack:creature:opponent",
    });

    const choiceAction = {
      ...onlyAction,
      label: "Attack with Hero",
      engineTargetActions: [
        onlyAction,
        {
          ...onlyAction,
          id: "attack:creature:planeswalker",
          targets: {
            defender: { permanent: { instanceId: "planeswalker" } },
          },
        },
      ],
      engineTargetKeys: ["defender"],
      targets: {},
    };
    expect(selectOnlyAttackDefender(
      choiceAction,
      targetPlanFromAction(choiceAction),
    )).toBeNull();
    expect(targetPlanFromAction(choiceAction)?.prompt)
      .toBe("Attack with Hero: click the player, planeswalker or battle to attack, outlined in red.");
  });
});

// Shapes below are trimmed from real Oracle Engine views (local self-play).
describe("identical Engine choices become table choices", () => {
  test("Unmask with no mana option: the exiled card is picked on the table", () => {
    const unmask = (id: string, imp: string) => ({
      id,
      kind: "castSpell",
      cardInstanceId: "unmask",
      label: "Cast Unmask from hand — exile Putrid Imp from hand",
      decisions: {
        __deepdeckTargetBattlefieldIdentitiesV1: {},
        alternativeExileCard: imp,
        castSourceZone: "hand",
      },
      targetOrder: ["targetPlayer"],
      targets: { targetPlayer: { player: { playerId: "p1" } } },
    });
    const presentations = castingPaymentPresentations([unmask("cast:4", "imp-a"), unmask("cast:10", "imp-b")]);

    expect(presentations).toHaveLength(1);
    expect(presentations[0].label).toBe("Cast Unmask from hand — exile a card from hand");
    const plan = targetPlanFromAction(presentations[0])!;
    expect(plan.keys).toEqual(["alternativeExileCard", "targetPlayer"]);
    expect(candidateTargetIds(plan)).toEqual(new Set(["imp-a", "imp-b"]));
    const next = selectPlanTarget(plan, ["imp-b"])!.plan!;
    expect(selectPlanTarget(next, ["p1"])).toEqual({ actionId: "cast:10" });
  });

  test("Force of Will: exile card and target spell, both mirrored in decisions, are two table steps", () => {
    const force = (id: string, exiled: string, spell: string) => ({
      id,
      kind: "castSpell",
      cardInstanceId: "force",
      label: `Cast Force of Will from hand — exile ${exiled} from hand`,
      decisions: {
        __deepdeckTargetBattlefieldIdentitiesV1: { targetStackObject: { id: spell, present: true } },
        alternativeExileCard: exiled,
        castSourceZone: "hand",
        targetStackObject: spell,
      },
      targetOrder: ["targetStackObject"],
      targets: { targetStackObject: { stackObject: { id: spell } } },
    });
    const presentations = castingPaymentPresentations([
      force("f:1", "brainstorm-a", "stack:1"),
      force("f:2", "brainstorm-a", "stack:2"),
      force("f:3", "brainstorm-b", "stack:1"),
      force("f:4", "brainstorm-b", "stack:2"),
    ]);

    expect(presentations).toHaveLength(1);
    const plan = targetPlanFromAction(presentations[0])!;
    expect(plan.keys).toEqual(["alternativeExileCard", "targetStackObject"]);
    const next = selectPlanTarget(plan, ["brainstorm-b"])!.plan!;
    expect(selectPlanTarget(next, ["stack:2"])).toEqual({ actionId: "f:4" });
  });

  test("the legend rule asks which copy to keep on the table, and starts on its own", () => {
    const keep = (card: string) => ({
      id: `legend-rule:p1:${card}`,
      kind: "chooseResolution",
      playerId: "p1",
      label: "Keep Samut, Hazoret's Champion",
      cardInstanceId: card,
      decisions: { legendRuleKeep: card },
    });
    const panels = decisionPanelActions([keep("samut-43"), keep("samut-44")]);

    expect(panels.abstract).toHaveLength(1);
    expect(panels.visual).toEqual([]);
    expect(panels.automatic).toBe(panels.abstract[0]);
    const plan = targetPlanFromAction(panels.automatic)!;
    expect(plan.prompt).toBe("Keep Samut, Hazoret's Champion — click the highlighted card you mean.");
    expect(candidateTargetIds(plan)).toEqual(new Set(["samut-43", "samut-44"]));
    expect(selectPlanTarget(plan, ["samut-44"])).toEqual({ actionId: "legend-rule:p1:samut-44" });
  });

  test("dredge stays next to drawing normally instead of hiding it", () => {
    const dredge = (card: string) => ({
      id: `dredge:${card}`,
      kind: "chooseResolution",
      label: "Dredge Life from the Loam (3)",
      cardInstanceId: card,
      decisions: { dredgeSource: card },
    });
    const draw = { id: "draw", kind: "chooseResolution", label: "Draw a card", decisions: {} };
    const panels = decisionPanelActions([dredge("loam-23"), dredge("loam-25"), draw]);

    expect(panels.abstract.map((action) => action.label)).toEqual([
      "Dredge Life from the Loam (3)",
      "Draw a card",
    ]);
    expect(panels.abstract[0].tableCardChoice).toBe(true);
    expect(panels.automatic).toBeNull();
    expect(selectPlanTarget(targetPlanFromAction(panels.abstract[0])!, ["loam-25"]))
      .toEqual({ actionId: "dredge:loam-25" });
  });

  test("leaves distinct labels, different decisions and targeted actions alone", () => {
    const actions = [
      { id: "a", kind: "chooseResolution", label: "Discard Island", cardInstanceId: "x", decisions: { entryDiscard: ["x"] } },
      { id: "b", kind: "chooseResolution", label: "Discard Swamp", cardInstanceId: "y", decisions: { entryDiscard: ["y"] } },
      { id: "c", kind: "chooseResolution", label: "Choose mode", cardInstanceId: "z", decisions: { mode: 1 } },
      { id: "d", kind: "chooseResolution", label: "Choose mode", cardInstanceId: "z", decisions: { mode: 2 } },
    ];
    expect(sameLabelCardPresentations(actions)).toEqual(actions);
  });

  test("a sacrifice paid as a cost asks for the permanent to sacrifice", () => {
    const plan = targetPlanFromAction({
      label: "Activate Lazotep Quarry ({T}, sacrifice): Add {W}",
      engineTargetKeys: ["sacrificeCost1"],
      engineTargetActions: [],
    });
    expect(plan?.prompt).toBe("Choose a highlighted permanent to sacrifice.");
  });
});

describe("life-costing automatic payments", () => {
  const self = { kind: "self" };
  const controller = { kind: "controllerOf", object: self };
  const tap = { kind: "tap", object: self };
  const land = (instanceId: string, name: string, rule: unknown) => ({
    instanceId,
    definition: { name, rules: [rule, { kind: "rulesMarker", text: "Color identity" }] },
  });
  const ancientTomb = land("tomb", "Ancient Tomb", {
    kind: "manaAbility",
    costs: [tap],
    effects: [
      { kind: "addMana", mana: "{C}{C}", player: controller },
      { kind: "dealDamage", amount: { kind: "integer", value: 2 }, recipient: controller, source: self },
    ],
  });
  const confluence = (id: string) => land(id, "Mana Confluence", {
    kind: "manaAbility",
    costs: [tap, { kind: "payLife", amount: { kind: "integer", value: 1 }, player: controller }],
    effects: [{ kind: "addMana", mana: { kind: "chooseColor", amount: 1 }, player: controller }],
  });
  const plains = land("plains", "Plains", {
    kind: "manaAbility",
    costs: [tap],
    effects: [{ kind: "addMana", mana: "{W}", player: controller }],
  });
  const state = { players: [{ battlefield: [ancientTomb, confluence("conf-1"), confluence("conf-2"), plains] }] };
  const paidBy = (...sources: [string, number?][]) => ({
    id: "activate:urzas-saga:5:0",
    kind: "activateAbility",
    label: "Activate Urza's Saga ({2})",
    decisions: {
      manaPayment: [
        ...sources.map(([sourceId, lifePaid]) => ({ sourceId, ruleIndex: 0, lifePaid: lifePaid ?? 0 })),
        { kind: "manaPaymentMetadata", manaPoolSymbols: [] },
      ],
    },
  });

  test("Ancient Tomb's self-damage is the life its payment costs", () => {
    expect(paymentLifeCost(paidBy(["tomb"]), state)).toEqual({ life: 2, sources: ["Ancient Tomb"] });
    expect(paymentLifeWarning(paidBy(["tomb"]), state)).toBe("pays 2 life (Ancient Tomb)");
  });

  test("paid life is counted once and repeated sources are grouped", () => {
    expect(paymentLifeWarning(paidBy(["conf-1", 1], ["conf-2", 1]), state)).toBe("pays 2 life (Mana Confluence ×2)");
  });

  test("tap-only sources, pool payments and actions without a payment carry no warning", () => {
    expect(paymentLifeWarning(paidBy(["plains"]), state)).toBe("");
    expect(paymentLifeWarning(paidBy(), state)).toBe("");
    expect(paymentLifeWarning({ id: "pass", kind: "passPriority" }, state)).toBe("");
  });

  test("a presentation reads the payment of its exact Engine action", () => {
    expect(paymentLifeWarning({ id: "targets:x", engineTargetActions: [paidBy(["tomb"])] }, state))
      .toBe("pays 2 life (Ancient Tomb)");
  });
});
