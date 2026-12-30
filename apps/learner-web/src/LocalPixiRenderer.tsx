/* eslint-disable @typescript-eslint/no-explicit-any -- @deepdeck/pixi exposes versioned Engine JSON. */
import {
  Children,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactElement,
  type RefObject,
  type ReactNode,
} from "react";
import { createApp, h, shallowRef, type App as VueApp, type ShallowRef } from "vue";
import { createPortal } from 'react-dom';
import * as DeepDeckPixi from "@deepdeck/pixi";

import type { EngineView } from "./LocalPixiTable";
import type { DeckPresentation, MatchContext } from "./api";
import type { LiveActivity } from "./liveTable";
import BroadcastViewControls from "./BroadcastViewControls";
import {
  broadcastSettingsInput,
  loadBroadcastView,
  saveBroadcastView,
  type BroadcastSettingsInput,
  type BroadcastView,
} from "./broadcastView";
import SpectatorPerspective, { recordedCardIsHidden } from './SpectatorPerspective';
import MatchSoundControls, { tableSound, type MatchCue, type SoundSignal } from './MatchSoundControls';
import { useSoundSettings } from './sound-settings';
import { clickedPayment, clickedTap, offeredActionIds, paymentWayLabel, payWith, useAutomaticPayment, type PaymentProposal, type PaymentSource } from './paymentChoice';
import { ambientLayer, cueAmount, matchCue, type AmbientLayer, type PixiActivity, type PixiSoundState, type PixiTableSound } from "@deepdeck/pixi";
import { useObservedHeight } from './observedHeight';
import { missingArtworkRequests, resolveMissingArtwork, type ArtworkRequest } from './missingCardArtwork';
import { PIXI_LABELS } from './pixiLabels';
import { useIdleControls } from './idleControls';
import { gameLogEntries } from './gameLog';
import OpponentPlayPanel from './OpponentPlayPanel';
import { controlledDecision, decidingPlayerId } from './playerControl';
import SideboardScreen, { matchScoreLabel, noSideboardNote, sideboardDecision } from './SideboardScreen';
import {
  cardOrderLegend,
  candidateTargetIds,
  castingPaymentPresentations,
  castingXNumberChoice,
  decisionPanelActions,
  paymentLifeWarning,
  confirmPlanStep,
  selectPlanTarget,
  selectOnlyAttackDefender,
  tableChoiceCardIds,
  targetPlanStep,
  targetPlanFromAction,
  type TargetPlan,
} from "./pixiInteraction";
import { announcedChoices, openedCardChoices, type CardChoices, type OpenedCard, type OpenedChoice } from './openedCard';
import PixiNumberField from './PixiNumberField';
import { ManaCost } from './DeckVisuals';
import { singleFlight } from "./actionSequence";
import {
  adjustBlocker,
  assignedDamage,
  combatDamageChoice,
  confirmDamagePlan,
  emptyDamagePlan,
  leftoverRecipient,
  planActionId,
  toggleBlocker,
  type DamagePlan,
} from "./combatDamage";
import {
  LOOP_BREAKPOINT_LABELS,
  inLoopShortcutRange,
  isLoopShortcutProposal,
  loopBreakpointChoice,
  loopNumberPrompt,
  loopShortcutProposal,
  loopShortcutRanges,
  type LoopBreakpointKind,
} from "./loopShortcut";

type Projection = Record<string, any>;
type PixiRuntime = {
  PixiGame: any;
  /** The table with the broadcast director and its overlays (spectator modes). */
  PixiBroadcastStage: any;
  /** Who a live table waits for, from the Engine's field; a neutral wait without it. */
  pixiActivity: (activity: unknown, lastFrameAt: number) => PixiActivity | null;
  BROADCAST_PRESETS: Readonly<Record<string, Readonly<Record<string, unknown>>>>;
  BROADCAST_SETTING_KEYS: readonly string[];
  gameSessionActionPresentations: (actions: any[]) => any[];
  gameSessionCardCatalogFromDeckSelections: (
    selections: DeckPresentation[],
  ) => Record<string, unknown>;
  pixiCombatLinks: (combat: Record<string, unknown>) => any[];
  /** Whether the cards chosen answer a card choice of the Engine, and the totals it asks for. */
  pixiCardSelectionStatus: typeof DeepDeckPixi.pixiCardSelectionStatus;
  pixiCardSelectionTotals: typeof DeepDeckPixi.pixiCardSelectionTotals;
  pixiManaDistributionText: typeof DeepDeckPixi.pixiManaDistributionText;
  projectGameSessionView: (view: EngineView, options: Record<string, unknown>) => Projection;
  /** A Scryfall image URL routed through the host's image cache (PixiImageUrl.mjs). */
  pixiImageUrl: (url: string) => string;
  // The opening hand's commands, shared with the playtest (PixiMulligan.mjs).
  pixiMulliganDecisionActions: (
    decision: unknown,
    options: { events: unknown[]; freeMulligans: number },
  ) => Array<{ id: string; label: string; primary?: boolean; disabled?: boolean }>;
  // Pass turn loop shared with the site (PixiQuickPlay.mjs).
  passTurnStep: (projection: Projection, run: QuickPlayRun | null) => QuickPlayStep;
  rememberStack: (run: QuickPlayRun, projection: Projection) => QuickPlayRun;
  startPassTurn: (projection: Projection) => QuickPlayRun | null;
};
type QuickPlayRun = Record<string, any>;
type QuickPlayStep =
  | { kind: "submit"; actionId: string }
  | { kind: "wait" }
  | { kind: "stop"; reason: string };

type Interaction = {
  /** Shown on a card instead of its selection order (damage assigned to a blocker). */
  badges?: Map<string, number>;
  /** What the table's own bar asks to be clicked (Pixi `scene.tableChoice`). */
  choice?: Record<string, unknown> | null;
  orderedIds?: string[];
  selectedIds?: Set<string>;
  targetableIds?: Set<string>;
  targeting?: boolean;
  prompt?: string;
};

export type GameNoteSort = "observed" | "name" | "type" | "mana" | "quantity";

function normalizedCardName(value: unknown) {
  return String(value ?? "").normalize("NFKC").trim().toLocaleLowerCase().replace(/\s+/gu, " ");
}

// eslint-disable-next-line react-refresh/only-export-components -- exported for presentation regression coverage.
export function gameNoteCardPresentation(card: any, cardCatalog: Record<string, unknown>) {
  const cardName = normalizedCardName(card?.name);
  const presentations = Object.values(cardCatalog) as any[];
  const metadata = presentations.find((candidate) => {
    return [candidate?.name, candidate?.flavorName].some(name => normalizedCardName(name) === cardName);
  }) ?? presentations.find((candidate) => {
    return (candidate?.faces ?? []).some((face: any) => normalizedCardName(face?.name) === cardName);
  }) ?? {};
  const hasManaValue = metadata.manaValue !== null && metadata.manaValue !== undefined;
  const manaValue = Number(metadata.manaValue);
  return {
    ...card,
    imageUrl: metadata.imageUrl ?? metadata.urlFront ?? "",
    manaValue: hasManaValue && Number.isFinite(manaValue) ? manaValue : null,
    typeLine: metadata.typeLine ?? "",
  };
}

// eslint-disable-next-line react-refresh/only-export-components -- exported for presentation regression coverage.
export function sortGameNoteCards(cards: any[], sort: GameNoteSort, direction: "asc" | "desc") {
  if (sort === "observed") return [...cards];
  const multiplier = direction === "asc" ? 1 : -1;
  const text = (value: unknown) => String(value ?? "").toLocaleLowerCase();
  return [...cards].sort((left, right) => {
    if (sort === "mana") {
      const leftValue = left.manaValue !== null && left.manaValue !== undefined && Number.isFinite(Number(left.manaValue))
        ? Number(left.manaValue)
        : null;
      const rightValue = right.manaValue !== null && right.manaValue !== undefined && Number.isFinite(Number(right.manaValue))
        ? Number(right.manaValue)
        : null;
      if (leftValue === null || rightValue === null) {
        if (leftValue === rightValue) return text(left.name).localeCompare(text(right.name));
        return leftValue === null ? 1 : -1;
      }
      if (leftValue !== rightValue) return (leftValue - rightValue) * multiplier;
    } else if (sort === "quantity") {
      const comparison = (Number(left.count ?? 0) - Number(right.count ?? 0)) * multiplier;
      if (comparison !== 0) return comparison;
    } else {
      const field = sort === "type" ? "typeLine" : "name";
      const comparison = text(left[field]).localeCompare(text(right[field])) * multiplier;
      if (comparison !== 0) return comparison;
    }
    return text(left.name).localeCompare(text(right.name));
  });
}

export type StackPlaybackEntry = {
  cardInstanceId: string;
  count: number;
  durationMs: number;
  firstSequence: number;
  kind: "spell" | "stackCopy" | "activatedAbility" | "triggeredAbility";
  lastSequence: number;
  stackId: string;
};

const pixi = DeepDeckPixi as unknown as PixiRuntime;

/**
 * A card image in the table's own windows (choices, previews): through the
 * Learner's image cache like the board, a name tile while there is no image
 * yet, and one more try after a failure before keeping the tile.
 */
function TableCardImage({ url, name, alt = "" }: { url?: string; name: string; alt?: string }) {
  const src = url ? pixi.pixiImageUrl(url) : "";
  const [state, setState] = useState({ src, attempt: 0, failed: false });
  const current = state.src === src ? state : { src, attempt: 0, failed: false };
  if (!src || current.failed) return <span className="pixi-table-card-fallback" role="img" aria-label={alt || undefined}>{name}</span>;
  return <img
    key={current.attempt}
    src={src}
    alt={alt}
    onError={() => {
      if (current.attempt) setState({ ...current, failed: true });
      else window.setTimeout(() => setState({ ...current, attempt: 1 }), 1000);
    }}
  />;
}

function sceneCard(card: any, kind: string, zone: string, interaction: Interaction) {
  const id = String(card?.id ?? "");
  const selected = Boolean(interaction.selectedIds?.has(id));
  const targetable = !selected && Boolean(interaction.targetableIds?.has(id));
  const selectedIndex = interaction.orderedIds?.indexOf(id) ?? -1;
  return {
    actionable: selected || (!interaction.targeting && Boolean(card?.actionState?.actionable)),
    attachedTo: card?.state?.attachedTo ?? null,
    commander: Boolean(card?.isCommander || zone === "commandZone"),
    counters: { ...(card?.state?.counters ?? {}) },
    faceDown: Boolean(card?.faceDown),
    id: card?.id,
    imageUrl: card?.imageUrl ?? "",
    kind,
    knownToViewer: Boolean(card?.knownToViewer),
    linkedTo: card?.state?.linkedExileSourceId ?? null,
    // What it named or chose as it entered: the table draws it on the card.
    chosenValues: card?.chosenValues ?? [],
    name: card?.name ?? "Unknown card",
    raw: card,
    selectionOrder: interaction.badges?.get(id) ?? (selectedIndex >= 0 ? selectedIndex + 1 : null),
    sourceZone: card?.sourceZone ?? zone,
    tapped: Boolean(card?.state?.tapped),
    targetable,
    typeLine: card?.typeLine ?? "",
  };
}

// eslint-disable-next-line react-refresh/only-export-components -- exported for interaction regression coverage.
// Watching or replaying a match uses the table's spectator view mode; playing
// uses the player mode. Both are the same Pixi table with different layers.
export function pixiScene(
  projection: Projection,
  interaction: Interaction = {},
  spectator?: string,
  viewMode: "player" | "spectator" = "player",
) {
  const players = projection.players ?? [];
  const local = (spectator && spectator !== 'global' ? players.find((player: any) => player.key === spectator) : null)
    ?? players.find((player: any) => player.role === "human") ?? players[0];
  const scenePlayers = players.map((player: any) => {
    const isLocal = player.key === local?.key;
    const battlefield = player.zones?.battlefield ?? {};
    const zone = (id: string) => ({
      cards: (player.zones?.[id]?.cards ?? []).map(
        (card: any) => sceneCard(card, "zone", id, interaction),
      ),
      count: Number(player.zones?.[id]?.count ?? 0),
      id,
    });
    return {
      active: player.key === projection.step?.playerKey,
      battlefield: [
        ...(battlefield.lands ?? []).map(
          (card: any) => sceneCard(card, "land", "battlefield", interaction),
        ),
        ...(battlefield.creatures ?? []).map(
          (card: any) => sceneCard(card, "creature", "battlefield", interaction),
        ),
        ...(battlefield.nonCreaturePermanents ?? []).map(
          (card: any) => sceneCard(card, "other", "battlefield", interaction),
        ),
      ],
      commanderDamage: player.commanderDamage ?? [],
      hand: (player.zones?.hand ?? []).map((card: any) => {
        const presented = sceneCard(card, "hand", "hand", interaction);
        return !recordedCardIsHidden(card) && (isLocal || card?.knownToViewer || spectator === 'global')
          ? presented
          : {
              ...presented,
              actionable: false,
              faceDown: true,
              imageUrl: "",
              name: "Hidden card",
              raw: { id: presented.id, typeLine: "Card" },
              targetable: false,
              typeLine: "Card",
            };
      }),
      handCount: Number(player.zones?.handCount ?? 0),
      id: player.key,
      life: Number(player.life ?? 0),
      local: isLocal,
      mana: Object.entries(player.zones?.manaPool ?? {}).map(([symbol, amount]) => ({ symbol, amount })),
      // Untapped / all, for the watched tables.
      manaSources: player.zones?.manaSources ?? null,
      matchWins: Number(player.matchWins ?? 0),
      name: player.name,
      priority: player.key === projection.priorityPlayer?.key,
      raw: player,
      targetable: Boolean(interaction.targetableIds?.has(String(player.key))),
      zones: [zone("commandZone"), zone("graveyard"), {
        cards: Number(player.zones?.libraryCount ?? 0) ? [
          player.zones?.libraryTop
            ? sceneCard(player.zones.libraryTop, "zone", "library", interaction)
            : { faceDown: true, id: `${player.key}:library`, kind: "zone", name: "Library" },
        ] : [],
        count: Number(player.zones?.libraryCount ?? 0),
        id: "library",
      }, zone("exile")],
    };
  });
  const outcome = projection.state?.outcome;
  const winner = outcome?.winner
    ? players.find((player: any) => player.key === outcome.winner)
    : null;
  return {
    // The engine's events, for the choices the spectator's story tells.
    events: projection.state?.events ?? [],
    combat: pixi.pixiCombatLinks(projection.combat ?? {}),
    controls: {
      // Every decision lives in the decision dock; the toolbar keeps only pass priority
      // and the opening hand (`controls.actions`), the same as in the playtest.
      advanceLabel: "",
      autoPassActive: false,
      canAdvance: false,
      canPassPriority: !interaction.targeting && Boolean(projection.passAction),
      canPassStack: false,
      passStackActive: false,
      showPassPriority: !interaction.targeting && Boolean(projection.passAction),
      showAdvance: false,
      showPassStack: false,
    },
    // A host-provided win probability for the bottom seat (0–1). The table
    // never computes it and hides the bar without it.
    evaluation: viewMode === "spectator" && typeof projection.evaluation === "number" ? projection.evaluation : null,
    // Best-of-N score from the engine's matchState; null for a single game.
    match: projection.match ? {
      gameNumber: Number(projection.match.gameNumber ?? 1),
      winsNeeded: Number(projection.match.winsNeeded ?? 0),
    } : null,
    outcome: outcome ? {
      draw: !outcome.winner,
      reason: outcome.reason,
      winnerId: outcome.winner ?? null,
      winnerName: winner?.name ?? outcome.winner ?? null,
    } : null,
    phase: projection.step?.phase ?? "",
    players: scenePlayers,
    replay: false,
    viewMode,
    stack: (projection.stack ?? []).map((item: any) => ({
      card: item.card,
      detail: item.type === "spell" ? "Spell" : "Ability on the stack",
      id: item.id,
      imageUrl: item.card?.imageUrl ?? "",
      name: item.label,
      raw: item,
      targetable: Boolean(
        interaction.targetableIds?.has(String(item.id)) ||
        interaction.targetableIds?.has(String(item.card?.id)),
      ),
      type: item.type,
    })),
    tableChoice: interaction.choice ?? null,
    // The top bar names the turn and the dock the prompt; the hint only reports the end.
    status: outcome ? winner ? `GG, ${winner.name}!` : "Game over: draw" : "",
    turn: { number: projection.step?.turn ?? 1, playerName: projection.step?.playerName ?? "" },
  };
}

/** Pixi's "Attack all" / "Clear attackers" slot is usable only when the host can run it now. */
// eslint-disable-next-line react-refresh/only-export-components -- exported for interaction regression coverage.
export function withAttackShortcuts<S extends { controls: Record<string, unknown> }>(scene: S, enabled: boolean): S {
  return { ...scene, controls: { ...scene.controls, canAttackAll: enabled } };
}

type PixiEventRefs = {
  controls: RefObject<(element: HTMLElement | null) => void>;
  decision: RefObject<(element: HTMLElement | null) => void>;
  settled: RefObject<(scene: Record<string, any>) => void>;
  card: RefObject<(payload: any) => void>;
  exit: RefObject<() => void>;
  hover: RefObject<(payload: any) => void>;
  leave: RefObject<() => void>;
  pass: RefObject<() => void>;
  passTurn: RefObject<() => void>;
  // The bar of the objects chosen on the table: confirm, undo or cancel.
  choice?: RefObject<(payload: { id?: string }) => void>;
  player: RefObject<(player: any) => void>;
  stack: RefObject<(item: any) => void>;
  // Pixi "Attack all" / "Clear attackers": `{ actionIds }` to declare or withdraw.
  sequence: RefObject<(payload: { actionIds?: string[] }) => void>;
  // The match's own dock commands: keep or mulligan, by Engine action id.
  dockAction: RefObject<(payload: { id?: string }) => void>;
  // Director cues (Contract 4); the table's own sound already hears them.
  broadcast?: RefObject<(cue: unknown) => void>;
  // What the table's audio reports: the theme playing, a needed click, an error.
  soundState?: RefObject<((state: PixiSoundState) => void) | undefined>;
  // Broadcast stage: the director's time-lapse rate for the shown frame, and full-screen holds (ms).
  playbackRate?: RefObject<((rate: number) => void) | undefined>;
  hold?: RefObject<((ms: number) => void) | undefined>;
};

/** What the spectator stage receives besides the table props (`PixiBroadcastStage`). */
export type BroadcastStageProps = {
  /** Replay: every frame as a light scene, for the director; null live. */
  scenes: Record<string, unknown>[] | null;
  frameIndex: number;
  playing: boolean;
  settings: BroadcastSettingsInput;
};
const SPECTATOR_STAGE: BroadcastStageProps = { scenes: null, frameIndex: 0, playing: true, settings: 'spectator' };

/** Host settings for every Pixi table: Learner branding, English text, no diagnostics. */
export const PIXI_HOST_PROPS = {
  brandName: "Deep Deck Learner",
  cardBackUrl: "/api/scryfall-backs/normal/0/a/0aeebaf5-8c7d-4636-9e82-8c27447861f7.jpg",
  // Mana symbols through the Learner's own cache: the browser never calls svgs.scryfall.io.
  manaSymbolBaseUrl: "/api/scryfall-symbols/card-symbols/",
  labels: PIXI_LABELS,
  showDiagnostics: false,
} as const;

// eslint-disable-next-line react-refresh/only-export-components -- exported for the spectator context regression test.
export function mountPixi(
  host: HTMLDivElement,
  initialScene: Record<string, unknown>,
  events: PixiEventRefs,
  mode: "play" | "replay",
  initialStage: BroadcastStageProps = SPECTATOR_STAGE,
) {
  const currentScene = shallowRef(initialScene);
  // Contract 2, set by the host after mounting: spectators only, a player's table never passes it on.
  const currentMatchContext = shallowRef<MatchContext | null>(null);
  // Live tables: who the game waits for, a player or the Engine; null says nothing.
  const currentActivity = shallowRef<PixiActivity | null>(null);
  // Spectator modes render the broadcast stage (the table plus the director); a player's table stays PixiGame.
  // Mounted with the director's frames already there, so the first frame's intro and cold open play.
  const currentStage = shallowRef<BroadcastStageProps>(initialStage);
  // The table's sound (settings, cue, music layer, decklists), set by the host after mounting.
  const currentSound = shallowRef<PixiTableSound | null>(null);
  const spectator = mode === "replay";
  const vue = createApp({
    render: () => h(spectator ? pixi.PixiBroadcastStage : pixi.PixiGame, {
      ...PIXI_HOST_PROPS,
      mode,
      scene: currentScene.value,
      matchContext: spectator ? currentMatchContext.value : null,
      activity: currentActivity.value,
      sound: currentSound.value,
      onSoundState: (state: PixiSoundState) => events.soundState?.current?.(state),
      ...(spectator ? {
        ...currentStage.value,
        "onUpdate:playbackRate": (rate: number) => events.playbackRate?.current?.(rate),
        onHold: (ms: number) => events.hold?.current?.(ms),
      } : {}),
      onControlsReady: (element: HTMLElement | null) => events.controls.current(element),
      onDecisionHostReady: (element: HTMLElement | null) => events.decision.current(element),
      onVisualSettled: (scene: Record<string, any>) => events.settled.current(scene),
      onCardClick: (payload: any) => events.card.current(payload),
      onCardHover: (payload: any) => events.hover.current(payload),
      onCardLeave: () => events.leave.current(),
      onExit: () => events.exit.current(),
      onPassPriority: () => events.pass.current(),
      onDockAction: (payload: any) => events.dockAction.current(payload),
      onTogglePassTurn: () => events.passTurn.current(),
      onPlayerClick: (player: any) => events.player.current(player),
      onStackClick: (item: any) => events.stack.current(item),
      onTableChoice: (payload: { id?: string }) => events.choice?.current(payload),
      onAttackAll: (payload: any) => events.sequence.current(payload),
      onClearAttackers: (payload: any) => events.sequence.current(payload),
      onBroadcastCue: (cue: unknown) => events.broadcast?.current?.(cue),
    }),
  });
  vue.config.errorHandler = (error) => {
    console.warn("Pixi table runtime error", error);
  };
  vue.mount(host);
  return { currentScene, currentActivity, currentMatchContext, currentStage, currentSound, vue };
}

/** The one place for the current decision: docked in Pixi's side column when
 *  it offers a host, otherwise floating above the toolbar. */
export function DecisionDock({ host, children }: { host: HTMLElement | null; children: ReactNode }) {
  const dock = <div className={`pixi-decision-dock${host ? " docked" : ""}`} role="region" aria-label="Current decision">
    {children}
  </div>;
  return host ? createPortal(dock, host) : dock;
}

// A dock fragment counts as empty when every conditional panel in it rendered nothing.
function hasDockContent(node: ReactElement): boolean {
  return Children.toArray((node.props as { children?: ReactNode }).children).length > 0;
}

function actionLabel(action: any) {
  return String(action?.label ?? action?.kind ?? action?.id ?? "Choose action")
    .replace(/^Choose\s+/u, "");
}

// The palette label, with the life its automatic mana payment costs.
function paidActionLabel(action: any, state: unknown) {
  const warning = paymentLifeWarning(action, state);
  return warning ? `${actionLabel(action)} — ${warning}` : actionLabel(action);
}

// A sentence with its mana symbols drawn: "How much {U}?".
function manaText(text: string): ReactNode[] {
  return text.split(/((?:\{[^{}]+\})+)/u).filter(Boolean).map((part, index) => part.startsWith("{")
    ? <ManaCost key={index} value={part} />
    : part);
}

const ZONE_LABELS: Record<string, string> = {
  exile: "Exile",
  graveyard: "Graveyard",
  hand: "Hand",
  library: "Library",
};

function zoneLabel(zone: unknown) {
  return ZONE_LABELS[String(zone ?? "")] ?? String(zone ?? "");
}

// "Searched: hand (4), library (21)": what the engine let the chooser see.
function revealedCardsLegend(cards: any[]) {
  const counts = new Map<string, number>();
  for (const card of cards) counts.set(zoneLabel(card.sourceZone), (counts.get(zoneLabel(card.sourceZone)) ?? 0) + 1);
  return `Searched: ${[...counts].map(([zone, count]) => `${zone.toLowerCase()} (${count})`).join(", ")}`;
}

/**
 * The selection a card choice starts with. A search that shows the cards it
 * looked through ("any number" of the cards found, as Surgical Extraction)
 * starts with every card found chosen, when they all fit: the usual play is
 * to take them all, and the player can still drop some or choose none.
 */
// eslint-disable-next-line react-refresh/only-export-components -- exported for selection regression coverage.
export function initialCardSelection(cardChoice: any): string[] {
  const initial = cardChoice?.initialSelectedCardIds ?? [];
  if (initial.length || !cardChoice?.revealedCards?.length || cardChoice.kind === "cardOrder") return initial;
  const ids = (cardChoice.cards ?? []).map((card: any) => String(card.id));
  return ids.length > 0 && ids.length <= Number(cardChoice.maximum ?? 0) ? ids : [];
}

// The cards of the choice window: the choosable cards off the table, then
// every card a visibility grant reveals for this decision, choosable ones
// first within each zone, each card once.
// eslint-disable-next-line react-refresh/only-export-components -- exported for visibility regression coverage.
export function choiceWindowCardList(zoneCards: any[], revealedCards: any[]) {
  const revealedIds = new Set(revealedCards.map((card: any) => String(card.id)));
  const zones = [...new Set(revealedCards.map((card: any) => String(card.sourceZone ?? "")))];
  const ordered = zones.flatMap((zone) => {
    const inZone = revealedCards.filter((card: any) => String(card.sourceZone ?? "") === zone);
    return [
      ...inZone.filter((card: any) => card.selectable !== false),
      ...inZone.filter((card: any) => card.selectable === false),
    ];
  });
  return [
    ...zoneCards.filter((card: any) => !revealedIds.has(String(card.id))),
    ...ordered.map((card: any) => ({ ...card, revealed: true })),
  ];
}

// eslint-disable-next-line react-refresh/only-export-components -- exported for visibility regression coverage.
export function visibleCardNameChoices(projection: Projection) {
  const players = projection.players ?? [];
  const local = players.find((player: any) => player.role === "human") ?? players[0];
  const cards = players.flatMap((player: any) => [
    ...(player.zones?.graveyard?.cards ?? []),
    ...(player.zones?.exile?.cards ?? []),
    ...(player.zones?.hand ?? []).filter(
      (card: any) => player.key === local?.key || card?.knownToViewer,
    ),
  ]);
  return [...new Map(cards
    .filter((card: any) => card?.id && card?.name)
    .map((card: any) => [String(card.id), card])).values()];
}

// The Engine transports its complete event log with every session view. Convert only newly
// observed stack insertions into short visual frames; rules execution itself never waits.
// eslint-disable-next-line react-refresh/only-export-components -- exported for playback regression coverage.
export function stackEventPlaybackEntries(events: any[], afterSequence: number) {
  const entries: StackPlaybackEntry[] = [];
  // Iterations replayed by a loop shortcut are not animated one by one.
  const loopRanges = loopShortcutRanges(events ?? []);
  for (const event of events ?? []) {
    const sequence = Number(event?.sequence ?? 0);
    if (loopRanges.length && inLoopShortcutRange(sequence, loopRanges)) continue;
    const kind = ({
      activatedAbilityPutOnStack: "activatedAbility",
      cardCycled: "activatedAbility",
      cardTypecycled: "activatedAbility",
      equipAbilityPutOnStack: "activatedAbility",
      reflexiveTriggeredAbilityPutOnStack: "triggeredAbility",
      spellCast: "spell",
      stackObjectCopied: "stackCopy",
      triggeredAbilityCopied: "triggeredAbility",
      triggeredAbilityPutOnStack: "triggeredAbility",
    } as Record<string, StackPlaybackEntry["kind"] | undefined>)[String(event?.kind)];
    if (!kind || sequence <= afterSequence) continue;
    const cardInstanceId = String(event?.cardInstanceId ?? "");
    const stackId = String(event?.detail?.stackId ?? `stack-event:${sequence}`);
    const previous = entries.at(-1);
    if (
      kind === "triggeredAbility" &&
      previous?.kind === kind &&
      previous.cardInstanceId === cardInstanceId &&
      sequence === previous.lastSequence + 1
    ) {
      previous.count += 1;
      previous.durationMs = 3;
      previous.lastSequence = sequence;
      continue;
    }
    entries.push({
      cardInstanceId,
      count: 1,
      durationMs: 300,
      firstSequence: sequence,
      kind,
      lastSequence: sequence,
      stackId,
    });
  }
  return entries;
}

function projectedCardById(projection: Projection, cardInstanceId: string) {
  const originalCopyId = cardInstanceId.match(/^copy:spell:(.*):\d+$/u)?.[1];
  const candidateIds = new Set([cardInstanceId, originalCopyId].filter(Boolean));
  const stackCard = (projection.stack ?? [])
    .find((item: any) => candidateIds.has(String(item?.card?.id ?? "")))?.card;
  if (stackCard) return stackCard;
  for (const player of projection.players ?? []) {
    const battlefield = player.zones?.battlefield ?? {};
    const cards = [
      ...(player.zones?.hand ?? []),
      ...(player.zones?.graveyard?.cards ?? []),
      ...(player.zones?.exile?.cards ?? []),
      ...(player.zones?.commandZone?.cards ?? []),
      ...(player.zones?.sideboard?.cards ?? []),
      ...(battlefield.lands ?? []),
      ...(battlefield.creatures ?? []),
      ...(battlefield.nonCreaturePermanents ?? []),
    ];
    const found = cards.find((card: any) => candidateIds.has(String(card?.id ?? "")));
    if (found) return found;
  }
  return null;
}

// eslint-disable-next-line react-refresh/only-export-components -- exported for playback regression coverage.
export function sceneWithStackPlayback(
  scene: Record<string, any>,
  projection: Projection,
  playback: StackPlaybackEntry | undefined,
) {
  if (!playback) return scene;
  const event = (projection.state?.events ?? []).find(
    (candidate: any) => Number(candidate?.sequence) === playback.firstSequence,
  );
  const card = projectedCardById(projection, playback.cardInstanceId);
  const name = String(card?.name ?? event?.detail?.cardName ?? "Unknown card");
  const activity = playback.kind === "spell"
    ? "Spell cast"
    : playback.kind === "stackCopy"
      ? "Stack object copied"
      : playback.kind === "triggeredAbility" ? "Triggered ability" : "Activated ability";
  const count = playback.count > 1 ? ` ×${playback.count}` : "";
  const stack = [...(scene.stack ?? [])];
  const existing = stack.findIndex((item: any) => item.id === playback.stackId);
  // Its controller stays the engine's: the stack object's, else the player the event names.
  const controllerId = stack[existing]?.raw?.controllerKey ?? event?.playerId ?? null;
  const replayItem = {
    controllerId,
    card: card ?? { id: playback.cardInstanceId, imageUrl: "", name },
    detail: `${activity}${count}`,
    id: playback.stackId,
    imageUrl: card?.imageUrl ?? "",
    name: `${name} — ${activity}${count}`,
    raw: { event, playback },
    targetable: false,
    type: playback.kind,
  };
  if (existing >= 0) stack[existing] = { ...stack[existing], ...replayItem };
  else stack.push(replayItem);
  return {
    ...scene,
    replay: true,
    stack,
    status: `${activity}${count}: ${name}`,
  };
}

/** Commander's first mulligan costs no card (`freeMulligans` of the game the Learner starts). */
function freeMulligans(projection: Projection) {
  return (projection.players ?? []).some((player: any) => (player.zones?.commandZone?.cards ?? []).some((card: any) => card?.isCommander)) ? 1 : 0;
}

function abstractResolutionLabel(action: any, projection: Projection) {
  const label = actionLabel(action);
  if (projection.decisionSourceCard?.name !== "Ponder") return label;
  const decisionId = projection.decision?.choice?.decisionId;
  const selected = decisionId ? action?.decisions?.[decisionId]?.[0] : null;
  if (selected === "Decline") return "Keep the current order";
  if (selected === "Perform the optional effects") return "Shuffle the library";
  return label;
}

/** Pixi's `activity` prop, with how far behind the watched table is. */
function liveNotice(live: LiveActivity | null): PixiActivity | null {
  const activity = live && pixi.pixiActivity(live.activity, live.lastFrameAt);
  return activity && live.behind ? { ...activity, behind: live.behind } : activity;
}

export default function LocalPixiRenderer({ flags, deckSelections, cardCatalog: replayCardCatalog, matchContext = null, matchup, mode = "play", view, onAction, onActionSequence, actionsBusy = false, live = null, onExit, spectatorPerspective, onSpectatorPerspectiveChange, soundEpoch = 0, controlledPlayerId, onHideHand, playbackControls, directorViews, frameIndex = 0, playing = true, onPlaybackRate, onHold }: {
  deckSelections: DeckPresentation[];
  cardCatalog?: Record<string, unknown>;
  /** Spectator views only (`mode="replay"`): decklists, top cards, plans and answers per seat. */
  matchContext?: MatchContext | null;
  matchup: string;
  /** Each player's flag, by Engine player id, drawn before the name. */
  flags?: Record<string, { name: string; url: string }>;
  mode?: "play" | "replay";
  controlledPlayerId?: string;
  onHideHand?: () => void;
  spectatorPerspective?: string;
  onSpectatorPerspectiveChange?: (value: string) => void;
  soundEpoch?: number;
  playbackControls?: ReactNode;
  /** Replay: every frame's view, for the broadcast director (memoize once per replay). */
  directorViews?: EngineView[];
  /** Replay: the index of `view` in `directorViews`. */
  frameIndex?: number;
  /** Live: false pauses the stage's delayed clock. */
  playing?: boolean;
  /** Replay: the director's time-lapse rate for the shown frame (1 = normal). */
  onPlaybackRate?: (rate: number) => void;
  /** Replay: hold the frame this many ms (cold open, intro). */
  onHold?: (ms: number) => void;
  view: EngineView;
  onAction: (actionId: string, extra?: Record<string, unknown>) => void;
  /** Submits Engine actions one step at a time ("Attack all"); resolves when done. */
  onActionSequence?: (actionIds: string[]) => Promise<void> | void;
  /** An action is being submitted: Pixi's attack shortcuts are disabled. */
  actionsBusy?: boolean;
  /** Live: who the Engine waits for, and how many received actions are not shown yet (`behind`). */
  live?: LiveActivity | null;
  onExit: () => void;
}) {
  const isReplay = mode === "replay";
  const idleControls = useIdleControls(isReplay);
  const host = useRef<HTMLDivElement>(null);
  const vue = useRef<VueApp<Element> | null>(null);
  const sceneRef = useRef<ShallowRef<Record<string, unknown>> | null>(null);
  const activityRef = useRef<ShallowRef<PixiActivity | null> | null>(null);
  const matchContextRef = useRef<ShallowRef<MatchContext | null> | null>(null);
  const stageRef = useRef<ShallowRef<BroadcastStageProps> | null>(null);
  const [broadcastView, setBroadcastView] = useState<BroadcastView>(() => loadBroadcastView());
  const chooseBroadcastView = useCallback((value: BroadcastView) => { setBroadcastView(value); saveBroadcastView(value); }, []);
  const broadcastKey = JSON.stringify(broadcastSettingsInput(broadcastView));
  // One settings object per choice: a new identity rebuilds the director.
  const broadcastSettings = useMemo(() => JSON.parse(broadcastKey) as BroadcastSettingsInput, [broadcastKey]);
  const playbackRateRef = useRef(onPlaybackRate);
  const holdRef = useRef(onHold);
  useEffect(() => { playbackRateRef.current = onPlaybackRate; holdRef.current = onHold; }, [onPlaybackRate, onHold]);
  const [controlsHost, setControlsHost] = useState<HTMLElement | null>(null);
  const [resolvedArtwork, setResolvedArtwork] = useState<Record<string, unknown>>({});
  const controlsRef = useRef(setControlsHost);
  // Pixi's side column hosts the decision dock on wide screens; null elsewhere.
  const [decisionHost, setDecisionHost] = useState<HTMLElement | null>(null);
  const decisionHostRef = useRef(setDecisionHost);
  const [soundSignal, setSoundSignal] = useState<SoundSignal | null>(null);
  // The music follows the settled frame on screen, like the cues.
  const [ambient, setAmbient] = useState<AmbientLayer>('silent');
  const stackSoundEpoch = useRef(soundEpoch);
  const lastAudibleView = useRef<EngineView | null>(null);
  const audioEpoch = useRef(soundEpoch);
  const settledStack = useRef('');
  const soundSequence = useRef(0);
  const [soundSettings] = useSoundSettings();
  const [automaticPayment, setAutomaticPayment] = useAutomaticPayment();
  // The permanent clicked to pay that makes mana in different ways.
  const [payingCardId, setPayingCardId] = useState<string | null>(null);
  // The ability that taps other permanents to pay, and the ones clicked for it.
  const [tapping, setTapping] = useState<{ wayId: string; chosen: string[] } | null>(null);
  const [soundState, setSoundState] = useState<PixiSoundState | null>(null);
  const soundStateRef = useRef<((state: PixiSoundState) => void) | undefined>(setSoundState);
  const soundRef = useRef<ShallowRef<PixiTableSound | null> | null>(null);
  const settledRef = useRef<(scene: Record<string, any>) => void>(() => {});
  const [targetPlan, setTargetPlan] = useState<TargetPlan | null>(null);
  const [sourceChoices, setSourceChoices] = useState<any[]>([]);
  const [selectedCardIds, setSelectedCardIds] = useState<string[]>([]);
  const [numberValue, setNumberValue] = useState<number | string>(0);
  // Several ways to use an opened card: the one whose number is being typed.
  const [announcing, setAnnouncing] = useState<string | null>(null);
  // The number sent last: a refusal is about that one, not the one typed since.
  const [refusedNumber, setRefusedNumber] = useState<number | null>(null);
  const [loopBreakpoints, setLoopBreakpoints] = useState<LoopBreakpointKind[]>([]);
  const [cardNameQuery, setCardNameQuery] = useState("");
  const [actionQuery, setActionQuery] = useState("");
  const [searchedCardNames, setSearchedCardNames] = useState<string[]>([]);
  const [hoveredCard, setHoveredCard] = useState<any | null>(null);
  const [notesOpen, setNotesOpen] = useState(false);
  const [notePreview, setNotePreview] = useState<any | null>(null);
  const [noteSort, setNoteSort] = useState<GameNoteSort>("observed");
  const [noteSortDirection, setNoteSortDirection] = useState<"asc" | "desc">("asc");
  const [stackPlaybackQueue, setStackPlaybackQueue] = useState<StackPlaybackEntry[]>([]);
  const [visualError, setVisualError] = useState("");
  const playbackCursor = useRef({ sequence: 0, sessionId: "" });

  const cardCatalog = useMemo(
    () => {
      const catalog: Record<string, any> = {...pixi.gameSessionCardCatalogFromDeckSelections(deckSelections), ...replayCardCatalog};
      for (const [key, artwork] of Object.entries(resolvedArtwork)) {
        if (!catalog[key]?.imageUrl && !catalog[key]?.urlFront) catalog[key] = {...catalog[key], ...(artwork as object)};
      }
      return catalog;
    },
    [deckSelections, replayCardCatalog, resolvedArtwork],
  );
  // The decks on the table for the music theme: their decklists, else the replay's cards.
  const soundDecks = useMemo(() => deckSelections.length
    ? deckSelections.map(deck => deck.cards)
    : replayCardCatalog ? [Object.values(replayCardCatalog) as Array<Record<string, unknown>>] : [], [deckSelections, replayCardCatalog]);
  const projection = useMemo(
    () => pixi.projectGameSessionView(view, {
      cardCatalog,
      playerRoleById: controlledPlayerId
        ? Object.fromEntries((view.state?.players ?? []).map(player=>[player.id,player.id===controlledPlayerId?'human':'ai']))
        : { "local-human": "human", "local-agent": "ai" },
    }),
    [cardCatalog, view, controlledPlayerId],
  );
  const directPresentations = useMemo(
    // The loop shortcut has its own button, outside the generic action palette.
    () => pixi.gameSessionActionPresentations(
      (projection.directActions ?? []).filter((action: any) => !isLoopShortcutProposal(action)),
    ),
    [projection.directActions],
  );
  const decisionPanels = useMemo(() => decisionPanelActions(
    directPresentations,
    Boolean(
      projection.resolutionCardChoice ||
      projection.dungeonChoice ||
      projection.cardNameChoice ||
      projection.numberChoice,
    ),
  ), [
    directPresentations,
    projection.cardNameChoice,
    projection.dungeonChoice,
    projection.numberChoice,
    projection.resolutionCardChoice,
  ]);
  const automaticTargetPlan = useMemo(() => {
    const resolution = projection.resolutionTargetChoice;
    if (resolution) {
      return targetPlanFromAction({
        engineTargetActions: resolution.actions,
        engineTargetKeys: [resolution.targetKey],
        label: resolution.prompt,
      }, resolution.prompt, view.targetPrompts);
    }
    return decisionPanels.automatic
      ? targetPlanFromAction(decisionPanels.automatic, undefined, view.targetPrompts)
      : null;
  }, [decisionPanels.automatic, projection.resolutionTargetChoice, view.targetPrompts]);
  const activeTargetPlan = targetPlan ?? automaticTargetPlan;
  const seatPlayerId = controlledPlayerId
    ?? (projection.players ?? []).find((player: any) => player.role === "human")?.key;
  // Sideboarding has its own full screen; it never goes through the table's card-choice paths.
  const sideboarding = !isReplay && view.decision?.playerId === seatPlayerId
    ? sideboardDecision(view.decision, projection.resolutionCardChoice?.initialSelectedCardIds)
    : null;
  const cardChoice = sideboarding ? null : projection.resolutionCardChoice;
  // How many, and what the Engine asks of the set as a whole (total power 12 or more).
  const cardSelection = useMemo(
    () => pixi.pixiCardSelectionStatus(cardChoice, selectedCardIds),
    [cardChoice, selectedCardIds],
  );
  const cardSelectionValid: boolean = cardSelection.complete;
  const orderLegend = cardOrderLegend(cardChoice);
  // Several blockers: the player clicks them on the table instead of answering one blocker at a time.
  const damageChoice = useMemo(() => {
    if (isReplay) return null;
    const choice = combatDamageChoice(projection);
    const owner = (projection.actions ?? []).find((action: any) => action?.kind === "assignCombatDamage")?.playerId;
    // The seat also assigns the damage of the player it controls.
    const decides = [owner, decidingPlayerId(projection.decision)].includes(seatPlayerId);
    return choice && (!seatPlayerId || !owner || decides) ? choice : null;
  }, [isReplay, projection, seatPlayerId]);
  const [damagePlan, setDamagePlan] = useState<DamagePlan | null>(null);
  useEffect(() => {
    setDamagePlan((current) => {
      if (!damageChoice) return null;
      return current && current.attackerId === damageChoice.attackerId ? current : emptyDamagePlan(damageChoice);
    });
  }, [damageChoice]);
  const damageBlockerIds = useMemo(
    () => new Set<string>((damageChoice?.blockers ?? []).map((blocker) => blocker.id)),
    [damageChoice],
  );
  // The match score shown beside the turn, e.g. "Game 3 · 1–1", sideboarding included.
  const matchLabel = matchScoreLabel((view as any).matchState, seatPlayerId);
  const sideboardNote = isReplay ? "" : noSideboardNote(view as any, seatPlayerId);
  const cardNameChoice = projection.cardNameChoice;
  const dungeonChoice = projection.dungeonChoice;
  const visibleNameCards = useMemo(() => visibleCardNameChoices(projection), [projection]);
  const visibleNameCardIds = useMemo(
    () => new Set<string>(visibleNameCards.map((card: any) => String(card.id))),
    [visibleNameCards],
  );
  // A search shows every card it found in its own window; any other choice of
  // a graveyard's or exile's cards is made in that pile's viewer.
  const tableCardIds = useMemo(
    () => tableChoiceCardIds(projection, !cardChoice?.revealedCards?.length),
    [cardChoice?.revealedCards?.length, projection],
  );
  const tableChoiceCards = useMemo(
    () => (cardChoice?.cards ?? []).filter((card: any) => tableCardIds.has(String(card.id))),
    [cardChoice, tableCardIds],
  );
  const zoneChoiceCards = useMemo(
    () => (cardChoice?.cards ?? []).filter((card: any) => !tableCardIds.has(String(card.id))),
    [cardChoice, tableCardIds],
  );
  // A search of a hidden zone (Surgical Extraction, a tutor on an opponent's
  // library): the engine shows the chooser every card found while the effect
  // resolves. The window lists them all, face up, the choosable ones lit.
  const choiceWindowCards = useMemo(
    () => choiceWindowCardList(zoneChoiceCards, cardChoice?.revealedCards ?? []),
    [cardChoice, zoneChoiceCards],
  );
  const tableChoiceIds = useMemo(
    () => new Set<string>(tableChoiceCards.map((card: any) => String(card.id))),
    [tableChoiceCards],
  );
  // A permanent that asks as it enters (devour) is not on the table yet: it is named.
  const enteringName = projection.decision?.kind === "replacementChoice" ? projection.decisionSourceCard?.name ?? "" : "";
  // Every card at once, when they may all be chosen.
  const everyCardIds = useMemo<string[]>(() => cardChoice?.kind === "cardSelection"
    && cardChoice.cards.length <= Number(cardChoice.maximum)
    ? cardChoice.cards.map((card: any) => String(card.id))
    : [], [cardChoice]);
  const opened = (isReplay ? null : projection.opened) as OpenedCard | null;
  const payment = opened?.payment ?? null;
  const payableActionIds = useMemo(() => offeredActionIds(opened?.actions ?? []), [opened]);
  const tapWay = tapping ? payment?.sources.find((source) => source.actionId === tapping.wayId) ?? null : null;
  const chosenIds = useMemo(
    () => payment ? tapWay && tapping ? tapping.chosen : payment.steps.flatMap((step) => step.tapped?.length ? step.tapped : [step.cardInstanceId]) : activeTargetPlan ? activeTargetPlan.chosen : selectedCardIds,
    [activeTargetPlan, payment, selectedCardIds, tapWay, tapping],
  );
  const selectedIds = useMemo(() => new Set(chosenIds), [chosenIds]);
  const targetableIds = useMemo(() => {
    if (payment) return new Set(tapWay ? tapWay.tappable : payment.sources.map((source) => source.cardInstanceId));
    if (activeTargetPlan) return candidateTargetIds(activeTargetPlan);
    if (cardNameChoice) return visibleNameCardIds;
    const maximumReached = selectedCardIds.length >= Number(cardChoice?.maximum ?? 0);
    return new Set<string>([...tableChoiceIds].filter(
      (id) => !maximumReached || selectedIds.has(id),
    ));
  }, [activeTargetPlan, cardChoice?.maximum, cardNameChoice, selectedCardIds.length, selectedIds, tableChoiceIds, payment, tapWay, visibleNameCardIds]);
  // Keep or mulligan, then the cards for the bottom: the table's own dock, as in the playtest.
  const mulliganActions = useMemo(() => isReplay || projection.decision?.playerId !== seatPlayerId ? []
    : pixi.pixiMulliganDecisionActions(projection.decision, {
      events: projection.state?.events ?? [],
      freeMulligans: freeMulligans(projection),
    }), [isReplay, projection, seatPlayerId]);
  const bottomIds = useMemo(() => projection.decision?.kind === "mulliganBottom" && mulliganActions.length
    ? new Set<string>((projection.decision.options ?? []).map((option: any) => String(option.cardInstanceId)))
    : null, [mulliganActions, projection]);
  // Asked in the bar, so that nothing covers the cards.
  const payingWays = useMemo(
    () => payment?.sources.filter((source) => source.cardInstanceId === payingCardId) ?? [],
    [payment, payingCardId],
  );
  // What the payment asks to tap for an ability, and whom the automatic one would.
  const payTexts = useMemo(() => {
    const names = new Map<string, string>((view.state?.players ?? []).flatMap((player: any) => player.battlefield)
      .map((card: any) => [String(card.instanceId), String(card.definition?.name ?? "")]));
    const mana = (step: PaymentSource) => step.mana.map((symbol) => `{${symbol}}`).join("");
    const labels = PIXI_LABELS.tableChoice;
    return {
      prompt: tapWay ? labels.payTap.replace("{name}", names.get(tapWay.cardInstanceId) ?? "")
        .replace("{count}", String(tapWay.taps)).replace("{mana}", mana(tapWay)) : "",
      automatic: (payment?.automaticSteps ?? []).filter((step) => step.tapped?.length).map((step) => labels.payTapAutomatic
        .replace("{name}", names.get(step.cardInstanceId) ?? "")
        .replace("{cards}", (step.tapped ?? []).map((id) => names.get(id) ?? "").join(", "))
        .replace("{mana}", mana(step))),
    };
  }, [payment, tapWay, view.state]);
  const interaction = useMemo<Interaction>(() => isReplay ? { targeting: true } : bottomIds ? { targetableIds: bottomIds, targeting: true } : damageChoice && damagePlan ? ({
    badges: new Map(Object.entries(damagePlan.amounts)),
    prompt: `Click a blocker to deal it lethal damage from ${damageChoice.attackerName}.`,
    selectedIds: new Set(Object.keys(damagePlan.amounts)),
    targetableIds: damagePlan.confirmed ? new Set<string>() : new Set(
      [...damageBlockerIds].filter((id) => damagePlan.amounts[id] || assignedDamage(damagePlan) < damagePlan.total),
    ),
    targeting: true,
  }) : ({
    choice: payment && tapWay && tapping ? {
      cancel: true,
      chosen: tapping.chosen.length,
      confirm: false,
      maximum: tapWay.taps,
      minimum: tapWay.taps,
      prompt: payTexts.prompt,
      step: `${view.decision?.id}:pay:${payment.actionId}:${tapWay.actionId}`,
    } : payment && payingWays.length ? {
      actions: payingWays.map((way) => ({ id: way.actionId, label: paymentWayLabel(way, PIXI_LABELS.tableChoice) })),
      cancel: true,
      chosen: 0,
      confirm: false,
      prompt: PIXI_LABELS.tableChoice.payWay,
      step: `${view.decision?.id}:pay:${payment.actionId}:${payingCardId}`,
    } : payment ? {
      actions: [{ id: "automatic", label: PIXI_LABELS.tableChoice.payAutomatically }],
      cancel: true,
      chosen: payment.steps.length,
      // The Engine takes the action by itself once nothing is left to pay.
      confirm: false,
      detail: [
        payment.paid.length ? PIXI_LABELS.tableChoice.payPaid.replace("{mana}", payment.paid.map((symbol) => `{${symbol}}`).join("")) : "",
        ...payTexts.automatic,
      ].filter(Boolean).join(" · "),
      prompt: payment.costLeft ? PIXI_LABELS.tableChoice.payPromptLeft.replace("{cost}", payment.costLeft)
        : payment.cost ? PIXI_LABELS.tableChoice.payPrompt.replace("{cost}", payment.cost) : PIXI_LABELS.tableChoice.payPromptAny,
      step: `${view.decision?.id}:pay:${payment.actionId}`,
    } : activeTargetPlan ? {
      ...targetPlanStep(activeTargetPlan),
      cancel: Boolean(targetPlan),
      chosen: activeTargetPlan.chosen.length,
      detail: activeTargetPlan.keys.length > 1 ? `Step ${activeTargetPlan.index + 1} of ${activeTargetPlan.keys.length}` : "",
      prompt: activeTargetPlan.prompt,
      step: `${view.decision?.id}:${activeTargetPlan.actions[0]?.id}:${activeTargetPlan.index}`,
    } : cardChoice && tableChoiceCards.length ? {
      actions: everyCardIds.length > 2
        ? [{ id: "all", label: PIXI_LABELS.tableChoice.chooseAll.replace("{count}", String(everyCardIds.length)), disabled: selectedCardIds.length === everyCardIds.length }]
        : [],
      chosen: selectedCardIds.length,
      complete: cardSelectionValid,
      // Ordering cards is confirmed even when only one is left; otherwise the bar
      // decides: a set is confirmed, one card among others is its own answer.
      confirm: cardChoice.kind === "cardOrder" || undefined,
      detail: [orderLegend, pixi.pixiCardSelectionTotals(cardSelection, PIXI_LABELS.tableChoice)].filter(Boolean).join(" · "),
      maximum: Number(cardChoice.maximum ?? 0),
      minimum: Number(cardChoice.minimum ?? 0),
      prompt: enteringName ? `${enteringName}: ${cardChoice.prompt}` : cardChoice.prompt,
      step: `${view.decision?.id}`,
    } : null,
    orderedIds: chosenIds,
    prompt: activeTargetPlan
      ? activeTargetPlan.prompt
      : cardChoice && tableChoiceCards.length
        ? cardChoice.prompt
      : cardNameChoice
        ? `${cardNameChoice.prompt} Click a visible hand, graveyard, or exile card.`
      : undefined,
    selectedIds,
    targetableIds,
    targeting: Boolean(payment || activeTargetPlan || cardChoice || cardNameChoice),
  }), [activeTargetPlan, bottomIds, cardChoice, cardNameChoice, cardSelection, cardSelectionValid, chosenIds, damageBlockerIds, damageChoice, damagePlan, enteringName, everyCardIds, isReplay, orderLegend, payTexts, payingCardId, payingWays, payment, selectedCardIds, selectedIds, tableChoiceCards.length, tapWay, tapping, targetPlan, targetableIds, view.decision?.id]);
  const localPlayerKey = useMemo(
    () => (projection.players ?? []).find((player: any) => player.role === "human")?.key as string | undefined,
    [projection.players],
  );
  const cardTexts = useMemo(() => new Map(Object.values(cardCatalog ?? {})
    .map((card: any) => [card?.name, card?.oracleText])), [cardCatalog]);
  const gameLog = useMemo(() => gameLogEntries(view, controlledPlayerId ?? localPlayerKey, 40, {
    cardText: (name) => String(cardTexts.get(name) ?? ""),
  }), [cardTexts, view, controlledPlayerId, localPlayerKey]);
  // Kept by value: the host may rebuild the same flags at each render.
  const flagsKey = JSON.stringify(flags ?? null);
  const playerFlags = useMemo(() => JSON.parse(flagsKey) as typeof flags | null, [flagsKey]);
  // Cards this player may see, by id: what the opponent's play panel can name and show.
  const visibleCard = useCallback((id: string) => {
    // The Engine sends every hand; the other players' stay face down here as on the table.
    if ((projection.players ?? []).some((player: any) => player.role !== "human"
      && (player.zones?.hand ?? []).some((card: any) => String(card?.id) === id && !card?.knownToViewer))) return null;
    const card = projectedCardById(projection, id);
    return card?.name && !card.faceDown && !card.state?.faceDown && !recordedCardIsHidden(card) ? { id, name: String(card.name), imageUrl: card.imageUrl } : null;
  }, [projection]);
  const activeStackPlayback = stackPlaybackQueue[0];
  const [settledStackId, setSettledStackId] = useState('');
  const visualMarker = useMemo(() => ({ view, epoch: soundEpoch, stack: activeStackPlayback }), [view, soundEpoch, activeStackPlayback]);
  // "Pass turn" (PixiQuickPlay.mjs): the run lives in a ref so a step never
  // re-sends; `quickPlay` only mirrors it for the button. "Attack all" is the
  // table's own slot, run below as one action sequence.
  const passTurnRun = useRef<QuickPlayRun | null>(null);
  const [quickPlay, setQuickPlay] = useState({ passTurn: false, tick: 0 });
  const localDecision = !isReplay && (projection.players ?? []).some(
    (player: any) => player.key === decidingPlayerId(projection.decision) && player.role === "human",
  );
  const quickPlayControls = useMemo(() => isReplay ? {} : {
    canPassTurn: quickPlay.passTurn || Boolean(
      localDecision && !interaction.targeting && pixi.startPassTurn(projection),
    ),
    passTurnActive: quickPlay.passTurn,
    showPassTurn: !projection.state?.outcome,
  }, [interaction.targeting, isReplay, localDecision, projection, quickPlay.passTurn]);
  const [sequenceRunning, setSequenceRunning] = useState(false);
  const attackLocked = actionsBusy || sequenceRunning || !onActionSequence;
  const scene = useMemo(
    () => {
      const base = withAttackShortcuts(pixiScene(
        projection,
        interaction,
        isReplay ? spectatorPerspective : undefined,
        isReplay ? "spectator" : "player",
      ), !attackLocked);
      return sceneWithStackPlayback(
        {
          ...base,
          players: playerFlags ? base.players.map((player: any) => ({ ...player, flag: playerFlags[player.id] })) : base.players,
          // A new key tells the live broadcast that the next game of the series starts.
          gameKey: String(view.sessionId ?? ''),
          controls: {
            ...base.controls, ...quickPlayControls,
            ...(mulliganActions.length ? { actions: mulliganActions.map((action) => ({ ...action, disabled: action.disabled || actionsBusy })), showPassTurn: false } : {}),
          },
          log: isReplay ? undefined : gameLog,
          replay: isReplay,
          subtitle: isReplay
            ? matchup || "Match replay"
            : [matchLabel, matchup].filter(Boolean).join(" · ") || undefined,
          visualMarker,
        },
        projection,
        activeStackPlayback,
      );
    },
    [actionsBusy, activeStackPlayback, attackLocked, playerFlags, gameLog, interaction, isReplay, matchLabel, matchup, mulliganActions, projection, quickPlayControls, spectatorPerspective, view, visualMarker],
  );
  // One "Attack all" / "Clear attackers" sequence at a time; clicks meanwhile are ignored.
  const sequenceHandlerRef = useRef(onActionSequence);
  useEffect(() => { sequenceHandlerRef.current = onActionSequence; }, [onActionSequence]);
  const runSequence = useMemo(() => singleFlight(
    (actionIds: string[]) => sequenceHandlerRef.current?.(actionIds),
    setSequenceRunning,
  ), []);
  const sequenceRef = useRef<(payload: { actionIds?: string[] }) => void>(() => undefined);
  useEffect(() => {
    sequenceRef.current = (payload) => {
      const actionIds = (payload?.actionIds ?? []).map(String);
      if (actionsBusy || actionIds.length === 0) return;
      void runSequence(actionIds);
    };
  }, [actionsBusy, runSequence]);
  // The cards an open choice shows (Ponder's top three, a search) sit in a hidden
  // zone: they are on none of the scene's lists, so they are added here.
  const missingArtKey = JSON.stringify(missingArtworkRequests(scene, [
    ...(cardChoice?.cards ?? []),
    ...(cardChoice?.revealedCards ?? []),
  ]));
  useEffect(() => {
    let active = true;
    for (const request of JSON.parse(missingArtKey) as ArtworkRequest[]) {
      void resolveMissingArtwork(request).then(artwork => {
        if (active && artwork) setResolvedArtwork(current => {
          const next = {...current, [request.key]: artwork};
          if (Object.keys(next).length > 512) delete next[Object.keys(next)[0]];
          return next;
        });
      });
    }
    return () => { active = false; };
  }, [missingArtKey]);
  settledRef.current = (displayed) => {
    const marker = displayed.visualMarker;
    if (!marker || marker !== visualMarker) return;
    const prior = lastAudibleView.current;
    const discontinuity = audioEpoch.current !== marker.epoch;
    audioEpoch.current = marker.epoch;
    lastAudibleView.current = marker.view;
    let cue: MatchCue | null = discontinuity ? null : matchCue(prior, marker.view);
    const stackKey = marker.stack ? `${marker.view.sessionId}:${marker.stack.firstSequence}` : '';
    if (stackKey) {
      setSettledStackId(stackKey);
      if (!discontinuity && prior?.sessionId === marker.view.sessionId && settledStack.current !== stackKey && (!cue || ['cast','ability','trigger','draw','mill','shuffle','phase','turn'].includes(cue))) {
        cue = marker.stack.kind === 'triggeredAbility' ? 'trigger' : marker.stack.kind === 'spell' ? 'cast' : 'ability';
      }
      settledStack.current = stackKey;
    }
    setAmbient(ambientLayer(marker.view));
    if (cue) setSoundSignal({ id: ++soundSequence.current, cue, amount: cueAmount(cue, prior, marker.view, marker.stack?.firstSequence) });
  };
  const initialScene = useRef(scene);
  const initialSelectionKey = JSON.stringify(
    initialCardSelection(projection.resolutionCardChoice),
  );
  const loopNumber = loopNumberPrompt(projection.numberChoice);
  // How much of one color, of mana to share between several.
  const sharedMana = projection.numberChoice?.manaDistribution ?? null;
  // Loop counts default to the maximum (accept / ask for everything); others to the minimum.
  const defaultNumber = loopNumber ? loopNumber.defaultValue : Number(projection.numberChoice?.minimum ?? 0);
  const loopProposal = isReplay ? null : loopShortcutProposal(view.decision);
  const breakpointChoice = useMemo(
    () => isReplay ? null : loopBreakpointChoice(view.decision),
    [isReplay, view.decision],
  );
  const breakpointKindsKey = breakpointChoice?.kinds.join(",") ?? "";

  const submit = useCallback((actionId: string, extra?: Record<string, unknown>) => {
    setTargetPlan(null);
    setSourceChoices([]);
    setPayingCardId(null);
    setTapping(null);
    // The Engine then asks how the opened card's action is paid, only when it matters.
    if (!extra && !automaticPayment && payableActionIds.has(actionId)) onAction("", { pay: { actionId } });
    else onAction(actionId, extra);
  }, [automaticPayment, onAction, payableActionIds]);
  const pay = useCallback((proposal: PaymentProposal) => submit("", { pay: proposal }), [submit]);
  // The Engine names the cards that can be used; one is opened to learn how, and put back without effect.
  const objectIds = useMemo(() => tableChoiceCardIds(projection, true), [projection]);
  const openedChoices = useMemo(() => openedCardChoices(opened, (id) => objectIds.has(id)), [objectIds, opened]);
  const openedNumber = (openedChoices.length === 1 ? openedChoices : openedChoices.filter((choice) => choice.action.id === announcing))
    .find((choice) => choice.number);
  // The card clicked here, until what it offers is on screen: a lone choice is then taken at once.
  const opening = useRef<string | null>(null);
  const openCard = useCallback((cardInstanceId: string, choices: CardChoices = {}) => {
    opening.current = cardInstanceId;
    submit("", { open: { cardInstanceId, choices } });
  }, [submit]);
  const closeCard = useCallback(() => {
    opening.current = null;
    setAnnouncing(null);
    submit("", { close: true });
  }, [submit]);
  // A confirmed damage plan answers the engine's blocker prompts one view at a time.
  const damageSent = useRef<string | null>(null);
  useEffect(() => {
    if (!damagePlan?.confirmed) {
      damageSent.current = null;
      return;
    }
    const actionId = planActionId(damagePlan, projection);
    if (!actionId || damageSent.current === actionId) return;
    damageSent.current = actionId;
    submit(actionId);
  }, [damagePlan, projection, submit]);

  const chooseCard = useCallback((cardId: string) => {
    if (!cardChoice || !cardChoice.cards.some((card: any) => String(card.id) === cardId)) return;
    const minimum = Number(cardChoice.minimum ?? 0);
    const maximum = Number(cardChoice.maximum ?? 0);
    if (
      cardChoice.kind !== "cardOrder" &&
      minimum === 1 &&
      maximum === 1 &&
      cardChoice.options?.[0]?.actionId
    ) {
      submit(cardChoice.options[0].actionId, { cardInstanceIds: [cardId] });
      return;
    }
    setSelectedCardIds((current) => {
      if (current.includes(cardId)) return current.filter((id) => id !== cardId);
      if (current.length >= maximum) return current;
      return [...current, cardId];
    });
  }, [cardChoice, submit]);

  const beginAction = useCallback((action: any) => {
    const plan = targetPlanFromAction(action, undefined, view.targetPrompts);
    setSourceChoices([]);
    if (!plan) {
      if (action?.id) submit(action.id);
      return;
    }
    const automaticDefender = selectOnlyAttackDefender(action, plan);
    if (automaticDefender?.actionId) {
      submit(automaticDefender.actionId);
      return;
    }
    if (automaticDefender?.plan) {
      setTargetPlan(automaticDefender.plan);
      return;
    }
    setTargetPlan(plan);
  }, [submit, view.targetPrompts]);
  useEffect(() => {
    if (!opened || opening.current !== opened.cardInstanceId || actionsBusy) return;
    opening.current = null;
    // One whose payment costs life is confirmed in the palette, never taken on one click.
    const [only, ...others] = openedChoices;
    if (only && !others.length && !only.number && !paymentLifeWarning(only.action, view.state)) beginAction(only.action);
  }, [actionsBusy, beginAction, opened, openedChoices, view.state]);
  const beginOpened = useCallback((choice: OpenedChoice) => {
    if (choice.number) setAnnouncing(choice.action.id);
    else beginAction(choice.action);
  }, [beginAction]);
  const cancelTargets = useCallback(() => {
    setTargetPlan(null);
    if (opened && openedChoices.length === 1) closeCard();
  }, [closeCard, opened, openedChoices.length]);

  const chooseEntity = useCallback((ids: string[]) => {
    if (!activeTargetPlan) return;
    const result = selectPlanTarget(activeTargetPlan, ids);
    if (!result) return;
    if (result.actionId) submit(result.actionId);
    else if (result.plan) setTargetPlan(result.plan);
  }, [activeTargetPlan, submit]);

  const chooseOnTable = useCallback((payload: { id?: string }) => {
    if (payment) {
      if (actionsBusy) return;
      const way = payingWays.find((source) => source.actionId === payload.id);
      if (tapWay && tapping) {
        if (payload.id === "undo") setTapping({ ...tapping, chosen: tapping.chosen.slice(0, -1) });
        else if (payload.id === "cancel") setTapping(null);
        return;
      }
      if (way?.taps) { setPayingCardId(null); setTapping({ wayId: way.actionId, chosen: [] }); }
      else if (way) pay(payWith(payment, [...payment.steps, way]));
      else if (payingWays.length && payload.id === "cancel") setPayingCardId(null);
      else if (payload.id === "undo") pay(payWith(payment, payment.steps.slice(0, -1)));
      else if (payload.id === "automatic") pay(payWith(payment, payment.steps, true));
      else if (payload.id === "cancel") closeCard();
      return;
    }
    if (!activeTargetPlan) {
      if (payload.id === "undo") setSelectedCardIds((current) => current.slice(0, -1));
      else if (payload.id === "all") setSelectedCardIds(everyCardIds);
      else if (payload.id === "confirm" && cardChoice) submit(cardChoice.options[0].actionId, { cardInstanceIds: selectedCardIds });
    } else if (payload.id === "undo") setTargetPlan({ ...activeTargetPlan, chosen: activeTargetPlan.chosen.slice(0, -1) });
    else if (payload.id === "cancel") cancelTargets();
    else if (payload.id === "confirm") {
      const result = confirmPlanStep(activeTargetPlan);
      if (result?.actionId) submit(result.actionId);
      else if (result?.plan) setTargetPlan(result.plan);
    }
  }, [actionsBusy, activeTargetPlan, cancelTargets, cardChoice, closeCard, everyCardIds, pay, payingWays, payment, selectedCardIds, submit, tapWay, tapping]);

  const handleCard = useCallback((payload: any) => {
    const card = payload?.card ?? payload;
    if (damageChoice) {
      const blockerId = String(card?.id ?? card?.instanceId ?? "");
      if (damageBlockerIds.has(blockerId)) {
        setDamagePlan((current) => current ? toggleBlocker(current, damageChoice, blockerId) : current);
      }
      return;
    }
    if (payment) {
      const paidId = String(card?.id ?? card?.instanceId ?? "");
      if (tapWay && tapping) {
        const tapped = actionsBusy ? null : clickedTap(payment, tapWay, tapping.chosen, paidId);
        if (tapped) setTapping({ ...tapping, chosen: tapped.chosen });
        if (tapped?.proposal) pay(tapped.proposal);
        return;
      }
      const clicked = actionsBusy ? null : clickedPayment(payment, paidId);
      if (clicked?.proposal) pay(clicked.proposal);
      else if (clicked?.ways?.length === 1) setTapping({ wayId: clicked.ways[0].actionId, chosen: [] });
      else if (clicked?.ways) setPayingCardId(paidId);
      return;
    }
    if (activeTargetPlan) {
      chooseEntity([String(card?.id ?? card?.instanceId ?? "")].filter(Boolean));
      return;
    }
    const cardId = String(card?.id ?? card?.instanceId ?? "");
    if (cardNameChoice && visibleNameCardIds.has(cardId) && card?.name) {
      submit(cardNameChoice.actionId, { cardName: String(card.name) });
      return;
    }
    if (cardChoice && tableChoiceIds.has(cardId)) {
      chooseCard(cardId);
      return;
    }
    if (card?.actionState?.opens) {
      openCard(cardId);
      return;
    }
    if (opened?.cardInstanceId === cardId) {
      if (openedChoices.length === 1) beginOpened(openedChoices[0]);
      return;
    }
    // While a card grid is open, its own resolution options are chosen there, not in a second palette.
    const choices = castingPaymentPresentations((card?.actionState?.options ?? []).filter(
      (option: any) => !(cardChoice && option?.kind === "chooseResolution"),
    ), (id) => objectIds.has(id));
    // A lone choice whose payment costs life is confirmed in the palette, never taken on one click.
    if (choices.length === 1 && !paymentLifeWarning(choices[0], view.state)) beginAction(choices[0]);
    else if (choices.length > 0) {
      const xChoice = castingXNumberChoice(choices);
      if (xChoice) setNumberValue(xChoice.minimum);
      setSourceChoices(choices);
    }
  }, [actionsBusy, activeTargetPlan, beginAction, beginOpened, cardChoice, cardNameChoice, chooseCard, chooseEntity, damageBlockerIds, damageChoice, objectIds, openCard, opened, openedChoices, pay, payment, submit, tableChoiceIds, tapWay, tapping, view.state, visibleNameCardIds]);

  const cardRef = useRef(handleCard);
  // The Pixi table shows its own large preview for table hovers; the React
  // preview below only serves the decision grids rendered here.
  const hoverRef = useRef<(payload: any) => void>(() => undefined);
  const leaveRef = useRef<() => void>(() => undefined);
  const playerRef = useRef<(player: any) => void>(() => undefined);
  const stackRef = useRef<(item: any) => void>(() => undefined);
  const passRef = useRef<() => void>(() => undefined);
  const passTurnRef = useRef<() => void>(() => undefined);
  const dockActionRef = useRef<(payload: { id?: string }) => void>(() => undefined);
  const exitRef = useRef(onExit);
  const choiceRef = useRef<(payload: { id?: string }) => void>(() => undefined);
  useEffect(() => { cardRef.current = handleCard; }, [handleCard]);
  useEffect(() => { choiceRef.current = chooseOnTable; }, [chooseOnTable]);
  useEffect(() => {
    playerRef.current = (player: any) => {
      const id = player?.key ?? player?.id;
      if (id) chooseEntity([String(id)]);
    };
    stackRef.current = (item: any) => {
      const cardId = [item?.card?.id, item?.card?.instanceId]
        .filter(Boolean)
        .map(String)
        .find((id) => tableChoiceIds.has(id));
      if (cardChoice && cardId) {
        chooseCard(cardId);
        return;
      }
      chooseEntity([
        item?.id,
        item?.card?.id,
        item?.card?.instanceId,
      ].filter(Boolean).map(String));
    };
    passRef.current = () => {
      if (projection.passAction?.id) submit(projection.passAction.id);
    };
    dockActionRef.current = (payload) => { if (payload?.id) submit(payload.id); };
    passTurnRef.current = () => {
      passTurnRun.current = passTurnRun.current || !localDecision
        ? null
        : pixi.startPassTurn(projection);
      setQuickPlay((current) => ({ ...current, passTurn: Boolean(passTurnRun.current), tick: current.tick + 1 }));
    };
  }, [cardChoice, chooseCard, chooseEntity, localDecision, projection, submit, tableChoiceIds]);
  // One quick-play step per engine view: at most one action, sent once the
  // table had a moment to show the previous one.
  useEffect(() => {
    let actionId: string | null = null;
    if (passTurnRun.current) {
      const step = pixi.passTurnStep(projection, passTurnRun.current);
      if (step.kind === "stop") passTurnRun.current = null;
      else if (step.kind === "submit") {
        passTurnRun.current = pixi.rememberStack(passTurnRun.current, projection);
        actionId = step.actionId;
      }
    }
    setQuickPlay((current) => (
      current.passTurn === Boolean(passTurnRun.current)
        ? current
        : { ...current, passTurn: Boolean(passTurnRun.current) }
    ));
    if (!actionId) return;
    const sending = actionId;
    const timer = window.setTimeout(() => submit(sending), 300);
    return () => window.clearTimeout(timer);
  }, [projection, quickPlay.tick, submit]);
  useEffect(() => { exitRef.current = onExit; }, [onExit]);
  useEffect(() => {
    setTargetPlan(null);
    setSourceChoices([]);
    setHoveredCard(null);
    setSelectedCardIds(JSON.parse(initialSelectionKey) as string[]);
    setNumberValue(defaultNumber);
    // Every breakpoint starts checked, like the Engine's default option.
    setLoopBreakpoints(breakpointKindsKey ? breakpointKindsKey.split(",") as LoopBreakpointKind[] : []);
    setCardNameQuery("");
    setActionQuery("");
    setSearchedCardNames([]);
  }, [breakpointKindsKey, defaultNumber, initialSelectionKey, view.decision?.id]);
  // A new number to announce starts at its lowest; a refused one stays as typed.
  const numberAsked = openedNumber ? `${view.decision?.id}:${openedNumber.action.id}:${openedNumber.number!.decisionId}` : "";
  const lowestAnnounced = openedNumber?.number?.minimum ?? 0;
  useEffect(() => {
    if (numberAsked) setNumberValue(lowestAnnounced);
  }, [lowestAnnounced, numberAsked]);
  useEffect(() => { setAnnouncing(null); }, [opened?.cardInstanceId, view.decision?.id]);
  useEffect(() => {
    if (!cardNameChoice || cardNameQuery.trim().length < 2) {
      setSearchedCardNames([]);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void fetch(`/api/v1/catalog/cards/autocomplete?query=${encodeURIComponent(cardNameQuery.trim())}`, {
        signal: controller.signal,
      })
        .then(async (response) => {
          if (!response.ok) throw new Error(`Card search failed (${response.status})`);
          return response.json() as Promise<{ data?: string[] }>;
        })
        .then((body) => setSearchedCardNames(Array.isArray(body.data) ? body.data : []))
        .catch((error: unknown) => {
          if (!(error instanceof DOMException && error.name === "AbortError")) {
            setSearchedCardNames([]);
          }
        });
    }, 300);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [cardNameChoice, cardNameQuery]);
  useEffect(() => {
    const events = projection.state?.events ?? [];
    const latestSequence = events.reduce(
      (latest: number, event: any) => Math.max(latest, Number(event?.sequence ?? 0)),
      0,
    );
    const sessionId = String(view.sessionId ?? "");
    if (stackSoundEpoch.current !== soundEpoch) {
      stackSoundEpoch.current = soundEpoch;
      playbackCursor.current = { sequence: latestSequence, sessionId };
      setStackPlaybackQueue([]);
      return;
    }
    if (playbackCursor.current.sessionId !== sessionId) {
      playbackCursor.current = { sequence: latestSequence, sessionId };
      setStackPlaybackQueue([]);
      return;
    }
    if (latestSequence < playbackCursor.current.sequence) {
      playbackCursor.current.sequence = latestSequence;
      setStackPlaybackQueue([]);
      return;
    }
    const additions = stackEventPlaybackEntries(events, playbackCursor.current.sequence);
    playbackCursor.current.sequence = latestSequence;
    if (additions.length) setStackPlaybackQueue((current) => [...current, ...additions]);
  }, [projection.state?.events, view.sessionId, soundEpoch]);
  useEffect(() => {
    if (!activeStackPlayback) return;
    if (settledStackId !== `${view.sessionId}:${activeStackPlayback.firstSequence}`) return;
    const timer = window.setTimeout(() => {
      setStackPlaybackQueue((current) => current.slice(1));
    }, activeStackPlayback.durationMs);
    return () => window.clearTimeout(timer);
  }, [activeStackPlayback, settledStackId, view.sessionId]);
  // The director's frames: light scenes (no stack playback), built once per replay and catalog.
  const directorScenes = useMemo(() => isReplay && directorViews
    ? directorViews.map(frame => pixiScene(
      pixi.projectGameSessionView(frame, { cardCatalog, playerRoleById: { "local-human": "human", "local-agent": "ai" } }),
      { targeting: true }, "global", "spectator"))
    : null, [cardCatalog, directorViews, isReplay]);
  const stageProps = useMemo<BroadcastStageProps>(
    () => ({ scenes: directorScenes, frameIndex, playing, settings: broadcastSettings }),
    [broadcastSettings, directorScenes, frameIndex, playing],
  );
  // Declared before the mount effect, so a table mounts with the current stage.
  const mountStage = useRef(stageProps);
  useEffect(() => { mountStage.current = stageProps; }, [stageProps]);
  useEffect(() => {
    if (!host.current) return;
    try {
      const mounted = mountPixi(host.current, initialScene.current, {
        controls: controlsRef,
        decision: decisionHostRef,
        settled: settledRef,
        card: cardRef,
        exit: exitRef,
        hover: hoverRef,
        leave: leaveRef,
        pass: passRef,
        passTurn: passTurnRef,
        player: playerRef,
        sequence: sequenceRef,
        dockAction: dockActionRef,
        choice: choiceRef,
        stack: stackRef,
        soundState: soundStateRef,
        playbackRate: playbackRateRef,
        hold: holdRef,
      }, mode, mountStage.current);
      vue.current = mounted.vue;
      sceneRef.current = mounted.currentScene;
      activityRef.current = mounted.currentActivity;
      matchContextRef.current = mounted.currentMatchContext;
      stageRef.current = mounted.currentStage;
      soundRef.current = mounted.currentSound;
    } catch (reason) {
      setVisualError(reason instanceof Error ? reason.message : "Pixi could not start.");
    }
    return () => {
      vue.current?.unmount();
      vue.current = null;
      sceneRef.current = null;
      activityRef.current = null;
      matchContextRef.current = null;
      stageRef.current = null;
      soundRef.current = null;
    };
  }, [mode]);
  // Declared after the mount effect: it also fills a freshly mounted table.
  useEffect(() => {
    if (matchContextRef.current) matchContextRef.current.value = matchContext;
  }, [matchContext, mode]);
  useEffect(() => {
    if (activityRef.current) activityRef.current.value = liveNotice(live);
  }, [live, mode]);
  useEffect(() => {
    if (sceneRef.current) sceneRef.current.value = scene;
  }, [scene]);
  useEffect(() => {
    if (stageRef.current) stageRef.current.value = stageProps;
  }, [stageProps, mode]);
  // The table plays the sound: the settings, the settled frame's cue and layer, the decklists.
  const sound = useMemo(() => tableSound({
    settings: soundSettings, signal: soundSignal, layer: ambient, decks: soundDecks,
    gameKey: view.sessionId, resetKey: `${view.sessionId}:${soundEpoch}`,
  }), [soundSettings, soundSignal, ambient, soundDecks, view.sessionId, soundEpoch]);
  useEffect(() => {
    if (soundRef.current) soundRef.current.value = sound;
  }, [sound, mode]);

  const visualDirectChoices = decisionPanels.visual;
  // The breakpoint choice shows four checkboxes instead of its 16 subset options.
  const abstractActions = breakpointChoice || mulliganActions.length ? [] : decisionPanels.abstract;
  const breakpointActionId = breakpointChoice?.actionFor(loopBreakpoints) ?? null;
  const zoneChoicePanelWidth = Math.min(
    54,
    Math.max(16, Math.min(choiceWindowCards.length, 6) * 8.25 + 1.6),
  );
  const searchableAbstractActions = abstractActions.length > 12;
  const filteredAbstractActions = searchableAbstractActions
    ? abstractActions.filter((action: any) => abstractResolutionLabel(action, projection)
      .toLocaleLowerCase()
      .includes(actionQuery.trim().toLocaleLowerCase()))
    : abstractActions;
  const cardNameSuggestions = [...new Set<string>([
    ...(cardNameChoice?.suggestions ?? []),
    ...visibleNameCards.map((card: any) => String(card.name)),
    ...searchedCardNames,
  ])].slice(0, 25);
  const sourceXChoice = castingXNumberChoice(sourceChoices);
  // Panels rendered beside Pixi anchor above its bottom toolbar, whose height grows when it wraps.
  const toolbarHeight = useObservedHeight(controlsHost?.closest(".pixi-game-controls") ?? null);
  const toolbarStyle = toolbarHeight
    ? { "--pixi-toolbar-height": `${toolbarHeight}px` } as CSSProperties
    : undefined;

  const waitingFor = !isReplay && !projection.state?.outcome && view.decision?.playerId
    && decidingPlayerId(view.decision) !== (controlledPlayerId ?? localPlayerKey)
    ? (projection.players ?? []).find((player: any) => player.key === decidingPlayerId(view.decision))?.name ?? "the other player"
    : "";
  // One player answering for another: said to the seat that answers, to the one that waits and to a replay.
  const control = projection.state?.outcome ? null : controlledDecision(view);
  // One place for every decision the player makes, in the order they arise.
  const damageLeft = damagePlan ? damagePlan.total - assignedDamage(damagePlan) : 0;
  const damageLeftover = damagePlan ? leftoverRecipient(damagePlan) : null;
  const dockContent = !isReplay && <>
    {damageChoice && damagePlan && <div className="pixi-damage-assignment" role="group" aria-label="Combat damage assignment">
      <strong>Assign {damagePlan.total} damage from {damageChoice.attackerName}</strong>
      <span>Click a blocker on the table to deal it lethal damage. Adjust with − and +.</span>
      <ul>
        {damageChoice.blockers.map((blocker) => {
          const amount = damagePlan.amounts[blocker.id] ?? 0;
          return <li key={blocker.id} className={amount >= blocker.lethal && amount > 0 ? "lethal" : undefined}>
            <span>{blocker.name} <small>lethal {blocker.lethal}</small></span>
            <button type="button" aria-label={`One less damage to ${blocker.name}`} disabled={damagePlan.confirmed || amount === 0} onClick={() => setDamagePlan((current) => current && adjustBlocker(current, blocker.id, -1))}>−</button>
            <output aria-label={`Damage to ${blocker.name}`}>{amount}</output>
            <button type="button" aria-label={`One more damage to ${blocker.name}`} disabled={damagePlan.confirmed || damageLeft === 0} onClick={() => setDamagePlan((current) => current && adjustBlocker(current, blocker.id, 1))}>+</button>
          </li>;
        })}
      </ul>
      <button type="button" disabled={damagePlan.confirmed} onClick={() => setDamagePlan((current) => current && confirmDamagePlan(current))}>
        {damageLeft > 0 && damageLeftover
          ? `Confirm · ${damageLeft} left to ${damageChoice.blockers.find((blocker) => blocker.id === damageLeftover)?.name ?? "the last blocker"}`
          : "Confirm damage"}
      </button>
    </div>}
    {cardNameChoice && <form
      className="pixi-card-name-choice"
      role="dialog"
      aria-label={cardNameChoice.prompt}
      onSubmit={(event) => {
        event.preventDefault();
        if (cardNameQuery.trim()) submit(cardNameChoice.actionId, { cardName: cardNameQuery.trim() });
      }}
    >
      <strong>{cardNameChoice.prompt}</strong>
      <span>Click a highlighted card in a visible hand, graveyard, or exile, or search any card name.</span>
      <div>
        <input
          autoFocus
          aria-label="Card name"
          list="pixi-card-name-suggestions"
          placeholder="e.g. Force of Will"
          value={cardNameQuery}
          onChange={(event) => setCardNameQuery(event.target.value)}
        />
        <datalist id="pixi-card-name-suggestions">
          {cardNameSuggestions.map((name) => <option key={name} value={name} />)}
        </datalist>
        <button type="submit" disabled={!cardNameQuery.trim()}>Choose</button>
      </div>
      {cardNameSuggestions.length > 0 && <div className="pixi-card-name-suggestions">
        {cardNameSuggestions.slice(0, 10).map((name) => <button
          key={name}
          type="button"
          onClick={() => submit(cardNameChoice.actionId, { cardName: name })}
        >{name}</button>)}
      </div>}
    </form>}
    {projection.numberChoice && <div className="pixi-action-palette">
      <strong>{loopNumber?.label ?? (sharedMana
        ? manaText(PIXI_LABELS.tableChoice.manaOf.replace("{mana}", `{${sharedMana.symbol}}`))
        : projection.numberChoice.prompt)}</strong>
      {sharedMana && <span>{manaText(pixi.pixiManaDistributionText(sharedMana, PIXI_LABELS.tableChoice))}</span>}
      <PixiNumberField
        key={view.decision?.id}
        action="Confirm"
        minimum={projection.numberChoice.minimum}
        maximum={projection.numberChoice.maximum}
        value={numberValue}
        onChange={setNumberValue}
        onConfirm={(value) => submit(projection.actions[0].id, { numberValue: value })}
      />
    </div>}
    {!activeTargetPlan && sourceXChoice && <div className="pixi-action-palette">
      <strong>Choose X</strong>
      <PixiNumberField
        label="X"
        action={PIXI_LABELS.announced.action}
        minimum={sourceXChoice.minimum}
        maximum={sourceXChoice.maximum}
        value={numberValue}
        onChange={setNumberValue}
        onConfirm={(value) => beginAction(sourceXChoice.options.get(value))}
      />
      <button type="button" className="subtle" onClick={() => setSourceChoices([])}>Cancel</button>
    </div>}
    {!activeTargetPlan && sourceChoices.length > 0 && !sourceXChoice && <div className="pixi-action-palette">
      <strong>Choose how to use this card</strong>
      <div>{sourceChoices.map((action) => <button key={action.id} type="button" onClick={() => beginAction(action)}>{paidActionLabel(action, view.state)}</button>)}</div>
      <button type="button" className="subtle" onClick={() => setSourceChoices([])}>Cancel</button>
    </div>}
    {!activeTargetPlan && !payment && opened && openedNumber && <div className="pixi-action-palette">
      <strong>{openedNumber.label}</strong>
      <PixiNumberField
        key={numberAsked}
        label={openedNumber.number!.decisionId === "xValue" ? "X" : ""}
        action={PIXI_LABELS.announced.action}
        minimum={openedNumber.number!.minimum}
        maximum={openedNumber.number!.maximum}
        value={numberValue}
        busy={actionsBusy}
        error={opened.refusal && numberValue === refusedNumber ? PIXI_LABELS.announced.refused.replace("{count}", String(refusedNumber)) : ""}
        onChange={setNumberValue}
        onConfirm={(value) => {
          setRefusedNumber(value);
          openCard(opened.cardInstanceId, announcedChoices(opened, openedNumber, value));
        }}
      />
      <button type="button" className="subtle" onClick={closeCard}>Cancel</button>
    </div>}
    {!activeTargetPlan && !payment && opened && !openedNumber && openedChoices.length > 0 && <div className="pixi-action-palette">
      <strong>Choose how to use this card</strong>
      <div>{openedChoices.map((choice) => <button key={choice.action.id} type="button" onClick={() => beginOpened(choice)}>{choice.label ?? paidActionLabel(choice.action, view.state)}</button>)}</div>
      <button type="button" className="subtle" onClick={closeCard}>Cancel</button>
    </div>}
    {!activeTargetPlan && sourceChoices.length === 0 && visualDirectChoices.length > 1 && <div className="pixi-action-palette">
      <strong>Choose an action, then its highlighted targets</strong>
      <div>{visualDirectChoices.map((action: any) => <button key={action.id} type="button" onClick={() => beginAction(action)}>{paidActionLabel(action, view.state)}</button>)}</div>
    </div>}
    {sideboardNote && <p className="pixi-sideboard-note" role="note">{sideboardNote}</p>}
    {!activeTargetPlan && sourceChoices.length === 0 && abstractActions.length > 0 && <div className={`pixi-action-palette${searchableAbstractActions ? " searchable" : ""}`}>
      <strong>{projection.decision?.choice?.prompt ?? "Choose an action"}</strong>
      {searchableAbstractActions && <label className="pixi-action-search">
        <span>Search choices</span>
        <input
          autoFocus
          type="search"
          placeholder="Type a name…"
          value={actionQuery}
          onChange={(event) => setActionQuery(event.target.value)}
        />
      </label>}
      <div>{filteredAbstractActions.map((action: any) => <button key={action.id} type="button" onClick={() => action.tableCardChoice ? beginAction(action) : submit(action.id)}>{abstractResolutionLabel(action, projection)}</button>)}</div>
      {searchableAbstractActions && filteredAbstractActions.length === 0 && <span>No matching choice.</span>}
    </div>}
    {!activeTargetPlan && sourceChoices.length === 0 && loopProposal && <div className="pixi-action-palette pixi-loop-shortcut">
      <strong>Boucle détectée</strong>
      {loopProposal.body.length > 0 && <ol className="pixi-loop-body">
        {loopProposal.body.map((label, index) => <li key={`${index}:${label}`}>{label}</li>)}
      </ol>}
      <div><button type="button" onClick={() => submit(loopProposal.actionId)}>Raccourcir la boucle</button></div>
    </div>}
    {breakpointChoice && <form
      className="pixi-action-palette pixi-loop-breakpoints"
      aria-label="Points d'arrêt de la boucle"
      onSubmit={(event) => {
        event.preventDefault();
        if (breakpointActionId) submit(breakpointActionId);
      }}
    >
      <strong>Arrêter la boucle si :</strong>
      {breakpointChoice.kinds.map((kind) => <label key={kind}>
        <input
          type="checkbox"
          checked={loopBreakpoints.includes(kind)}
          onChange={(event) => setLoopBreakpoints((current) => event.target.checked
            ? [...new Set([...current, kind])]
            : current.filter((value) => value !== kind))}
        />
        <span>{LOOP_BREAKPOINT_LABELS[kind]}</span>
      </label>)}
      <div><button type="submit" disabled={!breakpointActionId}>Confirmer</button></div>
    </form>}
    {waitingFor && <p className="pixi-decision-waiting" role="status">Waiting for {waitingFor}{control ? `, who decides for ${control.other}` : ""}…</p>}
    {!waitingFor && control && <p className="pixi-decision-waiting" role="status">You decide for {control.other}.</p>}
  </>;
  const dock = dockContent && hasDockContent(dockContent) ? dockContent : null;

  // Spectator tables dock the open watch bar below the table (player-app.css), so it covers no hand.
  return <div className={`local-pixi-layer${isReplay ? " watch-dock-below" : ""}${idleControls.idle ? " controls-idle" : ""}`} style={toolbarStyle} {...idleControls.handlers}>
    {controlsHost && createPortal(<>
      {playbackControls}
      {isReplay && control && <span className="replay-player-control" role="status">{control.decider} decides for {control.other}</span>}
      {isReplay && onSpectatorPerspectiveChange && <SpectatorPerspective view={view} value={spectatorPerspective ?? 'global'} onChange={onSpectatorPerspectiveChange} compact />}
      {isReplay && <BroadcastViewControls value={broadcastView} onChange={chooseBroadcastView} presets={pixi.BROADCAST_PRESETS ?? {}} settingKeys={pixi.BROADCAST_SETTING_KEYS ?? []} />}
      {/* Open over the table, it hides cards to click: in a game it waits behind the settings button. */}
      {isReplay ? <MatchSoundControls state={soundState} /> : <div className="pixi-in-settings">
        <label className="pixi-automatic-payment"><input type="checkbox" checked={automaticPayment} onChange={(event) => setAutomaticPayment(event.target.checked)} />Always pay costs automatically</label>
        <MatchSoundControls state={soundState} />
      </div>}
      {onHideHand && <button type="button" className="local-hide-hand" onClick={onHideHand}>Hide hand / pass screen</button>}
    </>, controlsHost)}
    <div className={`local-pixi-vue-host${isReplay ? " replay-pixi-vue-host" : ""}`} ref={host} />
    {(projection.gameNotes?.length ?? 0) > 0 && <aside className={`pixi-game-notes${notesOpen ? " open" : ""}`}>
      <button type="button" aria-expanded={notesOpen} onClick={() => setNotesOpen((open) => {
        if (open) setNotePreview(null);
        return !open;
      })}>
        <span aria-hidden="true">◉</span> Notes <b>{projection.gameNotes.length}</b>
      </button>
      {notesOpen && <div className="pixi-game-notes-panel">
        <header><strong>Cards seen</strong><button type="button" aria-label="Close notes" onClick={() => { setNotesOpen(false); setNotePreview(null); }}>×</button></header>
        <div className="pixi-game-notes-toolbar">
          <label><span>Sort cards</span><select value={noteSort} onChange={(event) => setNoteSort(event.target.value as GameNoteSort)}>
            <option value="observed">Observed order</option>
            <option value="name">Name</option>
            <option value="type">Type</option>
            <option value="mana">Mana value</option>
            <option value="quantity">Quantity</option>
          </select></label>
          <button
            type="button"
            disabled={noteSort === "observed"}
            aria-label={`Sort ${noteSortDirection === "asc" ? "descending" : "ascending"}`}
            onClick={() => setNoteSortDirection((direction) => direction === "asc" ? "desc" : "asc")}
          >{noteSortDirection === "asc" ? "↑ Asc" : "↓ Desc"}</button>
        </div>
        {projection.gameNotes.map((note: any, noteIndex: number) => <section key={`${note.sourceName}:${note.turnNumber}:${noteIndex}`}>
          <div><strong>{note.playerName}</strong><small>{note.sourceName} · turn {note.turnNumber}</small></div>
          {note.zones.map((zone: any) => <div className="pixi-game-note-zone" key={zone.zone}>
            <h4>{zone.zone === "library" ? "Library" : zone.zone === "hand" ? "Hand" : "Graveyard"}</h4>
            {zone.cards.length > 0 ? <ul>{sortGameNoteCards(
              zone.cards.map((card: any) => gameNoteCardPresentation(card, cardCatalog)),
              noteSort,
              noteSortDirection,
            ).map((card: any) => <li key={card.name}>
              <b>{card.count}×</b>
              <button
                type="button"
                onMouseEnter={() => setNotePreview(card)}
                onMouseLeave={() => setNotePreview(null)}
                onFocus={() => setNotePreview(card)}
                onBlur={() => setNotePreview(null)}
              >
                <span>{card.name}</span>
                <small>{card.typeLine || "Unknown type"} · MV {card.manaValue ?? "—"}</small>
              </button>
            </li>)}</ul> : <p>Empty</p>}
          </div>)}
          {!note.orderKnown && note.zones.some((zone: any) => zone.zone === "library") && <p className="pixi-game-note-warning">Known contents; order unknown after shuffle.</p>}
        </section>)}
      </div>}
      {notesOpen && notePreview?.imageUrl && <div className="pixi-note-card-preview" aria-hidden="true">
        <img src={notePreview.imageUrl} alt="" />
      </div>}
    </aside>}
    {!isReplay && !hoveredCard && !sideboarding && <OpponentPlayPanel sessionId={String(view.sessionId ?? '')} state={projection.state} cardById={visibleCard} image={card => <TableCardImage url={card.imageUrl} name={card.name} />} />}
    {hoveredCard?.imageUrl && <div className="pixi-hover-preview" aria-hidden="true">
      <TableCardImage url={hoveredCard.imageUrl} name={hoveredCard.name} />
    </div>}
    {visualError && <div className="pixi-visual-error" role="alert">Pixi: {visualError}</div>}
    {!isReplay && <>{dungeonChoice && <div className="pixi-dungeon-choice" role="dialog" aria-label={dungeonChoice.prompt}>
      <header>
        <strong>{dungeonChoice.prompt}</strong>
        {dungeonChoice.currentRoom && <span>Current room: {dungeonChoice.currentRoom}</span>}
      </header>
      {dungeonChoice.kind === "dungeon" ? <div className="pixi-dungeon-cards">
        {dungeonChoice.options.map((option: any) => {
          const card = dungeonChoice.cards.find((candidate: any) => String(candidate.id) === `dungeon:${option.dungeonId}`);
          return <button key={option.actionId} type="button" onClick={() => submit(option.actionId)}>
            {card?.imageUrl ? <img src={card.imageUrl} alt={card.name} /> : <span className="dungeon-card-fallback">Dungeon</span>}
            <strong>{card?.name ?? option.label}</strong>
          </button>;
        })}
      </div> : <div className="pixi-dungeon-room-choice">
        {dungeonChoice.cards[0]?.imageUrl && <img src={dungeonChoice.cards[0].imageUrl} alt={dungeonChoice.cards[0].name} />}
        <div><small>{dungeonChoice.cards[0]?.name}</small>{dungeonChoice.options.map((option: any) => <button key={option.actionId} type="button" onClick={() => submit(option.actionId)}>{option.label}</button>)}</div>
      </div>}
    </div>}
    {dock && <DecisionDock host={decisionHost}>{dock}</DecisionDock>}
    {sideboarding && <SideboardScreen
      key={view.decision?.id}
      cards={projection.resolutionCardChoice?.cards ?? []}
      decision={sideboarding}
      matchLabel={matchLabel}
      onHover={setHoveredCard}
      onSubmit={(actionId, cardInstanceIds) => submit(actionId, { cardInstanceIds })}
    />}
    {cardChoice && choiceWindowCards.length > 0 && <div
      className={`pixi-card-choice${tableChoiceCards.length && !cardChoice.revealedCards?.length ? " mixed-zone-choice" : ""}`}
      role="dialog"
      aria-label={cardChoice.prompt}
      style={tableChoiceCards.length ? undefined : {
        width: `min(calc(100vw - 2rem), ${zoneChoicePanelWidth}rem)`,
      }}
    >
      <header><div>
        <strong>{cardChoice.revealedCards?.length
          ? cardChoice.prompt
          : tableChoiceCards.length ? "Cards outside the table" : cardChoice.prompt}</strong>
        {cardChoice.revealedCards?.length > 0 && <small className="pixi-revealed-legend">{revealedCardsLegend(cardChoice.revealedCards)}</small>}
        <span>Select {cardChoice.minimum}–{cardChoice.maximum}</span>
        {orderLegend && <small className="pixi-order-legend">{orderLegend}</small>}
      </div></header>
      <div className="pixi-card-choice-grid">{choiceWindowCards.map((card: any) => {
        const order = selectedCardIds.indexOf(card.id);
        const choosable = card.selectable !== false;
        return <button
          key={card.id}
          type="button"
          className={[
            order >= 0 ? "selected" : "",
            card.revealed ? (choosable ? "choosable" : "revealed-only") : "",
          ].filter(Boolean).join(" ")}
          disabled={!choosable}
          aria-label={card.revealed ? `${card.name} (${zoneLabel(card.sourceZone)}${choosable ? "" : ", not choosable"})` : undefined}
          onClick={() => chooseCard(String(card.id))}
          onMouseEnter={() => setHoveredCard(card)}
          onMouseLeave={() => setHoveredCard(null)}
          onFocus={() => setHoveredCard(card)}
          onBlur={() => setHoveredCard(null)}
        >
          <TableCardImage url={card.imageUrl} name={card.name} />
          <span>{card.name}</span>
          {card.revealed && <small className="pixi-choice-zone">{zoneLabel(card.sourceZone)}</small>}
          {order >= 0 && <b>{order + 1}</b>}
        </button>;
      })}</div>
      {cardChoice.revealedCards?.length > 0 && <div className="pixi-choice-bulk">
        <button
          type="button"
          disabled={cardChoice.cards.length > Number(cardChoice.maximum) || selectedCardIds.length === cardChoice.cards.length}
          onClick={() => setSelectedCardIds(cardChoice.cards.map((card: any) => String(card.id)))}
        >Choose all ({cardChoice.cards.length})</button>
        <button
          type="button"
          disabled={selectedCardIds.length === 0 || Number(cardChoice.minimum) > 0}
          onClick={() => setSelectedCardIds([])}
        >Choose none</button>
      </div>}
      {(tableChoiceCards.length === 0 || cardChoice.revealedCards?.length > 0) && <button type="button" disabled={!cardSelectionValid} onClick={() => submit(cardChoice.options[0].actionId, { cardInstanceIds: selectedCardIds })}>Confirm selection ({selectedCardIds.length})</button>}
    </div>}
    </>}
  </div>;
}
