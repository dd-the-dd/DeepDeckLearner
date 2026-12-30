import { useEffect, useState } from 'react';

/** A mana ability that pays part of a cost, and what it costs besides (`projection.opened.payment`). */
export type PaymentSource = { actionId: string; cardInstanceId: string; label: string; mana: string[]; life?: number; sacrificed?: number; uncounterable?: boolean;
  /** How many other permanents its cost taps, chosen among `tappable`; `tapped` once they are. */
  taps?: number; tappable?: string[]; tapped?: string[] };

/** How an action is being paid, as the Engine states it: the client knows no mana rule. */
export type OpenPayment = {
  actionId: string;
  cost?: string;
  /** What is still to pay of it, once something is paid. */
  costLeft?: string;
  paid: string[];
  steps: PaymentSource[];
  sources: PaymentSource[];
  /** What the automatic payment would make and tap, when an ability taps other permanents for it. */
  automaticSteps?: PaymentSource[];
};

/** What the Engine is told (`pay`): the abilities chosen, in order, and `confirm` to pay the rest automatically. */
export type PaymentProposal = { actionId: string; steps?: string[]; confirm?: boolean };

export function payWith(payment: OpenPayment, steps: PaymentSource[], confirm = false): PaymentProposal {
  return { actionId: payment.actionId, steps: steps.map((step) => step.actionId), ...(confirm ? { confirm } : {}) };
}

/** The step that activates `way` by tapping these permanents. */
const tapStep = (way: PaymentSource, tapped: string[]): PaymentSource => ({ ...way, actionId: `${way.actionId}=${tapped.join(',')}`, tapped });

/**
 * A permanent clicked while paying: put back when it was chosen, else tapped
 * for its mana. Several `ways` are asked; null when it cannot pay.
 */
export function clickedPayment(payment: OpenPayment, cardId: string): { proposal?: PaymentProposal; ways?: PaymentSource[] } | null {
  const ways = payment.sources.filter((source) => source.cardInstanceId === cardId);
  // An ability that taps others can be used again: it is put back by what it tapped.
  const usedBy = (step: PaymentSource) => step.tapped?.includes(cardId) || (step.cardInstanceId === cardId && !(step.tapped && ways.length));
  if (payment.steps.some(usedBy)) return { proposal: payWith(payment, payment.steps.filter((step) => !usedBy(step))) };
  if (!ways.length) return null;
  // No choice of whom to tap: all of them.
  if (ways.length === 1 && ways[0].taps && ways[0].tappable?.length === ways[0].taps) {
    return { proposal: payWith(payment, [...payment.steps, tapStep(ways[0], ways[0].tappable)]) };
  }
  return ways.length === 1 && !ways[0].taps ? { proposal: payWith(payment, [...payment.steps, ways[0]]) } : { ways };
}

/**
 * A permanent clicked for the cost of `way`, among those `chosen` so far: the
 * choice then, and the proposal once it is whole. The Engine checks it.
 */
export function clickedTap(payment: OpenPayment, way: PaymentSource, chosen: string[], cardId: string): { chosen: string[]; proposal?: PaymentProposal } | null {
  if (chosen.includes(cardId)) return { chosen: chosen.filter((id) => id !== cardId) };
  if (!way.tappable?.includes(cardId)) return null;
  const next = [...chosen, cardId];
  if (next.length < (way.taps ?? 0)) return { chosen: next };
  return { chosen: next, proposal: payWith(payment, [...payment.steps, tapStep(way, next)]) };
}

type PaymentLabels = { payLife: string; paySacrifice: string; payUncounterable: string };

/** One way a permanent pays: its mana, then what else it does. */
export function paymentWayLabel(source: PaymentSource, labels: PaymentLabels): string {
  return [
    source.mana.map((symbol) => `{${symbol}}`).join('') || source.label,
    source.uncounterable ? labels.payUncounterable : '',
    source.life && source.life > 0 ? `−${labels.payLife.replace('{count}', String(source.life))}` : '',
    source.sacrificed ? labels.paySacrifice : '',
  ].filter(Boolean).join(' · ');
}

/** The Engine's ids of the opened card's actions, those behind one presentation included. */
export function offeredActionIds(actions: Array<{ id?: string; engineTargetActions?: Array<{ id?: string }> }>): Set<string> {
  return new Set(actions.flatMap((action) => [action.id, ...(action.engineTargetActions ?? []).map((exact) => exact.id)])
    .filter((id): id is string => Boolean(id)));
}

const KEY = 'deepdeck.automaticPayment.v1';
const CHANGED = 'deepdeck-automatic-payment';
const stored = () => { try { return window.localStorage.getItem(KEY) === '1'; } catch { return false; } };

/** Whether costs are always paid automatically; off by default, kept in this browser. */
export function useAutomaticPayment(): [boolean, (on: boolean) => void] {
  const [on, setOn] = useState(stored);
  useEffect(() => {
    const follow = (event: Event) => setOn((event as CustomEvent<boolean>).detail);
    window.addEventListener(CHANGED, follow);
    return () => window.removeEventListener(CHANGED, follow);
  }, []);
  return [on, (next) => {
    try { window.localStorage.setItem(KEY, next ? '1' : '0'); } catch { /* Private mode: kept for this page only. */ }
    window.dispatchEvent(new CustomEvent<boolean>(CHANGED, { detail: next }));
  }];
}
