/* eslint-disable @typescript-eslint/no-explicit-any -- Engine events are versioned JSON. */
// Turns the Engine's event stream into short sentences for the table's game log.
// Cards are named only once they are public (battlefield, graveyard, exile,
// stack, or named by the event itself); hidden draws stay "a card".

import { pixiChoiceNarrator, pixiLabelsEn } from "@deepdeck/pixi";

import { inLoopShortcutRange, loopShortcutRanges, loopShortcutSummary } from "./loopShortcut";

export type GameLogEntry = { id: string; turn: number; text: string };

type EngineCard = { instanceId?: string; definition?: { name?: string } };
type EngineEvent = {
  sequence?: number;
  turnNumber?: number;
  kind?: string;
  playerId?: string;
  cardInstanceId?: string;
  detail?: Record<string, any>;
};

const PUBLIC_ZONES = ["battlefield", "graveyard", "exile"] as const;

function publicCardNames(state: any): Map<string, string> {
  const names = new Map<string, string>();
  const add = (card: EngineCard | undefined) => {
    const name = card?.definition?.name;
    if (card?.instanceId && name) names.set(card.instanceId, name);
  };
  for (const player of state?.players ?? []) {
    for (const zone of PUBLIC_ZONES) (player?.[zone] ?? []).forEach(add);
  }
  for (const item of state?.stack ?? []) add(item?.card);
  return names;
}

/** The names a chosen card may be read by: public cards, this player's own, or all at an open table. */
function choosableCardNames(state: any, shown: Map<string, string>, localPlayerId?: string, omniscient = false) {
  const names = new Map(shown);
  for (const player of state?.players ?? []) {
    if (!omniscient && player?.id !== localPlayerId) continue;
    for (const zone of ["hand", "library", "sideboard"]) {
      for (const card of player?.[zone] ?? []) {
        const name = card?.definition?.name;
        if (card?.instanceId && name && name !== "Hidden card") names.set(card.instanceId, name);
      }
    }
  }
  return names;
}

function tokenName(instanceId = ""): string | undefined {
  // Token ids read "<owner>:token:<source>:<Name>:<index>".
  const parts = instanceId.split(":");
  const tokenIndex = parts.indexOf("token");
  return tokenIndex >= 0 && parts.length >= tokenIndex + 4 ? parts.at(-2) : undefined;
}

function plural(count: number, one: string, many: string) {
  return count === 1 ? `a ${one}` : `${count} ${many}`;
}

type GameLogOptions = {
  /** Rules text by card name, to say which modes were chosen. */
  cardText?: (cardName: string) => string;
  /** Local AI tables show every hand: their log names every chosen card. */
  omniscient?: boolean;
};

export function gameLogEntries(
  view: any, localPlayerId?: string, limit = 40, { cardText, omniscient = false }: GameLogOptions = {},
): GameLogEntry[] {
  const state = view?.state ?? {};
  const events: EngineEvent[] = state.events ?? [];
  const names = publicCardNames(state);
  const playerNames = new Map<string, string>(
    (state.players ?? []).map((player: any) => [String(player.id), String(player.name ?? player.id)]),
  );
  const isYou = (playerId?: string) => Boolean(localPlayerId) && playerId === localPlayerId;
  // Subject and verb agree: "You cast", "Reanimator casts".
  const who = (playerId: string | undefined, you: string, them: string) => isYou(playerId)
    ? `You ${you}`
    : `${playerNames.get(String(playerId)) ?? "A player"} ${them}`;
  // Choices and targets in words, the same as on the table (Pixi's PixiGameChoices).
  // It decides which chosen cards this player may read; a hidden one stays "a card".
  const choices = pixiChoiceNarrator({
    cardNames: choosableCardNames(state, names, localPlayerId, omniscient),
    cardText, labels: pixiLabelsEn, localPlayerId, omniscient, playerNames,
  });
  const card = (event: EngineEvent) => event.detail?.cardName
    ?? names.get(String(event.cardInstanceId))
    ?? tokenName(event.cardInstanceId)
    ?? "a card";

  const entries: GameLogEntry[] = [];
  const push = (event: EngineEvent, text: string) => entries.push({
    id: String(event.sequence ?? entries.length),
    turn: Number(event.turnNumber ?? 0),
    text,
  });
  // Consecutive draws or mills by one player become one line.
  let run: { kind: string; playerId?: string; count: number; event: EngineEvent } | null = null;
  const flush = () => {
    if (!run) return;
    const cards = plural(run.count, "card", "cards");
    push(run.event, run.kind === "cardDrawn"
      ? who(run.playerId, `draw ${cards}.`, `draws ${cards}.`)
      : who(run.playerId, `mill ${cards}.`, `mills ${cards}.`));
    run = null;
  };

  // A loop shortcut replays many iterations: show them as one line.
  const loopRanges = loopShortcutRanges(events);
  for (const [index, event] of events.entries()) {
    const kind = String(event.kind ?? "");
    choices.observe(event);
    if (kind === "loopShortcutCompleted") {
      flush();
      push(event, loopShortcutSummary(event.detail));
      continue;
    }
    if (loopRanges.length && inLoopShortcutRange(Number(event.sequence ?? -1), loopRanges)) continue;
    if (kind === "cardDrawn" || kind === "cardMilled") {
      if (run && run.kind === kind && run.playerId === event.playerId) {
        run.count += 1;
        continue;
      }
      flush();
      run = { kind, playerId: event.playerId, count: 1, event };
      continue;
    }
    const text = sentence(event, kind, index) ?? choices.sentence(event);
    if (text) {
      flush();
      push(event, text);
    }
  }
  flush();
  return entries.slice(-limit);

  /** What follows "cast X": its targets, modes and X. An ability's targets may come in the next events. */
  function aimed(event: EngineEvent, index: number) {
    return choices.castDetails(event, events.slice(index + 1, index + 40));
  }

  function sentence(event: EngineEvent, kind: string, index: number): string | null {
    const detail = event.detail ?? {};
    switch (kind) {
      case "turnStarted":
        return isYou(event.playerId)
          ? "Your turn begins."
          : `${playerNames.get(String(event.playerId)) ?? "A player"}'s turn begins.`;
      case "openingHandKept":
        return who(event.playerId, "keep your opening hand.", "keeps their opening hand.");
      case "mulliganTaken":
        return who(event.playerId, "take a mulligan.", "takes a mulligan.");
      case "landPlayed":
        return who(event.playerId, `play ${card(event)}.`, `plays ${card(event)}.`);
      case "spellCast":
        return who(event.playerId, `cast ${card(event)}${aimed(event, index)}.`, `casts ${card(event)}${aimed(event, index)}.`);
      case "activatedAbilityPutOnStack":
        return who(event.playerId, `activate ${card(event)}${aimed(event, index)}.`, `activates ${card(event)}${aimed(event, index)}.`);
      case "triggeredAbilityPutOnStack":
        return `${card(event)} triggers.`;
      case "spellCountered":
        return `${card(event)} is countered.`;
      case "attackDeclared": {
        const count = (detail.attackerIds ?? []).length;
        return count ? who(event.playerId,
          `attack with ${plural(count, "creature", "creatures")}.`,
          `attacks with ${plural(count, "creature", "creatures")}.`) : null;
      }
      case "lifeLost":
        return who(event.playerId, `lose ${detail.amount} life.`, `loses ${detail.amount} life.`);
      case "lifeGained":
        return who(event.playerId, `gain ${detail.amount} life.`, `gains ${detail.amount} life.`);
      case "lifePaid":
        return who(event.playerId, `pay ${detail.amount} life.`, `pays ${detail.amount} life.`);
      case "cardDiscarded":
        return who(event.playerId, `discard ${card(event)}.`, `discards ${card(event)}.`);
      case "librarySearched": {
        // The Engine names whose library was searched (Surgical Extraction
        // searches its target's owner's library, a tutor the searcher's own).
        const owner = detail.libraryOwnerId;
        if (!owner || owner === event.playerId) {
          return who(event.playerId, "search your library.", "searches their library.");
        }
        const library = isYou(owner) ? "your library" : `${playerNames.get(String(owner)) ?? "a player"}'s library`;
        return who(event.playerId, `search ${library}.`, `searches ${library}.`);
      }
      case "tokenCreated":
        return who(event.playerId, `create ${card(event)}.`, `creates ${card(event)}.`);
      case "permanentDied":
        if (detail.reason === "sacrificed") {
          return who(detail.owner ?? event.playerId, `sacrifice ${card(event)}.`, `sacrifices ${card(event)}.`);
        }
        if (detail.reason === "destroyed") return `${card(event)} is destroyed.`;
        if (detail.reason === "legendRule") return `${card(event)} goes to the graveyard (legend rule).`;
        return detail.wasCreature ? `${card(event)} dies.` : `${card(event)} goes to the graveyard.`;
      case "permanentExiled":
      case "cardExiled":
        return `${card(event)} is exiled.`;
      default:
        return null;
    }
  }
}
