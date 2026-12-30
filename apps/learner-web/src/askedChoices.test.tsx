import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { defineComponent } from "vue";

const table = vi.hoisted(() => ({ emit: (() => undefined) as (event: string, value: unknown) => void, scene: {} as { tableChoice?: Record<string, unknown> } }));

// The real projection and labels; only the drawn table is replaced.
vi.mock("@deepdeck/pixi", async (original) => ({
  ...await original<Record<string, unknown>>(),
  PixiGame: defineComponent({
    name: "PixiGame",
    props: { scene: { type: Object, default: () => ({}) } },
    emits: ["card-click", "table-choice"],
    setup(props, { emit }) {
      table.emit = (event, value) => emit(event as "card-click", value);
      return () => { table.scene = props.scene; return null; };
    },
  }),
}));

import LocalPixiRenderer from "./LocalPixiRenderer";

afterEach(cleanup);

const creature = (id: string, power: string) => ({
  instanceId: id, controller: "me", owner: "me", tapped: false, counters: {},
  definition: { id: `def-${id}`, name: id, typeLine: "Creature — Beast", power, toughness: "4", manaCost: "", rules: [] },
});
const seat = (id: string, battlefield: unknown[]) => ({
  id, name: id, life: 20, battlefield, hand: [], library: [], graveyard: [], exile: [], sideboard: [], commandZone: [],
  hasLost: false, landPlaysRemaining: 1, maxHandSize: 7, manaPool: [],
});

function show(decision: Record<string, unknown>) {
  const sent = vi.fn();
  const view = {
    sessionId: "s", revision: 1, schemaVersion: "mtg-game-session/v1",
    decision: { playerId: "me", sourceCard: creature("Great Devourer", "4"), ...decision },
    state: {
      activePlayer: 0, priorityPlayer: 0, events: [], outcome: null, schemaVersion: "mtg-game/v1", stack: [],
      status: "inProgress", step: "precombatMain", turnNumber: 3, unsupportedRules: [],
      players: [seat("me", ["a", "b", "c"].map((id) => creature(id, "5"))), seat("opponent", [])],
    },
  };
  render(<LocalPixiRenderer deckSelections={[]} matchup="" view={view as never} controlledPlayerId="me" onAction={sent} onExit={() => undefined} />);
  return sent;
}
const click = (id: string) => act(async () => table.emit("card-click", { id }));
const answer = (id: string) => act(async () => table.emit("table-choice", { id }));
const cards = (decisionId: string, more = {}) => ({
  choice: { kind: "cardSelection", decisionId, candidateCardInstanceIds: ["a", "b", "c"], minimum: 0, maximum: 3, prompt: "Choose any number of objects.", ...more },
  options: [{ id: "first", kind: "chooseResolution", playerId: "me", label: "Choose a", decisions: { [decisionId]: ["a"] } }],
});

test("a creature with devour takes any set clicked on the table", async () => {
  const sent = show({ id: "replacement:d:entryCountedObjects", kind: "replacementChoice", ...cards("entryCountedObjects") });
  expect(table.scene.tableChoice?.prompt).toBe("Great Devourer: Choose any number of objects.");
  await click("b");
  await click("c");
  expect(table.scene.tableChoice).toMatchObject({ chosen: 2, complete: true });
  await answer("confirm");
  expect(sent).toHaveBeenCalledWith("first", { cardInstanceIds: ["b", "c"] });
});

test("a total the Engine asks for is counted, and every card can be taken at once", async () => {
  const constraint = { kind: "totalAtLeast", property: "power", value: 12, values: { a: 5, b: 5, c: 5 } };
  const sent = show({ id: "cost:objects", kind: "resolutionChoice", ...cards("costObjects", { setConstraints: [constraint] }) });
  await click("a");
  await click("b");
  expect(table.scene.tableChoice).toMatchObject({ complete: false, detail: "Total power: 10 of at least 12" });
  await answer("all");
  expect(table.scene.tableChoice).toMatchObject({ chosen: 3, complete: true });
  // Several cards are confirmed: the bar shows its button.
  expect(table.scene.tableChoice?.confirm).not.toBe(false);
  await answer("confirm");
  expect(sent).toHaveBeenCalledWith("first", { cardInstanceIds: ["a", "b", "c"] });
});

test("mana to share is asked by its symbol, in the decision panel", async () => {
  const sent = show({
    id: "mana:U", kind: "resolutionChoice",
    choice: { kind: "numberSelection", decisionId: "manaDistribution:U", minimum: 0, maximum: 5, prompt: "How many {U}" },
    options: [{ id: "number", kind: "chooseResolution", playerId: "me", label: "Choose a number", decisions: { manaDistribution: { amount: 5, types: ["U", "B"], chosen: ["W", "W"] } } }],
  });
  const panel = screen.getByRole("region", { name: "Current decision" });
  expect(panel).toHaveTextContent("5 mana left to share");
  fireEvent.click(panel.querySelector('[data-shortcut="maximum"]')!);
  await act(async () => undefined);
  fireEvent.click(panel.querySelector("[data-confirm]")!);
  expect(sent).toHaveBeenCalledWith("number", { numberValue: 5 });
});
