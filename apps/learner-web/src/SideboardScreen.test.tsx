import { afterEach, describe, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import SideboardScreen, { groupSideboardCards, matchScoreLabel, noSideboardNote, sideboardDecision } from "./SideboardScreen";

const main = Array.from({ length: 60 }, (_, index) => `local-human:${index < 4 ? "bolt" : index < 8 ? "goyf" : "mountain"}:${index}`);
const side = Array.from({ length: 15 }, (_, index) => `local-human:${index < 3 ? "blast" : "pyro"}:${60 + index}`);

// The decision exactly as the Engine sends it after the human lost a game.
const lostGameDecision = {
  id: "sideboard:2:local-human:configure",
  kind: "sideboarding",
  playerId: "local-human",
  choice: {
    kind: "cardSelection",
    decisionId: "sideboard:2:local-human:configure:cards",
    candidateCardInstanceIds: [...main, ...side],
    minimum: 60,
    maximum: 75,
    prompt: "Compose le deck principal final. Il doit contenir au moins 60 cartes.",
  },
  options: [{
    id: "sideboard:2:local-human:configure:confirm",
    kind: "chooseResolution",
    label: "Confirmer le sideboard",
    playerId: "local-human",
    decisions: { "sideboard:2:local-human:configure:cards": [], initialMainDeckIds: main },
  }],
};

const card = (id: string) => {
  const name = id.split(":")[1];
  const details: Record<string, { name: string; typeLine: string; manaCost: string }> = {
    blast: { name: "Pyroblast", typeLine: "Instant", manaCost: "{R}" },
    bolt: { name: "Lightning Bolt", typeLine: "Instant", manaCost: "{R}" },
    goyf: { name: "Tarmogoyf", typeLine: "Creature — Lhurgoyf", manaCost: "{1}{G}" },
    mountain: { name: "Mountain", typeLine: "Basic Land — Mountain", manaCost: "" },
    pyro: { name: "Red Elemental Blast", typeLine: "Instant", manaCost: "{R}" },
  };
  return { id, imageUrl: `${name}.jpg`, ...details[name] };
};

describe("sideboarding screen", () => {
  afterEach(cleanup);
  test("reads the Engine decision of a player who lost the game", () => {
    const decision = sideboardDecision(lostGameDecision);
    expect(decision).toMatchObject({
      actionId: "sideboard:2:local-human:configure:confirm",
      maximum: 75,
      minimum: 60,
    });
    expect(decision?.initialMainDeckIds).toEqual(main);
    expect(sideboardDecision({ ...lostGameDecision, kind: "resolutionChoice" })).toBeNull();
  });

  test("the loser can keep the deck even when the table no longer knows its cards", () => {
    const onSubmit = vi.fn();
    render(<SideboardScreen cards={[]} decision={sideboardDecision(lostGameDecision)!} onSubmit={onSubmit} />);
    expect(screen.getByText(/card details are unavailable/u)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Keep deck" }));
    expect(onSubmit).toHaveBeenCalledWith("sideboard:2:local-human:configure:confirm", main);
  });

  test("swaps one copy at a time, warns below the minimum and resets", () => {
    const onSubmit = vi.fn();
    const onHover = vi.fn();
    render(<SideboardScreen
      cards={[...main, ...side].map(card)}
      decision={sideboardDecision(lostGameDecision)!}
      matchLabel="Before game 3 · 1–1"
      onHover={onHover}
      onSubmit={onSubmit}
    />);
    expect(screen.getByText(/Before game 3 · 1–1/u)).toBeTruthy();
    const bolt = () => screen.getByRole("button", { name: /Lightning Bolt: move one to the sideboard/u });
    expect(bolt().textContent).toContain("4");
    fireEvent.mouseEnter(bolt());
    expect(onHover).toHaveBeenLastCalledWith(expect.objectContaining({ name: "Lightning Bolt" }));

    fireEvent.click(bolt());
    expect(bolt().textContent).toContain("3");
    expect(screen.getByRole("alert").textContent).toContain("at least 60");
    expect((screen.getByRole("button", { name: "Done" }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: /Pyroblast: move one to the main deck/u }));
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    const submitted = onSubmit.mock.calls[0][1] as string[];
    expect(submitted).toHaveLength(60);
    expect(submitted.filter((id) => id.includes(":bolt:"))).toHaveLength(3);
    expect(submitted.filter((id) => id.includes(":blast:"))).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Reset to original" }));
    expect(bolt().textContent).toContain("4");
    expect(screen.getByRole("button", { name: "Keep deck" })).toBeTruthy();
  });

  test("groups by name and sorts by type then mana value", () => {
    const cards = new Map([...main, ...side].map((id) => [id, card(id)]));
    expect(groupSideboardCards(main, cards).map((group) => [group.card.name, group.ids.length])).toEqual([
      ["Tarmogoyf", 4], ["Lightning Bolt", 4], ["Mountain", 52],
    ]);
  });

  test("labels the match score from the seat's point of view", () => {
    const wins = { "batch-seat-1": 1, "local-human": 1 };
    expect(matchScoreLabel({ gameNumber: 2, gamesToWin: 2, phase: "sideboarding", winsByPlayerId: wins }, "local-human"))
      .toBe("Before game 3 · 1–1");
    expect(matchScoreLabel({ gameNumber: 3, gamesToWin: 2, phase: "game", winsByPlayerId: { "batch-seat-1": 1, "local-human": 0 } }, "local-human"))
      .toBe("Game 3 · 0–1");
    expect(matchScoreLabel({ gameNumber: 1, gamesToWin: 1, phase: "game", winsByPlayerId: {} }, "local-human")).toBe("");
  });

  // A 75-card deck saved without a sideboard: the Engine skips sideboarding and game 2 just
  // starts. The player is told why instead of losing the step without a word.
  test("explains a skipped sideboarding step at the next game's mulligan", () => {
    const gameTwo = (sideboard: unknown[], extra: Record<string, unknown> = {}) => ({
      decision: { kind: "mulligan", playerId: "local-human" },
      matchState: { gameNumber: 2, gamesToWin: 2, phase: "game", winsByPlayerId: { "batch-seat-2": 1, "local-human": 0 } },
      state: { players: [{ id: "local-human", sideboard }, { id: "batch-seat-2", sideboard: [] }] },
      ...extra,
    });
    expect(noSideboardNote(gameTwo([]), "local-human")).toMatch(/^Your deck has no sideboard, so there was nothing to swap before game 2\./u);
    expect(noSideboardNote(gameTwo([{ instanceId: "local-human:pyro:60" }]), "local-human")).toBe("");
    expect(noSideboardNote(gameTwo([], { matchState: { gameNumber: 1, gamesToWin: 2, phase: "game" } }), "local-human")).toBe("");
    expect(noSideboardNote(gameTwo([], { decision: { kind: "mulligan", playerId: "batch-seat-2" } }), "local-human")).toBe("");
    expect(noSideboardNote(gameTwo([], { matchState: { gameNumber: 2, gamesToWin: 1, phase: "game" } }), "local-human")).toBe("");
  });
});
