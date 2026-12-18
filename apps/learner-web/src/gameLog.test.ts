import { describe, expect, it } from "vitest";
import { gameLogEntries } from "./gameLog";

const card = (instanceId: string, name: string) => ({ instanceId, definition: { name } });

function view(events: object[], extra: Record<string, unknown> = {}) {
  return {
    state: {
      players: [
        { id: "p1", name: "Mill", battlefield: [card("p1:island:1", "Island")], graveyard: [], exile: [] },
        { id: "p2", name: "Reanimator", battlefield: [], graveyard: [card("p2:gris:7", "Griselbrand")], exile: [],
          hand: [card("p2:secret:9", "Entomb")] },
      ],
      stack: [],
      events,
      ...extra,
    },
  };
}

const event = (sequence: number, kind: string, fields: Record<string, unknown> = {}) => ({
  sequence, turnNumber: 3, kind, ...fields,
});

describe("game log", () => {
  it("writes plain sentences, speaking to the local player", () => {
    const entries = gameLogEntries(view([
      event(1, "turnStarted", { playerId: "p1" }),
      event(2, "landPlayed", { playerId: "p1", cardInstanceId: "p1:island:1" }),
      event(3, "spellCast", { playerId: "p2", detail: { cardName: "Entomb" } }),
      event(4, "permanentDied", { playerId: "p2", cardInstanceId: "p2:gris:7", detail: { reason: "lethalDamage", wasCreature: true } }),
      event(5, "lifeLost", { playerId: "p2", detail: { amount: 3 } }),
    ]), "p1");
    expect(entries.map((entry) => entry.text)).toEqual([
      "Your turn begins.",
      "You play Island.",
      "Reanimator casts Entomb.",
      "Griselbrand dies.",
      "Reanimator loses 3 life.",
    ]);
    expect(entries[0]).toMatchObject({ id: "1", turn: 3 });
  });

  it("says which card a permanent named, right after it is cast", () => {
    const named = { ...view([
      event(1, "spellCast", { playerId: "p1", cardInstanceId: "p1:peace:3", detail: { cardName: "Anointed Peacekeeper" } }),
      event(2, "lifeLost", { playerId: "p2", detail: { amount: 1 } }),
    ]), chosenValues: { "p1:peace:3": { chosenCardName: "Lightning Bolt" } } };
    expect(gameLogEntries(named, "p1").map((entry) => entry.text)).toEqual([
      "You cast Anointed Peacekeeper.",
      "Anointed Peacekeeper names Lightning Bolt.",
      "Reanimator loses 1 life.",
    ]);
  });

  it("names the searcher and whose library is searched", () => {
    const searches = view([
      event(1, "librarySearched", { playerId: "p1", detail: { libraryOwnerId: "p2" } }),
      event(2, "librarySearched", { playerId: "p2", detail: { libraryOwnerId: "p1" } }),
      event(3, "librarySearched", { playerId: "p1", detail: { libraryOwnerId: "p1" } }),
      event(4, "librarySearched", { playerId: "p2", detail: {} }),
    ]);
    expect(gameLogEntries(searches, "p1").map((entry) => entry.text)).toEqual([
      "You search Reanimator's library.",
      "Reanimator searches your library.",
      "You search your library.",
      "Reanimator searches their library.",
    ]);
    // A spectator reads both names.
    expect(gameLogEntries(searches).map((entry) => entry.text)[0]).toBe("Mill searches Reanimator's library.");
  });

  it("never names a card that is still hidden", () => {
    const [entry] = gameLogEntries(view([
      event(1, "cardDiscarded", { playerId: "p2", cardInstanceId: "p2:secret:9" }),
    ]), "p1");
    expect(entry.text).toBe("Reanimator discards a card.");
  });

  it("groups draws and mills, and leaves out priority noise", () => {
    const entries = gameLogEntries(view([
      event(1, "cardDrawn", { playerId: "p1" }),
      event(2, "cardDrawn", { playerId: "p1" }),
      event(3, "priorityPassed", { playerId: "p1" }),
      event(4, "cardMilled", { playerId: "p2" }),
      event(5, "cardMilled", { playerId: "p2" }),
      event(6, "cardMilled", { playerId: "p2" }),
      event(7, "cardDrawn", { playerId: "p2" }),
    ]), "p1");
    expect(entries.map((entry) => entry.text)).toEqual([
      "You draw 2 cards.",
      "Reanimator mills 3 cards.",
      "Reanimator draws a card.",
    ]);
  });

  it("names tokens from their id and keeps only the latest lines", () => {
    const [token] = gameLogEntries(view([
      event(1, "tokenCreated", { playerId: "p2", cardInstanceId: "p2:token:stack:17:Eldrazi Spawn Token:0" }),
    ]));
    expect(token.text).toBe("Reanimator creates Eldrazi Spawn Token.");
    const many = Array.from({ length: 60 }, (_, index) => event(index, "turnStarted", { playerId: "p2" }));
    expect(gameLogEntries(view(many), "p1", 40)).toHaveLength(40);
  });
});
