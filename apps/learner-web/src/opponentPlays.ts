/* eslint-disable @typescript-eslint/no-explicit-any -- Engine events are versioned JSON. */
// What the computer just did, one play at a time, for the person facing it: the cards, their
// targets and what it gave up. Reads only the events and cards this player's own view carries,
// so a hidden card is never named.

import { inLoopShortcutRange, loopShortcutRanges } from "./loopShortcut";

export type PlayCard = { id: string; name: string; imageUrl?: string };
export type OpponentPlay = { sequence: number; player: string; text: string; cards: PlayCard[]; targets: PlayCard[] };

/** The people of a local table; every other seat is played by the computer. */
const PERSON = /^local-human(?:-\d+)?$/;

const VERBS: Record<string, string> = {
  landPlayed: "plays",
  spellCast: "casts",
  stackObjectCopied: "copies",
  activatedAbilityPutOnStack: "activates",
  equipAbilityPutOnStack: "equips",
  cardCycled: "cycles",
  cardTypecycled: "cycles",
  triggeredAbilityPutOnStack: "gets a trigger from",
  reflexiveTriggeredAbilityPutOnStack: "gets a trigger from",
  attackerDeclared: "attacks with",
  blockerDeclared: "blocks with",
  cardDiscarded: "discards",
  permanentSacrificed: "sacrifices",
  cardsRevealed: "reveals",
  cardExiled: "exiles",
  permanentEnteredBattlefield: "puts onto the battlefield",
};
/** Several of these in a row are one choice: "attacks with" three creatures is one play. */
const GROUPED = new Set(["attackerDeclared", "blockerDeclared", "cardDiscarded", "permanentSacrificed", "cardsRevealed", "cardExiled", "permanentEnteredBattlefield"]);

function identifiers(value: any, found: Set<string> = new Set()): Set<string> {
  if (typeof value === "string") found.add(value);
  else if (Array.isArray(value)) value.forEach(item => identifiers(item, found));
  else if (value && typeof value === "object") Object.values(value).forEach(item => identifiers(item, found));
  return found;
}

export function opponentPlays(state: any, after: number, cardById: (id: string) => PlayCard | null): OpponentPlay[] {
  const events: any[] = state?.events ?? [];
  const players = new Map<string, string>((state?.players ?? []).map((player: any) => [String(player.id), String(player.name ?? player.id)]));
  const loops = loopShortcutRanges(events);
  const plays: Array<OpponentPlay & { kind: string; playerId: string; stackId: string }> = [];
  // A land drop or a resolving permanent also "enters": it was already shown when it was played.
  const announced = new Set<string>();
  for (const event of events) {
    const kind = String(event?.kind ?? "");
    const sequence = Number(event?.sequence ?? 0);
    const playerId = String(event?.playerId ?? "");
    const cardId = String(event?.cardInstanceId ?? "");
    if (kind === "landPlayed" || kind === "spellCast") announced.add(cardId);
    if (kind === "permanentLeftBattlefield") announced.delete(cardId);
    if (sequence <= after || loops.length && inLoopShortcutRange(sequence, loops)) continue;
    const stackId = String(event?.detail?.stackId ?? "");
    if (kind === "permanentBecameTarget" && stackId) {
      const play = plays.find(item => item.stackId === stackId);
      const target = cardById(cardId);
      if (play && target && !play.targets.some(item => item.id === target.id)) play.targets.push(target);
      continue;
    }
    if (!VERBS[kind] || !players.has(playerId) || PERSON.test(playerId)) continue;
    if (kind === "permanentEnteredBattlefield" && (announced.has(cardId) || cardId.includes(":token:"))) continue;
    const card = cardById(cardId);
    if (!card) continue;
    const previous = plays.at(-1);
    if (previous && previous.kind === kind && previous.playerId === playerId
      && (GROUPED.has(kind) || kind.toLowerCase().includes("triggered") && previous.cards[0].id === card.id)) {
      if (!previous.cards.some(item => item.id === card.id)) previous.cards.push(card);
      continue;
    }
    plays.push({ sequence, kind, playerId, stackId, player: players.get(playerId) ?? "", text: VERBS[kind], cards: [card], targets: [] });
  }
  // While it waits on the stack, the object itself says what it aims at: players and spells too.
  for (const item of state?.stack ?? []) {
    const play = plays.find(entry => entry.stackId && entry.stackId === String(item?.id));
    if (!play) continue;
    for (const id of identifiers(item?.targets)) {
      if (play.cards.some(card => card.id === id) || play.targets.some(target => target.id === id)) continue;
      const target = players.has(id) ? { id, name: PERSON.test(id) ? "You" : players.get(id) ?? id } : cardById(id);
      if (target) play.targets.push(target);
    }
  }
  return plays.map(({ sequence, player, text, cards, targets }) => ({ sequence, player, text, cards, targets }));
}
