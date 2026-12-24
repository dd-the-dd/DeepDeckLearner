import { describe, expect, it } from "vitest";

import { opponentPlays } from "./opponentPlays";

const NAMES: Record<string, string> = { bolt: "Lightning Bolt", island: "Island", bear: "Bear", elf: "Elf", mine: "My creature", fetched: "Volcanic Island" };
const cardById = (id: string) => NAMES[id] ? { id, name: NAMES[id] } : null;
const players = [{ id: "local-human", name: "You" }, { id: "batch-seat-2", name: "Astrid" }];
const event = (sequence: number, kind: string, cardInstanceId?: string, stackId?: string, playerId = "batch-seat-2") =>
  ({ sequence, kind, playerId, cardInstanceId, detail: stackId ? { stackId } : {} });
const read = (events: unknown[], stack: unknown[] = [], after = 0) =>
  opponentPlays({ players, events, stack }, after, cardById).map(play => [play.text, play.cards.map(card => card.name), play.targets.map(card => card.name)]);

describe("the computer's plays", () => {
  it("shows a land once, then a spell with its target", () => {
    expect(read([
      event(1, "landPlayed", "island"), event(2, "permanentEnteredBattlefield", "island"),
      event(3, "spellCast", "bolt", "stack:1"), event(4, "permanentBecameTarget", "mine", "stack:1"),
    ])).toEqual([["plays", ["Island"], []], ["casts", ["Lightning Bolt"], ["My creature"]]]);
  });
  it("reads a player targeted by a spell on the stack", () => {
    expect(read([event(1, "spellCast", "bolt", "stack:1")], [{ id: "stack:1", targets: { any: { player: "local-human" }, self: "bolt" } }]))
      .toEqual([["casts", ["Lightning Bolt"], ["You"]]]);
  });
  it("shows the card a search puts onto the battlefield, and attackers together", () => {
    expect(read([event(1, "permanentEnteredBattlefield", "fetched"), event(2, "attackerDeclared", "bear"), event(3, "attackerDeclared", "elf")]))
      .toEqual([["puts onto the battlefield", ["Volcanic Island"], []], ["attacks with", ["Bear", "Elf"], []]]);
  });
  it("never shows a person's plays, a hidden card or an old play", () => {
    expect(read([event(1, "spellCast", "bolt"), event(2, "landPlayed", "island", undefined, "local-human"), event(3, "cardDiscarded", "unknown")], [], 1)).toEqual([]);
  });
});
