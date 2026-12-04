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
  selectOnlyAttackDefender,
  selectPlanTarget,
  tableChoiceCardIds,
  targetPlanFromAction,
} from "./pixiInteraction";

describe("visual Pixi targeting", () => {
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
  });
});
