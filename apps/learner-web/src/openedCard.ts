/* eslint-disable @typescript-eslint/no-explicit-any -- Engine actions are versioned JSON protocol values. */
import type { OpenPayment } from './paymentChoice';
import { castingPaymentPresentations } from './pixiInteraction';

/** A number the Engine still waits for, and the opened card's actions that ask for it. */
export type OpenNumber = { decisionId: string; actionIds: string[]; minimum?: number; maximum?: number };

/** The choices already made for an opened card, as the Engine states them. */
export type CardChoices = { decisions?: Record<string, unknown>; [key: string]: unknown };

/** The card this seat opened (`projection.opened`): what it offers now, and what it still asks. */
export type OpenedCard = {
  cardInstanceId: string;
  actions: any[];
  choices: CardChoices;
  numbers: OpenNumber[];
  refusal: string | null;
  /** How the action taken is paid, while the Engine asks it. */
  payment?: OpenPayment | null;
};

/** One way to use the opened card; one with a `number` asks for it before the rest is listed. */
export type OpenedChoice = { action: any; label?: string; number?: OpenNumber };

export function openedCardChoices(opened: OpenedCard | null | undefined, isObject?: (id: string) => boolean): OpenedChoice[] {
  if (!opened) return [];
  const waiting = (action: any) => opened.numbers.find((number) => number.actionIds.includes(action.id));
  return [
    ...castingPaymentPresentations(opened.actions.filter((action) => !waiting(action)), isObject).map((action) => ({ action })),
    ...opened.actions.flatMap((action) => {
      const number = waiting(action);
      // The Engine shows it at one of its values: the player has not chosen that one.
      return number ? [{ action, number, label: String(action.label ?? '').replace(/\bX = \d+/u, 'X = …') }] : [];
    }),
  ];
}

/** The choices made so far with one more number, for the ability or the cast `choice` is. */
export function announcedChoices(opened: OpenedCard, choice: OpenedChoice, value: number): CardChoices {
  const decisions: Record<string, unknown> = { ...opened.choices.decisions, [choice.number!.decisionId]: value };
  if (openedCardChoices(opened).length > 1) {
    for (const id of ['abilityRuleIndex', 'castSourceZone']) {
      if (choice.action.decisions?.[id] !== undefined) decisions[id] = choice.action.decisions[id];
    }
  }
  return { ...opened.choices, decisions };
}
