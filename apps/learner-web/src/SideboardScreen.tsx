import { useMemo, useState, type DragEvent } from "react";
import "./sideboard-screen.css";

// Between-games sideboarding, laid out like MTG Arena / MTGO: the sideboard on
// top, the current main deck below, one click (or a drag) moves one copy. The
// Engine's decision stays the single source of truth: it names the cards, the
// main deck at the start of the step and the accepted main-deck sizes; this
// screen only displays them and submits the chosen main deck.

export type SideboardCard = {
  id: string;
  imageUrl?: string;
  manaCost?: string;
  manaValue?: number | null;
  name?: string;
  typeLine?: string;
};

export type SideboardDecision = {
  actionId: string;
  candidateIds: string[];
  initialMainDeckIds: string[];
  maximum: number;
  minimum: number;
  prompt?: string;
};

type Zone = "main" | "sideboard";

type EngineDecision = {
  kind?: string;
  choice?: { candidateCardInstanceIds?: unknown[]; kind?: string; maximum?: number; minimum?: number; prompt?: string } | null;
  options?: Array<{ decisions?: Record<string, unknown>; id?: string; kind?: string }> | null;
} | null | undefined;

type MatchState = {
  gameNumber?: number;
  gamesToWin?: number;
  phase?: string;
  winnerPlayerId?: string | null;
  winsByPlayerId?: Record<string, number>;
} | null | undefined;

type CardGroup = { card: SideboardCard; ids: string[]; key: string };

const TYPE_ORDER = ["Creature", "Planeswalker", "Battle", "Instant", "Sorcery", "Artifact", "Enchantment", "Land"];
const TYPE_LABELS: Record<string, string> = {
  Artifact: "Artifacts", Battle: "Battles", Creature: "Creatures", Enchantment: "Enchantments",
  Instant: "Instants", Land: "Lands", Other: "Other", Planeswalker: "Planeswalkers", Sorcery: "Sorceries",
};

// The sideboarding decision as the Engine sends it, or null for any other decision.
// eslint-disable-next-line react-refresh/only-export-components -- shared with the table renderer.
export function sideboardDecision(decision: EngineDecision, fallbackInitialMainDeckIds: string[] = []): SideboardDecision | null {
  const choice = decision?.choice;
  const option = (decision?.options ?? []).find((action) => action?.kind === "chooseResolution") ?? decision?.options?.[0];
  if (decision?.kind !== "sideboarding" || choice?.kind !== "cardSelection" || !option?.id) return null;
  const candidateIds = (choice.candidateCardInstanceIds ?? []).map(String);
  const declared = option.decisions?.initialMainDeckIds;
  const initialMainDeckIds = (Array.isArray(declared) ? declared : fallbackInitialMainDeckIds).map(String);
  return {
    actionId: String(option.id),
    candidateIds,
    initialMainDeckIds: initialMainDeckIds.filter((id: string) => candidateIds.includes(id)),
    maximum: Number(choice.maximum ?? candidateIds.length),
    minimum: Number(choice.minimum ?? 0),
    prompt: choice.prompt,
  };
}

// "Game 3 · 1–1" for a match of several games, the seat's own wins first.
// eslint-disable-next-line react-refresh/only-export-components -- shared with the table renderer.
export function matchScoreLabel(matchState: MatchState, seatPlayerId?: string) {
  const wins = matchState?.winsByPlayerId;
  if (!matchState || Number(matchState.gamesToWin ?? 1) <= 1 || !wins || typeof wins !== "object") return "";
  const ids = Object.keys(wins).sort((left, right) => Number(right === seatPlayerId) - Number(left === seatPlayerId));
  const score = ids.map((id) => Number(wins[id] ?? 0)).join("–");
  const gameNumber = Number(matchState.gameNumber ?? 1);
  if (matchState.phase === "complete" || matchState.winnerPlayerId) return `Match over · ${score}`;
  // The Engine reports the finished game's number until the next game starts.
  if (matchState.phase === "sideboarding") return `Before game ${gameNumber + 1} · ${score}`;
  return `Game ${gameNumber} · ${score}`;
}

type SeatView = {
  decision?: { kind?: string; playerId?: string } | null;
  matchState?: MatchState;
  state?: { players?: Array<{ id?: string; sideboard?: unknown }> } | null;
} | null | undefined;

// The Engine skips sideboarding for a deck without a sideboard (a 75-card main deck, say):
// without this note the next game just starts and the sideboard step looks lost.
// eslint-disable-next-line react-refresh/only-export-components -- shared with the table renderer.
export function noSideboardNote(view: SeatView, seatPlayerId?: string) {
  const match = view?.matchState;
  if (!seatPlayerId || !match || Number(match.gamesToWin ?? 1) <= 1 || Number(match.gameNumber ?? 1) < 2) return "";
  if (view?.decision?.kind !== "mulligan" || view.decision.playerId !== seatPlayerId) return "";
  const sideboard = view.state?.players?.find((player) => player.id === seatPlayerId)?.sideboard;
  if (!Array.isArray(sideboard) || sideboard.length > 0) return "";
  return `Your deck has no sideboard, so there was nothing to swap before game ${match.gameNumber}. `
    + "Mark sideboard cards as Sideboard in the deck to sideboard between games.";
}

function primaryType(typeLine = "") {
  // A land creature (Dryad Arbor) counts as a land, as deck lists show it.
  if (/\bLand\b/u.test(typeLine)) return "Land";
  return TYPE_ORDER.find((type) => new RegExp(`\\b${type}\\b`, "u").test(typeLine)) ?? "Other";
}

// eslint-disable-next-line react-refresh/only-export-components -- exported for sort coverage.
export function cardManaValue(card: SideboardCard) {
  const declared = Number(card.manaValue);
  if (card.manaValue !== null && card.manaValue !== undefined && Number.isFinite(declared)) return declared;
  // Only the front face counts outside the stack (CR 202.3b / 712.4a).
  const front = String(card.manaCost ?? "").split("//")[0];
  return [...front.matchAll(/\{([^}]+)\}/gu)].reduce((total, [, symbol]) => {
    if (/^\d+$/u.test(symbol)) return total + Number(symbol);
    if (/^[XYZ]$/u.test(symbol)) return total;
    return total + 1;
  }, 0);
}

function typeRank(card: SideboardCard) {
  const index = TYPE_ORDER.indexOf(primaryType(card.typeLine));
  return index < 0 ? TYPE_ORDER.length : index;
}

// eslint-disable-next-line react-refresh/only-export-components -- exported for sort coverage.
export function groupSideboardCards(ids: string[], cardsById: Map<string, SideboardCard>): CardGroup[] {
  const groups = new Map<string, CardGroup>();
  for (const id of ids) {
    const card = cardsById.get(id) ?? { id, name: "Unknown card" };
    const key = card.name ?? id;
    const group = groups.get(key);
    if (group) group.ids.push(id);
    else groups.set(key, { card, ids: [id], key });
  }
  return [...groups.values()].sort((left, right) => {
    return typeRank(left.card) - typeRank(right.card) ||
      cardManaValue(left.card) - cardManaValue(right.card) ||
      String(left.card.name ?? "").localeCompare(String(right.card.name ?? ""));
  });
}

function byType(groups: CardGroup[]) {
  const sections = new Map<string, CardGroup[]>();
  for (const group of groups) {
    const type = primaryType(group.card.typeLine);
    sections.set(type, [...(sections.get(type) ?? []), group]);
  }
  return [...sections.entries()];
}

export default function SideboardScreen({ cards, decision, matchLabel, onHover, onSubmit }: {
  cards: SideboardCard[];
  decision: SideboardDecision;
  matchLabel?: string;
  onHover?: (card: SideboardCard | null) => void;
  onSubmit: (actionId: string, cardInstanceIds: string[]) => void;
}) {
  const [mainIds, setMainIds] = useState<string[]>(decision.initialMainDeckIds);
  const [dropZone, setDropZone] = useState<Zone | null>(null);
  const cardsById = useMemo(() => new Map(cards.map((card) => [String(card.id), card])), [cards]);
  const mainSet = useMemo(() => new Set(mainIds), [mainIds]);
  const sideboardIds = useMemo(
    () => decision.candidateIds.filter((id) => !mainSet.has(id)),
    [decision.candidateIds, mainSet],
  );
  const mainGroups = useMemo(() => groupSideboardCards(mainIds, cardsById), [mainIds, cardsById]);
  const sideboardGroups = useMemo(() => groupSideboardCards(sideboardIds, cardsById), [sideboardIds, cardsById]);
  const missingCards = decision.candidateIds.some((id) => !cardsById.has(id));
  const initialSet = useMemo(() => new Set(decision.initialMainDeckIds), [decision.initialMainDeckIds]);
  const changed = mainIds.length !== initialSet.size || mainIds.some((id) => !initialSet.has(id));
  const swaps = mainIds.filter((id) => !initialSet.has(id)).length;
  const sideboardLimit = Math.max(0, decision.candidateIds.length - decision.minimum);
  const tooSmall = mainIds.length < decision.minimum;
  const tooLarge = mainIds.length > decision.maximum;
  const valid = !tooSmall && !tooLarge;

  const move = (group: CardGroup, from: Zone) => {
    // Move the most recently added copy first, so a swap and its undo cancel out.
    const id = group.ids[group.ids.length - 1];
    if (!id) return;
    setMainIds((current) => from === "main"
      ? current.filter((candidate) => candidate !== id)
      : [...current, id]);
  };
  const onDragStart = (event: DragEvent, group: CardGroup, from: Zone) => {
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("application/x-deepdeck-sideboard", JSON.stringify({ from, key: group.key }));
  };
  const onDrop = (event: DragEvent, to: Zone) => {
    event.preventDefault();
    setDropZone(null);
    try {
      const { from, key } = JSON.parse(event.dataTransfer.getData("application/x-deepdeck-sideboard"));
      if (from === to) return;
      const group = (from === "main" ? mainGroups : sideboardGroups).find((candidate) => candidate.key === key);
      if (group) move(group, from);
    } catch {
      // Not a sideboard card: ignore the drop.
    }
  };
  const zoneProps = (zone: Zone) => ({
    className: `sideboard-zone ${zone}${dropZone === zone ? " drop-target" : ""}`,
    onDragLeave: () => setDropZone(null),
    onDragOver: (event: DragEvent) => { event.preventDefault(); setDropZone(zone); },
    onDrop: (event: DragEvent) => onDrop(event, zone),
  });
  const renderGroup = (group: CardGroup, from: Zone) => {
    const name = group.card.name ?? "Unknown card";
    return <button
      key={group.key}
      type="button"
      className="sideboard-card"
      draggable
      aria-label={`${group.ids.length} ${name}: move one to the ${from === "main" ? "sideboard" : "main deck"}`}
      title={`Move one ${name} to the ${from === "main" ? "sideboard" : "main deck"}`}
      onClick={() => move(group, from)}
      onDragStart={(event) => onDragStart(event, group, from)}
      onMouseEnter={() => onHover?.(group.card)}
      onMouseLeave={() => onHover?.(null)}
      onFocus={() => onHover?.(group.card)}
      onBlur={() => onHover?.(null)}
    >
      {group.card.imageUrl
        ? <img src={group.card.imageUrl} alt="" draggable={false} />
        : <span className="sideboard-card-fallback">{name}</span>}
      <b className="sideboard-card-count">{group.ids.length}</b>
    </button>;
  };

  return <div className="sideboard-screen" role="dialog" aria-modal="true" aria-label="Sideboarding">
    <header className="sideboard-header">
      <div>
        <h2>Sideboarding{matchLabel && <small className="sideboard-match"> · {matchLabel}</small>}</h2>
        <p>Click or drag a card to move one copy between your deck and your sideboard.</p>
      </div>
      <div className="sideboard-counts" aria-live="polite">
        <span className={tooSmall || tooLarge ? "invalid" : ""}>
          Main deck <strong>{mainIds.length}</strong>/{decision.minimum}
        </span>
        <span>Sideboard <strong>{sideboardIds.length}</strong>/{sideboardLimit}</span>
        {changed && <span className="sideboard-swaps">{swaps} swap{swaps === 1 ? "" : "s"}</span>}
      </div>
    </header>
    {tooSmall && <p className="sideboard-warning" role="alert">
      Your main deck needs at least {decision.minimum} cards: add {decision.minimum - mainIds.length} more from your sideboard.
    </p>}
    {tooLarge && <p className="sideboard-warning" role="alert">
      Your main deck can hold at most {decision.maximum} cards.
    </p>}
    {missingCards && <p className="sideboard-warning" role="status">
      Some card details are unavailable. You can still keep your current deck.
    </p>}
    <section {...zoneProps("sideboard")} aria-label={`Sideboard, ${sideboardIds.length} cards`}>
      <h3>Sideboard <small>{sideboardIds.length}</small></h3>
      <div className="sideboard-row">
        {sideboardGroups.length
          ? sideboardGroups.map((group) => renderGroup(group, "sideboard"))
          : <p className="sideboard-empty">Drop cards here to take them out of your deck.</p>}
      </div>
    </section>
    <section {...zoneProps("main")} aria-label={`Main deck, ${mainIds.length} cards`}>
      <h3>Main deck <small>{mainIds.length}</small></h3>
      <div className="sideboard-columns">
        {byType(mainGroups).map(([type, groups]) => <div key={type} className="sideboard-column">
          <h4>{TYPE_LABELS[type] ?? type} <small>{groups.reduce((total, group) => total + group.ids.length, 0)}</small></h4>
          <div className="sideboard-row">{groups.map((group) => renderGroup(group, "main"))}</div>
        </div>)}
      </div>
    </section>
    <footer className="sideboard-footer">
      <button type="button" className="subtle" disabled={!changed} onClick={() => setMainIds(decision.initialMainDeckIds)}>
        Reset to original
      </button>
      <button type="button" disabled={!valid} onClick={() => onSubmit(decision.actionId, mainIds)}>
        {changed ? "Done" : "Keep deck"}
      </button>
    </footer>
  </div>;
}
