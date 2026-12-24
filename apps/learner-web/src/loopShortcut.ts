/* eslint-disable @typescript-eslint/no-explicit-any -- Engine decisions and events are versioned JSON. */
// Presentation of the Engine's loop-shortcut protocol
// (external/deepdeck-engine/docs/loop-shortcut-protocol.md). The Engine detects
// and replays the loop; this file only labels its decisions and events.

export const PROPOSE_LOOP_SHORTCUT = "proposeLoopShortcut";
export const LOOP_SHORTCUT_ITERATIONS = "loopShortcutIterations";
export const LOOP_SHORTCUT_ACCEPTED_ITERATIONS = "loopShortcutAcceptedIterations";
export const LOOP_SHORTCUT_BREAKPOINTS = "loopShortcutBreakpoints";
export const LEGACY_LOOP_ITERATIONS = "loopIterations";

export const LOOP_BREAKPOINT_KINDS = ["newLegalAction", "cardToGraveyard", "draw", "lifeChange"] as const;
export type LoopBreakpointKind = (typeof LOOP_BREAKPOINT_KINDS)[number];

export const LOOP_BREAKPOINT_LABELS: Record<LoopBreakpointKind, string> = {
  newLegalAction: "Nouvelle action possible",
  cardToGraveyard: "Carte mise au cimetière",
  draw: "Pioche",
  lifeChange: "Changement de points de vie",
};

const STOP_REASON_LABELS: Record<string, string> = {
  completed: "itérations terminées",
  breakpoint: "point d'arrêt",
  divergence: "la partie a divergé",
  noFurtherEffect: "plus aucun effet",
  randomness: "hasard",
  gameEnded: "fin de partie",
  windowEnded: "fin de la fenêtre de priorité",
  shortened: "raccourcie par l'adversaire",
};

export type LoopShortcutProposal = { actionId: string; body: string[]; maximum: number };

/** The "shortcut the loop" option of a priority decision, if the Engine offers one. */
export function loopShortcutProposal(decision: any): LoopShortcutProposal | null {
  const option = (decision?.options ?? []).find((candidate: any) => candidate?.kind === PROPOSE_LOOP_SHORTCUT);
  if (!option?.id) return null;
  const body = Array.isArray(option.decisions?.loopBody) ? option.decisions.loopBody.map(String) : [];
  return { actionId: String(option.id), body, maximum: Number(option.decisions?.maximumIterations ?? 1000) };
}

/** True for actions the dedicated loop button already shows. */
export function isLoopShortcutProposal(action: any): boolean {
  return action?.kind === PROPOSE_LOOP_SHORTCUT;
}

/** Label and default value of a loop number prompt; null for other number choices. */
export function loopNumberPrompt(choice: any): { label: string; defaultValue: number } | null {
  const maximum = Number(choice?.maximum ?? 0);
  switch (choice?.decisionId) {
    case LOOP_SHORTCUT_ITERATIONS:
      return { label: "Nombre d'itérations", defaultValue: maximum };
    case LOOP_SHORTCUT_ACCEPTED_ITERATIONS:
      return { label: "Itérations acceptées (0 = refuser)", defaultValue: maximum };
    case LEGACY_LOOP_ITERATIONS:
      return { label: "Combien de fois encore ?", defaultValue: maximum };
    default:
      return null;
  }
}

function optionBreakpoints(option: any): LoopBreakpointKind[] | null {
  const values = option?.decisions?.[LOOP_SHORTCUT_BREAKPOINTS];
  if (!Array.isArray(values)) return null;
  return values.filter((value: unknown): value is LoopBreakpointKind =>
    (LOOP_BREAKPOINT_KINDS as readonly string[]).includes(String(value)));
}

export type LoopBreakpointChoice = {
  kinds: LoopBreakpointKind[];
  /** The Engine option whose subset matches `selected`, or null if none does. */
  actionFor: (selected: Iterable<LoopBreakpointKind>) => string | null;
};

/** The breakpoint choice as checkboxes over the Engine's 16 subset options. */
export function loopBreakpointChoice(decision: any): LoopBreakpointChoice | null {
  const choice = decision?.choice;
  if (choice?.kind !== "optionSelection" || choice?.decisionId !== LOOP_SHORTCUT_BREAKPOINTS) return null;
  const subsets = new Map<string, string>();
  for (const option of decision?.options ?? []) {
    const breakpoints = optionBreakpoints(option);
    if (breakpoints && option?.id) subsets.set([...breakpoints].sort().join(","), String(option.id));
  }
  if (subsets.size === 0) return null;
  const offered = Array.isArray(choice.options) ? choice.options.map(String) : [...LOOP_BREAKPOINT_KINDS];
  return {
    kinds: LOOP_BREAKPOINT_KINDS.filter((kind) => offered.includes(kind)),
    actionFor: (selected) => subsets.get([...new Set(selected)].sort().join(",")) ?? null,
  };
}

export type LoopShortcutRange = { first: number; last: number };

/** Event ranges the Engine replayed during a shortcut, to collapse in logs and animations. */
export function loopShortcutRanges(events: any[]): LoopShortcutRange[] {
  return (events ?? []).flatMap((event: any) => {
    if (event?.kind !== "loopShortcutCompleted") return [];
    const first = Number(event.detail?.firstEventSequence);
    const last = Number(event.detail?.lastEventSequence);
    return Number.isFinite(first) && Number.isFinite(last) && last >= first ? [{ first, last }] : [];
  });
}

export function inLoopShortcutRange(sequence: number, ranges: LoopShortcutRange[]): boolean {
  return ranges.some((range) => sequence >= range.first && sequence <= range.last);
}

/** "Boucle raccourcie : 6 itérations (arrêt : itérations terminées)". */
export function loopShortcutSummary(detail: any): string {
  const performed = Number(detail?.performedIterations ?? 0);
  const iterations = `${performed} itération${performed === 1 ? "" : "s"}`;
  const reason = String(detail?.stopReason ?? "");
  let stop = STOP_REASON_LABELS[reason] ?? (reason || "inconnue");
  const breakpoint = detail?.breakpoint?.kind as LoopBreakpointKind | undefined;
  if (reason === "breakpoint" && breakpoint && LOOP_BREAKPOINT_LABELS[breakpoint]) {
    stop = `${stop} · ${LOOP_BREAKPOINT_LABELS[breakpoint].toLocaleLowerCase("fr")}`;
  }
  return `Boucle raccourcie : ${iterations} (arrêt : ${stop})`;
}
