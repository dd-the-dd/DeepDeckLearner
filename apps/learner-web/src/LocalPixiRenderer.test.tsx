import { describe, expect, test, vi } from "vitest";

vi.mock("@deepdeck/pixi", () => ({
  pixiCombatLinks: (combat: {
    attackers?: Array<{
      attackerId: string;
      defender?: {
        permanent?: { instanceId: string };
        player?: { playerId: string };
      };
    }>;
    blockers?: Array<{ attackerId: string; blockerId: string }>;
  } = {}) => [
    ...(combat.attackers ?? []).map((assignment) => ({
      kind: "attack",
      sourceCardId: assignment.attackerId,
      targetCardId: assignment.defender?.permanent?.instanceId ?? "",
      targetPlayerId: assignment.defender?.player?.playerId ?? "",
    })),
    ...(combat.blockers ?? []).map((assignment) => ({
      kind: "block",
      sourceCardId: assignment.blockerId,
      targetCardId: assignment.attackerId,
      targetPlayerId: "",
    })),
  ],
}));

import { render, screen, within } from "@testing-library/react";
import {
  DecisionDock,
  gameNoteCardPresentation,
  pixiScene,
  sortGameNoteCards,
  sceneWithStackPlayback,
  stackEventPlaybackEntries,
  choiceWindowCardList, initialCardSelection,
  visibleCardNameChoices,
} from "./LocalPixiRenderer";

describe("Pixi local-seat projection", () => {
  test('spectator seats remain fixed across turns and global shows only recorded identities', () => {
    const players = [
      {key:'a',role:'ai',zones:{hand:[{id:'mine',name:'Ponder',imageUrl:'ponder.jpg'}]}},
      {key:'b',role:'ai',zones:{hand:[{id:'theirs',name:'Daze',imageUrl:'daze.jpg'},{id:'hidden:hand:b:1',name:'Hidden card'}]}},
    ];
    for (const playerKey of ['a','b']) {
      const fixed = pixiScene({players,step:{playerKey}}, {}, 'b');
      expect(fixed.players.map((p: {local:boolean}) => p.local)).toEqual([false,true]);
      expect(fixed.players[0].hand[0].faceDown).toBe(true);
      expect(fixed.players[1].hand[0].name).toBe('Daze');
      const global = pixiScene({players,step:{playerKey}}, {}, 'global');
      expect(global.players[0].hand[0].name).toBe('Ponder');
      expect(global.players[1].hand[0].name).toBe('Daze');
      expect(global.players[1].hand[1].faceDown).toBe(true);
      expect(global.players[1].hand[1].imageUrl).toBe('');
    }
  });
  test("a permanent carries what it chose as it entered, and the scene the engine's events", () => {
    const players = [{ key: "a", role: "human", zones: { battlefield: { creatures: [
      { id: "a:peace:1", name: "Anointed Peacekeeper", chosenValues: [{ decisionId: "chosenCardName", value: "Lightning Bolt" }] },
      { id: "a:bear:2", name: "Grizzly Bears" },
    ] } } }];
    const events = [{ sequence: 1, kind: "cardNameChosen" }];
    const scene = pixiScene({ players, state: { events } } as never, {}, undefined, "player");
    const [peacekeeper, bear] = scene.players[0].battlefield;
    expect(peacekeeper).toMatchObject({ chosenValues: [{ value: "Lightning Bolt" }], name: "Anointed Peacekeeper" });
    expect(bear).toMatchObject({ chosenValues: [], name: "Grizzly Bears" });
    expect(scene.events).toBe(events);
  });
  test("a player carries their pool and their sources, for the watched table", () => {
    const players = [{ key: "a", role: "ai", zones: { manaPool: { B: 3 }, manaSources: { ready: 1, total: 4 } } }, { key: "b", role: "ai", zones: {} }];
    const scene = pixiScene({ players } as never, {}, "global", "spectator");
    expect(scene.players[0]).toMatchObject({ mana: [{ amount: 3, symbol: "B" }], manaSources: { ready: 1, total: 4 } });
    expect(scene.players[1]).toMatchObject({ mana: [], manaSources: null });
  });
  test("a finished game's scene names its winner for the outcome banner and the to-play tag", () => {
    const players = [
      { key: "a", name: "Ada", role: "ai", zones: {} },
      { key: "b", name: "Bea", role: "ai", zones: {} },
    ];
    const over = pixiScene({ players, state: { outcome: { winner: "b" } } } as never, {}, "global", "spectator");
    expect(over.outcome).toMatchObject({ draw: false, winnerId: "b", winnerName: "Bea" });
    const draw = pixiScene({ players, state: { outcome: { winner: null } } } as never, {}, "global", "spectator");
    expect(draw.outcome).toMatchObject({ draw: true, winnerName: null });
  });
  test("watching or replaying uses the spectator view mode, with the host evaluation only there", () => {
    const players = [
      { key: "a", name: "Ada", role: "ai", zones: {} },
      { key: "b", name: "Bea", role: "ai", zones: {} },
    ];
    expect(pixiScene({ players, evaluation: 0.6 }).viewMode).toBe("player");
    expect(pixiScene({ players, evaluation: 0.6 }).evaluation).toBeNull();
    const watched = pixiScene({ players, evaluation: 0.6 }, {}, "global", "spectator");
    expect(watched.viewMode).toBe("spectator");
    expect(watched.evaluation).toBe(0.6);
    expect(pixiScene({ players }, {}, "global", "spectator").evaluation).toBeNull();
  });
  test("passes the engine best-of-three score to the table and hides it for single games", () => {
    const players = [
      { key: "a", name: "Ada", role: "human", matchWins: 1, zones: {} },
      { key: "b", name: "Bea", role: "ai", matchWins: 0, zones: {} },
    ];
    const scene = pixiScene({ players, match: { gameNumber: 2, winsNeeded: 2, winsByPlayerKey: { a: 1, b: 0 } } });
    expect(scene.match).toEqual({ gameNumber: 2, winsNeeded: 2 });
    expect(scene.players.map((player: { matchWins?: number }) => player.matchWins)).toEqual([1, 0]);
    expect(pixiScene({ players, match: null }).match).toBeNull();
  });

  test("preserves every typed counter through the local live/replay adapter", () => {
    const counters = { "+1/+1": 1, "-1/-1": 1, charge: 3, loyalty: 5, custom: 2 };
    const scene = pixiScene({ players: [{ key: "p1", name: "Pilot", role: "human", zones: {
      battlefield: { nonCreaturePermanents: [{ id: "ee", name: "Engineered Explosives", state: { counters } }] },
    } }] });
    expect(scene.players[0].battlefield[0].counters).toEqual(counters);
    expect(scene.players[0].battlefield[0].counters).not.toBe(counters);
  });
  test("enriches observed cards with their catalog art and sortable characteristics", () => {
    expect(gameNoteCardPresentation({ count: 2, name: "Force of Will" }, {
      force: {
        imageUrl: "force.jpg",
        manaValue: 5,
        name: "Force of Will",
        typeLine: "Instant",
      },
    })).toEqual({
      count: 2,
      imageUrl: "force.jpg",
      manaValue: 5,
      name: "Force of Will",
      typeLine: "Instant",
    });
  });

  test("sorts observed cards by name, type, mana value, or quantity without losing their original order", () => {
    const cards = [
      { count: 1, manaValue: 5, name: "Force of Will", typeLine: "Instant" },
      { count: 4, manaValue: 1, name: "Birds of Paradise", typeLine: "Creature — Bird" },
      { count: 2, manaValue: null, name: "Unknown", typeLine: "" },
      { count: 3, manaValue: 0, name: "Forest", typeLine: "Basic Land — Forest" },
    ];

    expect(sortGameNoteCards(cards, "observed", "desc").map(card => card.name)).toEqual([
      "Force of Will", "Birds of Paradise", "Unknown", "Forest",
    ]);
    expect(sortGameNoteCards(cards, "name", "asc").map(card => card.name)).toEqual([
      "Birds of Paradise", "Force of Will", "Forest", "Unknown",
    ]);
    expect(sortGameNoteCards(cards, "type", "asc").map(card => card.name)).toEqual([
      "Unknown", "Forest", "Birds of Paradise", "Force of Will",
    ]);
    expect(sortGameNoteCards(cards, "mana", "desc").map(card => card.name)).toEqual([
      "Force of Will", "Birds of Paradise", "Forest", "Unknown",
    ]);
    expect(sortGameNoteCards(cards, "quantity", "desc").map(card => card.name)).toEqual([
      "Birds of Paradise", "Forest", "Unknown", "Force of Will",
    ]);
    expect(cards.map(card => card.name)).toEqual([
      "Force of Will", "Birds of Paradise", "Unknown", "Forest",
    ]);
  });

  test("a battlefield creature carries the engine's summoning sickness and keywords to the table", () => {
    const creature = (id: string, summoningSick: boolean, keywords: string[]) => ({
      id, keywords, name: id, state: { summoningSick, tapped: false }, typeLine: "Creature — Goblin",
    });
    const players = [{ key: "a", role: "human", zones: { battlefield: { creatures: [
      creature("Fresh", true, []), creature("Hasty", true, ["haste"]), creature("Veteran", false, []),
    ] } } }];
    const cards = pixiScene({ players } as never).players[0].battlefield;
    expect(cards.map((card: { raw: { state: { summoningSick: boolean }; keywords: string[] } }) =>
      [card.raw.state.summoningSick, card.raw.keywords])).toEqual([[true, []], [true, ["haste"]], [false, []]]);
  });

  test("each stack object keeps the engine's controller, matched to a seat, also while it is played back", () => {
    const players = [{ key: "a", name: "Ada", role: "human", zones: {} }, { key: "b", name: "Bo", role: "ai", zones: {} }];
    const stack = [
      { card: { id: "bolt", name: "Lightning Bolt" }, controllerKey: "a", id: "stack:1", label: "Lightning Bolt", type: "spell" },
      { card: { id: "bowmasters", name: "Orcish Bowmasters" }, controllerKey: "b", id: "stack:2", label: "Orcish Bowmasters - triggeredAbility", type: "triggeredAbility" },
    ];
    const projection = { players, stack, state: { events: [
      { cardInstanceId: "bowmasters", detail: { stackId: "stack:2" }, kind: "triggeredAbilityPutOnStack", playerId: "b", sequence: 4 },
      { cardInstanceId: "ponder", detail: { stackId: "stack:3" }, kind: "spellCast", playerId: "a", sequence: 5 },
    ] } } as never;
    const scene = pixiScene(projection);
    expect(scene.players.map((player: { id: string }) => player.id)).toEqual(["a", "b"]);
    expect(scene.stack.map((item: { raw: { controllerKey: string } }) => item.raw.controllerKey)).toEqual(["a", "b"]);
    const entry = (stackId: string, firstSequence: number) => ({ cardInstanceId: "", count: 1, durationMs: 300, firstSequence, kind: "spell" as const, lastSequence: firstSequence, stackId });
    // A played-back object already on the stack keeps the engine's controller.
    const replayed = sceneWithStackPlayback(scene, projection, entry("stack:2", 4));
    expect(replayed.stack[1].controllerId).toBe("b");
    // One not yet in the view: the player the engine's event names.
    const ahead = sceneWithStackPlayback(scene, projection, entry("stack:3", 5));
    expect(ahead.stack[2].controllerId).toBe("a");
  });

  test("plays every new stack object for 300ms and compresses repeated triggers", () => {
    expect(stackEventPlaybackEntries([
      {
        cardInstanceId: "spell",
        detail: { stackId: "stack:1" },
        kind: "spellCast",
        sequence: 8,
      },
      {
        cardInstanceId: "permanent",
        detail: { stackId: "stack:2" },
        kind: "triggeredAbilityPutOnStack",
        sequence: 9,
      },
      {
        cardInstanceId: "permanent",
        detail: { stackId: "stack:3" },
        kind: "triggeredAbilityPutOnStack",
        sequence: 10,
      },
      {
        cardInstanceId: "copy:spell:spell:1",
        detail: { stackId: "stack:4" },
        kind: "stackObjectCopied",
        sequence: 11,
      },
      { kind: "lifeLost", sequence: 12 },
    ], 7)).toEqual([
      expect.objectContaining({
        cardInstanceId: "spell",
        count: 1,
        durationMs: 300,
        kind: "spell",
      }),
      expect.objectContaining({
        cardInstanceId: "permanent",
        count: 2,
        durationMs: 3,
        firstSequence: 9,
        lastSequence: 10,
      }),
      expect.objectContaining({
        cardInstanceId: "copy:spell:spell:1",
        durationMs: 300,
        kind: "stackCopy",
      }),
    ]);
  });

  test("offers only visible hand, graveyard, and exile cards as clickable names", () => {
    const choices = visibleCardNameChoices({
      players: [
        {
          key: "local-human",
          role: "human",
          zones: {
            exile: { cards: [{ id: "exiled", name: "Swords to Plowshares" }] },
            graveyard: { cards: [{ id: "buried", name: "Cabal Therapy" }] },
            hand: [{ id: "mine", name: "Ponder" }],
            libraryTop: { id: "known-top", name: "Brainstorm" },
          },
        },
        {
          key: "opponent",
          role: "ai",
          zones: {
            exile: { cards: [] },
            graveyard: { cards: [] },
            hand: [
              { id: "known", knownToViewer: true, name: "Force of Will" },
              { id: "hidden", name: "Daze" },
            ],
          },
        },
      ],
    });

    expect(choices.map((card) => (card as { name: string }).name)).toEqual([
      "Cabal Therapy",
      "Swords to Plowshares",
      "Ponder",
      "Force of Will",
    ]);
  });

  test("shows the local hand and turns every opponent hand card face down", () => {
    const scene = pixiScene({
      players: [
        {
          key: "local-human",
          name: "You",
          role: "human",
          life: 20,
          zones: {
            battlefield: {},
            hand: [{ id: "mine", imageUrl: "mine.jpg", name: "Ponder" }],
          },
        },
        {
          key: "local-agent",
          name: "AI",
          role: "ai",
          life: 20,
          zones: {
            battlefield: {},
            hand: [{ id: "theirs", imageUrl: "secret.jpg", name: "Show and Tell" }],
          },
        },
      ],
      state: { outcome: null },
      step: { playerKey: "local-human", playerName: "You", turn: 1 },
    });

    expect(scene.players[0].local).toBe(true);
    expect(scene.players[0].hand[0]).toMatchObject({
      faceDown: false,
      imageUrl: "mine.jpg",
      name: "Ponder",
    });
    expect(scene.players[1].local).toBe(false);
    expect(scene.players[1].hand[0]).toMatchObject({
      actionable: false,
      faceDown: true,
      imageUrl: "",
      name: "Hidden card",
      targetable: false,
    });
  });

  test("keeps individually known opponent hand cards visible and targetable", () => {
    const scene = pixiScene({
      players: [
        {
          key: "local-human",
          name: "You",
          role: "human",
          life: 20,
          zones: { battlefield: {}, hand: [] },
        },
        {
          key: "local-agent",
          name: "AI",
          role: "ai",
          life: 20,
          zones: {
            battlefield: {},
            hand: [
              {
                id: "known-card",
                imageUrl: "known.jpg",
                knownToViewer: true,
                name: "Brainstorm",
              },
              {
                id: "unknown-card",
                imageUrl: "secret.jpg",
                name: "Secret card",
              },
            ],
          },
        },
      ],
      state: { outcome: null },
      step: { playerKey: "local-human", playerName: "You", turn: 1 },
    }, {
      targetableIds: new Set(["known-card"]),
      targeting: true,
    });

    expect(scene.players[1].hand[0]).toMatchObject({
      faceDown: false,
      imageUrl: "known.jpg",
      name: "Brainstorm",
      targetable: true,
    });
    expect(scene.players[1].hand[1]).toMatchObject({
      faceDown: true,
      imageUrl: "",
      name: "Hidden card",
      targetable: false,
    });
  });

  test("shows a known library top face up with its knowledge marker", () => {
    const scene = pixiScene({
      players: [{
        key: "local-agent",
        life: 20,
        name: "AI",
        role: "ai",
        zones: {
          battlefield: {},
          hand: [],
          libraryCount: 42,
          libraryTop: {
            id: "known-top",
            imageUrl: "known-top.jpg",
            knownToViewer: true,
            name: "Force of Will",
          },
        },
      }],
      state: { outcome: null },
      step: null,
    });

    expect(scene.players[0].zones[2].cards[0]).toMatchObject({
        faceDown: false,
        imageUrl: "known-top.jpg",
        knownToViewer: true,
      });
  });

  test("marks existing table entities as visual targets while targeting", () => {
    const scene = pixiScene({
      players: [
        {
          key: "local-human",
          name: "You",
          role: "human",
          life: 20,
          zones: {
            battlefield: {
              creatures: [{ id: "creature-1", name: "Target creature" }],
            },
            hand: [{
              id: "spell-1",
              name: "Target spell",
              actionState: { actionable: true },
            }],
          },
        },
        {
          key: "local-agent",
          name: "AI",
          role: "ai",
          life: 20,
          zones: { battlefield: {}, hand: [] },
        },
      ],
      stack: [{ id: "stack-1", label: "Spell on the stack", type: "spell" }],
      state: { outcome: null },
      step: { playerKey: "local-human", playerName: "You", turn: 1 },
    }, {
      selectedIds: new Set(["spell-1"]),
      targeting: true,
      targetableIds: new Set(["spell-1", "creature-1", "local-agent", "stack-1"]),
    });

    expect(scene.players[0].hand[0]).toMatchObject({
      actionable: true,
      targetable: false,
    });
    expect(scene.players[0].battlefield[0].targetable).toBe(true);
    expect(scene.players[1].targetable).toBe(true);
    expect(scene.stack[0].targetable).toBe(true);
    expect(scene.controls.canPassPriority).toBe(false);
    // The target prompt lives in the decision dock, not on a dead advance button.
    expect(scene.controls.showAdvance).toBe(false);
  });

  test("leaves abstract choices to the decision dock", () => {
    const scene = pixiScene({
      players: [],
      state: { outcome: null },
      step: null,
    });

    expect(scene.controls).toMatchObject({ showAdvance: false, advanceLabel: "" });
    expect(scene.turn).toEqual({ number: 1, playerName: "" });
  });

  test("projects the click order onto cards already visible on the table", () => {
    const scene = pixiScene({
      players: [{
        key: "local-human",
        name: "You",
        role: "human",
        life: 20,
        zones: {
          battlefield: {},
          hand: [
            { id: "first-card", name: "First" },
            { id: "second-card", name: "Second" },
          ],
        },
      }],
      state: { outcome: null },
      step: { playerKey: "local-human", playerName: "You", turn: 1 },
    }, {
      orderedIds: ["second-card", "first-card"],
      selectedIds: new Set(["first-card", "second-card"]),
    });

    expect(scene.players[0].hand[0].selectionOrder).toBe(2);
    expect(scene.players[0].hand[1].selectionOrder).toBe(1);
  });

  test("turns Engine combat assignments into Pixi attack and block arrows", () => {
    const scene = pixiScene({
      combat: {
        attackers: [{
          attackerId: "attacker",
          defender: { player: { playerId: "opponent" } },
        }],
        blockers: [{ attackerId: "attacker", blockerId: "blocker" }],
      },
      players: [],
      state: { outcome: null },
      step: null,
    });

    expect(scene.combat).toEqual([
      expect.objectContaining({
        kind: "attack",
        sourceCardId: "attacker",
        targetPlayerId: "opponent",
      }),
      expect.objectContaining({
        kind: "block",
        sourceCardId: "blocker",
        targetCardId: "attacker",
      }),
    ]);
  });
});

describe("decision dock and table status", () => {
  test("docks the decision inside Pixi's side column when it offers a host", () => {
    const host = document.createElement("div");
    document.body.append(host);
    const { unmount } = render(<DecisionDock host={host}><button type="button">Cast Brainstorm</button></DecisionDock>);
    const dock = within(host).getByRole("region", { name: "Current decision" });
    expect(dock.className).toBe("pixi-decision-dock docked");
    expect(within(dock).getByRole("button", { name: "Cast Brainstorm" })).toBeTruthy();
    expect(screen.getAllByRole("region", { name: "Current decision" })).toHaveLength(1);
    unmount();
    host.remove();
  });

  test("floats the decision above the toolbar without a host", () => {
    render(<DecisionDock host={null}><p>Choose a target.</p></DecisionDock>);
    const dock = screen.getByRole("region", { name: "Current decision" });
    expect(dock.className).toBe("pixi-decision-dock");
    expect(dock.textContent).toBe("Choose a target.");
  });

  test("names the turn, drops the advance button and keeps the hint for the outcome", () => {
    const scene = pixiScene({
      players: [{ key: "p1", name: "Pilot", role: "human", zones: {} }],
      step: { turn: 7, playerKey: "p1", playerName: "Pilot", phase: "main" },
    });
    expect(scene.turn).toEqual({ number: 7, playerName: "Pilot" });
    expect(scene.controls).toMatchObject({ showAdvance: false, advanceLabel: "" });
    expect(scene.status).toBe("");
  });
});

describe("search choice window", () => {
  test("lists every card a search reveals, choosable ones first in each zone", () => {
    const graveyardShock = { id: "g-shock", name: "Shock", sourceZone: "graveyard" };
    const revealed = [
      { id: "h-bear", name: "Grizzly Bears", selectable: false, sourceZone: "hand" },
      { id: "h-shock", name: "Shock", selectable: true, sourceZone: "hand" },
      { id: "l-island", name: "Island", selectable: false, sourceZone: "library" },
      { id: "l-shock", name: "Shock", selectable: true, sourceZone: "library" },
    ];
    const cards = choiceWindowCardList([graveyardShock, revealed[3]], revealed);
    expect(cards.map((card: { id: string; revealed?: boolean; selectable?: boolean }) => [card.id, Boolean(card.revealed), card.selectable !== false])).toEqual([
      ["g-shock", false, true],
      ["h-shock", true, true],
      ["h-bear", true, false],
      ["l-shock", true, true],
      ["l-island", true, false],
    ]);
  });

  test("without a reveal the window keeps the choosable cards off the table", () => {
    const cards = [{ id: "a", name: "A" }];
    expect(choiceWindowCardList(cards, [])).toEqual(cards);
  });

  test("a search starts with every card found chosen when they all fit", () => {
    // Surgical Extraction on Mishra's Bauble: the graveyard target, the copy
    // in hand and the copy in the library.
    const search = {
      cards: [{ id: "g-bauble" }, { id: "h-bauble" }, { id: "l-bauble" }],
      maximum: 3,
      minimum: 0,
      revealedCards: [{ id: "h-bauble", selectable: true, sourceZone: "hand" }],
    };
    expect(initialCardSelection(search)).toEqual(["g-bauble", "h-bauble", "l-bauble"]);
    // Thoughtseize takes one card among several: nothing is chosen for it.
    expect(initialCardSelection({ ...search, maximum: 1 })).toEqual([]);
    // A choice that reveals nothing keeps the engine's initial selection.
    expect(initialCardSelection({ ...search, revealedCards: undefined, initialSelectedCardIds: ["x"] })).toEqual(["x"]);
    expect(initialCardSelection({ ...search, revealedCards: undefined })).toEqual([]);
  });
});
