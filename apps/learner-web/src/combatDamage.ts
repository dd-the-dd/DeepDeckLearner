/* eslint-disable @typescript-eslint/no-explicit-any -- Engine actions and table cards are versioned JSON protocol values. */
/**
 * Combat damage among several blockers, chosen on the table.
 *
 * The engine asks for one blocker at a time ("Assign N damage from X to Y",
 * N from 0 to the damage left), in its own blocker order, and gives the last
 * blocker whatever is left. The player instead clicks blockers in any order:
 * a click gives lethal damage (capped by what is left), +/- adjust it, and
 * the confirmed plan is then answered prompt by prompt.
 */

export type DamageBlocker = { id: string; lethal: number; name: string };

export type DamageChoice = {
  attackerId: string;
  attackerName: string;
  /** The blockers still to receive damage, in the engine's order. */
  blockers: DamageBlocker[];
  /** The blocker the engine asks about now. */
  recipientId: string;
  /** Damage still to assign among `blockers`. */
  total: number;
};

export type DamagePlan = {
  attackerId: string;
  amounts: Record<string, number>;
  /** Blockers in click order: the leftover goes to the last one. */
  clicked: string[];
  confirmed: boolean;
  order: string[];
  total: number;
};

const ASSIGN = "assignCombatDamage";

function value(record: any, camel: string, snake: string) {
  return record?.[camel] ?? record?.[snake];
}

function battlefieldCards(projection: any): any[] {
  return (projection?.players ?? []).flatMap((player: any) => {
    const field = player?.battlefield;
    if (Array.isArray(field)) return field;
    return [
      ...(field?.creatures ?? []),
      ...(field?.lands ?? []),
      ...(field?.nonCreaturePermanents ?? []),
    ];
  });
}

function hasKeyword(card: any, keyword: string) {
  return (card?.keywords ?? []).some((entry: unknown) => String(entry).toLowerCase() === keyword);
}

/** Lethal damage for a blocker: its toughness left, or 1 against deathtouch. */
export function lethalDamage(blocker: any, deathtouch: boolean): number {
  if (deathtouch) return 1;
  const toughness = Number(blocker?.currentToughness ?? blocker?.toughness ?? 0)
    + (blocker?.currentToughness == null ? Number(blocker?.state?.toughnessModifier ?? 0) : 0);
  return Math.max(0, toughness - Number(blocker?.state?.damageMarked ?? 0));
}

/** The pending damage prompt, or null when the engine asks for something else. */
export function combatDamageChoice(projection: any): DamageChoice | null {
  const offered = (projection?.actions ?? []).filter((action: any) => action?.kind !== "passPriority");
  if (offered.length === 0 || offered.some((action: any) => action?.kind !== ASSIGN)) return null;
  const first = offered[0];
  const attackerId = String(value(first, "cardInstanceId", "card_instance_id") ?? "");
  const recipientId = String(first?.decisions?.combatDamageRecipient ?? "");
  if (!attackerId || !recipientId) return null;
  const total = Math.max(...offered.map((action: any) => Number(action?.decisions?.combatDamageAmount ?? 0)));
  const cards = new Map(battlefieldCards(projection).map((card: any) => [String(card?.id), card]));
  const attacker = cards.get(attackerId);
  const deathtouch = hasKeyword(attacker, "deathtouch");
  const ids = (projection?.combat?.blockers ?? [])
    .filter((block: any) => String(value(block, "attackerId", "attacker_id")) === attackerId)
    .map((block: any) => String(value(block, "blockerId", "blocker_id")))
    .filter((id: string) => cards.has(id));
  const start = ids.indexOf(recipientId);
  const remaining = start >= 0 ? ids.slice(start) : [recipientId];
  return {
    attackerId,
    attackerName: String(attacker?.name ?? "Attacker"),
    blockers: remaining.map((id: string) => ({
      id,
      lethal: lethalDamage(cards.get(id), deathtouch),
      name: String(cards.get(id)?.name ?? "Blocker"),
    })),
    recipientId,
    total,
  };
}

export function emptyDamagePlan(choice: DamageChoice): DamagePlan {
  return {
    attackerId: choice.attackerId,
    amounts: {},
    clicked: [],
    confirmed: false,
    order: choice.blockers.map((blocker) => blocker.id),
    total: choice.total,
  };
}

export function assignedDamage(plan: DamagePlan): number {
  return Object.values(plan.amounts).reduce((sum, amount) => sum + amount, 0);
}

/** A click: lethal damage (capped by what is left), or back to 0 when already assigned. */
export function toggleBlocker(plan: DamagePlan, choice: DamageChoice, blockerId: string): DamagePlan {
  const blocker = choice.blockers.find((entry) => entry.id === blockerId);
  if (!blocker || plan.confirmed) return plan;
  if ((plan.amounts[blockerId] ?? 0) > 0) {
    const amounts = { ...plan.amounts };
    delete amounts[blockerId];
    return { ...plan, amounts, clicked: plan.clicked.filter((id) => id !== blockerId) };
  }
  const left = plan.total - assignedDamage(plan);
  const amount = Math.min(Math.max(blocker.lethal, 1), left);
  if (amount <= 0) return plan;
  return {
    ...plan,
    amounts: { ...plan.amounts, [blockerId]: amount },
    clicked: [...plan.clicked.filter((id) => id !== blockerId), blockerId],
  };
}

/** +1 / -1 on one blocker, never past the damage left or below 0. */
export function adjustBlocker(plan: DamagePlan, blockerId: string, delta: number): DamagePlan {
  if (plan.confirmed || !plan.order.includes(blockerId)) return plan;
  const current = plan.amounts[blockerId] ?? 0;
  const left = plan.total - assignedDamage(plan);
  const next = Math.max(0, Math.min(current + delta, current + left));
  if (next === current) return plan;
  const amounts = { ...plan.amounts, [blockerId]: next };
  let clicked = plan.clicked.filter((id) => id !== blockerId);
  if (next === 0) delete amounts[blockerId];
  else clicked = [...clicked, blockerId];
  return { ...plan, amounts, clicked };
}

/** The blocker that receives the damage left unassigned at confirmation. */
export function leftoverRecipient(plan: DamagePlan): string | null {
  return plan.clicked.at(-1) ?? plan.order.at(-1) ?? null;
}

/** Locks the plan: every point of damage is placed, the leftover on `leftoverRecipient`. */
export function confirmDamagePlan(plan: DamagePlan): DamagePlan {
  const left = plan.total - assignedDamage(plan);
  const recipient = leftoverRecipient(plan);
  const amounts = { ...plan.amounts };
  if (left > 0 && recipient) amounts[recipient] = (amounts[recipient] ?? 0) + left;
  return { ...plan, amounts, confirmed: true };
}

/** The engine action answering the current prompt from a confirmed plan. */
export function planActionId(plan: DamagePlan, projection: any): string | null {
  if (!plan.confirmed) return null;
  const choice = combatDamageChoice(projection);
  if (!choice || choice.attackerId !== plan.attackerId) return null;
  const amount = Math.min(plan.amounts[choice.recipientId] ?? 0, choice.total);
  const action = (projection?.actions ?? []).find((candidate: any) =>
    candidate?.kind === ASSIGN &&
    String(candidate?.decisions?.combatDamageRecipient) === choice.recipientId &&
    Number(candidate?.decisions?.combatDamageAmount) === amount);
  return action?.id ? String(action.id) : null;
}
