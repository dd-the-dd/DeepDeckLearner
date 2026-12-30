import { act, cleanup, render } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { defineComponent } from "vue";

const table = vi.hoisted(() => ({
  emit: (() => undefined) as (event: string, value: unknown) => void,
  choice: null as Record<string, unknown> | null,
}));

// The real projection; only the drawn table is replaced.
vi.mock("@deepdeck/pixi", async (original) => ({
  ...await original<Record<string, unknown>>(),
  PixiGame: defineComponent({
    name: "PixiGame",
    props: { scene: { type: Object, default: () => ({}) } },
    emits: ["card-click", "table-choice"],
    setup(props, { emit }) {
      table.emit = (event, value) => emit(event as "card-click", value);
      return () => { table.choice = props.scene.tableChoice; return null; };
    },
  }),
}));

import LocalPixiRenderer from "./LocalPixiRenderer";
import { pixiTableChoiceBar } from "../../../external/deepdeck-pixi/src/helpers/PixiTableChoice.mjs";

afterEach(cleanup);

const IDS = ["a", "b", "c"];
const creature = (id: string) => ({
  instanceId: id, controller: "me", owner: "me", tapped: false, counters: {},
  definition: { id: `def-${id}`, name: id, typeLine: "Creature — Beast", power: "2", toughness: "2", manaCost: "", rules: [] },
});
const seat = (id: string, battlefield: unknown[]) => ({
  id, name: id, life: 20, battlefield, hand: [], library: [], graveyard: [], exile: [], sideboard: [], commandZone: [],
  hasLost: false, landPlaysRemaining: 1, maxHandSize: 7, manaPool: [],
});

function show(choice: Record<string, unknown>) {
  const sent = vi.fn();
  const view = {
    sessionId: "s", revision: 1, schemaVersion: "mtg-game-session/v1",
    decision: {
      id: "resolution:1", kind: "resolutionChoice", playerId: "me", sourceCard: creature("source"),
      choice: { decisionId: "chosen", prompt: "Choose creatures.", ...choice },
      options: [{ id: "first", kind: "chooseResolution", playerId: "me", label: "Choose", decisions: { chosen: ["a"] } }],
    },
    state: {
      activePlayer: 0, priorityPlayer: 0, events: [], outcome: null, schemaVersion: "mtg-game/v1", stack: [],
      status: "inProgress", step: "precombatMain", turnNumber: 3, unsupportedRules: [],
      players: [seat("me", IDS.map(creature)), seat("opponent", [])],
    },
  };
  render(<LocalPixiRenderer deckSelections={[]} matchup="" view={view as never} controlledPlayerId="me" onAction={sent} onExit={() => undefined} />);
  return sent;
}
const click = (id: string) => act(async () => table.emit("card-click", { id }));
const confirm = () => act(async () => table.emit("table-choice", { id: "confirm" }));
/** The bar as the table draws it: whether it has a Confirm button, and whether it can be pressed. */
const bar = () => pixiTableChoiceBar({ tableChoice: table.choice }) as { confirm: boolean; complete: boolean };

test("several cards clicked on the table are confirmed", async () => {
  const sent = show({ kind: "cardSelection", candidateCardInstanceIds: IDS, minimum: 2, maximum: 2 });
  await click("a");
  expect(bar()).toMatchObject({ confirm: true, complete: false });
  await click("c");
  expect(bar()).toMatchObject({ confirm: true, complete: true });
  expect(sent).not.toHaveBeenCalled();
  await confirm();
  expect(sent).toHaveBeenCalledWith("first", { cardInstanceIds: ["a", "c"] });
});

test("taking none of an optional choice is confirmed too", async () => {
  const sent = show({ kind: "cardSelection", candidateCardInstanceIds: IDS, minimum: 0, maximum: 1 });
  expect(bar()).toMatchObject({ confirm: true, complete: true });
  await confirm();
  expect(sent).toHaveBeenCalledWith("first", { cardInstanceIds: [] });
});

test("cards put in order are confirmed, even a lone one", async () => {
  const sent = show({ kind: "cardOrder", cardInstanceIds: ["b"] });
  expect(bar().confirm).toBe(true);
  await click("b");
  expect(sent).not.toHaveBeenCalled();
  await confirm();
  expect(sent).toHaveBeenCalledWith("first", { cardInstanceIds: ["b"] });
});

test("one card among others needs no confirmation: its click answers", async () => {
  const sent = show({ kind: "cardSelection", candidateCardInstanceIds: IDS, minimum: 1, maximum: 1 });
  expect(bar().confirm).toBe(false);
  await click("b");
  expect(sent).toHaveBeenCalledWith("first", { cardInstanceIds: ["b"] });
});
